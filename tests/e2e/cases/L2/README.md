# Case L2: Live Codex swarm run

Status: not-built (stub). Built by Epic 26. Status in this run: deferred by decision D15.

- What it does: Runs ccgm-swarm run --harness codex on a one-unit fixture plan. Spend cap: $5.
- Seeded fault that must fail it: Defined by Epic 26.
- Mode: `--full`.

`run.sh` exits 0 on pass, 77 while the case is not built, and any other code on failure.
`fault.sh` applies the seeded fault inside `$E2E_STATE`; `tests/e2e/run.sh --prove` then runs `run.sh` with the same `$E2E_STATE` and expects it to fail.
