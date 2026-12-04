# systematic-debugging

Debugging techniques for investigating a failure before fixing it.

`rules/condition-based-waiting.md` is path-scoped (#1061): it carries `paths:` frontmatter and loads only after Claude reads a file matching one of `**/*.test.*`, `**/*.spec.*`, `**/tests/**`, `**/test/**`, `**/__tests__/**`, `**/e2e/**`. It costs no context at session start otherwise.

## What It Does

Installs the `debugging-techniques` skill, loaded on demand, and one path-scoped rule. They give agents named moves during root-cause investigation:

- **Root Cause Tracing** - trace errors backward up the call chain to the originating trigger, not the surface symptom
- **Defense-in-Depth Validation** - once the origin is found, add validation at every layer the bad value passed through so the same class of bug is structurally impossible
- **Condition-Based Waiting** - replace arbitrary `sleep(N)` with `waitFor(condition)` to eliminate timing-based flaky tests
- **Animals vs Ghosts** - name which RL circuit a task falls in before diagnosing a stuck agent, so degraded output reads as a distribution gap, not defiance

## Manual Installation

```bash
# Global (all projects)
mkdir -p ~/.claude/skills ~/.claude/rules
cp -R skills/debugging-techniques ~/.claude/skills/debugging-techniques
cp rules/condition-based-waiting.md ~/.claude/rules/condition-based-waiting.md

# Project-level
mkdir -p .claude/rules
cp rules/condition-based-waiting.md .claude/rules/condition-based-waiting.md
```

## Files

| File | Description |
|------|-------------|
| `skills/debugging-techniques/SKILL.md` | Root-cause tracing, defense-in-depth validation, and the animals-vs-ghosts mental model, loaded on demand during debugging |
| `rules/condition-based-waiting.md` | Replace arbitrary sleeps with condition polling to kill flaky tests |
