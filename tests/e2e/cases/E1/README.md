# Case E1: Install matrix

Status: not-built (stub). Built by Epic 9.

- What it does: Installs each preset into each harness in a temp home, updates, uninstalls, and diffs against golden files.
- Seeded fault that must fail it: An emitter that writes one byte outside its markers.
- Mode: `--fast`.

`run.sh` exits 0 on pass, 77 while the case is not built, and any other code on failure.
`fault.sh` applies the seeded fault inside `$E2E_STATE`; `tests/e2e/run.sh --prove` then runs `run.sh` with the same `$E2E_STATE` and expects it to fail.
