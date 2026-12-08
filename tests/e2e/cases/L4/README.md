# Case L4: Live Antigravity run

Status: not-built (stub). Built by Epic 34. Status in this run: deferred: Epic 34 is deferred by decision D15.

- What it does: The Antigravity versions of L2 and L3, on the runner only. Spend cap: $7.
- Seeded fault that must fail it: Defined by Epic 34.
- Mode: `--full`.

`run.sh` exits 0 on pass, 77 while the case is not built, and any other code on failure.
`fault.sh` applies the seeded fault inside `$E2E_STATE`; `tests/e2e/run.sh --prove` then runs `run.sh` with the same `$E2E_STATE` and expects it to fail.
