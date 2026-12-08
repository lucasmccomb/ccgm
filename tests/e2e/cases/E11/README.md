# Case E11: Workflow stub

Status: not-built (stub). Built by Epic 16.

- What it does: Drives swarm.js through run-workflow-stub.mjs on the three-unit plan.
- Seeded fault that must fail it: The merge step calling gh directly, past ccgm-swarm merge.
- Mode: `--fast`.

`run.sh` exits 0 on pass, 77 while the case is not built, and any other code on failure.
`fault.sh` applies the seeded fault inside `$E2E_STATE`; `tests/e2e/run.sh --prove` then runs `run.sh` with the same `$E2E_STATE` and expects it to fail.
