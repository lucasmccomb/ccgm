# verify

A machine-checkable contract between a plan, a builder and a merge. A criteria file states what "done" means as commands with expected exit codes. A runner script runs them and writes a receipt. A checker re-derives what it can from git before anything merges. The builder writes none of these.

This is tamper evidence, not a sandbox. The builder runs as the same user as the runner. See "What the checker trusts" for what a forgery still costs.

## Flow

```
planner         specs/<unit>.json  ── ccgm-verify-criteria lint
test author     tests + commit     ── ccgm-verify-criteria red-proof --base <commit>
orchestrator    launch record      ── ccgm-verify-criteria launch <spec> --unit <id>
builder         source commits
verifier        receipt            ── ccgm-verify-criteria run <spec>
merge gate      exit 0 or reject   ── ccgm-verify-receipt --unit <id> --base <commit> --spec <path>
```

The orchestrator keeps the test-author commit and the spec path it launched with, and passes them as `--base` and `--spec` at merge time. Those values are the only anchors the builder cannot write, so the checker requires both.

## Commands

| Command | What it does |
|---------|--------------|
| `ccgm-verify-criteria lint <spec> [--json]` | Fails when a criterion has neither `verify` nor `rubric`, when no criterion is `kind: negative`, when `protected_paths` is empty, or on duplicate ids. The spec file itself is always protected. So is every file a verify command names through `-c`, `-p`, `--config-file`, `--rootdir` or `--confcutdir`, including inside `sh -c '...'`; a `-p` module name protects its `.py` file and package directory. A file or directory that `-c`, `--config-file`, `--rootdir` or `--confcutdir` names must exist at HEAD, or lint and launch fail; a `-p` module may be an installed plugin and need not exist. Every `-c` value is protected as a path and also parsed as a nested script, and one with spaces or shell characters need not exist. `--json` lists the effective paths. A command or nested script that does not parse fails lint, and every later step treats it as a hard error, never as nothing to protect. It warns about each rubric-only criterion, because that criterion blocks the receipt until judge verdicts exist. |
| `ccgm-verify-criteria launch <spec> --unit <id>` | Records `base_sha` (HEAD, the test-author commit), `spec_sha256`, `spec_path` and a byte copy of the spec. The spec must be committed unchanged at HEAD. Refuses to overwrite an earlier launch. |
| `ccgm-verify-criteria red-proof <spec> --base <sha> [--json] [--timeout S]` | Runs each `verify` in a temporary worktree at the base commit and labels it `red`, `green` or `unrunnable` (exit 126 or 127, or a timeout). Fails only if one is `green`, that is, already passes. |
| `ccgm-verify-criteria run <spec> [--timeout S]` | The only receipt writer. Runs the commands of the launched spec copy, never the current spec file; an edited spec only changes the recorded hash. Runs them in a fresh detached worktree at HEAD and removes it afterwards, so nothing outside the commit reaches them. Writes each command's output to a log whose first line records the criterion, command, exit, timeout flag and cleared environment. Records the protected-path diff and any weakened tests. |
| `ccgm-verify-criteria baseline [--write-baseline] [--check NAME=CMD] [--json]` | The behaviour of `ccgm-verify-baseline`: record failing checks once, then gate on new failures only. |
| `ccgm-verify-receipt --unit <id> --base <sha> --spec <path> [--json]` | Exit 0 only when every check in "What the checker trusts" holds. A missing or empty `--base` or `--spec` exits 2 with a one-line usage error. |

Exit codes: 0 ok, 1 a check failed, 2 usage or setup error.

A missing command (exit 126 or 127) or a timed-out command yields `incomplete`, never `pass`. A `kind: judge` criterion with only a rubric stays `incomplete`, because this runner produces no judge verdicts.

## Criteria

A criterion passes when its command exits with `expect_exit`. A `kind: negative` criterion asserts that a forbidden thing is rejected: for example, a test that deleting another user's item fails with a specific non-zero exit. It runs like any other criterion, and it must be red on the base commit, because the guard it tests does not exist yet. A regression guard that already holds on base cannot be a criterion here, since `red-proof` would report it `green`.

## What `run` refuses

`run` exits 2 and writes no receipt in any of these cases:

- **Uncommitted changes.** Anything `git status --porcelain` lists.
- **Hidden index entries.** A tracked file flagged skip-worktree or assume-unchanged, as `git ls-files -v` shows. Either flag hides a local edit from `git status`.
- **Any untracked file, in any directory.** Ignored files count too, whether `.gitignore`, `.git/info/exclude` or a global excludes file hides them. Such a file, for example a root `unittest/__main__.py` that shadows the standard library, could change a result without a trace in git.

So `run` needs a clean tree: build output and installed dependencies (`dist/`, `node_modules/`, `.venv/` and the like) removed, and never committed. A project whose tests need installed dependencies inside the repo cannot use `run` yet. That is a known limit.

Before that check, `run` deletes untracked bytecode: every `__pycache__` directory, every `.pyc` file and the root `.pytest_cache`. It lists what it deleted in `removed_untracked`.

`run` also removes test-runner override variables from the commands' environment: `PYTEST_*`, `UNITTEST_*`, `JEST_*`, `VITEST_*`, `MOCHA_*`, `NODE_OPTIONS`, `NODE_PATH`, `PYTHONPATH`, `PYTHONSTARTUP`, `PYTHONINSPECT` and `PYTHONWARNINGS`. It records their names in `env_cleared`. It then sets `PYTHONDONTWRITEBYTECODE=1` and `PYTEST_ADDOPTS=-p no:cacheprovider`, recorded in `env_set`, so no run leaves bytecode or a pytest cache behind. A spec that needs one of the cleared variables sets it inside its own command, where the protected spec covers it.

## Test weakening

`run` and the checker both flag these changes between the base and HEAD:

- a deleted test file;
- an added skip, only or xfail form in a test file: `@pytest.mark.skip`, `pytestmark = pytest.mark.skip`, `@unittest.skip*`, `raise SkipTest`, `pytest.importorskip`, `self.skipTest`, a `skip` imported and then used as a decorator, `it.only`, `describe.skip`, `xit`, `t.Skip`, `#[ignore]`, and bats `skip`;
- any change, in any directory, to a file that can configure a test runner: `package.json`, `conftest.py`, every `.ini`, `.toml`, `.cfg` and `.conf` file, and any `*.config.*`, `.mocharc*`, `vitest.workspace*`, `karma.*` or `karma-*`, or `ava.*` file. The whole file counts, not one key or section, so an unrelated `package.json` or `.ini` edit is flagged too. List the file in `protected_paths` if the builder must not change it.

Test-file names, config names and protected paths match regardless of case, so `Conftest.py`, `PyTest.INI`, `Test_Foo.py` and a command's `-c Runner/A.yml` against a committed `runner/a.yml` all count on a case-insensitive filesystem.

A file the spec protects is reported in the protected diff instead.

A flagged change turns every `pass` into `fail`.

## What the checker trusts

`ccgm-verify-receipt` takes the criteria and protected paths from the file at `--spec` in the `--base` commit, never from the run folder. From `launch.json` it reads only `base_sha`, `spec_sha256` and `spec_path`, and each must agree with the anchors. It fails unless all of the following hold:

- The spec at `--spec` in `--base` exists, passes lint and names the unit being checked.
- The launch base equals `--base`, and the launch `spec_path` equals `--spec`.
- The spec at `--base` hashes to the launch `spec_sha256`.
- `--base` is an ancestor of HEAD.
- The receipt's `unit`, `base_sha`, `head_sha` and `spec_sha256` match the anchors, the launch record and HEAD.
- The protected diff and the weakening scan, recomputed from git, are empty.
- Every log hashes to its recorded `stdout_sha256`.
- For each criterion, the receipt says `pass` and the log header shows the launched command with an exit equal to `expect_exit`. The checker derives the result from the log and does not take the receipt's word for it.

Known limits:

- **The anchors are only as good as the orchestrator's record.** A builder can rewrite the whole run folder consistently: relaunch after weakening a test, change `base_sha`, or point `spec_path` at a copy of the spec. Each passes every check inside the folder and fails only on `--base` or `--spec`. That is why both are required, and the orchestrator has to record them at launch, not read them back from the folder.
- **The whole run folder can be forged.** Same-user code can write a log with a forged header and record its hash in the receipt. Hashing makes that deliberate rather than accidental. Only an out-of-band record, such as the orchestrator keeping the receipt's sha256, would close it.
- **Code under test can patch the test framework,** for example a committed shadow of `unittest` or a monkeypatched assertion. Such changes show in the diff, and a reviewer has to catch them.
- **The weakening scan reads lines of text.** It does not catch a loosened assertion or an early `return`.
- **`red-proof` runs in a fresh worktree without installed dependencies.** A project whose tests need them reads `red` or `unrunnable` for the wrong reason.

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

`python3 -m unittest discover modules/verify/tests` builds a fixture git repo in a temp directory per test. `test_forgery.py` holds one test per forgery found in review, and `test_quoted_paths.py` covers paths git would quote.
