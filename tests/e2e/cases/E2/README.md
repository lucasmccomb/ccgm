# Case E2: Gate parity

Status: not-built (stub). Built by Epic 10.

- What it does: Sends 20 command fixtures through each hook dialect and compares verdicts.
- Seeded fault that must fail it: The segment splitter replaced by a whole-string match.
- Mode: `--fast`.

`run.sh` exits 0 on pass, 77 while the case is not built, and any other code on failure.
`fault.sh` applies the seeded fault inside `$E2E_STATE`; `tests/e2e/run.sh --prove` then runs `run.sh` with the same `$E2E_STATE` and expects it to fail.
