# Case E8: Registry and references

Status: not-built (stub). Built by Epic 8.

- What it does: Runs the registry check, the dangling-reference test and the preset-resolution test.
- Seeded fault that must fail it: A command name removed from one preset.
- Mode: `--fast`.

`run.sh` exits 0 on pass, 77 while the case is not built, and any other code on failure.
`fault.sh` applies the seeded fault inside `$E2E_STATE`; `tests/e2e/run.sh --prove` then runs `run.sh` with the same `$E2E_STATE` and expects it to fail.
