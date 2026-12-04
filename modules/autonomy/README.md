# autonomy

Confusion protocol: at a high-stakes architectural fork, stop and ask instead of guessing.

## What It Does

This module installs a rule file that instructs Claude to stop and ask at true architectural forks (two plausible architectures, contradictory codebase patterns, unclear destructive scope, missing context that changes the approach) and to present two or three options instead of picking one.

## Manual Installation

Copy the rule file into your Claude configuration:

```bash
# Global (all projects)
mkdir -p ~/.claude/rules
cp rules/confusion-protocol.md ~/.claude/rules/confusion-protocol.md

# Project-level
mkdir -p .claude/rules
cp rules/confusion-protocol.md .claude/rules/confusion-protocol.md
```

## Files

| File | Description |
|------|-------------|
| `rules/confusion-protocol.md` | Structured ambiguity escalation for high-stakes architectural forks |
