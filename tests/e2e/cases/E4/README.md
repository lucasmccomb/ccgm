# Case E4: Receipt gate

Status: not-built (stub). Built by Epic 17.

- What it does: Pushes a branch with a failing criterion, then one with a forged receipt, to a fixture remote.
- Seeded fault that must fail it: The pre-push drop-in removed.
- Mode: `--fast`.

`run.sh` exits 0 on pass, 77 while the case is not built, and any other code on failure.
`fault.sh` applies the seeded fault inside `$E2E_STATE`; `tests/e2e/run.sh --prove` then runs `run.sh` with the same `$E2E_STATE` and expects it to fail.
