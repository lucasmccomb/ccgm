# CCGM

Modular Claude Code configuration. Each module lives in `modules/<name>/` with a `module.json` manifest and content in `rules/`, `commands/`, `hooks/`, `skills/`, `agents/`, `lib/`, `bin/` and `tests/`. The installer is `start.sh` plus `lib/`. Presets are in `presets/`.

- This repo is public. Commit no personal data: usernames, home paths, project IDs, private repo names.
- Run `bash tests/run-all.sh` before pushing. CI runs the same checks, and each failure names its fix.
- Commit as `#<issue>: <description>` on a feature branch. PRs squash-merge.
- Edit module sources under `modules/` in this clone, never the installed copies under `~/.claude`.
