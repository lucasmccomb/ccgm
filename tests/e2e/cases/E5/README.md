# Case E5: Memory round trip

Status: not-built (stub). Built by Epic 12.

- What it does: Ingests fixtures from each harness format, searches, reads, builds L0, and runs cite-check.
- Seeded fault that must fail it: A cited session deleted from the archive.
- Mode: `--fast`.

`run.sh` exits 0 on pass, 77 while the case is not built, and any other code on failure.
`fault.sh` applies the seeded fault inside `$E2E_STATE`; `tests/e2e/run.sh --prove` then runs `run.sh` with the same `$E2E_STATE` and expects it to fail.
