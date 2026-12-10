#!/usr/bin/env python3
"""
PreToolUse:Bash hook to enforce GitHub Issues workflow.

Classification (plan.md §5 Epic 1): bypass-retained. Protected-branch
protections are NOT permission noise — they are the workflow contract.
`deny()` migrated to `hook_utils.hard_block()` (exit 2) so the rules
survive bypass mode. `ALLOW_MAIN_COMMIT=1` is the explicit escape hatch.

BLOCKS (via hard_block, bypass-proof):
1. Commits on protected branches (must use feature branch)
2. Commit messages without issue number prefix (^#\\d+:)
3. Direct pushes to protected branches (must use PR workflow)
4. Destructive git commands that would lose unsaved work (reset --hard,
   clean -f, checkout . / -- <path>, restore, branch -D). Allowed whenever
   nothing unsaved is at risk. Escape hatch: ALLOW_DESTRUCTIVE_GIT=1
5. Stash creation (git stash, stash push/save). Escape hatch: ALLOW_GIT_STASH=1
6. AI attribution (Co-Authored-By naming Claude/Anthropic/an AI model, or a
   "Generated with ... Claude Code" line) in a commit message.
   Escape hatch: ALLOW_AI_ATTRIBUTION=1
7. A commit that adds a [DEBUG-xxxx] tag (four hex digits) line.
   Escape hatch: ALLOW_DEBUG_TAG=1

ALLOWS:
- sync: prefix for log/coordination commits (no issue number needed)
- Merge commits and --amend without -m skip validation
- ALLOW_MAIN_COMMIT=1 env var for emergencies
- Not in a git repo → allow all

Every rule runs on every lexer segment of a chained command
(lib/shell_segments.py): `echo hi && git commit ...` is checked like
`git commit ...`. A violation in a piece only the quote-blind coarse split
finds asks instead of blocking, since it may be quoted text. An escape hatch
counts only from the environment or as a leading assignment of the segment it
governs (`ALLOW_GIT_STASH=1 git stash`), never from text elsewhere in the chain.
"""

from __future__ import annotations

import io
import json
import os
import re
import shlex
import stat
import subprocess
import sys
from contextlib import redirect_stderr
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, os.path.expanduser("~/.claude/lib"))
# Fallback for a checkout run in place: the module's own lib directory.
sys.path.append(str(Path(__file__).resolve().parent.parent / "lib"))
import hook_utils  # noqa: E402
from shell_segments import (  # noqa: E402
    advisory_decision,
    capped_git_subcommands,
    git_command,
    git_subcommand,
    policy_segments,
    static_path,
)

# ─── Protected branches ──────────────────────────────────────────────
# Any branch matching one of these names (case-insensitive) is blocked
# from direct commits and pushes. Use feature branches + PRs instead.
#
# To add custom branches, append to this list or use the setup script
# which writes them to a config file.
PROTECTED_BRANCHES = [
    "dev",
    "develop",
    "main",
    "master",
    "prod",
    "production",
    "release",
    "stag",
    "staging",
    "trunk",
]

# Load user-defined protected branches from config file (written by setup.sh)
_CUSTOM_BRANCHES_FILE = os.path.expanduser(
    "~/.claude/git-flow-protected-branches.json"
)
try:
    with open(_CUSTOM_BRANCHES_FILE) as f:
        _custom = json.load(f)
        if isinstance(_custom, list):
            PROTECTED_BRANCHES.extend(_custom)
except (FileNotFoundError, json.JSONDecodeError, TypeError):
    pass

# Normalize to lowercase set for O(1) lookup
PROTECTED_BRANCHES_SET = {b.lower() for b in PROTECTED_BRANCHES}

# ─── Direct-to-main repos ────────────────────────────────────────────
# Repos that use direct-to-main workflow (no feature branches, no issue numbers).
# Matched as substrings against the git remote URL. Populate via
# ~/.claude/git-flow-direct-to-main-repos.json: e.g. ["myorg/dotfiles"].
DIRECT_TO_MAIN_REPOS: list[str] = []

_DIRECT_TO_MAIN_FILE = os.path.expanduser(
    "~/.claude/git-flow-direct-to-main-repos.json"
)
try:
    with open(_DIRECT_TO_MAIN_FILE) as f:
        _d2m = json.load(f)
        if isinstance(_d2m, list):
            DIRECT_TO_MAIN_REPOS.extend(str(x) for x in _d2m)
except (FileNotFoundError, json.JSONDecodeError, TypeError):
    pass


def is_direct_to_main_repo(cwd: str | None = None) -> bool:
    """Check if the current repo is allowlisted for direct-to-main workflow."""
    try:
        result = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=2, cwd=cwd,
        )
        if result.returncode == 0:
            remote = result.stdout.strip()
            return any(repo in remote for repo in DIRECT_TO_MAIN_REPOS)
    except Exception:
        pass
    return False


def is_protected_branch(branch: str) -> bool:
    """Check if a branch name is in the protected list (case-insensitive)."""
    return branch.lower() in PROTECTED_BRANCHES_SET


def get_current_branch(cwd: str | None = None) -> str | None:
    """Get current git branch. Returns None if not in a git repo."""
    try:
        result = subprocess.run(
            ["git", "branch", "--show-current"],
            capture_output=True,
            text=True,
            timeout=2,
            cwd=cwd,
        )
        if result.returncode == 0:
            return result.stdout.strip()
        return None
    except Exception:
        return None


def extract_commit_message(command: str) -> str | None:
    """Extract commit message from git commit -m '...' or --message '...'."""
    # Heredoc patterns (e.g. -m "$(cat <<'EOF' ... EOF)") can't be reliably
    # parsed from the raw command string — skip validation and let git handle it.
    # This check MUST come before the regex patterns, which would otherwise
    # match the outer quotes and capture the raw heredoc syntax as the "message".
    if "-m" in command and "<<" in command:
        return None

    # Try quoted patterns first (single or double quotes)
    patterns = [
        r"""-m\s+"([^"]+)" """,
        r"""-m\s+'([^']+)' """,
        r'''--message\s+"([^"]+)"''',
        r"""--message\s+'([^']+)'""",
        # Unquoted (grab until next flag or end)
        r"""-m\s+(\S+)""",
    ]
    # Append a space to command to make patterns match at end of string
    cmd = command + " "
    for pattern in patterns:
        match = re.search(pattern, cmd)
        if match:
            # A coarse-split fragment (`-m "#12: a` cut at an operator inside
            # the quotes) leaves a stray quote on the unquoted capture.
            return match.group(1).strip("'\"")

    return None


def is_merge_commit(command: str) -> bool:
    """Check if this is a merge commit (auto-generated message)."""
    return "Merge branch" in command or "Merge pull request" in command


def is_amend_without_message(command: str) -> bool:
    """Check if this is --amend that preserves existing message."""
    return "--amend" in command and "-m" not in command and "--message" not in command


def is_sync_commit(message: str | None) -> bool:
    """Check if this is a sync/coordination commit (no issue number needed)."""
    if not message:
        return False
    return bool(re.match(r"^sync:", message, re.IGNORECASE))


def is_auto_commit(message: str | None) -> bool:
    """Check if this is an autoheal apply-path commit (`#auto:` prefix).

    autoheal's `lib/apply-proposal.py` (and the future /autoheal-apply
    command) write commits with `#auto: apply autoheal proposal {id}`
    when a proposal is mechanically applied to a feature branch. These
    are not issue commits and never run on main; the format is
    distinguishable enough to allow without weakening the issue-number
    rule for human commits.
    """
    if not message:
        return False
    return bool(re.match(r"^#auto:", message))


def validate_commit_message_format(message: str | None) -> bool:
    """Check if commit message starts with issue number: '#42: description'."""
    if not message:
        return True  # No message to validate (e.g., heredoc), skip
    return bool(re.match(r"^#\d+:", message))


def deny(reason: str) -> None:
    """Bypass-proof hard block. Exits 2 with reason on stderr.

    `permissionDecision: deny` from a PreToolUse hook is silently
    overridden by any later `ask` decision (GitHub issue #39344). The
    only signal Claude Code honors regardless of `permission_mode` is
    `exit 2`. `hook_utils.hard_block()` wraps that primitive.
    """
    hook_utils.hard_block(reason)


def check_commit(command: str, branch: str, cwd: str | None = None) -> None:
    """Validate one git commit segment against workflow rules."""
    # Direct-to-main repos skip all checks
    if is_direct_to_main_repo(cwd):
        return

    # Emergency bypass
    if os.environ.get("ALLOW_MAIN_COMMIT") == "1":
        print(
            "WARNING: ALLOW_MAIN_COMMIT bypass active - skipping all branch protections",
            file=sys.stderr,
        )
        return

    # Rule 1: No commits on protected branches
    if is_protected_branch(branch):
        deny(
            f"Cannot commit on protected branch '{branch}'. "
            "Create a feature branch first:\n"
            "  1. gh issue create  (if no issue exists)\n"
            "  2. git checkout -b {issue#}-{description} origin/main\n"
            "  3. Then commit with '#<issue>: description'\n\n"
            "Emergency bypass: ALLOW_MAIN_COMMIT=1 git commit ..."
        )

    # Skip message validation for merge commits and amends without new message
    if is_merge_commit(command) or is_amend_without_message(command):
        return

    # Rule 2: Commit message must have issue number prefix (or sync: / #auto: prefix)
    message = extract_commit_message(command)
    if (
        message
        and not is_sync_commit(message)
        and not is_auto_commit(message)
        and not validate_commit_message_format(message)
    ):
        deny(
            f'Commit message must start with issue number.\n'
            f'  Required format: "#{{issue_number}}: {{description}}"\n'
            f'  Example: "#42: Fix the login bug"\n'
            f'  Also allowed: "sync: update session log"\n'
            f'  Also allowed (autoheal apply path): "#auto: apply autoheal proposal {{id}}"\n'
            f'  Your message: "{message}"'
        )


def check_push(command: str, branch: str, cwd: str | None = None) -> None:
    """Validate one git push segment against workflow rules."""
    # Direct-to-main repos skip all checks
    if is_direct_to_main_repo(cwd):
        return

    # Emergency bypass
    if os.environ.get("ALLOW_MAIN_COMMIT") == "1":
        print(
            "WARNING: ALLOW_MAIN_COMMIT bypass active - skipping all branch protections",
            file=sys.stderr,
        )
        return

    # Only block pushes when on a protected branch
    if not is_protected_branch(branch):
        return

    # Parse what's being pushed to determine if it's actually pushing
    # the protected branch or an explicit different branch.
    # Allow: git push origin feature-branch (explicitly pushing a different branch)
    parts = command.split()
    if "push" in parts:
        parts = parts[parts.index("push") + 1:]  # skip assignments, git -C <path>

    # Find the refspec (what's being pushed)
    # git push origin branch-name -> pushing branch-name
    # git push -u origin HEAD -> pushing current branch
    # git push -> pushing current branch
    push_target = None
    skip_next = False
    found_remote = False

    for i, part in enumerate(parts):
        if skip_next:
            skip_next = False
            continue
        if part in ("-u", "--set-upstream", "--force", "-f", "--no-verify",
                     "--force-with-lease", "--delete", "-d"):
            if part in ("-u", "--set-upstream"):
                skip_next = False  # -u takes no argument by itself
            continue
        if part.startswith("-"):
            continue
        # Skip env var prefix like SKIP_CHECKS=1
        if "=" in part:
            continue
        if not found_remote:
            found_remote = True  # First non-flag arg is the remote
            continue
        # Second non-flag arg is the refspec
        push_target = part
        break

    # HEAD means current branch, explicit branch name could differ
    if push_target == "HEAD":
        push_target = branch  # Resolves to current (protected) branch
    elif push_target is None:
        # No explicit target -> defaults to current branch
        push_target = branch
    elif not is_protected_branch(push_target):
        return  # Pushing a specific non-protected branch, allow

    deny(
        f"Cannot push to protected branch '{branch}'. "
        "Use the feature branch + PR workflow:\n"
        "  1. git checkout -b {issue-number}-{description}\n"
        "  2. Make changes and commit\n"
        "  3. git push -u origin HEAD\n"
        "  4. gh pr create\n"
        "  5. gh pr merge --squash --delete-branch\n\n"
        "Emergency bypass: ALLOW_MAIN_COMMIT=1 git push ..."
    )


# ─── Destructive git commands ────────────────────────────────────────
# `reset --hard`, `clean -f`, `checkout .` / `checkout -- <path>`, `restore`
# and `branch -D` are blocked only when they would destroy unsaved work:
# tracked modifications, untracked files, or commits no remote has. On a
# clean tree they pass, so `git fetch && git reset --hard origin/main` works.
# Every git error fails open (allow), matching the rest of this hook.
# `reset --hard` is also blocked when HEAD holds commits no remote has: the
# reset would drop them even on a clean tree.
# Escape hatch: ALLOW_DESTRUCTIVE_GIT=1 (env, or a leading assignment of the
# segment).
_DESTRUCTIVE_HATCH = "ALLOW_DESTRUCTIVE_GIT"


def _git_out(args: list[str], cwd: str | None) -> str | None:
    """Run git, return stdout, or None on any error (caller fails open)."""
    try:
        result = subprocess.run(
            ["git", *args], capture_output=True, text=True, timeout=5, cwd=cwd
        )
    except Exception:
        return None
    return result.stdout if result.returncode == 0 else None


# shlex is pure Python (seconds per megabyte); past this size a segment is
# split on blanks instead, which keeps every hook call fast.
_SHLEX_LIMIT = 16 * 1024


def _tokens(segment: str) -> list[str]:
    if len(segment) > _SHLEX_LIMIT:
        return segment.split()
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


class Uncertain(Exception):
    """A rule cannot be decided before the command runs (a capped segment,
    an unknown `-C` repo, an unreadable message file). Callers ask in
    default mode and hard-block in bypass mode."""


def _parse_git_segment(
    segment: str, cwd: str | None, hatch_var: str = _DESTRUCTIVE_HATCH,
    unknown_repo: str | None = None,
):
    """Return (subcommand, args, repo_dir, hatch) for a git segment, else None.

    `hatch` is True when the segment carries an inline `<hatch_var>=1` prefix.
    When a `-C` path is not known before the command runs, repo_dir is
    `unknown_repo` (None unless the caller asks for the sentinel); callers
    that depend on the repo check _repo_unknown() and fail closed.
    """
    # The lexer's words: quoting, redirections, wrappers, assignments, any
    # path to git and its global options are read as shell_segments does.
    normal = git_command(segment)
    if normal is None:
        return None
    assignments, argv = normal
    hatch = f"{hatch_var}=1" in assignments
    found = git_subcommand(argv)
    if found is None:
        return None
    i, dirs = found
    if not all(static_path(d) for d in dirs):
        # `-C "$D"`, a glob or `~user`: the repository is not known until the
        # command runs.
        return argv[i], argv[i + 1:], unknown_repo, hatch
    repo = cwd
    for d in dirs:
        d = os.path.expanduser(d)
        repo = os.path.join(repo, d) if repo else d
    return argv[i], argv[i + 1:], repo, hatch


def _repo_unknown(segment: str) -> bool:
    """True if the segment's git `-C` path is not known before it runs."""
    command = git_command(segment)
    found = git_subcommand(command[1]) if command else None
    return bool(found) and not all(static_path(d) for d in found[1])


# The repo of a segment whose `-C` path is not known before it runs.
_UNKNOWN_REPO = "\x00unknown -C path"


def _tracked_changes(paths: list[str], repo: str | None) -> bool:
    """True if tracked files (limited to `paths` if given) have modifications."""
    out = _git_out(
        ["status", "--porcelain", "--untracked-files=no", "--", *paths], repo
    )
    return bool(out and out.strip())


def _default_ref(repo: str | None) -> str | None:
    head = _git_out(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], repo)
    if head and head.strip():
        return head.strip()
    for ref in ("origin/main", "origin/master"):
        if _git_out(["rev-parse", "--verify", "--quiet", ref], repo) is not None:
            return ref
    return None


def _squash_absorbed(branch: str, repo: str | None) -> bool:
    """True if the default branch already holds this branch's work as a squash.

    Same method as git-worktrees' worktree-sweep.sh: replay the branch's tree
    as one commit on the merge base; `git cherry` marks it upstream ("-") when
    the default branch contains an equivalent patch.
    """
    ref = _default_ref(repo)
    if not ref:
        return False
    base = _git_out(["merge-base", ref, f"refs/heads/{branch}"], repo)
    tree = _git_out(["rev-parse", f"refs/heads/{branch}^{{tree}}"], repo)
    if not base or not tree:
        return False
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "guard", "GIT_AUTHOR_EMAIL": "guard@localhost",
        "GIT_COMMITTER_NAME": "guard", "GIT_COMMITTER_EMAIL": "guard@localhost",
    }
    try:
        syn = subprocess.run(
            ["git", "commit-tree", tree.strip(), "-p", base.strip(), "-m", "_"],
            capture_output=True, text=True, timeout=5, cwd=repo, env=env,
        )
    except Exception:
        return False
    if syn.returncode != 0 or not syn.stdout.strip():
        return False
    cherry = _git_out(["cherry", ref, syn.stdout.strip()], repo)
    return bool(cherry) and cherry.startswith("-")


def _unpushed_branches(names: list[str], repo: str | None) -> list[str]:
    """Branches whose tip no remote-tracking ref contains and no squash absorbed."""
    bad = []
    for name in names:
        tip = _git_out(["rev-parse", "--verify", "--quiet", f"refs/heads/{name}"], repo)
        if tip is None:
            continue  # no such branch: git will error on its own
        remotes = _git_out(["branch", "-r", "--contains", tip.strip()], repo)
        if remotes is None or remotes.strip():
            continue  # git error (fail open) or pushed somewhere
        if not _squash_absorbed(name, repo):
            bad.append(name)
    return bad


def _flag_letters(args: list[str]) -> set[str]:
    """Short flag letters (clusters expanded) and long flags, up to `--`."""
    letters: set[str] = set()
    for a in args:
        if a == "--":
            break
        if a.startswith("--"):
            letters.add(a)
        elif a.startswith("-") and len(a) > 1:
            letters.update(a[1:])
    return letters


def _destructive_reason(sub: str, args: list[str], repo: str | None) -> str | None:
    """Return why this git command would destroy unsaved work, else None."""
    flags = _flag_letters(args)
    positional = [a for a in args if not a.startswith("-")]

    if sub == "reset" and "--hard" in flags:
        if _tracked_changes([], repo):
            return "the working tree has uncommitted changes to tracked files"
        branch = _git_out(["symbolic-ref", "--quiet", "--short", "HEAD"], repo)
        if branch and branch.strip() and _unpushed_branches([branch.strip()], repo):
            return (
                f"HEAD ('{branch.strip()}') holds commits no remote-tracking ref "
                "contains and no squash merge absorbed"
            )
    elif sub == "checkout" and ("--" in args or positional == ["."]):
        paths = args[args.index("--") + 1:] if "--" in args else positional
        if _tracked_changes(paths, repo):
            return "it would overwrite uncommitted changes in the given paths"
    elif sub == "restore":
        staged_only = ("--staged" in flags or "S" in flags) and not (
            "--worktree" in flags or "W" in flags
        )
        if staged_only:
            return None
        # collect paths, skipping the value of --source / -s
        paths, skip = [], False
        for a in args:
            if skip:
                skip = False
            elif a in ("-s", "--source"):
                skip = True
            elif not a.startswith("-"):
                paths.append(a)
        if paths and _tracked_changes(paths, repo):
            return "it would overwrite uncommitted changes in the given paths"
    elif sub == "clean":
        forced = "f" in flags or "--force" in flags
        if not forced or "n" in flags or "--dry-run" in flags or "i" in flags:
            return None
        # A dry run with the same flags lists exactly what -f would delete.
        dry = []
        for a in args:
            if a == "--force":
                continue
            if re.match(r"^-[^-]", a):
                a = "-" + a[1:].replace("f", "")
                if a == "-":
                    continue
            dry.append(a)
        out = _git_out(["clean", "-n", *dry], repo)
        if out and out.strip():
            return "it would delete untracked files:\n" + out.strip()
    elif sub == "branch":
        delete = "D" in flags or "d" in flags or "--delete" in flags
        force = "D" in flags or "f" in flags or "--force" in flags
        if delete and force:
            bad = _unpushed_branches(positional, repo)
            if bad:
                return (
                    "these branches hold commits no remote-tracking ref contains "
                    "and no squash merge absorbed: " + ", ".join(bad)
                )
    return None


def _destructive_shape(sub: str, args: list[str]) -> bool:
    """True if the command has a form _destructive_reason inspects, before
    looking at any repository state; a read-only form (`branch
    --show-current`, `restore --staged`, `clean -n`) is False."""
    flags = _flag_letters(args)
    positional = [a for a in args if not a.startswith("-")]
    if sub == "reset":
        return "--hard" in flags
    if sub == "checkout":
        return "--" in args or positional == ["."]
    if sub == "restore":
        staged_only = ("--staged" in flags or "S" in flags) and not (
            "--worktree" in flags or "W" in flags
        )
        return not staged_only and bool(positional)
    if sub == "clean":
        forced = "f" in flags or "--force" in flags
        return forced and not ({"n", "--dry-run", "i"} & set(flags))
    if sub == "branch":
        delete = "D" in flags or "d" in flags or "--delete" in flags
        return delete and ("D" in flags or "f" in flags or "--force" in flags)
    return False


def _destructive_segment(segment: str, cwd: str | None) -> None:
    if os.environ.get(_DESTRUCTIVE_HATCH) == "1":
        return
    parsed = _parse_git_segment(segment, cwd)
    if not parsed:
        return
    sub, args, repo, hatch = parsed
    if hatch:
        return
    if _destructive_shape(sub, args) and _repo_unknown(segment):
        raise Uncertain(
            f"`{segment}` may discard work in a repository whose -C path is not "
            "known before the command runs, so it cannot be checked."
        )
    try:
        reason = _destructive_reason(sub, args, repo)
    except Exception:
        return  # fail open
    if reason:
        deny(
            f"Blocked: `{segment}` would destroy unsaved work: {reason}.\n"
            "Commit (a WIP commit is fine) or push it first.\n\n"
            f"If you really mean it: {_DESTRUCTIVE_HATCH}=1 <command>"
        )


# ─── Rule checks: stash, AI attribution, debug tags ──────────────────
# Three prose rules (git-workflow "Never Stash" and "No AI Attribution in
# Commits", systematic-debugging Phase 4) enforced here. A check that cannot
# decide (git error, unparseable command, unreadable file) allows, matching
# the fail-open behavior of the destructive-git guard above.
# Escape hatches, each as an env var or a leading assignment of the segment:
_STASH_HATCH = "ALLOW_GIT_STASH"
_ATTRIBUTION_HATCH = "ALLOW_AI_ATTRIBUTION"
_DEBUG_TAG_HATCH = "ALLOW_DEBUG_TAG"

# A Co-Authored-By trailer is AI attribution when its email is on a vendor
# domain, or when its name is a tool name, alone or followed by a model name
# ("Claude", "Claude Code", "Claude Sonnet 5.5", "Copilot"). A person who
# shares a first name with a tool ("Claude Martin") is not matched.
_AI_EMAIL_DOMAINS = ("anthropic.com", "openai.com")
_AI_TOOL_NAME_RE = re.compile(
    r"(?:claude(?:\s+(?:code|(?:opus|sonnet|haiku)(?:[\s.\-]*[\d.x]+)*))?"
    r"|anthropic|openai|chatgpt|(?:github\s+)?copilot|codex|gpt[-\s]?[\w.\-]+"
    r"|gemini(?:\s+(?:pro|flash|ultra|nano|cli|code\s+assist|[\d.]+))*"
    r"|ai|llm)(?:\s*\[bot\])?",
    re.IGNORECASE,
)
_TRAILER_RE = re.compile(
    r"^[ \t]*co-authored-by[ \t]*[:=][ \t]*(?P<name>[^<\n]*?)[ \t]*(?:<(?P<email>[^>\n]*)>)?[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)
_GENERATED_RE = re.compile(
    r"^[ \t]*(?:[^\w\s][ \t]*)?generated\s+with\b[^\n]*claude\s+code",
    re.IGNORECASE | re.MULTILINE,
)
_DEBUG_TAG_RE = re.compile(r"\[DEBUG-[0-9a-fA-F]{4}\]")
# Paths where the tag is on purpose: this module's test fixtures and the
# debugging rule's own markdown. The deny message names both.
_DEBUG_TAG_EXEMPT_PREFIXES = ("modules/hooks/tests/",)
_DEBUG_TAG_EXEMPT_MD_PREFIX = "modules/systematic-debugging/"


def _stash_creates(args: list[str]) -> bool:
    """True if `git stash <args>` creates a stash (bare, flags, push, save)."""
    if not args:
        return True
    first = args[0]
    if first in ("--help", "-h"):
        return False
    return first.startswith("-") or first in ("push", "save")


class _CommitOptions(NamedTuple):
    messages: list[str]    # -m values and --trailer values
    files: list[str]       # -F paths
    all_flag: bool         # -a / --all
    paths: list[str]       # pathspecs after the options
    include: bool          # -i / --include
    dry_run: bool


# Long options that take a value in the next argument when no `=` is given.
_LONG_WITH_VALUE = frozenset({
    "--message", "--file", "--author", "--date", "--reuse-message", "--reedit-message",
    "--fixup", "--squash", "--template", "--cleanup", "--trailer", "--pathspec-from-file",
})


def _commit_options(args: list[str]) -> _CommitOptions:
    messages: list[str] = []
    files: list[str] = []
    paths: list[str] = []
    all_flag = include = dry_run = False
    i = 0
    while i < len(args):
        t = args[i]
        i += 1
        if t.startswith("<<"):
            break  # heredoc operand, not an option
        if t == "--":
            paths += args[i:]
            break
        if t.startswith("--"):
            name, eq, val = t.partition("=")
            if name == "--all":
                all_flag = True
            elif name == "--include":
                include = True
            elif name == "--dry-run":
                dry_run = True
            elif name in _LONG_WITH_VALUE:
                if not eq and i < len(args):
                    val, i = args[i], i + 1
                if name in ("--message", "--trailer"):
                    messages.append(val)
                elif name == "--file":
                    files.append(val)
        elif t.startswith("-") and len(t) > 1:
            for k, letter in enumerate(t[1:]):
                if letter == "a":
                    all_flag = True
                elif letter == "i":
                    include = True
                elif letter in "mFcCt":  # takes a value: rest of cluster or next arg
                    val = t[2 + k:]
                    if not val and i < len(args):
                        val, i = args[i], i + 1
                    if letter == "m":
                        messages.append(val)
                    elif letter == "F":
                        files.append(val)
                    break
        else:
            paths.append(t)
    return _CommitOptions(messages, files, all_flag, paths, include, dry_run)


_MESSAGE_FILE_MAX = 1_000_000


def _read_message_file(path: str, repo: str | None) -> str | None:
    """First _MESSAGE_FILE_MAX bytes of a regular -F file; "" for stdin (`-`,
    read from the heredoc); None when the content cannot be known (missing,
    unreadable, not a regular file, an invalid path)."""
    if path == "-":
        return ""
    full = path if os.path.isabs(path) or not repo else os.path.join(repo, path)
    try:
        if not stat.S_ISREG(os.stat(full).st_mode):
            return None
        with open(full, "rb") as fh:
            return fh.read(_MESSAGE_FILE_MAX).decode("utf-8", errors="replace")
    except (OSError, ValueError):
        return None


def _ai_trailer(m: re.Match) -> bool:
    email = (m.group("email") or "").rsplit("@", 1)
    domain = email[1].lower() if len(email) == 2 else ""
    if any(domain == d or domain.endswith("." + d) for d in _AI_EMAIL_DOMAINS):
        return True
    return bool(_AI_TOOL_NAME_RE.fullmatch(m.group("name").strip()))


def _attribution_line(texts: list[str]) -> str | None:
    """First AI-attribution line in the message texts, else None."""
    for text in texts:
        for m in _TRAILER_RE.finditer(text):
            if _ai_trailer(m):
                return m.group(0).strip()
        m = _GENERATED_RE.search(text)
        if m:
            return text[m.start():].split("\n", 1)[0].strip()
    return None


def _debug_tag_exempt(path: str) -> bool:
    return path.startswith(_DEBUG_TAG_EXEMPT_PREFIXES) or (
        path.startswith(_DEBUG_TAG_EXEMPT_MD_PREFIX) and path.endswith(".md")
    )


def _debug_tag_hits(opts: _CommitOptions, repo: str | None) -> list[str] | None:
    """`file:line: text` per added line holding a debug tag in what this commit
    will record; None on git error. `git commit <path>` records those paths as
    they are in the working tree; with -i, the staged changes too. A dry run
    records nothing."""
    if opts.dry_run:
        return []
    # --no-textconv and fsmonitor=false keep the diff from running a textconv
    # driver or fsmonitor hook. Comparing a working-tree file (-a, <path>) still
    # runs a configured clean filter; the staged diff runs no program.
    base = ["-c", "core.fsmonitor=false", "diff", "--no-color", "--no-ext-diff", "--no-textconv", "-U0"]
    if opts.paths:
        diffs = [base + ["HEAD", "--", *opts.paths]]
        if opts.include:
            diffs.append(base + ["--cached"])
    else:
        diffs = [base + (["HEAD"] if opts.all_flag else ["--cached"])]
    hits: list[str] = []
    for cmd in diffs:
        out = _git_out(cmd, repo)
        if out is None:
            return None
        path, line_no = "", 0
        for raw in out.split("\n"):
            if raw.startswith("+++ "):
                path = raw[4:].strip().strip('"')
                path = path[2:] if path.startswith("b/") else path
            elif raw.startswith("@@"):
                m = re.search(r"\+(\d+)", raw)
                line_no = int(m.group(1)) if m else 0
            elif raw.startswith("+") and not raw.startswith("+++"):
                hit = f"{path}:{line_no}: {raw[1:].strip()[:100]}"
                if _DEBUG_TAG_RE.search(raw) and not _debug_tag_exempt(path) and hit not in hits:
                    hits.append(hit)
                line_no += 1
    return hits


def _env_hatch(name: str) -> bool:
    return os.environ.get(name) == "1"


def _check_stash_segment(segment: str, cwd: str | None) -> None:
    parsed = _parse_git_segment(segment, cwd, _STASH_HATCH)
    if not parsed or parsed[0] != "stash" or parsed[3]:
        return
    if _stash_creates(parsed[1]):
        deny(
            f"Blocked: `{segment}` creates a stash. Stashes are invisible and "
            "easy to forget.\n"
            "Make a WIP commit instead (git add -A && git commit -m "
            "\"#N: WIP\"), then cherry-pick or rebase to move it.\n"
            "Allowed: git stash list, show, pop, apply, drop, branch.\n\n"
            f"If you really mean it: {_STASH_HATCH}=1 <command>"
        )


def _deny_attribution(texts: list[str]) -> None:
    line = _attribution_line(texts)
    if line:
        deny(
            f"Blocked: commit message carries AI attribution: \"{line}\".\n"
            "The human is the author. Remove the Co-Authored-By trailer or "
            "the \"Generated with ... Claude Code\" line.\n\n"
            f"If you really mean it: {_ATTRIBUTION_HATCH}=1 <command>"
        )


def _check_commit_segment(segment: str, cwd: str | None) -> None:
    attr = _parse_git_segment(segment, cwd, _ATTRIBUTION_HATCH)
    if not attr or attr[0] != "commit":
        return
    _, args, repo, attr_hatch = attr
    opts = _commit_options(args)

    unknown_repo = _repo_unknown(segment)
    if not attr_hatch and not _env_hatch(_ATTRIBUTION_HATCH):
        # -m and --trailer text first: no file read can hide it.
        texts = list(opts.messages)
        if "<<" in segment:  # heredoc body (unquoted `-F - <<EOF` form)
            texts.append(segment[segment.index("<<"):])
        _deny_attribution(texts)
        files = [
            None if unknown_repo and f != "-" and not os.path.isabs(f)
            else _read_message_file(f, repo)
            for f in opts.files
        ]
        _deny_attribution([t for t in files if t])
        if None in files:
            raise Uncertain(
                f"`{segment}` takes its message from a file whose content cannot "
                "be read now, so it cannot be checked for AI attribution."
            )

    tag = _parse_git_segment(segment, cwd, _DEBUG_TAG_HATCH)
    if tag and not tag[3] and not _env_hatch(_DEBUG_TAG_HATCH):
        if unknown_repo:
            raise Uncertain(
                f"`{segment}` commits in a repository whose -C path is not known "
                "before the command runs, so it cannot be checked for debug tags."
            )
        hits = _debug_tag_hits(opts, repo)
        if hits:
            deny(
                "Blocked: this commit adds temporary debug output tagged "
                "[DEBUG-xxxx]:\n  " + "\n  ".join(hits[:10]) + "\n"
                "Remove those lines and restage.\n"
                "Exempt: files under modules/hooks/tests/ and markdown under "
                "modules/systematic-debugging/ (tags there are on purpose).\n\n"
                f"If you really mean it: {_DEBUG_TAG_HATCH}=1 <command>"
            )


def _git_rules_segment(segment: str, cwd: str | None) -> None:
    try:
        if not _env_hatch(_STASH_HATCH):
            _check_stash_segment(segment, cwd)
        _check_commit_segment(segment, cwd)
    except (SystemExit, Uncertain):
        raise  # deny() exits 2; Uncertain is decided by the caller
    except Exception:
        return  # fail open


_MAIN_HATCH = "ALLOW_MAIN_COMMIT"


def _branch_rules_segment(segment: str, cwd: str | None) -> None:
    parsed = _parse_git_segment(segment, cwd, _MAIN_HATCH, unknown_repo=_UNKNOWN_REPO)
    if not parsed or parsed[0] not in ("commit", "push"):
        return
    sub, _, repo, hatch = parsed
    if hatch:
        print(
            f"WARNING: inline {_MAIN_HATCH}=1 - skipping branch protections for `{segment}`",
            file=sys.stderr,
        )
        return
    if repo == _UNKNOWN_REPO:
        # Fail closed: the `-C` path is not known, so assume a protected branch.
        branch = "main" if is_protected_branch("main") else PROTECTED_BRANCHES[0]
        repo = None
    else:
        branch = get_current_branch(repo)
    if not branch:
        return  # not in a git repo
    if sub == "commit":
        check_commit(segment, branch, repo)
    else:
        check_push(segment, branch, repo)


def evaluate_segment(segment: str, cwd: str | None) -> None:
    """Every rule on ONE segment, as given; a violation hard-blocks (exit 2).

    The dispatcher calls this once per segment it already split. A rule that
    cannot be decided raises Uncertain after every rule that can be decided
    has run, so a certain hard block always wins.
    """
    capped = capped_git_subcommands(segment)
    if capped is not None:
        _capped_segment(segment, cwd, capped)
        return
    pending: list[Uncertain] = []
    for rule in (_destructive_segment, _git_rules_segment, _branch_rules_segment):
        try:
            rule(segment, cwd)
        except Uncertain as exc:
            pending.append(exc)
    if pending:
        raise pending[0]


def _capped_segment(segment: str, cwd: str | None, subcommands: list[str]) -> None:
    """A segment past the lexer's cap that mentions git: its words cannot be
    read, so a commit or push on a protected branch hard-blocks and anything
    else that mentions git is Uncertain."""
    if (
        {"commit", "push"} & set(subcommands)
        and os.environ.get(_MAIN_HATCH) != "1"
        and is_protected_branch(get_current_branch(cwd) or "")
        and not is_direct_to_main_repo(cwd)
    ):
        deny(
            f"Cannot {'commit' if 'commit' in subcommands else 'push'} on protected "
            f"branch '{get_current_branch(cwd)}' (the command is too long or too "
            "deeply nested to read in full). Create a feature branch first."
        )
    raise Uncertain(
        "This command mentions git but is too long or too deeply nested to read "
        f"in full (subcommands seen: {', '.join(subcommands) or 'none'}), so it "
        "cannot be checked."
    )


def evaluate(command: str, cwd: str | None, bypass: bool = False) -> None:
    """Every rule on every segment of `command`; a violation hard-blocks.

    The segments are the lexer's, plus every coarse piece when the lexer
    reports ambiguity. A piece only the coarse split finds in a cleanly read
    command counts per advisory_decision: a violation there asks (exit 0
    with an ask decision) outside bypass mode and is ignored in bypass mode.
    """
    lexed, coarse_only, _ = policy_segments(command)
    pending: list[Uncertain] = []
    for segment in lexed:
        try:
            evaluate_segment(segment, cwd)
        except Uncertain as exc:
            pending.append(exc)
    if pending:
        if bypass:
            deny(str(pending[0]))
        hook_utils.emit_decision("ask", str(pending[0]))
        sys.exit(0)
    if advisory_decision(bypass) is None:
        return
    for piece in coarse_only:
        buf = io.StringIO()
        try:
            with redirect_stderr(buf):
                evaluate_segment(piece, cwd)
        except Uncertain as exc:
            hook_utils.emit_decision("ask", str(exc))
            sys.exit(0)
        except SystemExit as exc:
            if exc.code == 2:
                hook_utils.emit_decision(
                    "ask",
                    "Part of this command, read without its quoting, looks like a "
                    "blocked command, so it is not auto-approved:\n" + buf.getvalue().strip(),
                )
                sys.exit(0)


def main() -> None:
    input_data = hook_utils.read_hook_input()

    tool_name = input_data.get("tool_name", "")
    tool_input = input_data.get("tool_input", {})

    if tool_name != "Bash":
        sys.exit(0)

    command = tool_input.get("command", "").strip()
    if not command:
        sys.exit(0)

    evaluate(command, input_data.get("cwd"), hook_utils.is_bypass_mode(input_data))

    # No deny → exit silently, let other hooks handle allow/deny
    sys.exit(0)


if __name__ == "__main__":
    main()
