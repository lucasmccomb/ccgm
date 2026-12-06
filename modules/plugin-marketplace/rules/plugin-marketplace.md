---
paths:
  - "**/module.json"
  - "**/.claude-plugin/**"
  - "**/marketplace.json"
---
# Plugin Marketplace

CCGM can be installed two ways. They are not equivalent; pick deliberately.

## The two install paths

The bash installer (`start.sh`) is canonical; the plugin marketplace is an additive projection without the deep `settings.json` merge or global `CLAUDE.md` context (a plugin's `CLAUDE.md` never loads, and a plugin sets only the `agent` and `subagentStatusLine` settings keys).

**When deep settings or always-on CLAUDE.md context matters, use the bash installer.** The marketplace path is for users who want CCGM's commands, agents, and skills delivered through Claude Code's native plugin manager, with rules available behind an opt-in flag.

## How the marketplace is produced

The marketplace is **generated, never hand-maintained**, from `modules/*/module.json` by `python3 modules/plugin-marketplace/lib/gen_marketplace.py`. CI runs `--check` and `validate_marketplace.py` and fails on drift. Plugin rules reach a session only through the opt-in `hooks/plugin-rule-inject.py` (`CCGM_PLUGIN_RULE_INJECTION=true`).

## Rules of the road

- **Never hand-edit `marketplace.json` or any `plugin.json`.** Edit `module.json` and re-run the generator.
- **Never let the bash path regress** to accommodate the plugin path. The bash installer is canonical.
- After adding or changing a module, run the generator and commit its output in the same change.
