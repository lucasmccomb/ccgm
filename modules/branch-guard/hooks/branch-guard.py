#!/usr/bin/env python3
"""
PreToolUse hook that HARD-BLOCKS any work on a repo's default branch.

Why: the advisory <workflow-reminder> (enforce-issue-workflow.py) tells agents
to branch first, and enforce-git-workflow.py blocks `git commit` / `git push`
on protected branches — but neither stops the edits themselves. An agent that
ignores the reminder and edits on main produces uncommitted work that is
destroyed the moment main is hard-reset to origin. This gate fires BEFORE the
first edit, so no work is ever produced on the default branch at all.

Classification: bypass-retained. Denials use exit 2 (the semantics of
hook_utils.hard_block(), inlined here so the hook works under both the symlink
install and the plugin projection). A JSON `permissionDecision: deny` does not
survive bypass mode (GitHub issue #39344); exit 2 does.

Bash commands are split by the shared lexer (hooks module,
lib/shell_segments.py), plus a coarse split on every operator and bracket as
a safety net. A mutating git segment from the lexer blocks (exit 2). When
the lexer reports ambiguity, every coarse piece counts like a lexer segment
and blocks too. When it reads the command cleanly, a piece only the coarse
split finds counts per shell_segments.advisory_decision: it asks outside
bypass mode and is ignored in bypass mode. The inline escape hatch counts
on a lexer segment of a cleanly read command. Where the lib is absent (a
plugin install without the hooks module) only the coarse split runs, its
segments block, and the inline hatch is not honored.

BLOCKS while HEAD == the repo's default branch (whatever origin/HEAD says,
falling back to origin/main, origin/master, then local main/master):
  - Edit / MultiEdit / Write / NotebookEdit and the filesystem-MCP write tools,
    keyed on the TARGET FILE's repo (not the session cwd) — so edits to
    non-repo files (scratchpads, memory, ~/.claude state) never block
  - Bash commands containing a mutating git invocation — git commit / add /
    stage / apply — in any segment (&&, ||, ;, |, &, newline, subshell,
    brace group, $(), backticks), honoring `git -C <path>`

ALLOWS:
  - Any branch other than the default, including detached HEAD
  - ALLOW_MAIN_COMMIT=1 in the environment, or as a leading assignment of
    the same Bash segment (`ALLOW_MAIN_COMMIT=1 git commit ...`); text anywhere
    else in the command does not count (escape hatch for intentional
    main-only ops, e.g. appcast version bumps)
  - In-progress rebase / merge / cherry-pick / revert / bisect states
    (conflict resolution and `git add` during a merge must keep working)
  - Unborn HEAD (fresh `git init` before the first commit) so bootstrap works
  - Repos with NO origin remote — nothing to sync from means the loss
    scenario cannot occur; scratch repos and local journals stay frictionless
  - Repos allowlisted in ~/.claude/git-flow-direct-to-main-repos.json (the
    same allowlist enforce-git-workflow.py honors, e.g. agent-log repos)
  - GITIGNORED target paths (file tools only) — a gitignored file can never
    be committed to the default branch, so it is outside the loss scenario
    (e.g. .audit/ coordination state, .env files, local caches). Verified via
    `git check-ignore`; tracked files are never reported ignored, so
    tracked-but-pattern-matched paths stay blocked. This check FAILS CLOSED
    (git error => not ignored) — see is_gitignored() for why
  - Files outside any git repo; non-git Bash commands; unknown tools

KNOWN GAPS: raw shell redirection writes
(`echo > file`, `sed -i`) are not detectable from the command string, and a
`cd <elsewhere> && git add` segment is checked against the session cwd, not
the cd target. The Edit/Write gate is the primary defense; the git-command
gate is a second layer on top of enforce-git-workflow.py's commit/push rules.

On any git/filesystem error the hook FAILS OPEN (exit 0): a guard that cannot
determine the branch must not brick the session. It only denies on a positive
"this repo is checked out on its default branch" determination.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

# Fallback coarse split for installs without the shared lexer: every operator
# and bracket, quotes and comments ignored, so it only over-splits. Must equal
# shell_segments.COARSE_SPLIT (a test pins this).
_FALLBACK_SPLIT = re.compile(r"&&|\|\||\$\(|[<>]\(|(?<![<>])&(?!>)|(?<!>)\||[;\n(){}`]")

sys.path.insert(0, os.path.expanduser("~/.claude/lib"))
sys.path.append(str(Path(__file__).resolve().parents[2] / "hooks" / "lib"))
try:
    from shell_segments import (
        advisory_decision,
        capped_mentions_git,
        git_command,
        git_subcommand,
        leading_assignments,
        policy_segments,
        segment_command,
        segment_words,
        static_path,
    )
except ImportError:  # plugin install without the hooks module

    def capped_mentions_git(segment: str) -> bool:
        return False

    def git_subcommand(argv: list[str]) -> tuple[int, list[str | None]] | None:
        dirs: list[str | None] = []
        j = 1
        while j < len(argv) and argv[j].startswith("-"):
            arg = argv[j]
            if arg == "-C" or arg in _GIT_FLAGS_WITH_ARG:
                dirs += [argv[j + 1] if j + 1 < len(argv) else None] if arg == "-C" else []
                dirs += [None] if arg in ("--git-dir", "--work-tree") else []
                j += 2
            else:
                dirs += [arg[2:]] if arg.startswith("-C") else []
                dirs += [None] if arg.startswith(("--git-dir=", "--work-tree=")) else []
                j += 1
        return (j, dirs) if j < len(argv) else None

    def static_path(value: str | None) -> bool:
        return value is not None and not re.search(r"[$`*?\[{]|^~[^/]", value)

    def segment_command(command: str) -> tuple[list[str], bool]:
        return [command], True

    def segment_words(segment: str) -> tuple:
        return ()  # no lexer: quoted payloads are not read

    def git_command(segment: str) -> tuple[list[str], list[str]] | None:
        try:
            tokens = shlex.split(segment)
        except ValueError:
            tokens = re.findall(r"\S+", segment)
        at = next((k for k, t in enumerate(tokens) if t.rsplit("/", 1)[-1] == "git"), None)
        return None if at is None else ([], tokens[at:])

    def advisory_decision(bypass: bool) -> str | None:
        return None if bypass else "ask"

    def policy_segments(command: str) -> tuple[list[str], list[str], bool]:
        pieces = [p.strip() for p in _FALLBACK_SPLIT.split(command) if p.strip()]
        return pieces, [], True  # no lexer: the coarse pieces are authoritative

    def leading_assignments(segment: str) -> dict[str, str]:
        return {}  # without the shared lexer, only the env hatch counts

FILE_TOOLS = frozenset(
    {
        "Edit",
        "MultiEdit",
        "Write",
        "NotebookEdit",
        "mcp__filesystem__write_file",
        "mcp__filesystem__edit_file",
        "mcp__filesystem__move_file",
    }
)

MUTATING_GIT_SUBCOMMANDS = frozenset({"commit", "add", "stage", "apply"})

# Plumbing markers under $GIT_DIR that mean a multi-step operation is mid-flight.
IN_PROGRESS_MARKERS = (
    "rebase-merge",
    "rebase-apply",
    "MERGE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "BISECT_LOG",
)

# Same allowlist enforce-git-workflow.py reads: repos (matched as substrings of
# the origin URL) that legitimately use a direct-to-main workflow.
DIRECT_TO_MAIN_FILE = os.path.expanduser(
    "~/.claude/git-flow-direct-to-main-repos.json"
)

_TRUTHY = frozenset({"1", "true", "yes"})

# git global flags that consume the NEXT token as their argument.
_GIT_FLAGS_WITH_ARG = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}
)

# Tokens that may legitimately precede `git` in a segment.
_COMMAND_WRAPPERS = frozenset({"sudo", "command", "env", "nice", "nohup", "time"})


def env_bypass() -> bool:
    return os.environ.get("ALLOW_MAIN_COMMIT", "").strip().lower() in _TRUTHY


def inline_bypass(segment: str) -> bool:
    """ALLOW_MAIN_COMMIT=1 as a leading assignment of this segment."""
    value = leading_assignments(segment).get("ALLOW_MAIN_COMMIT", "")
    return value.strip().lower() in _TRUTHY


def hard_block(reason: str) -> None:
    """Bypass-proof deny: reason on stderr, exit 2 (hook_utils.hard_block parity)."""
    sys.stderr.write(reason.rstrip() + "\n")
    sys.stderr.flush()
    sys.exit(2)


def _git(args: list[str], cwd: str) -> str | None:
    """Run git in `cwd`; return stripped stdout on success, None on ANY failure."""
    try:
        proc = subprocess.run(
            ["git", *args], cwd=cwd, capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def current_branch(cwd: str) -> str | None:
    """Current branch name; 'HEAD' when detached; None outside a repo or on an
    unborn branch (rev-parse errors before the first commit — deliberate, so a
    fresh `git init` repo can be bootstrapped)."""
    return _git(["rev-parse", "--abbrev-ref", "HEAD"], cwd)


def default_branch(cwd: str) -> str | None:
    """The repo's default branch: origin/HEAD if known, else origin/{main,master},
    else — only when an origin remote exists — local {main,master}. None when
    undeterminable (fail open).

    Repos with NO origin remote return None on purpose: the loss scenario this
    guard exists for is uncommitted work destroyed when the default branch is
    hard-reset to origin. A local-only repo has nothing to sync from, so
    scratch `git init` repos and local journals stay frictionless.
    """
    head = _git(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], cwd)
    if head and "/" in head:
        return head.split("/", 1)[1]
    for cand in ("main", "master"):
        if _git(["show-ref", "--verify", "--quiet", f"refs/remotes/origin/{cand}"], cwd) is not None:
            return cand
    if _git(["remote", "get-url", "origin"], cwd) is None:
        return None
    for cand in ("main", "master"):
        if _git(["show-ref", "--verify", "--quiet", f"refs/heads/{cand}"], cwd) is not None:
            return cand
    return None


def in_progress_git_state(cwd: str) -> bool:
    git_dir = _git(["rev-parse", "--absolute-git-dir"], cwd)
    if not git_dir:
        return False
    return any(os.path.exists(os.path.join(git_dir, m)) for m in IN_PROGRESS_MARKERS)


def is_direct_to_main_repo(cwd: str) -> bool:
    try:
        with open(DIRECT_TO_MAIN_FILE) as f:
            allowlist = json.load(f)
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(allowlist, list):
        return False
    entries = [str(x) for x in allowlist if str(x).strip()]
    if not entries:
        return False
    remote = _git(["remote", "get-url", "origin"], cwd)
    if not remote:
        return False
    return any(entry in remote for entry in entries)


def default_branch_violation(check_dir: str) -> tuple[str, str] | None:
    """Return (branch, repo_root) iff check_dir's repo is on its default branch
    with no exemption. None means: allow."""
    branch = current_branch(check_dir)
    if not branch or branch == "HEAD":
        return None  # not a repo, unborn HEAD, or detached HEAD
    default = default_branch(check_dir)
    if not default or branch != default:
        return None
    if in_progress_git_state(check_dir):
        return None
    if is_direct_to_main_repo(check_dir):
        return None
    repo_root = _git(["rev-parse", "--show-toplevel"], check_dir) or check_dir
    return branch, repo_root


def deny(action: str, branch: str, repo_root: str) -> None:
    hard_block(
        f"BRANCH GUARD: blocked {action} — HEAD is on '{branch}', the default "
        f"branch of {repo_root}.\n"
        f"Work is NEVER done directly on '{branch}': uncommitted changes here are "
        f"destroyed the next time '{branch}' is synced to origin.\n"
        "\n"
        "Create a feature branch FIRST, then retry this exact operation:\n"
        "\n"
        f"  git fetch origin && git checkout -b {{issue#}}-{{short-desc}} origin/{branch}\n"
        "\n"
        "  Branch format: {issue#}-{short-desc}   (e.g. 1217-add-login-form)\n"
        "\n"
        f"Escape hatch — ONLY for {branch}-only operations the user explicitly "
        "requested (e.g. appcast version bumps): set ALLOW_MAIN_COMMIT=1 "
        "(inline for Bash, at the start of the same segment: "
        "`ALLOW_MAIN_COMMIT=1 git ...`). In-progress "
        "rebase/merge/cherry-pick states are exempt automatically."
    )


# ─── File tools ──────────────────────────────────────────────────────


def target_paths(tool_name: str, tool_input: dict) -> list[str]:
    if tool_name == "mcp__filesystem__move_file":
        return [
            v
            for k in ("source", "destination")
            if isinstance((v := tool_input.get(k)), str) and v
        ]
    for key in ("file_path", "notebook_path", "path"):
        value = tool_input.get(key)
        if isinstance(value, str) and value:
            return [value]
    return []


def resolve_path(raw_path: str, cwd: str) -> Path | None:
    """Canonicalize raw_path (~, env vars, symlinks). Symlinks are resolved on
    purpose: editing an installed symlink must be attributed to the repo the
    real file lives in."""
    expanded = os.path.expandvars(os.path.expanduser(raw_path))
    path = Path(expanded)
    if not path.is_absolute():
        path = Path(cwd or os.getcwd()) / path
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return None


def existing_anchor_dir(path: Path) -> str | None:
    """Nearest EXISTING ancestor directory of a canonicalized path — the
    directory whose repo owns the file."""
    directory = path if path.is_dir() else path.parent
    while not directory.exists():
        if directory.parent == directory:
            return None
        directory = directory.parent
    return str(directory)


def is_gitignored(path: Path, check_dir: str) -> bool:
    """True iff git POSITIVELY reports `path` as ignored in check_dir's repo.

    A gitignored file can never be committed to the default branch, so it is
    outside the loss scenario this guard exists for (uncommitted work destroyed
    when main is hard-reset to origin) — e.g. .audit/ coordination state, .env
    files, local caches. `git check-ignore` never reports TRACKED files as
    ignored (even when they match an ignore pattern), so a tracked-but-
    pattern-matched file — which IS committable — stays blocked.

    DELIBERATE EXCEPTION to this hook's fail-open convention: this exemption
    WIDENS the gate, so on any git error it returns False (not ignored) and
    the block stands. Failing open on the branch determination keeps a broken
    repo usable; failing open here would open the gate exactly when git state
    is too broken to trust the answer.
    """
    try:
        proc = subprocess.run(
            ["git", "check-ignore", "-q", "--", str(path)],
            cwd=check_dir,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    # 0 = ignored; 1 = not ignored; 128 = error → fail closed (not ignored).
    return proc.returncode == 0


# ─── Bash ────────────────────────────────────────────────────────────


def git_mutations(command: str) -> tuple[list, list]:
    """Scan a shell command for mutating git invocations.

    Returns (blocking, advisory): lists of (subcommand, c_path_or_None), one
    entry per segment whose first program is `git` (after env-assignment/
    wrapper prefixes) invoking a mutating subcommand. `-C <path>` is captured
    so the check runs against the repo git actually operates on. `blocking`
    comes from the lexer's segments; a segment with ALLOW_MAIN_COMMIT=1 as a
    leading assignment is skipped when the lexer read the command without
    ambiguity. `advisory` comes from pieces only the coarse split finds.
    """
    lexed, coarse_only, ambiguous = policy_segments(command)
    blocking = [
        hit for seg in lexed
        if ambiguous or not inline_bypass(seg)
        for part in [seg, *_payloads(seg)]
        for hit in _mutation(part)
    ]
    advisory = [hit for seg in coarse_only for hit in _mutation(seg)]
    return blocking, advisory


def _payloads(segment: str) -> list[str]:
    """Commands inside the quoted words of a segment the lexer reads as
    ambiguous (`bash -c '...'`, `eval '...'`, a `-c alias.x='!...'`): each
    fixed quoted value, and the part after its first `=` with a leading `!`
    dropped, is split into segments. One level deep."""
    if not segment_command(segment)[1]:
        return []
    out: list[str] = []
    for word in segment_words(segment) or ():
        if not (word.quoted and word.value):
            continue
        for text in dict.fromkeys((word.value, word.value.split("=", 1)[-1].lstrip("!"))):
            out.extend(policy_segments(text)[0])
    return out


def _mutation(segment: str) -> list[tuple[str, str | None]]:
    """[(subcommand, c_path)] if this segment runs a mutating git command."""
    found: list[tuple[str, str | None]] = []
    # git's argv from the lexer's words (shell_segments.git_command): quoting,
    # redirections, assignments and wrappers never hide it.
    if capped_mentions_git(segment):
        # Past the lexer's cap: an unknown mutation in an unknown repository.
        return [(UNKNOWN_SUBCOMMAND, _UNKNOWN_DIR)]
    command = git_command(segment)
    parsed = git_subcommand(command[1]) if command else None
    if parsed is None:
        return found
    i, dirs = parsed
    tokens = command[1]
    if tokens[i] in MUTATING_GIT_SUBCOMMANDS:
        found.append((tokens[i], _compose_dirs(dirs)))
    return found


# The c_path of a repository not known before the command runs.
_UNKNOWN_DIR = "$unknown"


# The subcommand of a capped segment that mentions git but names none the
# hooks know: asks outside bypass mode, blocks in it.
UNKNOWN_SUBCOMMAND = "<unknown subcommand>"


def _compose_dirs(dirs: list[str | None]) -> str | None:
    """The directory several `-C` options name, each relative to the one
    before (as git reads them). A path not known before the command runs
    (or a `--git-dir`/`--work-tree`) gives _UNKNOWN_DIR, so _violation fails
    closed on it."""
    path: str | None = None
    for d in dirs:
        if not static_path(d):
            return _UNKNOWN_DIR
        d = os.path.expanduser(d)
        path = d if path is None or os.path.isabs(d) else os.path.join(path, d)
    return path


def _violation(c_path: str | None, cwd: str) -> tuple[str, str] | None:
    """default_branch_violation for the repo a git command acts on. A `-C`
    path not known before the command runs (an expansion, a substitution, a
    glob, `~user`) counts as a repo on its default branch: fail closed."""
    if c_path is not None and (not static_path(c_path) or not os.path.isdir(_check_dir(c_path, cwd))):
        return ("its default branch (assumed)",
                "a repository not known before the command runs (an unresolvable "
                "-C path, --git-dir or --work-tree, or a command too long to read)")
    return default_branch_violation(_check_dir(c_path, cwd))


def _check_dir(c_path: str | None, cwd: str) -> str:
    if not c_path:
        return cwd
    expanded = os.path.expandvars(os.path.expanduser(c_path))
    return expanded if os.path.isabs(expanded) else os.path.join(cwd, expanded)


def ask(action: str, branch: str, repo_root: str) -> None:
    """Prompt (exit 0): a piece of the command, read without its quoting,
    looks like a mutating git command on the default branch."""
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "ask",
        "permissionDecisionReason": (
            f"BRANCH GUARD: part of this command, read without its quoting, looks "
            f"like {action} while HEAD is on '{branch}', the default branch of "
            f"{repo_root}. Confirm it is only quoted text."
        ),
    }}))
    sys.exit(0)


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        sys.exit(0)  # malformed payload: never wedge the session

    tool_name = data.get("tool_name", "")
    tool_input = data.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        sys.exit(0)
    cwd = data.get("cwd") or os.getcwd()

    if env_bypass():
        sys.exit(0)

    if tool_name in FILE_TOOLS:
        for raw in target_paths(tool_name, tool_input):
            target = resolve_path(raw, cwd)
            if target is None:
                continue
            anchor = existing_anchor_dir(target)
            if not anchor:
                continue
            violation = default_branch_violation(anchor)
            # check-ignore runs only on an actual violation (feature-branch
            # edits — the common case — never pay for the extra subprocess).
            if violation and not is_gitignored(target, anchor):
                deny(f"{tool_name} of {raw}", *violation)
        sys.exit(0)

    if tool_name == "Bash":
        command = tool_input.get("command", "") or ""
        blocking, advisory = git_mutations(command)
        bypass = data.get("permission_mode") == "bypassPermissions"
        # Every hit first: a certain violation denies; an unknown one asks
        # only after no hit denied (it denies in bypass mode).
        uncertain = None
        for subcommand, c_path in blocking:
            violation = _violation(c_path, cwd)
            if violation and subcommand == UNKNOWN_SUBCOMMAND and not bypass:
                uncertain = uncertain or (subcommand, violation)
            elif violation:
                deny(f"`git {subcommand}`", *violation)
        if uncertain:
            ask(f"`git` ({uncertain[0]})", *uncertain[1])
        if advisory_decision(data.get("permission_mode") == "bypassPermissions"):
            for subcommand, c_path in advisory:
                violation = _violation(c_path, cwd)
                if violation:
                    ask(f"`git {subcommand}`", *violation)
        sys.exit(0)

    sys.exit(0)


if __name__ == "__main__":
    main()
