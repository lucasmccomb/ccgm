# test-driven-development

Testing anti-patterns agents default to under pressure.

`rules/testing-anti-patterns.md` is path-scoped (#1061): it carries `paths:` frontmatter and loads only after Claude reads a file matching one of `**/*.test.*`, `**/*.spec.*`, `**/tests/**`, `**/test/**`, `**/__tests__/**`, `**/e2e/**`. It costs no context at session start otherwise.

## What It Does

Installs a path-scoped rule on five testing mistakes: testing mock behavior, test-only methods on production classes, mocking without reading the dependency, incomplete mocks, and tests written after the code. Each has a gate question to ask before writing the test.

## Manual Installation

```bash
# Global (all projects)
mkdir -p ~/.claude/rules
cp rules/testing-anti-patterns.md ~/.claude/rules/testing-anti-patterns.md

# Project-level
mkdir -p .claude/rules
cp rules/testing-anti-patterns.md .claude/rules/testing-anti-patterns.md
```

## Files

| File | Description |
|------|-------------|
| `rules/testing-anti-patterns.md` | Five testing mistakes agents default to under pressure, each with a Gate Function |
