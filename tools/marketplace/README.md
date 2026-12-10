# Marketplace tooling

Maintainer tooling that makes CCGM installable as a **native Claude Code plugin marketplace** — additively. The bash installer (`start.sh`) remains the canonical, full-fidelity path.

This is repo tooling under `tools/marketplace/`. It is not an installable module.

## What it ships

| File | Purpose |
|------|---------|
| `lib/gen_marketplace.py` | Generator. Projects `modules/*/module.json` into `.claude-plugin/marketplace.json` + per-module `.claude-plugin/plugin.json`. Deterministic; `--check` for CI. |
| `lib/validate_marketplace.py` | Dependency-free structural validator for the marketplace + every plugin manifest. CI fallback when the `claude` CLI is absent. |
| `plugin-rule-inject.py` | The one SessionStart hook. The generator links it into each rules-bearing plugin as `hooks/rule-inject.py` (a symlink; Claude Code copies the target into its cache on install). It injects that plugin's `rules/*.md` as `additionalContext` (opt-in via `CCGM_PLUGIN_RULE_INJECTION`). |

## Why a marketplace projection

Claude Code plugins ship commands, agents, skills, hooks, and output styles. A plugin's `CLAUDE.md` is **not** loaded as context. A plugin can only contribute the `agent`/`subagentStatusLine` settings keys. So:

- **Commands / agents / skills / output styles** map cleanly to native plugin components.
- **Rules** (`rules/*.md`), which the bash path auto-loads, are bridged by the SessionStart rule-injection hook.
- **Deep `settings.json` merge + global `CLAUDE.md`** have no plugin equivalent — that is why the bash installer stays canonical.

## Usage

```bash
# Regenerate after changing any module.json
python3 tools/marketplace/lib/gen_marketplace.py

# CI: fail if committed output drifted from module.json
python3 tools/marketplace/lib/gen_marketplace.py --check

# Validate (no claude CLI required)
python3 tools/marketplace/lib/validate_marketplace.py

# Validate with the real CLI when available
claude plugin validate .claude-plugin/marketplace.json --strict
```

## Plugin name override

A plugin is named for its module directory. Set `"pluginName"` in `module.json` to give it another name. `claude plugin validate --strict` rejects names that read as Anthropic's own, such as any name containing "claude". `global-claude-md` ships as plugin `global-config` for this reason. The catalog `source` still uses the directory name.

## Installing CCGM as a marketplace (end user)

```bash
claude plugin marketplace add lucasmccomb/ccgm
claude plugin install code-quality@ccgm
# rules behind a flag (opt-in, token cost):
echo 'CCGM_PLUGIN_RULE_INJECTION=true' >> ~/.claude/.ccgm.env
```

## The two install paths

The bash installer (`start.sh`) is canonical. The marketplace is an additive projection without the deep `settings.json` merge or the global `CLAUDE.md` context. A plugin's `CLAUDE.md` never loads, and a plugin sets only the `agent` and `subagentStatusLine` settings keys. When deep settings or always-on `CLAUDE.md` context matter, use the bash installer.

## Rules of the road

- Never hand-edit `marketplace.json` or any `plugin.json`. The generator writes them from `module.json`.
- Never change the bash path to suit the plugin path. The bash installer is canonical.
- After a module change, run the generator and commit its output in the same change.
