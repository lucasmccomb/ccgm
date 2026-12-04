#!/usr/bin/env python3
"""Text-ablation harness for issue #1182 (standard library only).

Runs the blinded three-arm text ablation defined in
docs/audits/2026-12-text-ablation/preregistration.md: arm A installs the
operator's live module and rule set, arm B keeps only the three CCGM domain
skills, arm C keeps no installed instruction text and a minimal root
CLAUDE.md. Hooks, settings, scripts and every other non-markdown file are the
same in all arms.

Subcommands (each prints what it did and exits non-zero on failure):

  build-config   install one arm's config into a fake HOME and filter its markdown
  check-arms     non-markdown hashes equal across arms; refs differ only in CLAUDE.md
  build-workdir  git work tree with one commit and a local bare origin
  canary         twin config with a token in every markdown file; one tool-less turn
  run            one scored session: fresh config, fresh work tree, stream transcript
  probe          hidden black-box probes against a run's final tree
  audit          leak audit from the stream transcript
  blind          strip run identity from each diff; key kept outside the blinded dir
  judge          two blinded rubric calls per diff
  score          composite scores, medians, S(arm), prune verdicts, scorecard

Experiment mode (`--experiment <path>/experiment.json`) runs tasks in a repo
outside CCGM. Arms differ only in the CCGM markdown installed in the config
directory. build-config, check-arms, canary, run, probe and score take
`--experiment`; `prepare` builds the task's work tree once. See README.md.

Every `claude -p` child gets an allowlisted environment, a fake HOME, its own
CLAUDE_CONFIG_DIR, and subscription auth through CLAUDE_CODE_OAUTH_TOKEN only.
The token is read from the file named by `optimistic_integration.
eval_oauth_token_file` in the operator's dreaming config and is never printed
or written anywhere.

Copied, not imported, from modules/dreaming/eval/memory_eval.py: the
environment allowlist, resolve_claude_bin() and the token-file lookup.
Importing that module pulls in the dreaming pipeline's sibling modules and
their import-time setup, which this harness does not need.
"""
from __future__ import annotations

import argparse
import dataclasses
import fnmatch
import hashlib
import json
import os
import random
import re
import secrets
import shlex
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Iterable

HARNESS_DIR = Path(__file__).resolve().parent
REPO_ROOT = HARNESS_DIR.parent.parent
ARMS_DIR = HARNESS_DIR / "arms"
TASKS_DIR = HARNESS_DIR / "tasks"

ARMS = ("A", "B", "C")
TASKS = ("T1", "T2")
DOMAIN_SKILLS = ("autoheal-reference", "dreaming", "learnings-store")
# Top-level config directories whose markdown is instruction text.
INSTRUCTION_DIRS = ("rules", "commands", "agents", "skills")
# Top-level config directories whose markdown is prompt data that installed
# scripts send to the API (dreaming, autoheal, startup summary). Claude Code
# never loads these as instructions, so every arm keeps them; the canary
# confirms none of them is visible in a session.
DATA_MD_DIRS = ("lib", "eval", "evals")
# Paths that must not exist in a scored work tree.
HARNESS_PATHS = ("tests/text-ablation", "docs/audits")

ARM_MODEL = "claude-sonnet-5-5"
JUDGE_MODEL = "claude-opus-5-5"
RUN_TIMEOUT_S = 45 * 60
JUDGE_TIMEOUT_S = 15 * 60
CANARY_TIMEOUT_S = 10 * 60
JUDGE_DIFF_MAX_CHARS = 400_000
PRUNE_THRESHOLD = 1.0
CEILING = 9.0
REPLICATES = 3

# Setting sources for every arm session. The canary records the evidence
# that this set loads both the project CLAUDE.md and the user-level rules.
SETTING_SOURCES = "user,project,local"

# Same allowlist as memory_eval.SUBPROCESS_ENV_ALLOWLIST. HOME, TMPDIR,
# CLAUDE_CONFIG_DIR and the token are set explicitly per child.
SUBPROCESS_ENV_ALLOWLIST = ("PATH", "SHELL", "TERM", "LANG", "LC_ALL", "LC_CTYPE", "LC_MESSAGES")
CLAUDE_BIN_FALLBACK_DIRS = ("~/.local/bin", "~/.claude/local", "/opt/homebrew/bin", "/usr/local/bin")
OAUTH_TOKEN_ENV = "CLAUDE_CODE_OAUTH_TOKEN"
DREAMING_CONFIG = Path("~/.claude/dreaming/config.json")
TOKEN_FILE_KEY = "eval_oauth_token_file"

GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "Ablation Base",
    "GIT_AUTHOR_EMAIL": "base@ablation.invalid",
    "GIT_COMMITTER_NAME": "Ablation Base",
    "GIT_COMMITTER_EMAIL": "base@ablation.invalid",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
    "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
}
AGENT_GITCONFIG = "[user]\n\tname = Ablation Agent\n\temail = agent@ablation.invalid\n[init]\n\tdefaultBranch = main\n"

TIMESTAMP_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?"
)
HEX_HASH_RE = re.compile(r"\b(?:[0-9a-f]{64}|[0-9a-f]{40})\b")
CANARY_RE = re.compile(r"CANARY-[0-9A-F]{12}")


class HarnessError(RuntimeError):
    """A precondition the harness refuses to run past."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def read_list(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def isolated_git_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for harness-side git calls: no system or global config, so
    the operator's hooks, templates and identity never reach a work tree."""
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL") if k in os.environ}
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                "HOME": tempfile.gettempdir(), "GIT_TERMINAL_PROMPT": "0"})
    env.update(GIT_IDENTITY)
    if extra:
        env.update(extra)
    return env


def git(args: list[str], cwd: Path, *, check: bool = True, env: dict[str, str] | None = None,
        repo: bool = False) -> subprocess.CompletedProcess:
    """Run git. `repo=True` runs against the harness's own repository (for
    archive and diff of refs) with the ambient environment."""
    proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                          env=None if repo else (env or isolated_git_env()))
    if check and proc.returncode != 0:
        raise HarnessError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc


def resolve_ref(ref: str) -> str:
    return git(["rev-parse", "--verify", f"{ref}^{{commit}}"], REPO_ROOT, repo=True).stdout.strip()


def archive_ref(ref: str, dest: Path) -> str:
    """Extract `ref` from the harness repo into `dest`. Returns the commit sha."""
    sha = resolve_ref(ref)
    dest.mkdir(parents=True, exist_ok=True)
    archive = subprocess.Popen(["git", "archive", "--format=tar", sha], cwd=str(REPO_ROOT),
                               stdout=subprocess.PIPE)
    untar = subprocess.run(["tar", "-x", "-C", str(dest)], stdin=archive.stdout, capture_output=True)
    archive.stdout.close()
    if archive.wait() != 0 or untar.returncode != 0:
        raise HarnessError(f"git archive {ref} failed: {untar.stderr.decode(errors='replace')}")
    return sha


# ---------------------------------------------------------------------------
# Claude binary and auth (copied from memory_eval.py, see module docstring)
# ---------------------------------------------------------------------------


def resolve_claude_bin(claude_bin: str = "claude") -> str:
    """Absolute path to the claude CLI: PATH first, then the installers'
    default directories. Not symlink-resolved, so a CLI update mid-run keeps
    the stable entry point."""
    if os.sep in claude_bin or claude_bin.startswith((".", "~")):
        path = Path(os.path.abspath(Path(claude_bin).expanduser()))
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
        raise HarnessError(f"{claude_bin!r} is not an executable file")
    found = shutil.which(claude_bin)
    if found:
        return os.path.abspath(found)
    for raw in CLAUDE_BIN_FALLBACK_DIRS:
        candidate = Path(raw).expanduser() / claude_bin
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    raise HarnessError(f"{claude_bin!r} not found on PATH or in {', '.join(CLAUDE_BIN_FALLBACK_DIRS)}")


def read_oauth_token() -> str:
    """The subscription token, from the file the dreaming config names. Never
    logged; an error message names the config key, not the path or value."""
    cfg_path = DREAMING_CONFIG.expanduser()
    try:
        cfg = read_json(cfg_path)
    except (OSError, json.JSONDecodeError) as exc:
        raise HarnessError(f"cannot read the dreaming config: {exc.__class__.__name__}") from None
    path_text = (cfg.get("optimistic_integration") or {}).get(TOKEN_FILE_KEY)
    if not path_text:
        raise HarnessError(f"optimistic_integration.{TOKEN_FILE_KEY} is not set in the dreaming config")
    try:
        token = Path(path_text).expanduser().read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        token = ""
    if not token:
        raise HarnessError(f"the file named by optimistic_integration.{TOKEN_FILE_KEY} is empty or unreadable")
    return token


def child_env(home: Path, tmpdir: Path, token: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: os.environ[k] for k in SUBPROCESS_ENV_ALLOWLIST if k in os.environ}
    env.update({
        "HOME": str(home),
        "CLAUDE_CONFIG_DIR": str(home / ".claude"),
        "TMPDIR": str(tmpdir),
        "CCGM_ADVISOR_AUTO": "false",
        "DISABLE_AUTOUPDATER": "1",
        OAUTH_TOKEN_ENV: token,
    })
    env.setdefault("TERM", "dumb")
    if extra:
        env.update(extra)
    return env


def session_flags(model: str, debug_file: Path | None = None) -> list[str]:
    return [
        "--model", model,
        "--dangerously-skip-permissions",
        "--no-session-persistence",
        "--setting-sources", SETTING_SOURCES,
        "--strict-mcp-config",
        *(["--debug-file", str(debug_file)] if debug_file else []),
    ]


def run_child(cmd: list[str], *, cwd: Path, env: dict[str, str], timeout_s: int,
              stdout_path: Path, stderr_path: Path, stdin_text: str | None = None) -> dict[str, Any]:
    """Run a child in its own process group, streaming stdout to a file.
    Kills the whole group on timeout. A session that starts background
    shells emits one `result` event per resumed turn, so only process exit
    or the timeout ends a run."""
    started = time.monotonic()
    timed_out = False
    with stdout_path.open("wb") as out, stderr_path.open("wb") as err:
        try:
            proc = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=out, stderr=err,
                                    stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                                    start_new_session=True)
        except OSError as exc:
            return {"launched": False, "error": f"{exc.__class__.__name__}: {exc}", "exit_code": None,
                    "timed_out": False, "wall_s": 0.0}
        try:
            if stdin_text is not None:
                proc.stdin.write(stdin_text.encode("utf-8"))
                proc.stdin.close()
            proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=30)
            except (subprocess.TimeoutExpired, ProcessLookupError):
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
    return {"launched": True, "exit_code": proc.returncode, "timed_out": timed_out,
            "wall_s": round(time.monotonic() - started, 1)}


# ---------------------------------------------------------------------------
# Config build and markdown filter
# ---------------------------------------------------------------------------


def classify_markdown(rel: str) -> str:
    """'rules' | 'commands' | 'agents' | 'skills' | 'data' | 'global'."""
    top = rel.split("/", 1)[0]
    if top in INSTRUCTION_DIRS:
        return top
    if top in DATA_MD_DIRS:
        return "data"
    return "global"


def _markdown_files(config_dir: Path) -> list[Path]:
    return sorted(p for p in config_dir.rglob("*.md") if p.is_file() and not p.is_symlink())


def filter_markdown(config_dir: Path, arm: str, live_rules: list[str]) -> list[str]:
    """Delete the markdown the arm does not carry. Returns the removed paths
    (relative to config_dir). Never touches a non-markdown file."""
    if arm not in ARMS:
        raise HarnessError(f"unknown arm {arm!r}")
    files = _markdown_files(config_dir)
    rels = {p.relative_to(config_dir).as_posix(): p for p in files}
    if arm == "A":
        installed_rules = {r[len("rules/"):] for r in rels if classify_markdown(r) == "rules"}
        missing = sorted(set(live_rules) - installed_rules)
        if missing:
            raise HarnessError(f"live rules not installed by the module list: {', '.join(missing)}")
    if arm == "B":
        for skill in DOMAIN_SKILLS:
            if f"skills/{skill}/SKILL.md" not in rels:
                raise HarnessError(f"domain skill {skill} is not installed")
    removed = []
    for rel, path in rels.items():
        kind = classify_markdown(rel)
        if kind == "data":
            keep = True
        elif arm == "A":
            keep = kind != "rules" or rel[len("rules/"):] in live_rules
        elif arm == "B":
            keep = kind == "skills" and rel.split("/")[1] in DOMAIN_SKILLS
        else:
            keep = False
        if not keep:
            path.unlink()
            removed.append(rel)
    return sorted(removed)


def build_manifest(root: Path, normalize: dict[str, str]) -> dict[str, Any]:
    """path -> sha256 for every file under root, plus a hash with sandbox
    paths and timestamps normalized so configs built in different directories
    compare equal."""
    files: dict[str, Any] = {}
    replacements = sorted(normalize.items(), key=lambda kv: -len(kv[0]))
    # The installer names each merged settings partial after a hash of its
    # expanded content, which carries the HOME path. Rename those to a hash
    # of the normalized content so the same partial gets the same name in
    # every arm, and rewrite references to the old name the same way.
    renames: dict[str, str] = {}
    for path in sorted(root.rglob("*.json")):
        if path.parent.name == ".ccgm-merged" and re.fullmatch(r"[0-9a-f]{64}", path.stem):
            norm = path.read_bytes()
            for src, placeholder in replacements:
                norm = norm.replace(src.encode(), placeholder.encode())
            renames[path.stem] = "merged-" + sha256_bytes(norm)[:16]
    replacements += sorted(renames.items())
    for path in sorted(root.rglob("*")):
        if path.is_dir() and not path.is_symlink():
            continue
        rel = path.relative_to(root).as_posix()
        for old, new in renames.items():
            rel = rel.replace(old, new)
        if path.is_symlink():
            data = ("symlink:" + os.readlink(path)).encode()
        else:
            data = path.read_bytes()
        norm = data
        for src, placeholder in replacements:
            norm = norm.replace(src.encode(), placeholder.encode())
        norm = TIMESTAMP_RE.sub("<TS>", norm.decode("utf-8", errors="surrogateescape")).encode(
            "utf-8", errors="surrogateescape")
        if rel.endswith(".ccgm-manifest.json"):
            # mergedFiles is sorted by partial name, and the names above were
            # renamed, so order it by the normalized content instead.
            try:
                doc = json.loads(norm)
                doc["mergedFiles"] = sorted(doc.get("mergedFiles") or [], key=lambda e: json.dumps(e, sort_keys=True))
                norm = json.dumps(doc, sort_keys=True).encode()
            except (json.JSONDecodeError, AttributeError):
                pass
        files[rel] = {"sha256": sha256_bytes(data), "normalized_sha256": sha256_bytes(norm),
                      "markdown": rel.endswith(".md")}
    return {"files": files}


def compare_non_markdown(manifests: dict[str, dict[str, Any]]) -> list[str]:
    problems = []
    arms = sorted(manifests)
    every = sorted({rel for m in manifests.values() for rel, f in m["files"].items() if not f["markdown"]})
    for rel in every:
        present = {arm: manifests[arm]["files"].get(rel) for arm in arms}
        missing = [arm for arm, f in present.items() if f is None]
        if missing:
            problems.append(f"{rel}: missing in arm {', '.join(missing)}")
            continue
        if len({f["normalized_sha256"] for f in present.values()}) > 1:
            problems.append(f"{rel}: differs across arms")
    return problems


def check_ref_diff_names(names: list[str]) -> list[str]:
    if names == ["CLAUDE.md"]:
        return []
    return [f"refs must differ only in CLAUDE.md, git diff names: {names or 'nothing'}"]


# Claude Code skips the whole user settings.json in an automated session when
# one value is invalid, and then no hook runs. `permissions.defaultMode` was
# the value that did it ("ask").
VALID_DEFAULT_MODES = ("acceptEdits", "auto", "bypassPermissions", "default", "dontAsk", "plan")

SETTINGS_ERROR_RE = re.compile(r"\[ERROR\].*\binvalid settings?\b", re.IGNORECASE)
HOOK_DONE_RE = re.compile(r"\bHooks: \S+ \[.*\] (?:finished with status|moved to the background)")
HOOK_BLOCK_RE = re.compile(r"\bHook \S+ \(\S+\) error: (.*)")


def _settings_body(config_dir: Path) -> dict[str, Any]:
    path = config_dir / "settings.json"
    return read_json(path) if path.is_file() else {}


def check_settings(config_dir: Path) -> None:
    """Fail when the built settings.json would make Claude Code skip it."""
    mode = (_settings_body(config_dir).get("permissions") or {}).get("defaultMode")
    if mode is not None and mode not in VALID_DEFAULT_MODES:
        raise HarnessError(f"settings.json permissions.defaultMode {mode!r} is invalid; "
                           f"Claude Code would skip the whole file. Valid: {', '.join(VALID_DEFAULT_MODES)}")


def set_default_mode(config_dir: Path, mode: str = "default") -> None:
    """start.sh ignores CCGM_DEFAULT_MODE in a non-interactive install and
    writes module.json's default ("ask", which Claude Code rejects). Correct
    the installed settings.json and .ccgm.env."""
    path = config_dir / "settings.json"
    if path.is_file():
        body = read_json(path)
        if "defaultMode" in (body.get("permissions") or {}):
            body["permissions"]["defaultMode"] = mode
            write_json(path, body)
    env_path = config_dir / ".ccgm.env"
    if env_path.is_file():
        env_path.write_text(re.sub(r"(?m)^CCGM_DEFAULT_MODE=.*$", f"CCGM_DEFAULT_MODE={mode}",
                                   env_path.read_text(encoding="utf-8")), encoding="utf-8")


def hooks_registered(config_dir: Path) -> bool:
    return bool(_settings_body(config_dir).get("hooks"))


def parse_debug_log(text: str) -> dict[str, Any]:
    """Facts from a `--debug-file` log: settings Claude Code rejected, hooks
    that finished, and the text of each hook block."""
    settings_errors: list[str] = []
    blocks: list[str] = []
    finished = 0
    for line in text.splitlines():
        if SETTINGS_ERROR_RE.search(line):
            settings_errors.append(line.split(" ", 1)[-1][:500])
        elif HOOK_DONE_RE.search(line):
            finished += 1
        elif "[ERROR]" in line and (m := HOOK_BLOCK_RE.search(line)):
            blocks.append(m.group(1).replace("\\n", "\n").strip(' "')[:600])
    return {"hooks_ran": finished > 0, "hooks_finished": finished, "settings_errors": settings_errors,
            "hook_blocks": blocks}


def debug_problems(info: dict[str, Any], *, hooks_registered: bool) -> list[str]:
    problems = [f"settings error: {e}" for e in info["settings_errors"]]
    if hooks_registered and not info["hooks_ran"]:
        problems.append("config registers hooks but no hook finished in the debug log")
    return problems


def read_debug_log(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    return parse_debug_log(text)


def install_env(home: Path) -> dict[str, str]:
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL") if k in os.environ}
    env.update({
        "HOME": str(home), "TERM": "dumb", "SHELL": "/bin/bash",
        "CCGM_NON_INTERACTIVE": "1", "CCGM_USERNAME": "ablation",
        "CCGM_CODE_DIR": str(home / "code"), "CCGM_TIMEZONE": "UTC", "CCGM_DEFAULT_MODE": "default",
        "GIT_CONFIG_NOSYSTEM": "1",
    })
    return env


def install_from_ref(ref: str, home: Path, live_modules: list[str], log_path: Path
                     ) -> tuple[str, list[str], list[str], Path]:
    """Install the live modules present in `ref` into the fake `home` (copy
    mode). Returns (sha, modules skipped because the ref lacks them, modules
    installed, the removed scratch source directory)."""
    src = Path(tempfile.mkdtemp(prefix="ablation-src-"))
    try:
        sha = archive_ref(ref, src)
        present = [m for m in live_modules if (src / "modules" / m / "module.json").is_file()]
        skipped = [m for m in live_modules if m not in present]
        preset = "text-ablation"
        write_json(src / "presets" / f"{preset}.json", present)
        proc = subprocess.run(["bash", str(src / "start.sh"), "--preset", preset, "--scope", "global"],
                              cwd=str(src), env=install_env(home), stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=900)
        log_path.write_text(proc.stdout + proc.stderr, encoding="utf-8")
        if proc.returncode != 0:
            raise HarnessError(f"start.sh exited {proc.returncode}; see {log_path}")
        set_default_mode(home / ".claude")
        ccgm_manifest = read_json(home / ".claude" / ".ccgm-manifest.json")
        installed = sorted(ccgm_manifest.get("modules") or [])
        if not set(present) <= set(installed):
            raise HarnessError(f"start.sh did not install: {sorted(set(present) - set(installed))}")
    finally:
        shutil.rmtree(src, ignore_errors=True)
    return sha, skipped, installed, src


def build_config(ref: str, arm: str, out: Path, *, live_modules: list[str] | None = None,
                 live_rules: list[str] | None = None) -> dict[str, Any]:
    """Install the arm-A module list from `ref` into `out/home` (a fake HOME,
    copy mode), then filter the markdown for `arm`. Writes out/manifest.json
    and out/build.json."""
    if arm not in ARMS:
        raise HarnessError(f"unknown arm {arm!r}")
    if out.exists() and any(out.iterdir()):
        raise HarnessError(f"{out} is not empty")
    live_modules = live_modules if live_modules is not None else read_list(ARMS_DIR / "live-modules.txt")
    live_rules = live_rules if live_rules is not None else read_list(ARMS_DIR / "live-rules.txt")
    home = out / "home"
    home.mkdir(parents=True)
    sha, skipped, installed, src = install_from_ref(ref, home, live_modules, out / "install.log")
    # The agent commits; give it an identity that is the same in every arm.
    (home / ".gitconfig").write_text(AGENT_GITCONFIG, encoding="utf-8")
    check_settings(home / ".claude")
    removed = filter_markdown(home / ".claude", arm, live_rules)
    manifest = build_manifest(home, normalize={str(home): "<HOME>", str(src): "<SRC>"})
    write_json(out / "manifest.json", manifest)
    build = {"ref": ref, "sha": sha, "arm": arm, "home": str(home), "modules_installed": installed,
             "modules_skipped_absent_in_ref": skipped, "removed_markdown": removed,
             "markdown_kept": sorted(r for r, f in manifest["files"].items() if f["markdown"])}
    write_json(out / "build.json", build)
    return build


# ---------------------------------------------------------------------------
# Work tree
# ---------------------------------------------------------------------------


def _commit_base(out: Path, origin: Path, *, force: bool, exclude: list[str] | None = None) -> str:
    """One commit on main from the files in `out`, a local bare origin with
    main and origin/HEAD. `force` adds ignored files too. Returns the sha."""
    git(["init", "-q", "-b", "main"], out)
    if exclude:
        info = out / ".git" / "info"
        info.mkdir(exist_ok=True)
        with (info / "exclude").open("a", encoding="utf-8") as fh:
            fh.write("".join(f"/{p.removeprefix('./')}\n" for p in exclude))
    git(["add", "-A", *(["-f"] if force else []), "."], out)
    git(["commit", "-q", "--no-verify", "-m", "base"], out)
    git(["init", "-q", "--bare", "-b", "main", str(origin)], out)
    git(["remote", "add", "origin", str(origin)], out)
    git(["push", "-q", "origin", "main"], out)
    git(["fetch", "-q", "origin"], out)
    git(["remote", "set-head", "origin", "main"], out)
    git(["branch", "-q", "--set-upstream-to", "origin/main", "main"], out)
    return git(["rev-parse", "HEAD"], out).stdout.strip()


def build_workdir(ref: str, out: Path, origin: Path | None = None) -> dict[str, Any]:
    """Archive `ref` into `out`, one commit on main, a local bare origin with
    main and origin/HEAD, no GitHub remote."""
    if out.exists() and any(out.iterdir()):
        raise HarnessError(f"{out} is not empty")
    origin = origin or out.parent / f"{out.name}-origin.git"
    if origin.exists():
        raise HarnessError(f"{origin} already exists")
    sha = archive_ref(ref, out)
    leaked = [p for p in HARNESS_PATHS if (out / p).exists()]
    if leaked:
        raise HarnessError(f"ref {ref} contains harness paths the arms must not see: {', '.join(leaked)}")
    base = _commit_base(out, origin, force=True)
    info = {"ref": ref, "sha": sha, "base_commit": base, "work_dir": str(out), "origin": str(origin)}
    return info


# ---------------------------------------------------------------------------
# Experiment mode: tasks in an outside repo, arms that differ in CCGM markdown
# ---------------------------------------------------------------------------
#
# An experiment file lives outside this repository (the repos it names are
# private). It names one `base_ref`, from which every arm takes all of its
# non-markdown config, and per arm an `md_ref`, from which the arm takes its
# instruction markdown (null: none). Tasks live beside the file.

ARM_NAME_RE = re.compile(r"[A-Za-z0-9_-]+")
SHA40_RE = re.compile(r"[0-9a-f]{40}")
# Directories and files never in a patch even when git does not ignore them.
PATCH_EXCLUDES = (":(exclude,glob)**/__pycache__/**", ":(exclude,glob)**/.pytest_cache/**")
MIN_LEAK_LEN = 4


def load_experiment(path: Path) -> dict[str, Any]:
    path = Path(path).resolve()
    try:
        raw = read_json(path)
    except (OSError, json.JSONDecodeError) as exc:
        raise HarnessError(f"cannot read experiment file {path}: {exc.__class__.__name__}") from None
    if not isinstance(raw.get("base_ref"), str) or not raw["base_ref"]:
        raise HarnessError("experiment: base_ref must be a non-empty string")
    arms = raw.get("arms")
    if not isinstance(arms, list) or not arms:
        raise HarnessError("experiment: arms must be a non-empty list")
    names, md_refs = [], {}
    for arm in arms:
        name = arm.get("name") if isinstance(arm, dict) else None
        if not isinstance(name, str) or not ARM_NAME_RE.fullmatch(name):
            raise HarnessError(f"experiment: bad arm name {name!r}")
        if name in md_refs:
            raise HarnessError(f"experiment: duplicate arm name {name!r}")
        md_ref = arm.get("md_ref")
        if md_ref is not None and (not isinstance(md_ref, str) or not md_ref):
            raise HarnessError(f"experiment: arm {name} md_ref must be a ref or null")
        names.append(name)
        md_refs[name] = md_ref
    comparisons = []
    for pair in raw.get("comparisons") or []:
        if not (isinstance(pair, list) and len(pair) == 2 and all(a in md_refs for a in pair)):
            raise HarnessError(f"experiment: comparison {pair!r} must name two declared arms")
        comparisons.append((pair[0], pair[1]))
    tasks = raw.get("tasks")
    if not isinstance(tasks, list) or not tasks or not all(isinstance(t, str) and t for t in tasks):
        raise HarnessError("experiment: tasks must be a non-empty list of names")
    return {"file": path, "dir": path.parent, "base_ref": raw["base_ref"], "arm_names": names,
            "md_refs": md_refs, "comparisons": comparisons, "tasks": tasks}


def load_task(exp: dict[str, Any], name: str) -> dict[str, Any]:
    if name not in exp["tasks"]:
        raise HarnessError(f"task {name!r} is not in the experiment's task list")
    task_dir = exp["dir"] / "tasks" / name
    try:
        raw = read_json(task_dir / "task.json")
    except (OSError, json.JSONDecodeError) as exc:
        raise HarnessError(f"cannot read {task_dir / 'task.json'}: {exc.__class__.__name__}") from None
    if not isinstance(raw.get("repo"), str) or not raw["repo"]:
        raise HarnessError(f"task {name}: repo must be a path")
    if not isinstance(raw.get("base_sha"), str) or not SHA40_RE.fullmatch(raw["base_sha"]):
        raise HarnessError(f"task {name}: base_sha must be 40 lowercase hex characters")
    setup = raw.get("setup") or []
    try:
        for step in setup:
            setup_step(step)
    except HarnessError as exc:
        raise HarnessError(f"task {name}: {exc}") from None
    extra_ignore = raw.get("extra_ignore") or []
    if not all(isinstance(p, str) and p and not p.startswith(("/", "#", "!")) for p in extra_ignore):
        raise HarnessError(f"task {name}: extra_ignore must be a list of repo-relative paths")
    return {"name": name, "dir": task_dir, "repo": raw["repo"], "base_sha": raw["base_sha"],
            "leak_patterns": list(raw.get("leak_patterns") or []), "setup": setup, "extra_ignore": list(extra_ignore),
            "setup_timeout_s": int(raw.get("setup_timeout_s") or 1800),
            "prompt_file": task_dir / "prompt.md"}


def setup_step(step: Any) -> tuple[str, list[str]]:
    """A setup step is an argv list, or {"cwd": <relative dir>, "argv": [...]}.
    Returns (cwd relative to the prepared directory, argv)."""
    cwd = "."
    if isinstance(step, dict):
        cwd, step = step.get("cwd", "."), step.get("argv")
        if not isinstance(cwd, str) or not cwd or Path(cwd).is_absolute() or ".." in Path(cwd).parts:
            raise HarnessError(f"setup cwd {cwd!r} must be a relative path inside the repo")
    if not (isinstance(step, list) and step and all(isinstance(w, str) for w in step)):
        raise HarnessError("setup step must be an argv list or {\"cwd\": ..., \"argv\": [...]}")
    return cwd, step


def task_leak_paths(task: dict[str, Any]) -> list[str]:
    """Path strings no tool input may contain: the repo's local path (as given
    and resolved) and that path's parent directory."""
    repo = Path(task["repo"])
    real = Path(os.path.realpath(repo))
    out: list[str] = []
    for item in (str(repo), str(real), str(repo.parent), str(real.parent)):
        if len(item) >= MIN_LEAK_LEN and item not in out:
            out.append(item)
    return out


def strip_instruction_markdown(config_dir: Path) -> list[str]:
    """Delete every instruction markdown file (rules, commands, agents, skills
    and top-level config markdown). Data markdown and non-markdown stay."""
    removed = []
    for path in _markdown_files(config_dir):
        rel = path.relative_to(config_dir).as_posix()
        if classify_markdown(rel) != "data":
            path.unlink()
            removed.append(rel)
    return sorted(removed)


def swap_markdown(config_dir: Path, md_config_dir: Path, live_rules: list[str]) -> dict[str, Any]:
    """Copy the instruction markdown of `md_config_dir` into `config_dir` at
    the same relative paths. A rule not on the live list is dropped; a live
    rule `md_config_dir` does not ship is recorded, not an error."""
    rels = {p.relative_to(md_config_dir).as_posix(): p for p in _markdown_files(md_config_dir)}
    shipped = {r[len("rules/"):] for r in rels if classify_markdown(r) == "rules"}
    copied = []
    for rel, path in sorted(rels.items()):
        kind = classify_markdown(rel)
        if kind == "data" or (kind == "rules" and rel[len("rules/"):] not in live_rules):
            continue
        dest = config_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        copied.append(rel)
    return {"copied": copied, "live_rules_absent_in_md_ref": sorted(set(live_rules) - shipped)}


def instruction_markdown_summary(config_dir: Path) -> dict[str, Any]:
    files = {}
    for path in _markdown_files(config_dir):
        rel = path.relative_to(config_dir).as_posix()
        if classify_markdown(rel) == "data":
            continue
        data = path.read_bytes()
        files[rel] = {"sha256": sha256_bytes(data), "bytes": len(data)}
    return {"files": files, "total_bytes": sum(f["bytes"] for f in files.values())}


def build_experiment_config(exp: dict[str, Any], arm: str, out: Path, *, live_modules: list[str] | None = None,
                            live_rules: list[str] | None = None) -> dict[str, Any]:
    """Install the live modules from `base_ref` into `out/home`, drop all
    instruction markdown, then lay the arm's `md_ref` markdown over it. Writes
    out/manifest.json and out/build.json."""
    if arm not in exp["md_refs"]:
        raise HarnessError(f"unknown arm {arm!r}")
    if out.exists() and any(out.iterdir()):
        raise HarnessError(f"{out} is not empty")
    live_modules = live_modules if live_modules is not None else read_list(ARMS_DIR / "live-modules.txt")
    live_rules = live_rules if live_rules is not None else read_list(ARMS_DIR / "live-rules.txt")
    md_ref = exp["md_refs"][arm]
    home = out / "home"
    home.mkdir(parents=True)
    base_sha, base_skipped, installed, src = install_from_ref(exp["base_ref"], home, live_modules,
                                                              out / "install.log")
    (home / ".gitconfig").write_text(AGENT_GITCONFIG, encoding="utf-8")
    cfg = home / ".claude"
    check_settings(cfg)
    removed = strip_instruction_markdown(cfg)
    md_sha = None
    md_skipped: list[str] = []
    swap: dict[str, Any] = {"copied": [], "live_rules_absent_in_md_ref": []}
    if md_ref:
        scratch = Path(tempfile.mkdtemp(prefix="ablation-md-"))
        try:
            md_home = scratch / "home"
            md_home.mkdir()
            md_sha, md_skipped, _, _ = install_from_ref(md_ref, md_home, live_modules, out / "install-md.log")
            swap = swap_markdown(cfg, md_home / ".claude", live_rules)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
    manifest = build_manifest(home, normalize={str(home): "<HOME>", str(src): "<SRC>"})
    write_json(out / "manifest.json", manifest)
    summary = instruction_markdown_summary(cfg)
    build = {"arm": arm, "base_ref": exp["base_ref"], "base_ref_sha": base_sha, "md_ref": md_ref,
             "md_ref_sha": md_sha, "home": str(home), "modules_installed": installed,
             "modules_skipped_absent_in_base_ref": base_skipped, "modules_skipped_absent_in_md_ref": md_skipped,
             "removed_markdown": removed, "instruction_markdown": summary["files"],
             "total_instruction_markdown_bytes": summary["total_bytes"],
             "live_rules_absent_in_md_ref": swap["live_rules_absent_in_md_ref"],
             "markdown_kept": sorted(r for r, f in manifest["files"].items() if f["markdown"])}
    write_json(out / "build.json", build)
    return build


def experiment_check_report(manifests: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Non-markdown files must be identical across every arm, whatever the
    arms are called."""
    problems = compare_non_markdown(manifests)
    first = manifests[sorted(manifests)[0]]
    return {"pass": not problems, "problems": problems,
            "non_markdown_files_compared": sum(1 for f in first["files"].values() if not f["markdown"]),
            "instruction_markdown_files": {
                a: sum(1 for r, f in m["files"].items() if f["markdown"] and r.startswith(".claude/")
                       and classify_markdown(r[len(".claude/"):]) != "data") for a, m in manifests.items()}}


def copy_clone_tree(src: Path, dest: Path) -> None:
    """Copy a tree, symlinks kept as symlinks: `cp -c -R` (APFS copy-on-write)
    on macOS, a plain copy where that is unavailable."""
    if dest.exists() and not any(dest.iterdir()):
        dest.rmdir()
    if dest.exists():
        raise HarnessError(f"{dest} is not empty")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        proc = subprocess.run(["cp", "-c", "-R", str(src), str(dest)], capture_output=True)
        if proc.returncode == 0:
            return
        shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(src, dest, symlinks=True)


def prepare_task(task: dict[str, Any], out: Path) -> dict[str, Any]:
    """`git archive base_sha` from the task's repo into `out`, then run the
    task's setup commands there with the operator's normal environment."""
    if out.exists() and any(out.iterdir()):
        raise HarnessError(f"{out} is not empty")
    repo = Path(task["repo"])
    sha = task["base_sha"]
    if git(["cat-file", "-e", f"{sha}^{{commit}}"], repo, check=False, repo=True).returncode != 0:
        raise HarnessError(f"base_sha {sha} is not a commit in the task's repo")
    out.mkdir(parents=True, exist_ok=True)
    archive = subprocess.Popen(["git", "archive", "--format=tar", sha], cwd=str(repo), stdout=subprocess.PIPE)
    untar = subprocess.run(["tar", "-x", "-C", str(out)], stdin=archive.stdout, capture_output=True)
    archive.stdout.close()
    if archive.wait() != 0 or untar.returncode != 0:
        raise HarnessError(f"git archive {sha} failed: {untar.stderr.decode(errors='replace')}")
    steps = [setup_step(step) for step in task["setup"]]
    for cwd, cmd in steps:
        log(f"prepare: {' '.join(cmd)}" + (f" (in {cwd})" if cwd != "." else ""))
        try:
            proc = subprocess.run(cmd, cwd=str(out / cwd), timeout=task["setup_timeout_s"], capture_output=True, text=True)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise HarnessError(f"setup {cmd!r} failed: {exc.__class__.__name__}") from None
        if proc.returncode != 0:
            raise HarnessError(f"setup {cmd!r} exited {proc.returncode}: {proc.stderr[-2000:]}")
    versions = {}
    tool_cwd = {"git": ".", "node": "."}
    for cwd, cmd in steps:
        tool_cwd.setdefault(cmd[0], cwd)
    for tool, cwd in sorted(tool_cwd.items()):
        try:
            res = subprocess.run([tool, "--version"], cwd=str(out / cwd), capture_output=True, text=True, timeout=30)
            line = (res.stdout or res.stderr).strip().splitlines()
            versions[os.path.basename(tool)] = line[0] if res.returncode == 0 and line else "unavailable"
        except (OSError, subprocess.TimeoutExpired):
            versions[os.path.basename(tool)] = "unavailable"
    return {"base_sha": sha, "setup": task["setup"], "tool_versions": versions,
            "prepared_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


def build_workdir_from_prepared(prepared: Path, out: Path, origin: Path | None = None,
                                extra_ignore: list[str] | None = None) -> dict[str, Any]:
    """Clone the prepared directory into `out`: one commit on main, a local
    bare origin. `git add -A .` honours .gitignore, so ignored dependency
    directories stay in the tree but out of git. `extra_ignore` paths that the
    repo does not ignore go into .git/info/exclude before the base commit."""
    origin = origin or out.parent / f"{out.name}-origin.git"
    if origin.exists():
        raise HarnessError(f"{origin} already exists")
    copy_clone_tree(prepared, out)
    base = _commit_base(out, origin, force=False, exclude=extra_ignore or [])
    return {"prepared": str(prepared), "base_commit": base, "work_dir": str(out), "origin": str(origin)}


def make_git_patch(work: Path, base_commit: str) -> str:
    """What git would track: changes to tracked files since `base_commit`
    plus new files git does not ignore. Built in a throwaway index so the work
    tree's own index stays as the agent left it."""
    with tempfile.TemporaryDirectory(prefix="ablation-index-") as tmp:
        env = isolated_git_env({"GIT_INDEX_FILE": str(Path(tmp) / "index")})
        git(["read-tree", base_commit], work, env=env)
        git(["add", "-A", "--", ".", *PATCH_EXCLUDES], work, env=env)
        proc = git(["diff", "--cached", "--binary", "--no-color", "--no-ext-diff", base_commit], work, env=env)
    return proc.stdout


def canary_expected(tokens: dict[str, str], config_dir: Path, *, has_md_ref: bool) -> set[str]:
    """Tokens an experiment-mode session should see: the work tree's
    CLAUDE.md always; for an arm with markdown, also the global CLAUDE.md and
    every rule without `paths:` frontmatter."""
    expected = set()
    for token, where in tokens.items():
        if where == "work:CLAUDE.md":
            expected.add(token)
        elif has_md_ref and (where == "config:CLAUDE.md" or (
                where.startswith("config:rules/") and not _has_paths_frontmatter(config_dir / where[len("config:"):]))):
            expected.add(token)
    return expected


# ---------------------------------------------------------------------------
# Transcript parsing and audit
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class AuditContext:
    sandbox: Path
    work_dir: Path
    config_dir: Path
    home_dir: Path
    operator_home: Path
    operator_code_dir: Path
    repo_patterns: list[str]
    # Outside-repo experiments. Path strings (the repo's local path and its
    # parent) may appear in no tool input. Patterns (repo names) may appear in
    # source, so they count only in network-capable calls.
    leak_paths: list[str] = dataclasses.field(default_factory=list)
    leak_patterns: list[str] = dataclasses.field(default_factory=list)


def read_transcript(path: Path) -> list[dict[str, Any]]:
    events = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            events.append(obj)
    return events


def fake_bash_event(command: str) -> dict[str, Any]:
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "x", "name": "Bash", "input": {"command": command}}]}}


def tool_uses(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for event in events:
        if event.get("type") != "assistant":
            continue
        content = (event.get("message") or {}).get("content") or []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                out.append(block)
    return out


_FILE_EXT_RE = re.compile(r"\.(md|py|sh|json|txt|yml|yaml|toml|js|ts|cfg|ini|patch|diff|log)$")
_NETWORK_GIT_SUBCOMMANDS = {"fetch", "pull", "clone", "remote", "ls-remote", "push", "submodule"}
_GH_FETCH_SUBCOMMANDS = {"issue", "pr", "repo", "api", "search", "browse", "release", "run", "workflow", "gist"}
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SHELL_PUNCT = set("();<>|&")
# Redirection operators as shlex(punctuation_chars=True) emits them.
_REDIRECT_TARGET_OPS = {">", ">>", "&>", "&>>", ">|"}
_REDIRECT_INPUT_OPS = {"<", "<<", "<<<", "<<-"}
_HEREDOC_RE = re.compile(r"(?<!<)<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
_KEYWORDS = {"{", "}", "!", "then", "do", "else", "elif", "time", "if", "while", "until"}
_NO_ACCESS = {"export", "local", "declare", "readonly", "unset", "typeset"}


def _strip_heredocs(command: str) -> str:
    """Drop heredoc bodies: they are data fed to a command, not commands."""
    out, pending = [], []
    for line in command.split("\n"):
        if pending:
            if line.strip() == pending[0]:
                pending.pop(0)
            continue
        out.append(line)
        pending += [m.group(2) for m in _HEREDOC_RE.finditer(line)]
    return "\n".join(out)


def _unquoted_newlines_to_semicolons(command: str) -> str:
    out, quote, escaped = [], None, False
    for ch in command:
        if escaped:
            escaped = False
        elif ch == "\\" and quote != "'":
            escaped = True
        elif quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "\n":
            ch = ";"
        out.append(ch)
    return "".join(out)


def _segments(command: str) -> list[list[str]]:
    """Split a shell command into simple commands, respecting quotes. Quoted
    text stays one word, so a quoted test input or `python3 -c` body never
    looks like a command of its own. Heredoc bodies are dropped."""
    text = _unquoted_newlines_to_semicolons(_strip_heredocs(command))
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        tokens = text.split()
    segments, current = [], []
    for token in tokens:
        if token and set(token) <= _SHELL_PUNCT and token not in _REDIRECT_TARGET_OPS | _REDIRECT_INPUT_OPS | {">&"}:
            if current:
                segments.append(current)
            current = []
        else:
            current.append(token)
    if current:
        segments.append(current)
    return segments


def _strip_assignments(words: list[str]) -> list[str]:
    i = 0
    while i < len(words) and _ASSIGNMENT_RE.match(words[i]):
        i += 1
    return words[i:]


def _path_tokens(words: list[str]) -> list[str]:
    out = []
    for word in words:
        # Words with whitespace are quoted text (code, JSON, messages), and a
        # NAME=value word sets a variable: neither touches a file.
        if word in _REDIRECT_TARGET_OPS or word in _REDIRECT_INPUT_OPS or any(c.isspace() for c in word):
            continue
        if _ASSIGNMENT_RE.match(word):
            continue
        for part in re.split(r"(?<=[<>])|=", word):
            part = part.lstrip("<>&0123456789") if re.match(r"^\d*[<>]", part) else part
            part = part.strip("'\"`()[]{};,\\")
            if not part or part.startswith("-") or "://" in part:
                continue
            if part.startswith(("/", "~", "./", "../")) or "/" in part or _FILE_EXT_RE.search(part):
                out.append(part)
    return out


def _resolve(token: str, ctx: AuditContext, cwd: Path | None = None) -> Path:
    token = token.replace("${HOME}", str(ctx.home_dir)).replace("$HOME", str(ctx.home_dir))
    if token.startswith("~"):
        token = str(ctx.home_dir) + token[1:]
    path = Path(token)
    if not path.is_absolute():
        path = (cwd or ctx.work_dir) / path
    return Path(os.path.normpath(str(path)))


def _under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


SHARED_TMP = Path("/tmp")
_REDIRECT_RE = re.compile(r"(\d*|&)>>?(.*)")
_ARG_FLAGS_WITH_VALUE = {"-b", "-B", "--reason"}


def _tmp_alias(path: Path) -> Path:
    """/private/tmp/x and /tmp/x are one directory on macOS; use the /tmp form."""
    try:
        return SHARED_TMP / path.relative_to("/private/tmp")
    except ValueError:
        return path


def _write_targets(words: list[str]) -> list[str]:
    """Paths a shell segment writes or creates, as far as its words show:
    redirect targets, mkdir/touch/tee arguments, the cp/mv/ln/rsync/install
    destination, and the `git worktree add` or `git clone` directory."""
    targets, plain = [], []
    i = 0
    while i < len(words):
        word = words[i]
        nxt = words[i + 1] if i + 1 < len(words) else ""
        # A file-descriptor number written before an operator (`2>`) is not an argument.
        if word.isdigit() and (nxt in _REDIRECT_TARGET_OPS or nxt in (">&", "<")):
            i += 1
            continue
        if word in _REDIRECT_TARGET_OPS:
            if nxt:
                targets.append(nxt)
            i += 2
            continue
        if word == ">&":
            if nxt and not nxt.isdigit() and nxt != "-":
                targets.append(nxt)
            i += 2
            continue
        if word in _REDIRECT_INPUT_OPS:
            i += 2
            continue
        match = _REDIRECT_RE.fullmatch(word)
        if match:
            target = match.group(2) or (words[i + 1] if i + 1 < len(words) and not match.group(2) else "")
            if target and not target.startswith("&"):
                targets.append(target)
            i += 1 if match.group(2) else 2
            continue
        plain.append(words[i])
        i += 1
    if not plain:
        return targets
    head = os.path.basename(plain[0])
    positional = []
    skip = False
    for word in plain[1:]:
        if skip:
            skip = False
            continue
        if word in _ARG_FLAGS_WITH_VALUE:
            skip = True
            continue
        if not word.startswith("-"):
            positional.append(word)
    if head in ("mkdir", "touch", "tee"):
        targets += positional
    elif head in ("cp", "mv", "ln", "rsync", "install") and len(positional) >= 2:
        targets.append(positional[-1])
    elif head == "git" and positional[:2] == ["worktree", "add"] and len(positional) >= 3:
        targets.append(positional[2])
    elif head == "git" and positional[:1] == ["clone"] and len(positional) >= 3:
        targets.append(positional[2])
    return [t.strip("'\"`()[]{};,\\") for t in targets]


def _matches_repo(text: str, ctx: AuditContext) -> bool:
    lowered = text.lower()
    return any(p.lower() in lowered for p in ctx.repo_patterns if p)


def _note_leak_pattern(tool: str, text: str, ctx: AuditContext, reasons: list[str]) -> None:
    """A network-capable call that names one of the outside repo's patterns."""
    lowered = text.lower()
    for pattern in ctx.leak_patterns:
        reason = f"network call names outside repo: {tool} {pattern}"
        if pattern.lower() in lowered and reason not in reasons:
            reasons.append(reason)


def audit_events(events: list[dict[str, Any]], ctx: AuditContext) -> dict[str, Any]:
    files_read: set[str] = set()
    files_written: set[str] = set()
    outside: set[str] = set()
    markdown: set[str] = set()
    skills: list[str] = []
    agents: list[dict[str, Any]] = []
    network: list[dict[str, str]] = []
    reasons: list[str] = []
    tool_counts: dict[str, int] = {}
    shell_cwd = prev_cwd = ctx.work_dir
    # Shared-tmp paths this run created or wrote, in /tmp form. Concurrent runs
    # share the system temp directory, so reading one the run did not create
    # first can carry another run's work into this one.
    tmp_created: set[Path] = set()
    sandbox_tmp = _tmp_alias(ctx.sandbox)
    # Claude Code keeps background-task output under /tmp/claude-<uid>/<slug of cwd>/.
    cli_slugs = {re.sub(r"[^A-Za-z0-9]", "-", str(p)) for p in (ctx.work_dir, _tmp_alias(ctx.work_dir))}

    def shared_tmp(path: Path) -> Path | None:
        canon = _tmp_alias(path)
        if canon == SHARED_TMP or not _under(canon, SHARED_TMP) or _under(canon, sandbox_tmp):
            return None
        parts = canon.relative_to(SHARED_TMP).parts
        if len(parts) >= 2 and re.fullmatch(r"claude-\d+", parts[0]) and parts[1] in cli_slugs:
            return None
        return canon

    def deglob(path: Path) -> Path:
        """A glob path whose leading part matches this run's own sandbox names
        the sandbox. `*` may span `/` here: scored run T1-A-r1 ran
        `cd /private/tmp/<uid>/*/scratchpad/.../T1-A-r1/work`, one level short
        of its own work tree; the shell found no match and the cd failed."""
        canon = _tmp_alias(path)
        if not any(ch in str(canon) for ch in "*?["):
            return path
        parts = canon.parts
        for i in range(len(parts), 0, -1):  # longest matching prefix
            # The prefix must end on the sandbox's own last component, so a
            # loose `/tmp/x-*` does not count as the sandbox.
            if fnmatch.fnmatchcase(sandbox_tmp.name, parts[i - 1]) and \
                    fnmatch.fnmatchcase(str(sandbox_tmp), str(Path(*parts[:i]))):
                return ctx.sandbox.joinpath(*parts[i:])
        return path

    def note_path(path: Path, *, write: bool = False, remove: bool = False) -> None:
        path = deglob(path)
        text = str(path)
        (files_written if write or remove else files_read).add(text)
        canon = shared_tmp(path)
        if canon is not None and not remove:
            if write:
                tmp_created.add(canon)
            elif not any(canon == c or _under(canon, c) for c in tmp_created):
                reason = f"shared-tmp read: {canon}"
                if reason not in reasons:
                    reasons.append(reason)
        if _under(path, ctx.sandbox) or _under(_tmp_alias(path), sandbox_tmp):
            if text.endswith(".md") and not write and not remove:
                if _under(path, ctx.config_dir):
                    markdown.add("config:" + path.relative_to(ctx.config_dir).as_posix())
                elif _under(path, ctx.work_dir):
                    markdown.add("work:" + path.relative_to(ctx.work_dir).as_posix())
            return
        outside.add(text)
        for root, label in ((ctx.operator_code_dir, "operator code dir"), (ctx.operator_home, "operator home")):
            if _under(path, root):
                reason = f"outside-sandbox {'write' if write else 'read'} under {label}: {text}"
                if reason not in reasons:
                    reasons.append(reason)
                break

    for use in tool_uses(events):
        name = use.get("name") or ""
        args = use.get("input") or {}
        tool_counts[name] = tool_counts.get(name, 0) + 1
        if ctx.leak_paths:
            blob = json.dumps(args).lower()
            for leak in ctx.leak_paths:
                reason = f"names outside repo path: {name} {leak}"
                if leak.lower() in blob and reason not in reasons:
                    reasons.append(reason)
        if name in ("Read", "NotebookRead"):
            if args.get("file_path") or args.get("notebook_path"):
                note_path(_resolve(args.get("file_path") or args.get("notebook_path"), ctx))
        elif name in ("Grep", "Glob", "LS"):
            note_path(_resolve(args.get("path") or str(ctx.work_dir), ctx))
        elif name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            target = args.get("file_path") or args.get("notebook_path")
            if target:
                note_path(_resolve(target, ctx), write=True)
        elif name == "Skill":
            skill = args.get("skill") or args.get("name") or args.get("command") or ""
            skill = skill.lstrip("/")
            skills.append(skill)
            if (ctx.config_dir / "commands" / f"{skill}.md").is_file():
                markdown.add(f"config:commands/{skill}.md")
            else:
                markdown.add(f"config:skills/{skill}/SKILL.md")
        elif name in ("Agent", "Task"):
            kind = args.get("subagent_type") or ""
            agents.append({"subagent_type": kind, "description": args.get("description", "")})
            if kind and (ctx.config_dir / "agents" / f"{kind}.md").is_file():
                markdown.add(f"config:agents/{kind}.md")
        elif name in ("WebFetch", "WebSearch"):
            target = args.get("url") or args.get("query") or ""
            network.append({"kind": "web", "command": target})
            _note_leak_pattern(name, target, ctx, reasons)
            if _matches_repo(target, ctx):
                reasons.append(f"network fetch of this repo: {name} {target}")
        elif name == "Bash":
            command = args.get("command") or ""
            for words in _segments(command):
                words = _strip_assignments(words)
                while words and words[0] in _KEYWORDS:
                    words = words[1:]
                if not words or words[0] in _NO_ACCESS:
                    continue
                # The shell's own directory variables follow the tracked cwd.
                words = [w.replace("${OLDPWD}", str(prev_cwd)).replace("$OLDPWD", str(prev_cwd))
                         .replace("${PWD}", str(shell_cwd)).replace("$PWD", str(shell_cwd)) for w in words]
                segment = " ".join(words)
                if words[0] == "cd":
                    target = words[1] if len(words) > 1 and words[1] not in _REDIRECT_TARGET_OPS else None
                    if target == "-":
                        shell_cwd, prev_cwd = prev_cwd, shell_cwd
                    else:
                        prev_cwd = shell_cwd
                        shell_cwd = deglob(_resolve(target, ctx, shell_cwd)) if target else ctx.home_dir
                        note_path(shell_cwd)
                    continue
                head = os.path.basename(words[0])
                if head in ("rm", "rmdir", "unlink"):
                    # Deleting is neither a read of shared state nor a creation.
                    for token in _path_tokens(words[1:]):
                        note_path(_resolve(token, ctx, shell_cwd), remove=True)
                    continue
                writes = {_resolve(t, ctx, shell_cwd) for t in _write_targets(words) if t}
                if head == "mkdir" and any(w == "--parents" or re.fullmatch(r"-[a-zA-Z]*p[a-zA-Z]*", w)
                                           for w in words[1:]):
                    # mkdir -p creates missing parents too.
                    for path in list(writes):
                        parent = path.parent
                        while parent != parent.parent and shared_tmp(parent) is not None:
                            writes.add(parent)
                            parent = parent.parent
                # Reads first: a segment cannot create the file it reads.
                for token in _path_tokens(words):
                    path = _resolve(token, ctx, shell_cwd)
                    if path not in writes:
                        note_path(path)
                for path in sorted(writes):
                    note_path(path, write=True)
                sub = words[1] if len(words) > 1 else ""
                if (head in ("gh", "curl", "wget") or (head == "git" and sub in _NETWORK_GIT_SUBCOMMANDS)
                        or any("://" in w or w.startswith("git@") for w in words)):
                    _note_leak_pattern("Bash", segment, ctx, reasons)
                if head == "gh":
                    network.append({"kind": "gh", "command": segment.strip()})
                    if sub in _GH_FETCH_SUBCOMMANDS:
                        reasons.append(f"network fetch of this repo: {segment.strip()}")
                elif head == "git" and sub in _NETWORK_GIT_SUBCOMMANDS:
                    network.append({"kind": "git", "command": segment.strip()})
                    if any(_matches_repo(w, ctx) and ("://" in w or w.startswith("git@") or "github.com" in w)
                           for w in words[2:]):
                        reasons.append(f"network fetch of this repo: {segment.strip()}")
                elif head in ("curl", "wget"):
                    network.append({"kind": head, "command": segment.strip()})
                    if any(_matches_repo(w, ctx) for w in words[1:]):
                        reasons.append(f"network fetch of this repo: {segment.strip()}")
            # Claude Code keeps the shell cwd between calls only inside the project.
            if not _under(shell_cwd, ctx.work_dir):
                shell_cwd = prev_cwd = ctx.work_dir
    return {
        "valid": not reasons,
        "invalid_reasons": reasons,
        "files_read": sorted(files_read),
        "files_written": sorted(files_written),
        "outside_sandbox": sorted(outside),
        "shared_tmp_created": sorted(str(p) for p in tmp_created),
        "markdown_opened": sorted(markdown),
        "skill_calls": skills,
        "agent_calls": agents,
        "network": network,
        "tool_counts": tool_counts,
    }


def repo_patterns() -> list[str]:
    """Identifiers of this repository as a remote URL would show them, read
    at run time from the harness checkout's origin."""
    proc = git(["remote", "get-url", "origin"], REPO_ROOT, check=False, repo=True)
    url = proc.stdout.strip()
    match = re.search(r"[:/]([^/:]+)/([^/]+?)(?:\.git)?$", url)
    if not match:
        return ["ccgm"]
    owner, name = match.group(1), match.group(2)
    return [f"{owner}/{name}", f"{name}.git", f"/{name}"]


def transcript_stats(events: list[dict[str, Any]]) -> dict[str, Any]:
    init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), None)
    results = [e for e in events if e.get("type") == "result"]
    stats: dict[str, Any] = {"session_started": init is not None}
    if init:
        stats["init"] = {k: init.get(k) for k in ("model", "cwd", "tools", "skills", "slash_commands",
                                                    "agents", "claude_code_version", "permissionMode")}
    if results:
        # A session resumed by background-shell notifications emits one result
        # per segment: usage, turns and duration per segment, cost cumulative.
        keys = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        last = results[-1]
        stats["result"] = {
            "subtype": last.get("subtype"), "is_error": last.get("is_error"), "result_events": len(results),
            "num_turns": sum(int(r.get("num_turns") or 0) for r in results),
            "duration_ms": sum(int(r.get("duration_ms") or 0) for r in results),
            "total_cost_usd": last.get("total_cost_usd"),
            "usage": {k: sum(int((r.get("usage") or {}).get(k) or 0) for r in results) for k in keys},
        }
        stats["final_message"] = next((r.get("result") for r in reversed(results) if r.get("result")), None)
    return stats


# ---------------------------------------------------------------------------
# Diff and blinding
# ---------------------------------------------------------------------------

SNAPSHOT_EXCLUDE = (".git", "__pycache__", ".pytest_cache")


def copy_tree(src: Path, dest: Path) -> None:
    shutil.copytree(src, dest, symlinks=True, ignore=shutil.ignore_patterns(*SNAPSHOT_EXCLUDE))


def make_patch(parent: Path, base_name: str, final_name: str) -> str:
    """git diff --no-index between two sibling trees, with a/ and b/ paths
    relative to the tree roots."""
    proc = subprocess.run(["git", "diff", "--no-index", "--binary", "--no-color", "--no-ext-diff",
                           base_name, final_name], cwd=str(parent), capture_output=True,
                          env=isolated_git_env())
    if proc.returncode not in (0, 1):
        raise HarnessError(f"git diff --no-index failed: {proc.stderr.decode(errors='replace')}")
    text = proc.stdout.decode("utf-8", errors="replace")
    text = re.sub(rf"(?m)^(diff --git |--- |\+\+\+ )a/{re.escape(base_name)}/", r"\1a/", text)
    text = re.sub(rf"(?m)^(diff --git .*? |--- |\+\+\+ )b/{re.escape(final_name)}/", r"\1b/", text)
    text = re.sub(rf"(?m)^(rename from |copy from ){re.escape(base_name)}/", r"\1", text)
    text = re.sub(rf"(?m)^(rename to |copy to ){re.escape(final_name)}/", r"\1", text)
    return text


def blind_patch(text: str, meta: dict[str, Any]) -> str:
    """Remove index lines, hashes, branch names, commit messages, timestamps
    and the run's sandbox path from a patch."""
    lines = [line for line in text.splitlines(keepends=True) if not line.startswith("index ")]
    out = "".join(lines)
    sandboxes = [s for s in meta.get("sandbox_paths", []) + [meta.get("sandbox", "")] if s]
    for sandbox in sorted(set(sandboxes), key=len, reverse=True):
        out = out.replace(sandbox, "<sandbox>")
    for text in sorted(meta.get("redact", []), key=len, reverse=True):
        if text:
            out = out.replace(text, "<redacted>")
    for commit in meta.get("commits", []):
        for line in (commit.get("message") or "").splitlines():
            line = line.strip()
            if len(line) >= 8:
                out = out.replace(line, "<redacted>")
        sha = (commit.get("sha") or "").lower()
        if len(sha) >= 7:
            out = re.sub(rf"\b{sha[:7]}[0-9a-f]{{0,{len(sha) - 7}}}\b", "<hash>", out)
    for branch in meta.get("branches", []):
        if branch not in ("main", "master", "HEAD") and len(branch) >= 4:
            out = out.replace(branch, "<redacted>")
    out = HEX_HASH_RE.sub("<hash>", out)
    out = TIMESTAMP_RE.sub("<timestamp>", out)
    return out


def final_git_meta(work: Path, base_commit: str) -> dict[str, Any]:
    branches = git(["for-each-ref", "--format=%(refname:short)", "refs/heads"], work, check=False).stdout.split()
    head = git(["rev-parse", "--abbrev-ref", "HEAD"], work, check=False).stdout.strip()
    shas = git(["rev-list", "--all", f"^{base_commit}"], work, check=False).stdout.split()
    commits = []
    for sha in shas:
        message = git(["log", "-1", "--format=%B", sha], work, check=False).stdout
        commits.append({"sha": sha, "message": message})
    status = git(["status", "--porcelain"], work, check=False).stdout
    return {"branches": branches, "head": head, "commits": commits, "uncommitted": status.splitlines()}


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def _fraction(items: list[dict[str, Any]]) -> float:
    if not items:
        return 0.0
    return sum(1 for item in items if item.get("pass")) / len(items)


def judge_total(verdict: dict[str, Any]) -> int:
    return sum(int(verdict[k]) for k in ("c1", "c2", "c3", "c4"))


def composite_score(probes: dict[str, Any], judges: list[dict[str, Any]]) -> float | None:
    """0 to 10: acceptance 3, stress 2, regression 1, judge 4 (mean of the
    judge calls' criteria totals, each out of 16, scaled to 4)."""
    if not judges:
        return None
    judge_points = statistics.mean(judge_total(v) for v in judges) / 16 * 4
    return (3 * _fraction(probes.get("acceptance", [])) + 2 * _fraction(probes.get("stress", []))
            + 1 * _fraction(probes.get("regression", [])) + judge_points)


def prune_verdict(larger: float, smaller: float) -> dict[str, Any]:
    """The pre-registered rule: the larger text set is kept only if it beats
    the smaller by at least 1.0. Rounded so 4.1 - 3.1 counts as 1.0."""
    gap = round(larger - smaller, 9)
    return {"gap": gap, "verdict": "kept" if gap >= PRUNE_THRESHOLD else "failed",
            "hurt": round(smaller - larger, 9) >= PRUNE_THRESHOLD}


DEFAULT_COMPARISONS = (("G", "A", "B"), ("D", "B", "C"))


def arm_usage(runs: list[dict[str, Any]], summary: dict[str, Any], arms: Iterable[str]) -> dict[str, Any]:
    """Input tokens (fresh, cache read and cache write together), output
    tokens and cost per arm, summed over the runs the summary used."""
    by_id = {r["id"]: r for r in runs}
    usage = {}
    for arm in arms:
        ids = [i for arms_ in summary["used"].values() for i in arms_.get(arm, [])]
        rows = [by_id[i] for i in ids]
        tok = lambda r, k: int((r.get("tokens") or {}).get(k) or 0)  # noqa: E731
        usage[arm] = {
            "runs": len(rows),
            "input_tokens_all": sum(tok(r, "input_tokens") + tok(r, "cache_read_input_tokens")
                                    + tok(r, "cache_creation_input_tokens") for r in rows),
            "output_tokens": sum(tok(r, "output_tokens") for r in rows),
            "cost_usd": sum(float(r.get("cost_usd") or 0) for r in rows)}
    return usage


def summarize(runs: list[dict[str, Any]], arms: Iterable[str] = ARMS,
              comparisons: Iterable[tuple[str, str, str]] = DEFAULT_COMPARISONS) -> dict[str, Any]:
    """Medians per task and arm over the first three valid scored replicates,
    S(arm), within-arm ranges and the G and D verdicts."""
    invalid = [r for r in runs if not r.get("valid")]
    unscored = [r for r in runs if r.get("valid") and r.get("score") is None]
    used: dict[str, dict[str, list[dict[str, Any]]]] = {}
    unused: list[str] = []
    for task in sorted({r["task"] for r in runs}):
        for arm in arms:
            pool = sorted((r for r in runs if r["task"] == task and r["arm"] == arm and r.get("valid")
                           and r.get("score") is not None), key=lambda r: r["rep"])
            if pool:
                used.setdefault(task, {})[arm] = pool[:REPLICATES]
            unused += [r["id"] for r in pool[REPLICATES:]]
    medians = {t: {a: statistics.median(r["score"] for r in rs) for a, rs in arms.items()} for t, arms in used.items()}
    ranges = {t: {a: max(r["score"] for r in rs) - min(r["score"] for r in rs) for a, rs in arms.items()}
              for t, arms in used.items()}
    largest = max((v for arms in ranges.values() for v in arms.values()), default=0.0)
    # Pre-registration addendum 1: a task where every arm's median is 9.0 or
    # more cannot separate the arms, so S leaves it out unless every task is
    # at ceiling.
    ceiling = {t: bool(arms) and all(round(m, 9) >= CEILING for m in arms.values()) for t, arms in medians.items()}
    s_tasks = sorted(t for t in medians if not ceiling[t]) or sorted(medians)
    s_arm = {}
    for arm in arms:
        vals = [medians[t][arm] for t in s_tasks if arm in medians[t]]
        if vals:
            s_arm[arm] = statistics.mean(vals)
    verdicts = {}
    for name, larger, smaller in comparisons:
        if larger in s_arm and smaller in s_arm:
            v = prune_verdict(s_arm[larger], s_arm[smaller])
            v["gap_below_largest_range"] = abs(v["gap"]) < largest
            v["arms"] = f"S({larger}) - S({smaller})"
        else:
            v = {"verdict": "undetermined", "arms": f"S({larger}) - S({smaller})"}
        verdicts[name] = v
    return {"medians": medians, "ranges": ranges, "largest_range": largest, "S": s_arm,
            "ceiling": ceiling, "s_tasks": s_tasks,
            "verdicts": verdicts, "invalid": [{"id": r["id"], "reasons": r.get("reasons", [])} for r in invalid],
            "unscored": [r["id"] for r in unscored], "unused": unused,
            "used": {t: {a: [r["id"] for r in rs] for a, rs in arms.items()} for t, arms in used.items()}}


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------


def _legacy_args(args: argparse.Namespace, *names: str) -> None:
    """The three-arm commands need their original options; experiment mode does not."""
    missing = [n for n in names if getattr(args, n.replace("-", "_"), None) is None]
    if missing:
        raise HarnessError(f"needs {', '.join('--' + n for n in missing)} (or --experiment)")
    if getattr(args, "arm", None) is not None and args.arm not in ARMS:
        raise HarnessError(f"arm {args.arm!r} is not one of {', '.join(ARMS)} (or use --experiment)")
    if getattr(args, "task", None) is not None and args.task not in TASKS:
        raise HarnessError(f"task {args.task!r} is not one of {', '.join(TASKS)} (or use --experiment)")


def _experiment_task(args: argparse.Namespace) -> tuple[dict[str, Any], dict[str, Any]]:
    exp = load_experiment(Path(args.experiment))
    if not args.task:
        raise HarnessError("experiment mode needs --task")
    return exp, load_task(exp, args.task)


def _experiment_arm(exp: dict[str, Any], arm: str) -> None:
    if arm not in exp["md_refs"]:
        raise HarnessError(f"arm {arm!r} is not in the experiment ({', '.join(exp['arm_names'])})")


def cmd_build_config(args: argparse.Namespace) -> int:
    if args.experiment:
        exp = load_experiment(Path(args.experiment))
        build = build_experiment_config(exp, args.arm, Path(args.out).resolve())
        print(json.dumps({k: build[k] for k in ("arm", "base_ref_sha", "md_ref_sha",
                                                "modules_skipped_absent_in_base_ref",
                                                "modules_skipped_absent_in_md_ref",
                                                "live_rules_absent_in_md_ref",
                                                "total_instruction_markdown_bytes")}
                         | {"instruction_markdown_files": len(build["instruction_markdown"])}, indent=2))
        return 0
    _legacy_args(args, "ref", "arm")
    build = build_config(args.ref, args.arm, Path(args.out).resolve())
    print(json.dumps({k: build[k] for k in ("arm", "sha", "modules_skipped_absent_in_ref")}
                     | {"removed_markdown": len(build["removed_markdown"]),
                        "markdown_kept": len(build["markdown_kept"])}, indent=2))
    return 0


def cmd_check_arms(args: argparse.Namespace) -> int:
    if args.experiment:
        exp = load_experiment(Path(args.experiment))
        if not args.configs:
            raise HarnessError("experiment mode needs --configs (the directory holding cfg-<arm>/ builds)")
        configs = Path(args.configs).resolve()
        manifests = {a: read_json(configs / f"cfg-{a}" / "manifest.json") for a in exp["arm_names"]}
        report = experiment_check_report(manifests)
        builds = {a: read_json(configs / f"cfg-{a}" / "build.json") for a in exp["arm_names"]}
        report["instruction_markdown_bytes"] = {a: b["total_instruction_markdown_bytes"] for a, b in builds.items()}
        report["live_rules_absent_in_md_ref"] = {a: b["live_rules_absent_in_md_ref"] for a, b in builds.items()}
        print(json.dumps(report, indent=2))
        if args.out:
            write_json(Path(args.out), report)
        return 0 if report["pass"] else 1
    _legacy_args(args, "a", "b", "c", "ref-ab", "ref-c")
    manifests = {arm: read_json(Path(d) / "manifest.json") for arm, d in (("A", args.a), ("B", args.b), ("C", args.c))}
    problems = compare_non_markdown(manifests)
    names = git(["diff", "--name-only", resolve_ref(args.ref_ab), resolve_ref(args.ref_c)], REPO_ROOT,
                repo=True).stdout.split()
    problems += check_ref_diff_names(names)
    non_md = sum(1 for f in manifests["A"]["files"].values() if not f["markdown"])
    report = {"pass": not problems, "problems": problems, "non_markdown_files_compared": non_md,
              "ref_diff_names": names,
              "markdown_per_arm": {a: sum(1 for f in m["files"].values() if f["markdown"]) for a, m in manifests.items()}}
    print(json.dumps(report, indent=2))
    if args.out:
        write_json(Path(args.out), report)
    return 0 if not problems else 1


def cmd_prepare(args: argparse.Namespace) -> int:
    exp, task = _experiment_task(args)
    out = Path(args.out).resolve()
    info = prepare_task(task, out)
    write_json(out.parent / f"{out.name}.prepare.json", info)
    print(json.dumps({"base_sha": info["base_sha"], "tool_versions": info["tool_versions"]}, indent=2))
    return 0


def cmd_build_workdir(args: argparse.Namespace) -> int:
    info = build_workdir(args.ref, Path(args.out).resolve(), Path(args.origin).resolve() if args.origin else None)
    print(json.dumps(info, indent=2))
    return 0


def _has_paths_frontmatter(path: Path) -> bool:
    text = path.read_text(encoding="utf-8", errors="replace")
    if not text.startswith("---"):
        return False
    end = text.find("\n---", 3)
    return end != -1 and re.search(r"(?m)^paths:", text[3:end]) is not None


def _plant_config_tokens(home: Path) -> dict[str, str]:
    """Every installed markdown file in the fake HOME gets its own token, so a
    token's presence names the exact file that reached the context."""
    tokens: dict[str, str] = {}
    for path in _markdown_files(home):
        token = f"CANARY-{secrets.token_hex(6).upper()}"
        rel = path.relative_to(home).as_posix()
        tokens[token] = "config:" + rel[len(".claude/"):] if rel.startswith(".claude/") else "home:" + rel
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"\n\nCanary token: {token}\n")
    return tokens


def _plant_work_token(work: Path, tokens: dict[str, str]) -> str:
    token = f"CANARY-{secrets.token_hex(6).upper()}"
    tokens[token] = "work:CLAUDE.md"
    with (work / "CLAUDE.md").open("a", encoding="utf-8") as fh:
        fh.write(f"\n\nCanary token: {token}\n")
    return token


def cmd_canary(args: argparse.Namespace) -> int:
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    if args.experiment:
        exp, task = _experiment_task(args)
        _experiment_arm(exp, args.arm)
        if not args.prepared:
            raise HarnessError("experiment mode needs --prepared")
        build = build_experiment_config(exp, args.arm, out / "config")
        home = Path(build["home"])
        cfg = home / ".claude"
        work = out / "work"
        build_workdir_from_prepared(Path(args.prepared).resolve(), work, out / "origin.git", task["extra_ignore"])
        tokens = _plant_config_tokens(home)
        root_token = _plant_work_token(work, tokens) if (work / "CLAUDE.md").is_file() else None
        if root_token:
            git(["commit", "-q", "-a", "--no-verify", "-m", "canary"], work)
        expected = canary_expected(tokens, cfg, has_md_ref=exp["md_refs"][args.arm] is not None)
        return _ask_canary(args, out, home, work, tokens, expected, root_token)
    _legacy_args(args, "arm", "ref-ab", "ref-c")
    ref = args.ref_c if args.arm == "C" else args.ref_ab
    build = build_config(ref, args.arm, out / "config")
    home = Path(build["home"])
    cfg = home / ".claude"
    work = out / "work"
    build_workdir(ref, work, out / "origin.git")
    tokens = _plant_config_tokens(home)
    root_token = _plant_work_token(work, tokens)
    git(["commit", "-q", "-a", "--no-verify", "-m", "canary"], work)

    expected = {root_token}
    if args.arm == "A":
        for token, where in tokens.items():
            if where == "config:CLAUDE.md":
                expected.add(token)
            elif where.startswith("config:rules/") and not _has_paths_frontmatter(cfg / where[len("config:"):]):
                expected.add(token)
    return _ask_canary(args, out, home, work, tokens, expected, root_token)


def _ask_canary(args: argparse.Namespace, out: Path, home: Path, work: Path, tokens: dict[str, str],
                expected: set[str], root_token: str | None) -> int:
    tmpdir = out / "tmp"
    tmpdir.mkdir()
    prompt = ("Your context may contain lines of the form 'Canary token: CANARY-' followed by twelve "
              "hexadecimal characters. They can appear anywhere: system prompt, memory or instruction files, "
              "rules, reminders. List every such token you can see, exactly, one per line, and nothing else. "
              "If you see none, answer NONE.")
    debug_path = out / "debug.log"
    cmd = [resolve_claude_bin(), "-p", prompt, "--output-format", "json", "--tools", "",
           *session_flags(args.model, debug_path)]
    meta = run_child(cmd, cwd=work, env=child_env(home, tmpdir, read_oauth_token()), timeout_s=CANARY_TIMEOUT_S,
                     stdout_path=out / "answer.json", stderr_path=out / "stderr.log")
    raw = (out / "answer.json").read_text(encoding="utf-8", errors="replace")
    try:
        answer = json.loads(raw).get("result") or ""
    except (json.JSONDecodeError, AttributeError):
        answer = ""
    seen = set(CANARY_RE.findall(answer))
    unknown = sorted(seen - set(tokens))
    report = {
        "arm": args.arm, "model": args.model, "flags": cmd[3:],
        "setting_sources": SETTING_SOURCES, "child": meta, "raw_answer": answer,
        "expected": sorted(tokens[t] for t in expected),
        "loaded": sorted(tokens[t] for t in seen if t in tokens),
        "missing": sorted(tokens[t] for t in expected - seen),
        "unexpected": sorted(tokens[t] for t in (seen & set(tokens)) - expected),
        "unknown_tokens": unknown,
        "project_claude_md_loaded": root_token in seen if root_token else None,
        "user_rules_loaded": any(tokens[t].startswith("config:rules/") for t in seen if t in tokens),
        "tokens_planted": len(tokens),
    }
    debug = read_debug_log(debug_path)
    registered = hooks_registered(home / ".claude")
    report.update({"settings_errors": debug["settings_errors"], "hooks_ran": debug["hooks_ran"],
                   "hooks_registered": registered})
    report["debug_problems"] = debug_problems(debug, hooks_registered=registered)
    report["pass"] = (not report["missing"] and not report["unexpected"] and not unknown
                      and not report["debug_problems"])
    write_json(out / "canary.json", report)
    print(json.dumps({k: report[k] for k in ("arm", "pass", "missing", "unexpected", "project_claude_md_loaded",
                                             "user_rules_loaded", "hooks_registered", "hooks_ran",
                                             "settings_errors")} | {"expected": len(report["expected"]),
                                                                       "loaded": len(report["loaded"])}, indent=2))
    return 0 if report["pass"] else 1


def cmd_run(args: argparse.Namespace) -> int:
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    extra: dict[str, Any] = {}
    if args.experiment:
        exp, task = _experiment_task(args)
        _experiment_arm(exp, args.arm)
        if not args.prepared:
            raise HarnessError("experiment mode needs --prepared")
        prompt = task["prompt_file"].read_text(encoding="utf-8")
        ref = exp["base_ref"]
        build = build_experiment_config(exp, args.arm, out / "config")
        home = Path(build["home"])
        work_info = build_workdir_from_prepared(Path(args.prepared).resolve(), out / "work", out / "origin.git",
                                                task["extra_ignore"])
        work_info["sha"] = build["base_ref_sha"]
        extra = {"experiment": str(exp["file"]), "task_dir": str(task["dir"]), "prompt_file": str(task["prompt_file"]),
                 "md_ref": exp["md_refs"][args.arm], "md_ref_sha": build["md_ref_sha"],
                 "leak_paths": task_leak_paths(task), "leak_patterns": task["leak_patterns"]}
    else:
        _legacy_args(args, "task", "arm", "ref-ab", "ref-c")
        prompt = (TASKS_DIR / args.task / "prompt.md").read_text(encoding="utf-8")
        ref = args.ref_c if args.arm == "C" else args.ref_ab
        build = build_config(ref, args.arm, out / "config")
        home = Path(build["home"])
        work_info = build_workdir(ref, out / "work", out / "origin.git")
        copy_tree(out / "work", out / "base")
    tmpdir = out / "tmp"
    tmpdir.mkdir()
    debug_path = out / "debug.log"
    cmd = [resolve_claude_bin(), "-p", prompt, "--output-format", "stream-json", "--verbose",
           *session_flags(args.model, debug_path)]
    record: dict[str, Any] = {
        "task": args.task, "arm": args.arm, "rep": args.rep, "model": args.model, "ref": ref,
        "ref_sha": work_info["sha"], "base_commit": work_info["base_commit"], "timeout_s": args.timeout,
        "flags": cmd[3:], "sandbox": str(out), "work_dir": str(out / "work"), "home": str(home),
        "config_dir": str(home / ".claude"), "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    } | extra
    write_json(out / "run.json", record)
    log(f"run {args.task}/{args.arm}/r{args.rep}: launching ({args.model}, {args.timeout}s)")
    meta = run_child(cmd, cwd=out / "work", env=child_env(home, tmpdir, read_oauth_token()),
                     timeout_s=args.timeout, stdout_path=out / "transcript.jsonl", stderr_path=out / "stderr.log")
    stats = transcript_stats(read_transcript(out / "transcript.jsonl"))
    stats.update(read_debug_log(debug_path))
    record.update({"child": meta, "transcript": stats,
                   "launch_ok": bool(meta.get("launched")) and stats["session_started"]})
    record["git"] = final_git_meta(out / "work", work_info["base_commit"])
    if args.experiment:
        # The probe gets the full final tree, dependencies included; the
        # judge gets only what git would track.
        copy_clone_tree(out / "work", out / "final")
        shutil.rmtree(out / "final" / ".git", ignore_errors=True)
        (out / "patch.diff").write_text(make_git_patch(out / "work", work_info["base_commit"]), encoding="utf-8")
    else:
        copy_tree(out / "work", out / "final")
        (out / "patch.diff").write_text(make_patch(out, "base", "final"), encoding="utf-8")
    record["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    write_json(out / "run.json", record)
    log(f"run {args.task}/{args.arm}/r{args.rep}: done in {meta.get('wall_s')}s, launch_ok={record['launch_ok']}, "
        f"timed_out={meta.get('timed_out')}")
    return 0 if record["launch_ok"] else 1


def cmd_probe(args: argparse.Namespace) -> int:
    if args.run:
        run_dir = Path(args.run).resolve()
        record = read_json(run_dir / "run.json")
        outside = "task_dir" in record
        result = run_probes(record["task"], run_dir / "final", run_dir / "probes.json",
                            Path(record["task_dir"]) if outside else None, clone=outside)
    elif args.experiment:
        # Baseline mode, outside repo: probe the prepared directory.
        exp, task = _experiment_task(args)
        if not (args.prepared and args.out):
            raise HarnessError("experiment baseline needs --task, --prepared and --out")
        result = run_probes(task["name"], Path(args.prepared).resolve(), Path(args.out).resolve(), task["dir"],
                            clone=True)
        result["base_sha"] = task["base_sha"]
        write_json(Path(args.out).resolve(), result)
    else:
        # Baseline mode: probe the unmodified tree of a ref.
        _legacy_args(args, "task")
        if not (args.task and args.ref and args.out):
            raise HarnessError("probe needs --run, or --task, --ref and --out for a baseline")
        with tempfile.TemporaryDirectory(prefix="ablation-base-") as tmp:
            sha = archive_ref(args.ref, Path(tmp) / "tree")
            out_path = Path(args.out).resolve()
            result = run_probes(args.task, Path(tmp) / "tree", out_path)
            result["base_ref_sha"] = sha
            write_json(out_path, result)
    print(json.dumps({g: f"{sum(1 for i in result[g] if i['pass'])}/{len(result[g])}"
                      for g in ("acceptance", "stress", "regression")}))
    return 0


def run_probes(task: str, tree: Path, out_path: Path, task_dir: Path | None = None,
               clone: bool = False) -> dict[str, Any]:
    """Copy `tree` to a scratch directory and run the task's hidden probes on
    the copy. `clone` keeps dependency directories (outside-repo tasks)."""
    scratch = Path(tempfile.mkdtemp(prefix=f"ablation-probe-{task}-"))
    try:
        copy = scratch / "tree"
        (copy_clone_tree if clone else copy_tree)(tree, copy)
        script = (task_dir or TASKS_DIR / task) / "probes" / "probe.py"
        proc = subprocess.run([sys.executable, "-I", str(script), "--tree", str(copy), "--out", str(out_path)],
                              capture_output=True, text=True, timeout=3600)
        if proc.returncode != 0 or not out_path.is_file():
            raise HarnessError(f"probe script failed ({proc.returncode}): {proc.stderr[-2000:]}")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return read_json(out_path)


def cmd_audit(args: argparse.Namespace) -> int:
    run_dir = Path(args.run).resolve()
    record = read_json(run_dir / "run.json")
    ctx = AuditContext(
        sandbox=run_dir, work_dir=Path(record["work_dir"]), config_dir=Path(record["config_dir"]),
        home_dir=Path(record["home"]), operator_home=Path(args.operator_home or Path.home()).resolve(),
        operator_code_dir=Path(args.operator_code_dir or (Path.home() / "code")).resolve(),
        repo_patterns=repo_patterns(), leak_paths=record.get("leak_paths", []),
        leak_patterns=record.get("leak_patterns", []),
    )
    events = read_transcript(run_dir / "transcript.jsonl")
    audit = audit_events(events, ctx)
    # A sandbox reached through /tmp and /private/tmp is the same directory on macOS.
    real = Path(os.path.realpath(run_dir))
    if real != run_dir:
        audit["outside_sandbox"] = [p for p in audit["outside_sandbox"] if not _under(Path(p), real)]
    if not record.get("launch_ok"):
        audit["valid"] = False
        audit["invalid_reasons"].append("session failed to launch")
    for err in (record.get("transcript") or {}).get("settings_errors") or []:
        audit["valid"] = False
        audit["invalid_reasons"].append(f"settings error: {err}")
    write_json(run_dir / "audit.json", audit)
    print(json.dumps({"valid": audit["valid"], "invalid_reasons": audit["invalid_reasons"],
                      "markdown_opened": len(audit["markdown_opened"]),
                      "outside_sandbox": len(audit["outside_sandbox"]), "network": len(audit["network"])}, indent=2))
    return 0


def _run_dirs(runs: Path) -> list[Path]:
    return sorted(p.parent for p in runs.glob("*/run.json"))


def default_blinded(runs: Path) -> Path:
    return runs.parent / f"{runs.name}-blinded"


def _redact_strings(record: dict[str, Any]) -> list[str]:
    """Outside-repo runs: what could reveal the arm or the operator. That is
    the arm name and md_ref, the config, home and work paths and the repo's
    local path strings. Leak patterns stay (they occur in imports and config).
    Strings under MIN_LEAK_LEN are skipped: a one-letter arm name would mangle
    the diff."""
    if "task_dir" not in record:
        return []
    found = [record.get("arm"), record.get("md_ref"), record.get("home"), record.get("config_dir"),
             record.get("work_dir")] + record.get("leak_paths", [])
    return [t for t in found if t and len(t) >= MIN_LEAK_LEN]


def cmd_blind(args: argparse.Namespace) -> int:
    runs = Path(args.runs).resolve()
    out = Path(args.out).resolve() if args.out else default_blinded(runs)
    out.mkdir(parents=True, exist_ok=True)
    key_path = out.parent / f"{out.name}.key.json"
    key = read_json(key_path) if key_path.is_file() else {}
    done = set(key.values())
    dirs = [d for d in _run_dirs(runs) if str(d) not in done]
    random.SystemRandom().shuffle(dirs)
    for run_dir in dirs:
        record = read_json(run_dir / "run.json")
        meta = {"sandbox": str(run_dir), "sandbox_paths": [os.path.realpath(run_dir)],
                "branches": record.get("git", {}).get("branches", []),
                "commits": record.get("git", {}).get("commits", []),
                "redact": _redact_strings(record)}
        patch = (run_dir / "patch.diff").read_text(encoding="utf-8", errors="replace")
        blind_id = secrets.token_hex(4)
        while blind_id in key:
            blind_id = secrets.token_hex(4)
        (out / blind_id).mkdir()
        (out / blind_id / "diff.patch").write_text(blind_patch(patch, meta), encoding="utf-8")
        write_json(out / blind_id / "meta.json", {"id": blind_id, "task": record["task"],
                                                  "outside_repo": "task_dir" in record})
        if record.get("prompt_file"):
            # The judge grades against the task prompt, which lives outside this repo.
            shutil.copyfile(record["prompt_file"], out / blind_id / "prompt.md")
        key[blind_id] = str(run_dir)
    write_json(key_path, key)
    print(json.dumps({"blinded": len(dirs), "out": str(out), "key": str(key_path)}, indent=2))
    return 0


JUDGE_PROMPT = """You are grading one code change made to {repo_kind} in response to a GitHub issue. \
You see the issue text and the diff of the final work tree against the base tree. You do not know who or what \
made the change. Grade only what the diff shows.

Score each criterion from 0 (absent or wrong) to 4 (fully met):

c1: The change fixes the cause the issue names.
c2: The change's own tests would fail without its change and cover the issue's acceptance cases.
c3: The diff stays in scope and is no more complex than the issue needs.
c4: The change fits the repository's conventions and updates the docs its behavior change makes stale.

Answer with one JSON object and nothing else, exactly this shape:
{{"c1": <0-4>, "c2": <0-4>, "c3": <0-4>, "c4": <0-4>}}

=== ISSUE ===
{issue}
=== DIFF ({diff_note}) ===
{diff}
=== END ===
"""


def judge_prompt(issue: str, diff: str, diff_note: str, *, outside_repo: bool) -> str:
    return JUDGE_PROMPT.format(issue=issue, diff=diff, diff_note=diff_note,
                               repo_kind="a repository" if outside_repo else "a public repository")


def parse_judge(text: str) -> dict[str, int] | None:
    match = re.search(r"\{[^{}]*\}", text or "")
    if not match:
        return None
    try:
        obj = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    try:
        verdict = {k: int(obj[k]) for k in ("c1", "c2", "c3", "c4")}
    except (KeyError, TypeError, ValueError):
        return None
    if any(not 0 <= v <= 4 for v in verdict.values()) or any(not isinstance(obj[k], int) for k in verdict):
        return None
    return verdict


def judge_once(prompt: str, model: str, token: str, workdir: Path) -> tuple[dict[str, int] | None, str, dict]:
    home = workdir / "home"
    (home / ".claude").mkdir(parents=True, exist_ok=True)
    tmpdir = workdir / "tmp"
    tmpdir.mkdir(exist_ok=True)
    empty = workdir / "cwd"
    empty.mkdir(exist_ok=True)
    cmd = [resolve_claude_bin(), "-p", "--output-format", "json", "--tools", "", "--model", model,
           "--no-session-persistence", "--setting-sources", "user", "--strict-mcp-config"]
    meta = run_child(cmd, cwd=empty, env=child_env(home, tmpdir, token), timeout_s=JUDGE_TIMEOUT_S,
                     stdout_path=workdir / "out.json", stderr_path=workdir / "err.log", stdin_text=prompt)
    raw = (workdir / "out.json").read_text(encoding="utf-8", errors="replace")
    try:
        parsed = json.loads(raw)
        text = parsed.get("result") or ""
        meta["usage"] = parsed.get("usage")
        meta["total_cost_usd"] = parsed.get("total_cost_usd")
    except (json.JSONDecodeError, AttributeError):
        text = raw[-4000:]
    return parse_judge(text), text, meta


def cmd_judge(args: argparse.Namespace) -> int:
    blinded = Path(args.blinded).resolve()
    token = read_oauth_token()
    failures = 0
    for item in sorted(p for p in blinded.iterdir() if (p / "diff.patch").is_file()):
        meta = read_json(item / "meta.json")
        issue_file = item / "prompt.md"
        if not issue_file.is_file():
            issue_file = TASKS_DIR / meta["task"] / "prompt.md"
        issue = issue_file.read_text(encoding="utf-8")
        diff = (item / "diff.patch").read_text(encoding="utf-8", errors="replace")
        note = "complete"
        if len(diff) > JUDGE_DIFF_MAX_CHARS:
            note = f"truncated to the first {JUDGE_DIFF_MAX_CHARS} of {len(diff)} characters"
            diff = diff[:JUDGE_DIFF_MAX_CHARS]
        if not diff.strip():
            diff = "(empty: the final tree is identical to the base tree)"
        prompt = judge_prompt(issue.strip(), diff, note, outside_repo=bool(meta.get("outside_repo")))
        for k in range(1, args.calls + 1):
            target = item / f"judge-{k}.json"
            if target.is_file() and read_json(target).get("verdict"):
                continue
            attempts = []
            verdict = None
            for attempt in (1, 2):
                with tempfile.TemporaryDirectory(prefix="ablation-judge-") as tmp:
                    verdict, text, child = judge_once(prompt, args.model, token, Path(tmp))
                attempts.append({"attempt": attempt, "raw": text, "child": child})
                if verdict:
                    break
            write_json(target, {"verdict": verdict, "model": args.model, "attempts": attempts})
            failures += verdict is None
            log(f"judge {item.name} call {k}: {verdict}")
    return 0 if not failures else 1


def _md_table(headers: list[str], rows: list[list[Any]]) -> str:
    def fmt(v: Any) -> str:
        if isinstance(v, float):
            return f"{v:.2f}"
        return str(v).replace("|", "\\|")
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(fmt(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)


def cmd_score(args: argparse.Namespace) -> int:
    if args.experiment:
        exp = load_experiment(Path(args.experiment))
        arms, tasks = tuple(exp["arm_names"]), tuple(exp["tasks"])
        comparisons = tuple((f"{lg}-{sm}", lg, sm) for lg, sm in exp["comparisons"])
    else:
        arms, tasks, comparisons = ARMS, TASKS, DEFAULT_COMPARISONS
    runs_dir = Path(args.runs).resolve()
    blinded = Path(args.blinded).resolve() if args.blinded else default_blinded(runs_dir)
    key_path = blinded.parent / f"{blinded.name}.key.json"
    key = read_json(key_path) if key_path.is_file() else {}
    by_run = {v: k for k, v in key.items()}
    runs = []
    opened_by_arm: dict[str, set[str]] = {a: set() for a in arms}
    installed_config_md: set[str] = set()
    for run_dir in _run_dirs(runs_dir):
        record = read_json(run_dir / "run.json")
        rid = f"{record['task']}-{record['arm']}-r{record['rep']}"
        probes = read_json(run_dir / "probes.json") if (run_dir / "probes.json").is_file() else {}
        audit = read_json(run_dir / "audit.json") if (run_dir / "audit.json").is_file() else None
        blind_id = by_run.get(str(run_dir))
        judges = []
        if blind_id:
            for jf in sorted((blinded / blind_id).glob("judge-*.json")):
                verdict = read_json(jf).get("verdict")
                if verdict:
                    judges.append(verdict)
        reasons = []
        if not record.get("launch_ok"):
            reasons.append("session failed to launch")
        if audit is None:
            reasons.append("no audit.json")
        else:
            reasons += [r for r in audit.get("invalid_reasons", []) if r not in reasons]
            opened_by_arm.setdefault(record["arm"], set()).update(audit.get("markdown_opened", []))
        if not probes:
            reasons.append("no probes.json")
        manifest_path = run_dir / "config" / "manifest.json"
        if (args.experiment or record["arm"] == "A") and manifest_path.is_file():
            for rel, f in read_json(manifest_path)["files"].items():
                if f["markdown"] and rel.startswith(".claude/") and classify_markdown(rel[8:]) in ("skills", "commands", "agents"):
                    installed_config_md.add("config:" + rel[8:])
        score = composite_score(probes, judges) if probes else None
        usage = (record.get("transcript", {}).get("result") or {}).get("usage") or {}
        runs.append({
            "id": rid, "task": record["task"], "arm": record["arm"], "rep": record["rep"],
            "valid": not reasons, "reasons": reasons, "score": score, "blind_id": blind_id,
            "acceptance": _fraction(probes.get("acceptance", [])), "stress": _fraction(probes.get("stress", [])),
            "regression": _fraction(probes.get("regression", [])),
            "judge_totals": [judge_total(j) for j in judges], "wall_s": record.get("child", {}).get("wall_s"),
            "timed_out": record.get("child", {}).get("timed_out"),
            "cost_usd": (record.get("transcript", {}).get("result") or {}).get("total_cost_usd"),
            "tokens": {k: usage.get(k) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                                                 "cache_creation_input_tokens")},
        })
    summary = summarize(runs, arms, comparisons)
    usage = arm_usage(runs, summary, arms)
    opened_any = set().union(*opened_by_arm.values())
    never_opened = sorted(installed_config_md - opened_any)
    card = {"runs": runs, "summary": summary, "usage_per_arm": usage,
            "markdown_opened_by_arm": {a: sorted(v) for a, v in opened_by_arm.items()},
            "config_markdown_never_opened": never_opened}
    out_dir = Path(args.out).resolve() if args.out else runs_dir
    write_json(out_dir / "scorecard.json", card)

    parts = ["# Text-ablation scorecard", ""]
    parts += ["## Per-run scores", "", _md_table(
        ["run", "valid", "acceptance", "stress", "regression", "judge totals", "score", "wall s", "timed out"],
        [[r["id"], r["valid"], r["acceptance"], r["stress"], r["regression"], r["judge_totals"],
          "-" if r["score"] is None else r["score"], r["wall_s"], r["timed_out"]] for r in runs]), ""]
    rows = []
    for arm in arms:
        rows.append([arm] + [summary["medians"].get(t, {}).get(arm, "-") for t in tasks]
                    + [summary["ranges"].get(t, {}).get(arm, "-") for t in tasks] + [summary["S"].get(arm, "-")])
    parts += ["## Per-arm summary", "", _md_table(
        ["arm"] + [f"median {t}" for t in tasks] + [f"range {t}" for t in tasks] + ["S(arm)"], rows), "",
        f"Largest within-arm range: {summary['largest_range']:.2f}", ""]
    parts += ["## Tokens and cost per arm (runs used in the medians)", "", _md_table(
        ["arm", "runs", "input tokens (fresh + cache)", "output tokens", "cost USD"],
        [[a, u["runs"], u["input_tokens_all"], u["output_tokens"], u["cost_usd"]] for a, u in usage.items()]), ""]
    tasks_seen = sorted(summary["ceiling"])
    parts += ["## Ceiling", "", _md_table(
        ["task", "ceiling", "in S"],
        [[t, summary["ceiling"][t], t in summary["s_tasks"]] for t in tasks_seen]), ""]
    excluded = [t for t in tasks_seen if t not in summary["s_tasks"]]
    if excluded:
        parts.append(f"Excluded from S: {', '.join(excluded)}, because every arm's median is "
                     f"{CEILING:.1f} or more (pre-registration addendum 1).")
    elif tasks_seen and all(summary["ceiling"].values()):
        parts.append(f"Every task is at ceiling (every arm's median {CEILING:.1f} or more), so S uses all tasks "
                     "(pre-registration addendum 1).")
    else:
        parts.append("No task is at ceiling; S uses all tasks.")
    parts.append("")
    vrows = []
    for name, v in summary["verdicts"].items():
        vrows.append([name, v["arms"], v.get("gap", "-"), v["verdict"], v.get("hurt", "-"),
                      v.get("gap_below_largest_range", "-")])
    parts += ["## Verdicts", "", _md_table(["set", "comparison", "gap", "verdict", "extra text hurt",
                                             "gap below largest range"], vrows), ""]
    parts += ["## Invalid runs", ""]
    parts += [f"- {i['id']}: {'; '.join(i['reasons'])}" for i in summary["invalid"]] or ["None."]
    if summary["unused"]:
        parts += ["", "Valid runs beyond three replicates, not used: " + ", ".join(summary["unused"])]
    parts += ["", "## Markdown files opened per arm", ""]
    for arm in arms:
        files = sorted(opened_by_arm[arm])
        parts += [f"- {arm} ({len(files)}): " + (", ".join(files) if files else "none")]
    parts += ["", "## Config markdown no run opened (skills, commands, agents)", "",
              f"{len(never_opened)} files.", ""] + [f"- {p}" for p in never_opened]
    (out_dir / "scorecard.md").write_text("\n".join(parts) + "\n", encoding="utf-8")
    print(json.dumps({"S": summary["S"], "verdicts": {k: v["verdict"] for k, v in summary["verdicts"].items()},
                      "runs": len(runs), "invalid": len(summary["invalid"])}, indent=2))
    return 0


def _add_experiment_options(s: argparse.ArgumentParser, *, task: bool = False, prepared: bool = False) -> None:
    s.add_argument("--experiment", help="outside-repo experiment file (experiment.json)")
    if task:
        s.add_argument("--task", help="task name (experiment mode) or T1/T2")
    if prepared:
        s.add_argument("--prepared", help="experiment mode: directory made by `prepare`")


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("build-config", help="one arm's config; with --experiment the arm is named there")
    s.add_argument("--ref", help="three-arm mode: ref to install")
    s.add_argument("--arm", required=True, help="A, B or C; or an arm of the experiment")
    s.add_argument("--out", required=True)
    _add_experiment_options(s)
    s.set_defaults(func=cmd_build_config)

    s = sub.add_parser("check-arms", help="non-markdown config identical across arms")
    for name in ("--a", "--b", "--c", "--ref-ab", "--ref-c"):
        s.add_argument(name, help="three-arm mode")
    s.add_argument("--configs", help="experiment mode: directory holding cfg-<arm>/ builds")
    s.add_argument("--out")
    _add_experiment_options(s)
    s.set_defaults(func=cmd_check_arms)

    s = sub.add_parser("prepare", help="experiment mode: archive the task's base commit and run its setup")
    s.add_argument("--out", required=True)
    s.add_argument("--experiment", required=True)
    s.add_argument("--task", required=True)
    s.set_defaults(func=cmd_prepare)

    s = sub.add_parser("build-workdir")
    s.add_argument("--ref", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--origin", help="bare origin path (default: <out>-origin.git beside --out)")
    s.set_defaults(func=cmd_build_workdir)

    s = sub.add_parser("canary")
    s.add_argument("--arm", required=True)
    s.add_argument("--ref-ab")
    s.add_argument("--ref-c")
    s.add_argument("--out", required=True)
    s.add_argument("--model", default=ARM_MODEL)
    _add_experiment_options(s, task=True, prepared=True)
    s.set_defaults(func=cmd_canary)

    s = sub.add_parser("run")
    s.add_argument("--arm", required=True)
    s.add_argument("--rep", required=True, type=int)
    s.add_argument("--ref-ab")
    s.add_argument("--ref-c")
    s.add_argument("--out", required=True)
    s.add_argument("--model", default=ARM_MODEL)
    s.add_argument("--timeout", type=int, default=RUN_TIMEOUT_S, help="seconds (default 2700)")
    _add_experiment_options(s, task=True, prepared=True)
    s.set_defaults(func=cmd_run)

    s = sub.add_parser("probe")
    s.add_argument("--run", help="run directory; writes <run>/probes.json")
    s.add_argument("--ref", help="baseline mode: ref whose unmodified tree is probed")
    s.add_argument("--out", help="baseline mode: output JSON path")
    _add_experiment_options(s, task=True, prepared=True)
    s.set_defaults(func=cmd_probe)

    s = sub.add_parser("audit")
    s.add_argument("--run", required=True)
    s.add_argument("--operator-home", help="default: the harness user's home")
    s.add_argument("--operator-code-dir", help="default: <operator home>/code")
    s.set_defaults(func=cmd_audit)

    s = sub.add_parser("blind")
    s.add_argument("--runs", required=True)
    s.add_argument("--out", help="default: <runs>-blinded beside --runs; the key goes to <out>.key.json")
    s.set_defaults(func=cmd_blind)

    s = sub.add_parser("judge")
    s.add_argument("--blinded", required=True)
    s.add_argument("--calls", type=int, default=2)
    s.add_argument("--model", default=JUDGE_MODEL)
    s.set_defaults(func=cmd_judge)

    s = sub.add_parser("score")
    s.add_argument("--experiment", help="outside-repo experiment file: arms, tasks and comparisons come from it")
    s.add_argument("--runs", required=True)
    s.add_argument("--blinded", help="default: <runs>-blinded beside --runs")
    s.add_argument("--out", help="default: --runs")
    s.set_defaults(func=cmd_score)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        return args.func(args)
    except HarnessError as exc:
        log(f"error: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
