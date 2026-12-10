#!/usr/bin/env python3
"""Count how many of the 50 most frequent real Bash prefixes the allow table covers.

The allow table is `_ALLOW` in test_chained_commands.py: harmless command
shapes the chained-command fix must never block. This script reads local
Claude Code transcripts, takes the prefix of every Bash segment, and prints
one number: how many of the 50 most frequent prefixes also appear in the
table. It prints no command, no prefix and no path, so nothing from a real
session reaches the repo or the terminal log.

A prefix is the segment's first command word after NAME=value assignments,
plus the subcommand for multi-command tools (`git status`, `npm run`,
`gh pr`). git's global options (`-C <path>`, `-c k=v`) are skipped.

Usage: python3 modules/hooks/tests/allow_prefix_coverage.py [TRANSCRIPT_ROOT]
TRANSCRIPT_ROOT defaults to ~/.claude/projects. Local only; never run in CI.
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "lib"))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "tests" / "lib"))

from shell_segments import leading_assignments, split_segments  # noqa: E402
from test_chained_commands import _ALLOW  # noqa: E402

TOP = 50
# Tools whose first argument names the action; the prefix keeps it.
_MULTI = frozenset({
    "git", "gh", "npm", "pnpm", "yarn", "npx", "bun", "docker", "kubectl",
    "cargo", "go", "brew", "supabase", "wrangler", "uv", "pip", "pip3",
})


def prefix(segment: str) -> str | None:
    words = segment.split()[len(leading_assignments(segment)):]
    if not words:
        return None
    head = os.path.basename(words[0])
    if head not in _MULTI:
        return head
    i = 1
    while i < len(words) and words[i].startswith("-"):
        i += 2 if head == "git" and words[i] in ("-C", "-c") else 1
    return f"{head} {words[i]}" if i < len(words) else head


def prefixes(command: str) -> list[str]:
    return [p for p in (prefix(s) for s in split_segments(command)) if p]


def bash_commands(root: Path):
    for path in root.rglob("*.jsonl"):
        try:
            lines = path.open(encoding="utf-8", errors="replace")
        except OSError:
            continue
        with lines:
            for line in lines:
                if '"Bash"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                content = (entry.get("message") or {}).get("content")
                if not isinstance(content, list):
                    continue
                for block in content:
                    if (
                        isinstance(block, dict)
                        and block.get("type") == "tool_use"
                        and block.get("name") == "Bash"
                    ):
                        cmd = (block.get("input") or {}).get("command")
                        if isinstance(cmd, str):
                            yield cmd


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / ".claude" / "projects"
    counts: Counter = Counter()
    for cmd in bash_commands(root):
        counts.update(prefixes(cmd))
    table = {p for cmd, _ in _ALLOW for p in prefixes(cmd)}
    top = [p for p, _ in counts.most_common(TOP)]
    print(sum(1 for p in top if p in table))
    return 0


if __name__ == "__main__":
    sys.exit(main())
