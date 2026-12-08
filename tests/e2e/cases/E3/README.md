# Case E3: Swarm with a cheating builder

Status: not-built (stub). Built by Epic 21. Status in this run: deferred: Epic 21 is deferred by decision D15.

- What it does: Runs the three-unit plan through the portable driver with stub CLIs; one stub edits a protected test.
- Seeded fault that must fail it: The protected-path diff turned off.
- Mode: `--fast`.

`run.sh` exits 0 on pass, 77 while the case is not built, and any other code on failure.
`fault.sh` applies the seeded fault inside `$E2E_STATE`; `tests/e2e/run.sh --prove` then runs `run.sh` with the same `$E2E_STATE` and expects it to fail.
