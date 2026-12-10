#!/usr/bin/env python3
"""
PreToolUse hook that enforces Bash permissions from settings.json.

Classification (plan.md §5 Epic 1): bypass-suppressible for allow/deny pattern
matching; the curated destructive set and smart-rules run OUTSIDE the bypass
short-circuit so they survive bypass mode via `hook_utils.hard_block()`.

Execution order in main():
  1. curated destructive set (always run; hard_block, bypass-proof)
  2. force branch delete (always run; hard_block, bypass-proof)
  3. smart-rules (always run; destructive-reset → hard_block, bypass-proof)
  4. bypass-mode short-circuit (exit 0)
  5. settings.json allow/deny pattern matching (per-segment)

Every check runs PER SEGMENT (lib/shell_segments.py), and the chain's verdict
is its strictest segment's: any denied segment denies the chain, and the
chain is allowed only when every segment is allowed, by an allow pattern or by
the reset-to-remote smart rule. One allowed segment never approves the rest
(GitHub issues #660, #1217).

This hook exists because Claude Code's built-in permission system has bugs:
- Issue #15921: VSCode extension ignores Bash permissions
- Issue #13340: Piped commands bypass permission allowlist

This hook properly implements the allow/deny logic that settings.json SHOULD provide.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.expanduser("~/.claude/lib"))
# Fallback for a checkout run in place: the module's own lib directory.
sys.path.append(str(Path(__file__).resolve().parent.parent / "lib"))
import hook_utils  # noqa: E402
from shell_segments import advisory_decision, leading_assignments, policy_segments  # noqa: E402

# Settings file locations in precedence order (highest first)
SETTINGS_FILES = [
    Path.home() / ".claude" / "settings.json",
    # Add project-level settings if needed
]

def load_settings() -> tuple[list[str], list[str]]:
    """Load and merge settings from all settings files."""
    allow_patterns: list[str] = []
    deny_patterns: list[str] = []

    for settings_file in SETTINGS_FILES:
        if settings_file.exists():
            try:
                with open(settings_file, 'r') as f:
                    settings = json.load(f)
                    permissions = settings.get("permissions", {})

                    # Extract Bash patterns from allow list
                    for rule in permissions.get("allow", []):
                        if rule.startswith("Bash(") and rule.endswith(")"):
                            pattern = rule[5:-1]  # Extract pattern from Bash(...)
                            allow_patterns.append(pattern)

                    # Extract Bash patterns from deny list
                    for rule in permissions.get("deny", []):
                        if rule.startswith("Bash(") and rule.endswith(")"):
                            pattern = rule[5:-1]  # Extract pattern from Bash(...)
                            deny_patterns.append(pattern)
            except (json.JSONDecodeError, IOError):
                continue

    return allow_patterns, deny_patterns

def pattern_matches_command(pattern: str, command: str) -> bool:
    """
    Check if a permission pattern matches a command.

    Patterns use prefix matching with :* as wildcard suffix.
    Examples:
        - "mkdir:*" matches "mkdir -p /foo/bar"
        - "git status:*" matches "git status"
        - "npm run lint" matches exactly "npm run lint" or "npm run lint ..."

    NOTE: This matches a SINGLE command segment. Whole-command matching is
    done by check_pattern_decision(), which first decomposes a chained
    command into segments via split_command_segments() and applies this
    matcher to each. A bare prefix match against a whole chained string
    (e.g. "echo hi && rm -rf /") would let a benign leading command smuggle
    a dangerous trailing one past the deny list — see GitHub issue #660.
    """
    command = command.strip()

    # Handle :* wildcard suffix (matches anything after the prefix)
    if pattern.endswith(":*"):
        prefix = pattern[:-2]  # Remove :*
        return command.startswith(prefix)

    # Handle patterns with space before * (e.g., "mkdir *")
    if pattern.endswith(" *"):
        prefix = pattern[:-2]  # Remove " *"
        return command.startswith(prefix)

    # Exact match or prefix match
    return command.startswith(pattern)


def split_command_segments(command: str) -> list[str]:
    """The lexer's segments of `command` (lib/shell_segments). Deny and hard
    blocks are decided on these; coarse-only pieces can only prompt."""
    return policy_segments(command)[0]


# Curated set of destructive command shapes that must be hard-blocked even in
# bypass-permission mode. These mirror the destructive-git-reset smart-rule:
# each is checked ABOVE the bypass short-circuit and promoted to
# hook_utils.hard_block() (exit 2), the only mechanism that survives bypass
# mode (GitHub issue #39344). Patterns are deliberately narrow — they target
# whole-disk / root destruction, not ordinary cleanup like `rm -rf ./build`.
_DESTRUCTIVE_PATTERNS: list[tuple[str, "re.Pattern[str]"]] = [
    # rm with recursive+force flags targeting the filesystem root or a
    # top-level system dir. Matches combined (-rf/-fr) and split (-r ... -f)
    # flag forms; the flag run must contain both r and f.
    (
        "recursive root delete",
        re.compile(
            r"\brm\b(?=(?:\s+-[a-zA-Z]*)*\s+-[a-zA-Z]*r[a-zA-Z]*\b)"
            r"(?=(?:\s+-[a-zA-Z]*)*\s+-[a-zA-Z]*f[a-zA-Z]*\b)"
            r".*?\s(?:/|/\*|~|\$HOME|/etc|/usr|/bin|/var|/boot|/lib|/sys|/dev)"
            r"(?:/\S*)?\s*$"
        ),
    ),
    # Filesystem creation over a block device (mkfs, mkfs.ext4, etc.).
    ("filesystem format (mkfs)", re.compile(r"\bmkfs(?:\.[a-z0-9]+)?\b")),
    # Raw disk write via dd to a device node.
    ("raw disk write (dd of=/dev)", re.compile(r"\bdd\b[^\n]*\bof=/dev/")),
    # Overwriting a partition / whole disk device directly.
    ("device overwrite", re.compile(r"\bof=/dev/(?:sd|hd|nvme|disk|mapper)\S*")),
    # Forking bomb.
    ("fork bomb", re.compile(r":\s*\(\s*\)\s*\{\s*:\s*\|\s*:")),
    # Overwriting a whole disk via shred.
    ("disk shred", re.compile(r"\bshred\b[^\n]*\s/dev/")),
]


def destructive_segment(segment: str) -> tuple[str | None, str | None]:
    """(label, reason) if ONE segment is a curated destructive shape."""
    for label, regex in _DESTRUCTIVE_PATTERNS:
        if regex.search(segment):
            return (
                label,
                f"Refusing destructive command ({label}): {segment!r}. "
                "This is hard-blocked even in bypass-permission mode. "
                "If this is intentional, run it manually outside Claude Code.",
            )
    return (None, None)


def check_destructive(command: str) -> tuple[str | None, str | None]:
    """
    Detect curated destructive command shapes in any segment of `command`.

    Run ABOVE the bypass short-circuit in main(); a hit is promoted to
    hook_utils.hard_block() (exit 2) so it cannot be bypassed by
    --dangerously-skip-permissions. Decomposes the command first so a
    destructive segment hidden behind a benign one (e.g.
    "echo go && rm -rf /") is still caught.

    Returns (label, reason) on the first destructive segment, else (None, None).
    """
    for segment in split_command_segments(command):
        label, reason = destructive_segment(segment)
        if label:
            return (label, reason)
    return (None, None)


# Escape hatch for a genuinely-intended force delete of an unmerged branch.
# Honored from the environment, or as a leading assignment of the segment it
# governs (`ALLOW_BRANCH_FORCE_DELETE=1 git branch -D x`), matching
# ALLOW_MAIN_COMMIT in branch-guard.py.
_FORCE_DELETE_HATCH = "ALLOW_BRANCH_FORCE_DELETE"
_TRUTHY = frozenset({"1", "true", "yes"})


def _git_branch_args(segment: str) -> list[str] | None:
    """Return the argument tokens of a `git branch` segment, else None.

    Skips the global options that may sit between `git` and the subcommand
    (`-C <path>`, `-c key=val`, `--git-dir=...`), so `git -C /repo branch -D x`
    is recognized. Anything that is not a `git branch` invocation — including a
    segment that merely mentions the string in a grep pattern or an echo —
    returns None.
    """
    tokens = segment.split()
    while tokens and "=" in tokens[0] and not tokens[0].startswith("-"):
        tokens.pop(0)  # leading NAME=value assignments
    if not tokens or tokens[0] != "git":
        return None
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("-C", "-c"):
            i += 2  # consumes its value
            continue
        if tok.startswith("--") or tok.startswith("-"):
            i += 1
            continue
        break
    if i >= len(tokens) or tokens[i] != "branch":
        return None
    return tokens[i + 1:]


def is_force_branch_delete(segment: str) -> bool:
    """True if `segment` is a `git branch` invocation that force-deletes.

    Covers every spelling git accepts, not just the literal `-D` prefix the
    settings.json deny pattern matches: `-D`, `-d -f`, `--delete --force`,
    combined short flags (`-Df`, `-fd`), and any order.
    """
    args = _git_branch_args(segment)
    if args is None:
        return False
    has_delete = has_force = False
    for tok in args:
        if tok == "--":
            break
        if tok.startswith("--"):
            if tok == "--delete":
                has_delete = True
            elif tok == "--force":
                has_force = True
        elif tok.startswith("-") and len(tok) > 1:
            letters = tok[1:]
            if "D" in letters:
                has_delete = has_force = True
            if "d" in letters:
                has_delete = True
            if "f" in letters:
                has_force = True
    return has_delete and has_force


def check_force_branch_delete(command: str) -> tuple[str | None, str | None]:
    """Block `git branch` force-deletes, naming the segment and the way out.

    Runs ABOVE the bypass short-circuit in main() so the reason reaches the
    agent in bypassPermissions sessions. There, the settings.json pattern
    check never runs, and Claude Code's own deny enforcement emits a generic
    "Permission to use Bash with command <whole chain> has been denied" — which
    reads as if worktree removal were blocked and makes agents abandon teardown
    (GitHub issue #907).

    Returns (segment, reason) on the first force-delete segment, else
    (None, None).
    """
    for segment in split_command_segments(command):
        found, reason = force_delete_segment(segment)
        if found:
            return (found, reason)
    return (None, None)


def force_delete_segment(segment: str) -> tuple[str | None, str | None]:
    """(segment, reason) if ONE segment force-deletes a branch without the hatch."""
    if os.environ.get(_FORCE_DELETE_HATCH, "").strip().lower() in _TRUTHY:
        return (None, None)
    if not is_force_branch_delete(segment):
        return (None, None)
    hatch = leading_assignments(segment).get(_FORCE_DELETE_HATCH, "")
    if hatch.strip().lower() in _TRUTHY:
        return (None, None)
    return (
        segment,
        f"Force-deleting a branch is blocked. ONLY this segment is at fault: {segment!r}\n"
        "Every other segment of your command is permitted — `git worktree remove` and "
        "`git worktree prune` are both on the allow list. Re-run them without this segment "
        "and they will succeed.\n"
        "\n"
        "`git branch -D` can discard commits that exist nowhere else, so it is never "
        "permitted ad hoc. Use the janitor, which deletes a branch only after verifying "
        "the default branch already contains its work (merged OR squash-merged):\n"
        "\n"
        "  # tear down one worktree: remove it, prune, delete its branch if absorbed\n"
        "  bash ~/.claude/lib/worktree-sweep.sh --worktree <path-to-worktree>\n"
        "\n"
        "  # worktree already gone? sweep leftover absorbed branches\n"
        "  bash ~/.claude/lib/worktree-sweep.sh --merged-branches\n"
        "\n"
        "(That script ships with the git-worktrees module. If it is not installed, "
        "`git branch -d` still deletes a normally-merged branch; a squash-merged one "
        "needs the hatch below.)\n"
        "\n"
        "If the branch is genuinely unmerged and you intend to discard its commits, say so "
        f"explicitly: `{_FORCE_DELETE_HATCH}=1 git branch -D <branch>`.",
    )


def _reset_hard_target(segment: str) -> str | None:
    """For a `git reset --hard` segment, its target ("" when bare), else None.

    Skips leading NAME=value assignments and git's global options, so
    `git -C <path> reset --hard origin/main` is recognized.
    """
    tokens = segment.split()
    while tokens and "=" in tokens[0] and not tokens[0].startswith("-"):
        tokens.pop(0)
    if not tokens or tokens[0] != "git":
        return None
    i = 1
    while i < len(tokens) and tokens[i].startswith("-"):
        i += 2 if tokens[i] in ("-C", "-c") else 1
    if i >= len(tokens) or tokens[i] != "reset":
        return None
    args = tokens[i + 1:]
    if "--hard" not in args:
        return None
    positional = [a for a in args if not a.startswith("-")]
    return positional[0] if positional else ""


def _smart_rule(segment: str) -> tuple[str | None, str | None]:
    target = _reset_hard_target(segment)
    if target is None:
        return (None, None)
    if target.startswith("origin/"):
        return ("allow", "git reset --hard to remote ref (safe)")
    return (
        "hard_block",
        "git reset --hard without remote ref is blocked. "
        "Use 'git reset --hard origin/<branch>' to reset to a remote ref, "
        "or 'git pull --ff-only' to sync.",
    )


def check_smart_rules(command: str) -> tuple[str | None, str | None]:
    """
    Context-aware rules for commands that are safe in some forms but dangerous in others.
    These run BEFORE settings.json patterns AND before the bypass-mode short-circuit.

    git reset --hard: allowed when targeting a remote ref (origin/main),
    hard-blocked otherwise (bare, HEAD~3, a local ref).

    Returns: (decision, reason) where decision is:
      - "hard_block": any segment is a reset --hard without a remote ref
      - "allow": EVERY segment is a reset --hard to a remote ref. The allow
        approves only its own segments, never the rest of a chain.
      - None: fall through to bypass / pattern matching
    """
    results = [_smart_rule(seg) for seg in split_command_segments(command)]
    for decision, reason in results:
        if decision == "hard_block":
            return (decision, reason)
    if results and all(decision == "allow" for decision, _ in results):
        return results[0]
    return (None, None)


def segment_decision(
    segment: str, allow_patterns: list[str], deny_patterns: list[str]
) -> tuple[str | None, str | None]:
    """Allow/deny decision for ONE segment from settings.json patterns."""
    for pattern in deny_patterns:
        if pattern_matches_command(pattern, segment):
            return ("deny", f"Command segment {segment!r} matches deny pattern: {pattern}")
    if any(pattern_matches_command(p, segment) for p in allow_patterns):
        return ("allow", f"Command segment {segment!r} matches an allow pattern")
    return (None, None)


def chain_decision(decisions: list[tuple[str | None, str | None]]) -> tuple[str | None, str | None]:
    """The strictest segment decision: any deny denies; allow needs every segment."""
    for decision, reason in decisions:
        if decision == "deny":
            return (decision, reason)
    if decisions and all(decision == "allow" for decision, _ in decisions):
        return ("allow", "All command segments are allowed")
    return (None, None)


def check_pattern_decision(command: str, allow_patterns: list[str], deny_patterns: list[str]) -> tuple[str | None, str | None]:
    """
    Allow/deny decision from settings.json patterns, evaluated PER SEGMENT.

      - DENY if ANY segment matches ANY deny pattern. A chain is only as safe
        as its most dangerous link.
      - ALLOW only if EVERY segment matches some allow pattern. One
        un-allowed segment means the whole chain falls through (returns None),
        so the caller's normal permission flow still applies to it.

    Returns: (decision, reason) where decision is "allow", "deny", or None.
    """
    return chain_decision([
        segment_decision(seg, allow_patterns, deny_patterns)
        for seg in split_command_segments(command)
    ])


def coarse_finding(
    pieces: list[str], allow_patterns: list[str], deny_patterns: list[str]
) -> str | None:
    """Reason to prompt when a coarse-only piece would deny or hard-block.

    Such a piece comes from a split that ignores quoting, so it may be quoted
    text: it prompts, never blocks.
    """
    for piece in pieces:
        for found, reason in (
            destructive_segment(piece),
            force_delete_segment(piece),
            _smart_rule(piece),
            segment_decision(piece, allow_patterns, deny_patterns),
        ):
            if found and found != "allow":
                return (
                    "Part of this command, read without its quoting, looks like a "
                    f"blocked command, so it is not auto-approved:\n{reason}"
                )
    return None


def main() -> None:
    input_data = hook_utils.read_hook_input()

    tool_name = input_data.get("tool_name", "")
    tool_input = input_data.get("tool_input", {})

    # Only handle Bash commands
    if tool_name != "Bash":
        sys.exit(0)

    command = tool_input.get("command", "")
    if not command:
        sys.exit(0)

    lexed, coarse_only, ambiguous = policy_segments(command)

    # 1. Hard blocks run first and OUTSIDE the bypass short-circuit, per
    #    lexer segment, so chaining cannot hide them: the curated destructive
    #    set, force branch-delete (the only place its actionable reason can
    #    reach the agent in bypass mode, issue #907), and the destructive
    #    git reset smart-rule.
    for segment in lexed:
        for found, reason in (destructive_segment(segment), force_delete_segment(segment)):
            if found:
                hook_utils.hard_block(reason or "destructive command blocked")
    smart = [_smart_rule(seg) for seg in lexed]
    for smart_decision, smart_reason in smart:
        if smart_decision == "hard_block":
            hook_utils.hard_block(smart_reason or "destructive smart-rule matched")

    # 2. Bypass mode: skip pattern matching. A reset-to-remote allow approves
    #    only its own segment, and an ambiguous command is never allowed.
    if hook_utils.is_bypass_mode(input_data):
        decision, reason = chain_decision(
            [(d, r) if d == "allow" else (None, None) for d, r in smart]
        )
        if decision and not ambiguous:
            hook_utils.emit_decision(decision, reason or "")
        sys.exit(0)

    # 3. Pattern matching against settings.json allow/deny lists, per segment.
    allow_patterns, deny_patterns = load_settings()
    decision, reason = chain_decision([
        (d, r) if d == "allow" else segment_decision(seg, allow_patterns, deny_patterns)
        for seg, (d, r) in zip(lexed, smart)
    ])
    if ambiguous and decision != "deny":
        # Same as the dispatcher's ambiguity check: never allow, prompt.
        decision, reason = "ask", (
            "The command could not be split into segments with certainty, "
            "so it is not auto-approved."
        )

    # 4. Pieces only the coarse split sees can raise the verdict to ask
    #    (shell_segments.advisory_decision; bypass mode returned above).
    if decision != "deny" and advisory_decision(False):
        finding = coarse_finding(coarse_only, allow_patterns, deny_patterns)
        if finding:
            decision, reason = "ask", finding

    if decision:
        hook_utils.emit_decision(decision, reason or "")

    sys.exit(0)


if __name__ == "__main__":
    main()
