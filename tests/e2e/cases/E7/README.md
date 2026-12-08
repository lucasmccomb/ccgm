# Case E7: Git hooks

Status: not-built (stub). Built by Epic 19.

- What it does: Commits on main, force-pushes and passes --no-verify in a fixture repo with no harness running.
- Seeded fault that must fail it: The hooks uninstalled.
- Mode: `--fast`.

`run.sh` exits 0 on pass, 77 while the case is not built, and any other code on failure.
`fault.sh` applies the seeded fault inside `$E2E_STATE`; `tests/e2e/run.sh --prove` then runs `run.sh` with the same `$E2E_STATE` and expects it to fail.
