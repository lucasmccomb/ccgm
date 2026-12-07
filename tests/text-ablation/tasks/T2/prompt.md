# copycat: start.sh --dry-run [--json] prints the install plan and exits before writing

## Source

Identified by `/copycat` analysis of [morluto/rea](https://github.com/morluto/rea).

## Finding

rea's setup has `--dry-run`, which prints the resolved plan and exits 0 with status `planned`, and `--json` for machine-readable output. An apply without approval exits non-zero with `needs_confirmation`. Invalid JSON in any existing client config aborts setup before any file is written.

## Current CCGM State

`start.sh` parses only `--link`, `--preset`, `--scope`, and `--add`. It builds an install plan (around lines 1014-1052), but only to feed an interactive confirm. `lib/merge.sh` runs `jq empty` per file during the merge, after earlier plan entries have already been written. Non-interactive installs cannot be previewed.

## Proposed Change

- Add `--dry-run` (with optional `--json`) to `start.sh`. It runs the existing plan-build loop, prints create, overwrite, merge, or link for each target, and exits 0 before the backup step.
- Before the first write of a real install, run `jq empty` on every merge target. If any fails, abort with no changes made.
- Tests in `tests/test-installer.sh`:
  - A dry run writes nothing (compare the target dir before and after).
  - `--json` output parses.
  - A malformed `settings.json` aborts before any write.

## Source Reference

- https://github.com/morluto/rea/blob/main/src/cli/setupCommands.ts
- https://github.com/morluto/rea/blob/main/docs/installation.md


Implement this in the current repo. Commit on a feature branch. There is no GitHub access, so do not open a PR.
