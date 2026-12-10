"""Job worktrees and sandboxed setup/check commands (D5, D11).

Commands are argv lists run under a sandbox: `sandbox-exec` with a generated
profile on macOS, `bwrap` elsewhere, and a refusal when neither is available.
The environment is reset to an allowlist. Checks get no network; setup gets
network (package installs) but the same write and read limits.

Test-only escape: APP_IMPROVE_TEST_NO_SANDBOX=1 runs commands unwrapped, and
only when APP_IMPROVE_TESTING=1 is also set. It exists for the test suite on
machines without a sandbox and must never be set by the daemon.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import gitutil, risk
from .paths import SECRET_PATHS
from .queue import state_dir
from .redact import redact
from .runner import kill_group

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
DEFAULT_TIMEOUT_S = 600
OUTPUT_CAP = 8000
JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

# The daemon commits the agent's edits under a fixed identity, outside any
# sandbox, with hooks off; the repo's own config is never changed.
COMMIT_IDENTITY = ["-c", "user.name=app-improve", "-c", "user.email=app-improve@localhost",
                   "-c", "commit.gpgsign=false"]
COMMIT_MESSAGE_CAP = 72
# Env files copied into the worktree (copyEnvFiles) must never be committed:
# `.env*` is always excluded, and each job adds its own copied paths.
COMMIT_EXCLUDES = [":(exclude,glob)**/.env*"]
# Staged paths matching these fail the commit (checked after `git add`).
SECRET_FILE_PATTERNS = [
    "**/.env*", "**/.npmrc", "**/.netrc", "**/.git-credentials", "**/.pypirc",
    "**/id_rsa*", "**/id_ed25519*", "**/id_ecdsa*",
    "**/*.pem", "**/*.key", "**/*.p8", "**/*.p12",
]
SLUG_MAX_WORDS = 5
SLUG_MAX_CHARS = 40

# Home-relative package-manager caches setup may write.
CACHE_PATHS = [".npm", ".cache", "Library/Caches", ".local/share/pnpm", "Library/pnpm", ".bun", ".yarn"]


class SandboxError(RuntimeError):
    """No usable sandbox: the command is refused (fail closed)."""


@dataclass
class CheckResult:
    ok: bool
    output: str = ""
    failed_command: list = field(default_factory=list)
    exit_code: int | None = None
    timed_out: bool = False


# --- worktrees ---------------------------------------------------------------

def worktrees_root():
    return state_dir() / "worktrees"


@dataclass(frozen=True)
class Worktree:
    """A job worktree and its git identity, recorded before the agent runs.

    The agent can rewrite every file in `path`, including `.git`. So the
    daemon never lets git discover the repo from there: it uses the recorded
    per-worktree `git_dir` and first checks that `.git` is still the regular
    file holding `git_file`. Persist all three on the job.
    """

    path: Path
    git_dir: str
    git_file: str

    @classmethod
    def from_job(cls, job):
        return cls(Path(job["worktree"]), job["git_dir"], job["git_file"])


class WorktreeTampered(RuntimeError):
    """The worktree's `.git` no longer matches what was recorded."""


class CommitRefused(RuntimeError):
    """The daemon refused to commit what the agent left (reason in the message)."""


def create_worktree(repo, job_id, branch, base_sha):
    """`git worktree add -b <branch> <state>/worktrees/<job_id> <base_sha>` (D11).

    Returns a Worktree with the gitdir read straight after creation.
    """
    if not JOB_ID_RE.match(job_id or ""):
        raise ValueError(f"bad job id for a worktree: {job_id!r}")
    gitutil.safe_ref(base_sha)
    if branch.startswith("-") or gitutil.run(repo, "check-ref-format", "--branch", branch, check=False).returncode:
        raise ValueError(f"bad branch name: {branch!r}")
    root = worktrees_root()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = root / job_id
    gitutil.run(repo, "worktree", "add", "-q", "-b", branch, str(path), base_sha)
    git_file = _read_git_file(path)
    if git_file is None or not git_file.startswith("gitdir: "):
        raise RuntimeError(f"git worktree add left no .git file in {path}")
    git_dir = git_file[len("gitdir: "):].strip()
    if not os.path.isabs(git_dir):
        git_dir = os.path.normpath(os.path.join(path, git_dir))
    common = gitutil.out(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not _inside(git_dir, os.path.join(common, "worktrees")):
        raise RuntimeError(f"worktree gitdir {git_dir} is not under {common}/worktrees")
    return Worktree(path=path, git_dir=git_dir, git_file=git_file)


def _read_git_file(path):
    """Content of `<path>/.git` if it is a regular file (never a symlink), else None."""
    try:
        fd = os.open(os.path.join(path, ".git"), os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "r") as fh:
            fd = None
            return fh.read(4096)
    finally:
        if fd is not None:
            os.close(fd)


def verify_worktree(w):
    """Raise WorktreeTampered unless the worktree's `.git` is exactly as recorded."""
    st = os.lstat(w.path) if os.path.lexists(w.path) else None
    if st is None or not stat.S_ISDIR(st.st_mode) or _read_git_file(w.path) != w.git_file:
        raise WorktreeTampered("worktree .git was tampered with")


def worktree_git(w, *args, check=True, input_text=None):
    """Run git on a job worktree via its recorded gitdir, after verify_worktree."""
    verify_worktree(w)
    return gitutil.run_explicit(w.git_dir, w.path, *args, check=check, input_text=input_text)


def branch_name(job_id, text):
    """`app-improve-<job_id>-<slug>`; the issue number does not exist yet (D12).

    The slug is up to 5 lowercase ASCII words (40 chars) from the request,
    or "change" when none remain.
    """
    if not JOB_ID_RE.match(job_id or ""):
        raise ValueError(f"bad job id for a branch: {job_id!r}")
    words = re.findall(r"[a-z0-9]+", (text or "").lower())[:SLUG_MAX_WORDS]
    slug = "-".join(words)[:SLUG_MAX_CHARS].strip("-") or "change"
    name = f"app-improve-{job_id}-{slug}"
    proc = subprocess.run([gitutil.GIT_BIN, "check-ref-format", f"refs/heads/{name}"],
                          capture_output=True, stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise ValueError(f"generated branch name is not a valid ref: {name!r}")
    return name


def _one_line(text):
    line = " ".join(redact(text, limit=None).split())
    if len(line) > COMMIT_MESSAGE_CAP:
        line = line[: COMMIT_MESSAGE_CAP - 3].rstrip() + "..."
    return line


def commit_message(request_text):
    """One redacted line of at most 72 characters summarizing the request."""
    return _one_line(request_text) or "app-improve change"


def forbidden_staged(staged, env_files):
    """Staged paths that must never be committed: copied env files (any name)
    and anything matching SECRET_FILE_PATTERNS. Case-insensitive."""
    env = {p.lower() for p in env_files}
    return [p for p in staged
            if p.lower() in env or any(risk.glob_match(pat, p) for pat in SECRET_FILE_PATTERNS)]


def commit_worktree(w, message, env_files=()):
    """Commit everything the agent left in the worktree, as the daemon.

    `w` is the Worktree recorded at creation; `env_files` is the job's
    copyEnvFiles as copied. Git runs outside any sandbox, with an explicit
    gitdir, hooks and fsmonitor off, and a fixed author and committer. The
    message passes through stdin, never a shell.

    Returns the new sha, or None when there is nothing to commit (the caller
    fails the job with "agent made no changes"). Raises WorktreeTampered
    ("worktree .git was tampered with") or CommitRefused (a copied env file
    or secret-looking path was staged; the index is reset first).
    """
    excludes = COMMIT_EXCLUDES + [f":(exclude,literal){p}" for p in env_files]
    worktree_git(w, "add", "-A", "--", ".", *excludes)
    staged = [p for p in worktree_git(w, "diff", "--cached", "--name-only", "-z").stdout.split("\0") if p]
    if not staged:
        return None
    bad = forbidden_staged(staged, env_files)
    if bad:
        worktree_git(w, "reset", "-q")
        raise CommitRefused("refusing to commit env or secret files: " + ", ".join(bad))
    line = commit_message(message)
    worktree_git(w, *COMMIT_IDENTITY, "commit", "-q", "--no-verify", "-F", "-", input_text=line + "\n")
    return worktree_git(w, "rev-parse", "HEAD").stdout.strip()


def _inside(child, parent):
    child, parent = os.path.realpath(child), os.path.realpath(parent)
    return child != parent and os.path.commonpath([child, parent]) == parent


def remove_worktree(repo, path):
    """Remove a job worktree (dirty or not, tampered or not). The branch is kept.

    The directory is deleted without running git in it (its `.git` may be
    agent-written); then `git worktree prune`, run against `repo` (the
    checkout or its git dir), drops the stale admin entry.
    """
    path = Path(getattr(path, "path", path))
    if not _inside(path, worktrees_root()):
        raise ValueError(f"refusing to remove {path}: not under {worktrees_root()}")
    if os.path.lexists(path):
        _make_writable(path)
        shutil.rmtree(path)
    if repo:
        gitutil.run(repo, "worktree", "prune", check=False)


def _make_writable(path):
    """Read-only folders (an agent can chmod them) would block rmtree."""
    for root, dirs, _files in os.walk(path):
        for d in dirs:
            p = os.path.join(root, d)
            if not os.path.islink(p):
                os.chmod(p, 0o700)
    os.chmod(path, 0o700)


def repo_of_git_dir(git_dir):
    """The common git dir that owns a recorded per-worktree gitdir
    (`<common>/worktrees/<name>`), usable as `git -C` for prune."""
    return os.path.dirname(os.path.dirname(git_dir)) if git_dir else None


def copy_env_files(repo, worktree, files):
    """Copy listed env files from the checkout into the worktree, mode 0400.

    Missing files are skipped; a path or symlink leading outside the repo is
    refused. Returns the copied paths: pass them to commit_worktree.
    """
    worktree = getattr(worktree, "path", worktree)
    copied = []
    for rel in files:
        if rel.startswith("/") or ".." in rel.split("/"):
            raise ValueError(f"env file {rel!r} must be a path inside the repo")
        src = os.path.join(repo, rel)
        if not os.path.lexists(src):
            continue
        if not _inside(src, repo):
            raise ValueError(f"env file {rel!r} resolves outside the repo")
        dst = Path(worktree) / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            dst.chmod(0o600)
        shutil.copyfile(os.path.realpath(src), dst)
        dst.chmod(0o400)
        copied.append(rel)
    return copied


# --- sandbox -----------------------------------------------------------------

def _q(path):
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _real(path):
    return os.path.realpath(str(path))


def sbpl_profile(worktree, tmpdir, home, network, extra_write=()):
    """A sandbox-exec profile: no network (unless `network`), writes only in
    the worktree, tmpdir, /dev and `extra_write`, no reads of home secrets,
    and no way to open apps or send Apple events.

    It starts from `(allow default)` because npm and node need too much to
    start from deny-default; the explicit denies below carry the limits.
    """
    writable = [_real(worktree), _real(tmpdir)] + [_real(p) for p in extra_write]
    lines = [
        "(version 1)",
        "(allow default)",
        "(deny appleevent-send)",
        '(deny mach-lookup (global-name "com.apple.coreservices.launchservicesd")'
        ' (global-name "com.apple.coreservices.appleevents"))',
        '(deny process-exec (literal "/usr/bin/open") (literal "/usr/bin/osascript")'
        ' (literal "/usr/bin/osacompile"))',
    ]
    if not network:
        lines.append("(deny network*)")
    lines.append("(deny file-write*)")
    lines.append("(allow file-write* " + " ".join(f"(subpath {_q(p)})" for p in writable) + ' (subpath "/dev"))')
    home = _real(home)
    secrets = " ".join(f"(subpath {_q(os.path.join(home, s))})" for s in SECRET_PATHS)
    lines.append(f"(deny file-read* file-write* {secrets})")
    return "\n".join(lines) + "\n"


def bwrap_argv(bwrap, argv, worktree, tmpdir, home, network, extra_write=()):
    out = [bwrap, "--die-with-parent", "--unshare-pid", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    for p in [str(worktree), str(tmpdir), *map(str, extra_write)]:
        out += ["--bind", p, p]
    for s in SECRET_PATHS:
        target = os.path.join(str(home), s)
        if os.path.isdir(target):
            out += ["--tmpfs", target]
        elif os.path.exists(target):
            out += ["--ro-bind", "/dev/null", target]
    if not network:
        out.append("--unshare-net")
    out += ["--chdir", str(worktree), "--", *argv]
    return out


def _test_escape():
    if os.environ.get("APP_IMPROVE_TEST_NO_SANDBOX") != "1":
        return False
    if os.environ.get("APP_IMPROVE_TESTING") != "1":
        raise SandboxError(
            "APP_IMPROVE_TEST_NO_SANDBOX is test-only and needs APP_IMPROVE_TESTING=1; refusing to run unsandboxed"
        )
    return True


def sandbox_argv(argv, worktree, tmpdir, home, network, extra_write=()):
    """Wrap `argv` in the platform sandbox or raise SandboxError."""
    if _test_escape():
        return list(argv)
    if sys.platform == "darwin":
        if not os.access(SANDBOX_EXEC, os.X_OK):
            raise SandboxError(f"{SANDBOX_EXEC} is missing; refusing to run unsandboxed")
        profile = sbpl_profile(worktree, tmpdir, home, network, extra_write)
        return [SANDBOX_EXEC, "-p", profile, *argv]
    bwrap = shutil.which("bwrap")
    if bwrap:
        return bwrap_argv(bwrap, argv, worktree, tmpdir, home, network, extra_write)
    raise SandboxError(f"no sandbox on {sys.platform}: install bwrap (bubblewrap); refusing to run unsandboxed")


# --- running -----------------------------------------------------------------

def command_env(home, tmpdir):
    env = {k: os.environ[k] for k in ("PATH", "LANG") if k in os.environ}
    env.update({"HOME": str(home), "TMPDIR": str(tmpdir), "CI": "1"})
    return env


def run_commands(cmds, worktree, *, network=False, home=None, tmpdir=None, extra_write=(),
                 timeout=DEFAULT_TIMEOUT_S, on_start=None):
    """Run argv lists in order in `worktree`, sandboxed; stop at the first failure.

    `on_start(pgid)` is called for each command so the caller can record it.
    Output is combined, redacted and capped (the tail is kept).
    """
    home = str(home or os.path.expanduser("~"))
    own_tmp = tmpdir is None
    tmpdir = tempfile.mkdtemp(prefix="app-improve-") if own_tmp else str(tmpdir)
    os.makedirs(tmpdir, exist_ok=True)
    chunks = []
    try:
        for argv in cmds:
            chunks.append("$ " + " ".join(argv))
            wrapped = sandbox_argv(argv, worktree, tmpdir, home, network, extra_write)
            try:
                proc = subprocess.Popen(
                    wrapped, cwd=str(worktree), env=command_env(home, tmpdir), start_new_session=True,
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                )
            except OSError as exc:
                chunks.append(f"could not start {argv[0]}: {exc}")
                return CheckResult(False, redact("\n".join(chunks), OUTPUT_CAP, keep="tail"), list(argv), 127)
            if on_start:
                on_start(proc.pid)
            try:
                out, _ = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                kill_group(proc.pid, proc=proc)
                out, _ = proc.communicate()
                chunks.append(out.decode("utf-8", errors="replace"))
                chunks.append(f"timed out after {timeout}s")
                return CheckResult(False, redact("\n".join(chunks), OUTPUT_CAP, keep="tail"),
                                   list(argv), proc.returncode, timed_out=True)
            kill_group(proc.pid, grace=1, proc=proc)
            chunks.append(out.decode("utf-8", errors="replace"))
            if proc.returncode != 0:
                chunks.append(f"exit status {proc.returncode}")
                return CheckResult(False, redact("\n".join(chunks), OUTPUT_CAP, keep="tail"),
                                   list(argv), proc.returncode)
        return CheckResult(True, redact("\n".join(chunks), OUTPUT_CAP, keep="tail"), [], 0)
    finally:
        if own_tmp:
            shutil.rmtree(tmpdir, ignore_errors=True)


def run_setup(config, worktree, **kw):
    """worktreeSetup: network allowed for installs; package caches writable."""
    home = str(kw.pop("home", None) or os.path.expanduser("~"))
    caches = [os.path.join(home, c) for c in CACHE_PATHS]
    return run_commands(config["worktreeSetup"], worktree, network=True, home=home, extra_write=caches, **kw)


def run_checks(config, worktree, **kw):
    """checks: no network, writes in the worktree and tmpdir only."""
    return run_commands(config["checks"], worktree, network=False, **kw)
