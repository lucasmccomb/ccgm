# Case E9: Doctor

Status: built by Epic 2 (tests only; the case fails until the epic code lands).

- What it does: Runs ccgm-doctor on each preset in a temp home.
- Seeded fault that must fail it: A hook declared by a module but not registered.
- Mode: `--fast`.

`run.sh` exits 0 on pass, 77 while the case is not built, and any other code on failure.
`fault.sh` applies the seeded fault inside `$E2E_STATE`; `tests/e2e/run.sh --prove` then runs `run.sh` with the same `$E2E_STATE` and expects it to fail.
