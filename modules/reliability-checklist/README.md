# reliability-checklist

A repo keeps its past incidents as checks that fire on the diffs most likely to repeat them.

## What It Does

- The repo holds `.claude/reliability-checklist.md`. Each item has a trigger readable from a diff (path globs, regexes over added or removed lines), a check, and the incidents or PRs behind it.
- `ccgm-reliability-match <base> [<head>]` reads the checklist from the base ref (`git show`, never the working tree, so a PR cannot edit its way out of an item) and prints the items the diff fires as JSON. It matches triggers only; it runs no checks.
- The `reliability-checklist` skill runs the matcher, runs each matched item's check, and reports `pass`, `fail`, or `needs-human` per item with evidence.
- `ce-review` runs the matcher in Phase 0 when the checklist exists on base, hands matched items to its reliability reviewer, and adds a "Reliability checklist" line to its summary and envelope.

The file format, trigger rules, and a full example are in `skills/reliability-checklist/references/format.md`.

## Files

| Source | Target | Purpose |
|--------|--------|---------|
| `bin/ccgm-reliability-match` | `bin/ccgm-reliability-match` | Deterministic matcher (Python 3, stdlib only) |
| `skills/reliability-checklist/SKILL.md` | `skills/reliability-checklist/SKILL.md` | Skill that runs matched checks |
| `skills/reliability-checklist/references/format.md` | `skills/reliability-checklist/references/format.md` | Checklist format and example |

## Tests

```bash
python3 modules/reliability-checklist/tests/test-reliability-match.py
```

Builds throwaway git repos and checks which items fire, including that an item added only in the PR head never fires.

## Manual Installation

```bash
mkdir -p ~/.claude/bin ~/.claude/skills/reliability-checklist/references
cp bin/ccgm-reliability-match ~/.claude/bin/
chmod +x ~/.claude/bin/ccgm-reliability-match
cp skills/reliability-checklist/SKILL.md ~/.claude/skills/reliability-checklist/
cp skills/reliability-checklist/references/format.md ~/.claude/skills/reliability-checklist/references/
```
