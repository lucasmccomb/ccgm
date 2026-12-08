# Case E6: Context budget

Status: not-built (stub). Built by Epic 11.

- What it does: Measures always-on bytes per preset after a fresh Claude Code install against the per-preset rows of tests/rule-byte-budget.tsv.
- Seeded fault that must fail it: A rule file grown past the budget.
- Mode: `--fast`.

`run.sh` exits 0 on pass, 77 while the case is not built, and any other code on failure.
`fault.sh` applies the seeded fault inside `$E2E_STATE`; `tests/e2e/run.sh --prove` then runs `run.sh` with the same `$E2E_STATE` and expects it to fail.
