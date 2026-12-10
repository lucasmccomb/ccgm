# verify

A machine-checkable contract between a plan, a builder and a merge. A criteria file states what "done" means as commands with expected exit codes. A runner script runs them and writes a receipt. A checker re-derives what it can from git before anything merges. The builder writes none of these.

This is tamper evidence, not a sandbox. The builder runs as the same user as the runner. The design makes a forged pass cost more and leave traces.

## Flow

```
planner         specs/<unit>.json  ── ccgm-verify-criteria lint
test author     tests + commit     ── ccgm-verify-criteria red-proof --base <commit>
orchestrator    launch record      ── ccgm-verify-criteria launch <spec> --unit <id>
builder         source commits
verifier        receipt            ── ccgm-verify-criteria run <spec>
merge gate      exit 0 or reject   ── ccgm-verify-receipt --unit <id>
```

## Commands

| Command | What it does |
|---------|--------------|
| `ccgm-verify-criteria lint <spec> [--json]` | Fails when a criterion has neither `verify` nor `rubric`, when no criterion is `kind: negative`, when `protected_paths` is empty, or on duplicate ids. The spec file itself is always protected; `--json` lists the effective paths. |
| `ccgm-verify-criteria launch <spec> --unit <id>` | Records `base_sha` (HEAD, the test-author commit), `spec_sha256`, the protected paths and a byte copy of the spec. The spec must be committed unchanged at HEAD. Refuses to overwrite an earlier launch. |
| `ccgm-verify-criteria red-proof <spec> --base <sha> [--json]` | Runs each `verify` in a temporary worktree at the base commit. Fails if any already passes. |
| `ccgm-verify-criteria run <spec> [--timeout S]` | The only receipt writer. Runs each command in a clean working tree, logs its output, and records exit code, start time and output hash. Records the protected-path diff and any weakened tests: deleted test files, or added `skip`, `only` or `xfail` markers. |
| `ccgm-verify-criteria baseline [--write-baseline] [--check NAME=CMD] [--json]` | The behaviour of `ccgm-verify-baseline`: record failing checks once, then gate on new failures only. |
| `ccgm-verify-receipt --unit <id> [--json]` | Exit 0 only when `head_sha` is HEAD, the spec hash and base match the launch, the protected diff recomputed from git is empty, no test was weakened, every log hashes to its record, and every criterion passed with a recorded exit equal to `expect_exit`. |

Exit codes: 0 ok, 1 a check failed, 2 usage or setup error.

A missing command (exit 126 or 127) or a timed-out command yields `incomplete`, never `pass`. A `kind: judge` criterion with only a rubric stays `incomplete` in the receipt; this runner produces no judge verdicts.

## Run folder

`${CCGM_HOME:-~/.claude}/verify/runs/<unit>/` holds `launch.json`, `spec.json`, `receipt.json` and `logs/<index>.log`. Nothing in it is committed, so a receipt never has to name its own commit.

## Schemas

`schemas/criteria.schema.json`, `receipt.schema.json` and `verdict.schema.json` describe the three files. A verdict gives each criterion `pass`, `fail` or `unknown` with evidence. A finding carries a `repro_cmd`, or `needs_human: true`.

## Agents

- `test-author`: writes tests under the protected paths only, and proves them red.
- `verifier`: runs `ccgm-verify-criteria run` and returns the receipt path, nothing else.

## Manual Installation

```bash
mkdir -p ~/.claude/bin ~/.claude/agents ~/.claude/lib/verify/schemas
cp bin/ccgm-verify-criteria ~/.claude/bin/ccgm-verify-criteria
cp bin/ccgm-verify-receipt ~/.claude/bin/ccgm-verify-receipt
chmod +x ~/.claude/bin/ccgm-verify-criteria ~/.claude/bin/ccgm-verify-receipt
cp agents/test-author.md ~/.claude/agents/test-author.md
cp agents/verifier.md ~/.claude/agents/verifier.md
cp schemas/criteria.schema.json ~/.claude/lib/verify/schemas/criteria.schema.json
cp schemas/receipt.schema.json ~/.claude/lib/verify/schemas/receipt.schema.json
cp schemas/verdict.schema.json ~/.claude/lib/verify/schemas/verdict.schema.json
```

`ccgm-verify-receipt` loads `ccgm-verify-criteria` from its own directory, so install both into the same `bin`.

## Tests

`python3 -m unittest discover modules/verify/tests` builds a fixture git repo in a temp directory per test.
