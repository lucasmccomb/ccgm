# ccgm-doctor checks

`ccgm-doctor checks` runs every check in this folder. To add a check, add a file here; never edit the CLI.

## Contract

- Each `*.py` file whose name does not start with `_` is one check. The file stem is the check's name.
- Files that start with `_` are helpers. The loader never runs them as checks.
- A check file defines `run(claude_dir: pathlib.Path) -> list[dict]`.
- Each finding dict has the keys `check`, `severity` (`error` or `warn`), `path` and `detail`, as the checks in `lib/doctor.py` do.
- An empty list means the check found nothing.
- A check that raises, fails to import or returns something other than a list becomes one `error` finding named after the check. The other checks still run.

## Running

```bash
ccgm-doctor checks [--claude-dir PATH] [--check NAME] [--json]
```

Exit 0 when no check reports a finding. Exit 1 when any check reports a finding or fails. Exit 2 for an unknown `--check` name or a missing `--claude-dir`.

## Installing a check

The CLI looks for this folder next to its own `bin/` folder. Register each check file in `modules/ccgm-doctor/module.json` with the target `checks/<name>.py`. A copy-mode install then places it in `~/.claude/checks/`, beside `~/.claude/bin/ccgm-doctor`.
