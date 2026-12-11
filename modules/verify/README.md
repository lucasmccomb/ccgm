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
| `ccgm-verify-criteria lint <spec> [--json]` | Fails when a criterion has neither `verify` nor `rubric`, when no criterion is `kind: negative`, when `protected_paths` is empty, or on duplicate ids. The spec file itself is always protected. So is every file that the setup or a verify command names through `-c`, `-p`, `--config-file`, `--rootdir` or `--confcutdir`, including inside `sh -c '...'`. See "Flags that name files" below. Lint also checks `setup` and `allowed_dependencies` when present. `--json` lists the effective paths. A command or nested script that does not parse fails lint, and every later step treats it as a hard error, never as nothing to protect. Lint accepts a `setup` or `verify.cmd` only when it uses letters, digits, spaces, `_ . / = : , @ + % -` and quotes, joined by `&&`, `||`, `;` or `|`. It names the first character outside that set, such as `$`, `#`, `>`, `*` or a newline. It also refuses `eval`, `env -S` and a quoted word with whitespace (any `sh -c '...'` script). A segment may not start with a shell keyword or builtin such as `if`, `trap`, `source`, `export`, `time`, `cd`, `true` or `test`. `echo` and `exit` stay allowed, since neither runs another program. No word may set a variable (`A=1`), as a prefix or alone. After a `|`, only `grep`, `head`, `tail`, `wc`, `sort`, `uniq`, `cut`, `tr` and `cat` may run. `command` and `exec` are allowed only as a plain wrapper. A shell, `xargs` or interpreter (`node`, `python`, `perl`, `ruby`, `deno`, `bun`) may not read code from stdin. That rules out one after a `|`, a shell with `-s`, a script of `-`, `/dev/stdin` or `/dev/fd/*`, and one with nothing to run. Move such logic into a script under a protected path. It warns about each rubric-only criterion, because that criterion blocks the receipt until judge verdicts exist. |
| `ccgm-verify-criteria launch <spec> --unit <id>` | Records `base_sha` (HEAD, the test-author commit), `spec_sha256`, `spec_path` and a byte copy of the spec. The spec must be committed unchanged at HEAD. Refuses to overwrite an earlier launch. |
| `ccgm-verify-criteria red-proof <spec> --base <sha> [--json] [--timeout S]` | Runs the spec's `setup`, if any, then each `verify`, in a temporary worktree at the base commit. A failing setup exits 2. It labels each criterion `red`, `green` or `unrunnable` (exit 126 or 127, or a timeout). Fails only if one is `green`, that is, already passes. |
| `ccgm-verify-criteria run <spec> [--timeout S]` | The only receipt writer. Runs the commands of the launched spec copy, never the current spec file; an edited spec only changes the recorded hash. Runs the spec's `setup`, if any, then the criteria, in a fresh detached worktree at HEAD, and removes it afterwards. Untracked files and installed dependencies in the checkout never reach them. If setup fails, every criterion is `incomplete`. Writes each command's output, the setup's in `logs/setup.log`, to a log whose first line records the criterion, command, exit, timeout flag and cleared environment. Records the protected-path diff and any weakened tests. |
| `ccgm-verify-criteria baseline [--write-baseline] [--check NAME=CMD] [--json]` | The behaviour of `ccgm-verify-baseline`: record failing checks once, then gate on new failures only. |
| `ccgm-verify-receipt --unit <id> --base <sha> --spec <path> [--json]` | Exit 0 only when every check in "What the checker trusts" holds. A missing or empty `--base` or `--spec` exits 2 with a one-line usage error. |

Lint's command rules have a narrow job. The spec is read from the launch base and protected, so its author is trusted. These command rules do not defend against a hostile spec author. They exist so `spec_programs` can name every program a spec runs, which the lockfile check needs to reserve those names. A command lint cannot read is refused, not guessed at.

The lockfile rule is coarse on purpose, because lockfile metadata comes from the branch and is not trusted. A branch can forge `hasInstallScript`, `bin` or dependency edges. A package can also run install scripts or ship pytest plugins, `.pth` files or entry points that no lockfile shows. So every new or changed package, npm or Python, must be listed by name in `allowed_dependencies`. There is no reachability walk.

Exit codes: 0 ok, 1 a check failed, 2 usage or setup error.

A missing command (exit 126 or 127) or a timed-out command yields `incomplete`, never `pass`. A `kind: judge` criterion with only a rubric stays `incomplete`, because this runner produces no judge verdicts.

## Criteria

A criterion passes when its command exits with `expect_exit`. A `kind: negative` criterion asserts that a forbidden thing is rejected: for example, a test that deleting another user's item fails with a specific non-zero exit. It runs like any other criterion, and it must be red on the base commit, because the guard it tests does not exist yet. A regression guard that already holds on base cannot be a criterion here, since `red-proof` would report it `green`.

Two optional fields serve projects with installed dependencies:

- `setup`: a command that `run` and `red-proof` run in the fresh worktree before the criteria, such as `npm ci` or `uv sync --frozen`. A committed lockfile keeps it reproducible. Its output goes in `logs/setup.log`, hashed in the receipt, and the checker requires its exit to be 0.
- `allowed_dependencies`: the dependency names the branch may add or change, per `package.json` or `pyproject.toml`. See "Allowed dependencies" below.
- `allowed_lockfiles`: the lockfiles the branch may change to match those dependencies. See "Allowed lockfiles" below.

Both come from the spec at the launch base only. A branch that adds them to its own spec only changes the protected spec file.

### Allowed dependencies

`allowed_dependencies` maps a `package.json` or `pyproject.toml` path to the dependency names the branch may add or change there, for example `{"package.json": ["left-pad"]}`. Lint rejects any other file type, so no other config file can be allowed to change. The file is parsed at base and HEAD. Everything outside its dependency tables must be identical. Inside them, each added or changed entry must be a listed name with a valid value, and no entry may be removed.

- **Dependency tables.** In `package.json` these are `dependencies`, `devDependencies`, `peerDependencies` and `optionalDependencies`. In `pyproject.toml` they are `[project].dependencies`, `[project.optional-dependencies]` and `[tool.poetry.dependencies]`.
- **npm values.** A semver range, built from versions with `x` or `*`, `^`, `~`, comparison operators, `||` and hyphen ranges. Or a dist-tag matching `^[A-Za-z][A-Za-z0-9-]*$`, such as `latest` or `beta`. A tag has no dots or underscores, because npm reads `foo.tgz` as a local file. Paths, `file:`, `link:`, `workspace:`, git, URLs and `npm:` aliases never match.
- **Python values.** A PEP 508 name with plain extras and at least one version specifier. A direct reference (`name @ url`) never matches. A Poetry entry is a version constraint or a table with `version` and plain keys only, never `path`, `git` or `url`. Optional groups are matched by name, and the set of group names must not change. Two names that normalize alike in one table, at base or HEAD, make the change weakening.

A name that is not listed is weakening, so a new test-runner plugin needs the planner to list it. `run` also sets `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, so an installed pytest plugin loads only when a command names it with `-p`.

### Allowed lockfiles

A setup command such as `npm ci` or `uv sync` installs what a lockfile pins, so a lockfile change can swap the runner. Lockfiles are `package-lock.json`, `npm-shrinkwrap.json`, `yarn.lock`, `pnpm-lock.yaml`, `bun.lockb`, `bun.lock`, `poetry.lock`, `uv.lock`, `Pipfile.lock`, `requirements*.txt` and `constraints*.txt`, in any directory. A change to one is weakening unless the spec at the launch base lists its path in `allowed_lockfiles`.

A listed lockfile is parsed at base and HEAD, and whole entries are compared. npm entries are keyed by install path, such as `node_modules/is-odd/node_modules/is-number`. uv and Poetry records are keyed by name. Every field counts, including npm's `bin`, `os`, `cpu` and `optional` and uv and Poetry markers and dependency edges. The change must pass these rules:

- **Listed names.** An entry may be added or changed only when its name is in `allowed_dependencies`. This covers new transitive packages and nested copies too. A new or changed npm entry also needs an `integrity` hash.
- **Python packages.** In `uv.lock` and `poetry.lock`, a new or changed package must have an allowed name and install from wheels only. It may list no sdist, and its version must be PEP 440 public, with no `+local` part. Every file must be a `.whl` whose name starts with the package's escaped name and version, such as `typing_extensions-4.12.2-`. In uv, each wheel also needs a hash. Platform tags are not checked.
- **Removed entries.** Any entry except a runner may be removed, so an upgrade may drop a transitive package.
- **Runner subtrees.** No npm key may be added, removed or changed under a runner package, such as `node_modules/mocha/node_modules/ms`.
- **npm resolution changes.** Every requirer present at base and HEAD must load each name it requires from the same path. Node finds that path by taking the nearest `node_modules/<name>` going up. Requirers are the project root, workspace folders and installed packages, including runners, through all four dependency maps. Only an allowed package may load from a new path. The root may do so only for allowed names.
- **npm bin names.** A new or changed bin name must match `[A-Za-z0-9._-]+` and may not be `.` or `..`.
- **Reserved commands.** No new or changed entry may declare a bin a runner declares at base, even under an allowed name. The same holds for every program the spec's `setup` and `verify.cmd` commands run. A segment holding a launcher, such as `env`, `timeout`, `xargs`, `find`, `npx`, `uv`, `node`, `python` or a shell, reserves every word that is not an option. Names are compared case-insensitively. A fixed list is reserved even with no runner locked: `mocha`, `_mocha`, `jest`, `vitest`, `ava`, `karma`, `jasmine`, `pytest`, `py.test`, `tap`, `uvu`, `node`, `npm`, `npx`, `c8`, `nyc`, `ts-node`, `tsx` and `cross-env`.
- **Runners.** No test-runner entry may be added, changed or removed, even under an allowed name. That covers `jest`, `vitest`, `mocha`, `ava`, `karma`, `jasmine` and their `-*` plugins, `@jest/*`, `@vitest/*`, `*-jest`, `pytest`, `pytest-*`, `pluggy`, `nose` and `iniconfig`.
- **Registry.** Every package must come from the default registry. For npm, `version` must be plain semver, and `resolved` must be `https://registry.npmjs.org/<name>/-/<basename>-<version>.tgz` for that entry.
- **URLs.** Each `resolved` and wheel URL is parsed. A query, fragment, `%`, `..` or backslash refuses it, and scheme and host compare case-insensitively. For uv, `source` must be `https://pypi.org/simple` and file URLs must start with `https://files.pythonhosted.org/`. A `poetry.lock` entry may not have a `source` table.

Entries that are not registry packages are held still:

- **npm names.** A package's name is the part of its key after the last `node_modules/`. A different `name` field is an npm alias, which makes the file unreadable. Every `node_modules/` segment and dependency name must follow npm's name grammar: an optional `@scope/`, lowercase, no backslash, no leading `.` or `_`.
- **npm top-level keys.** Every top-level key except `packages` must match the base lockfile. That covers `name`, `lockfileVersion`, `requires` and v2's legacy `dependencies` section.
- **Links and workspaces.** npm `link` entries, npm keys outside `node_modules/`, and uv editable or virtual workspace members must match the base lockfile exactly.
- **The project entry.** npm's root `""` entry and uv's `"."` entry may change only in their dependency records, and only for allowed names. Records are read where the format puts them: npm's four dependency maps, key by key, and uv's dependency lists and `metadata.requires-dist` and `requires-dev`. Each record is compared field by field. Anything else in the entry must not change.

Only formats the standard library can read are parsed: npm lockfile versions 2 and 3 (`package-lock.json`, `npm-shrinkwrap.json`) with `json`, and `uv.lock` and `poetry.lock` with `tomllib`. A change to `yarn.lock`, `pnpm-lock.yaml`, `bun.lock`, `bun.lockb`, `Pipfile.lock`, `requirements*.txt` or `constraints*.txt` is always weakening. Lint refuses to list one of those in `allowed_lockfiles`, and a listed file that fails to parse is weakening. A lockfile must already exist at base, since a new one adds a project entry.

### Flags that name files

How lint reads a flag value depends on the program it belongs to:

- **A test runner** (`pytest`, `python -m pytest`, `jest`, `vitest`, `mocha`, `ava`, `karma`, also behind `npx`, `pnpm`, `yarn`, `uv run` and the like): a `-c`, `--config-file`, `--rootdir` or `--confcutdir` path must exist at HEAD, or lint and launch fail. A `-p` module protects its `.py` file and package directory and may be an installed plugin.
- **A shell** (`sh`, `bash`, `zsh`, `dash`, `ksh`): a `-c` value is protected as a path and parsed as a nested script; one with spaces or shell characters need not exist. Its other flags go to the script it runs and read as a runner's do.
- **Any other program** (`grep -c`, `cut -c`, `head -c`, `python -c`, `./wrap -c`): the value is protected as a path but need not exist. A `-c` value is also parsed as a nested script, since the program may hand it to a shell.
- **A shell anywhere in the command**, as in `find . -exec bash -ec '...'` or `bash -o posix +x -c '...'`: lint reads the shell's options. A `-` or `+` cluster holding `o` or `O` takes the next word as its argument, and a lone `-` or `--` ends the options. Any cluster holding `c` marks the next word that is not an option as the script. When the argument count is unclear, every later word counts as both a possible script and a path. That covers a `--long` option or a cluster joining `c` with `o`.

## What `run` refuses

`run` exits 2 and writes no receipt in any of these cases:

- **Uncommitted changes to tracked files.** Anything `git status --porcelain --untracked-files=no` lists. Untracked and ignored files, such as `node_modules/` or `.venv/`, are fine: the fresh worktree never sees them. Nor does it see an edit hidden by a skip-worktree or assume-unchanged flag.
- **A checkout that does not match the commit.** After checking out the fresh worktree, `run` requires an empty `git status` and a quiet `git diff <rev>`. It also hashes every file's raw bytes against its blob. An `eol`, `text`, `working-tree-encoding` or `ident` attribute that changes the checked-out bytes is refused, even where status and diff stay quiet. Git runs with `core.autocrlf=false` and `core.eol=lf`.
- **A filter.** Either of two checks refuses. `git config --includes` shows a `filter.<name>.smudge`, `.clean` or `.process` key in any config the kit's git calls can see. Or `git check-attr filter` reports a filter for any file at HEAD, from a `.gitattributes` at any depth, `.git/info/attributes` or a macro. A smudge filter would rewrite the fresh worktree on checkout. `red-proof` refuses the same way at the base.

Every git call the kit makes, the worktree checkout included, runs under a clean config environment. That means `GIT_CONFIG_GLOBAL=/dev/null` and `GIT_CONFIG_NOSYSTEM=1`, no `GIT_CONFIG_COUNT` or `GIT_CONFIG_PARAMETERS`, and `core.attributesFile=/dev/null`. It also uses `--no-replace-objects`, `GIT_NO_REPLACE_OBJECTS=1` and `core.hooksPath=/dev/null`.

Sparse checkout is off: `core.sparseCheckout=false`, `core.sparseCheckoutCone=false` and `index.sparse=false`, so the fresh worktree holds every file. Every diff runs with `--no-ext-diff`, `--no-textconv`, `--no-color` and `--text`. Local state cannot change what runs or what the weakening scan sees. That covers replace refs, hooks, sparse patterns and attribute files outside the repo. It also covers external diff programs, textconv drivers, color, `-diff` and `diff.<driver>.binary`.

`run` also removes variables that change what a runner selects or loads from the environment of the setup and the criteria: `PYTEST_*` (`PYTEST_PLUGINS` included), `UNITTEST_*`, `JEST_*`, `VITEST_*`, `MOCHA_*`, `NODE_OPTIONS`, `NODE_PATH`, `PYTHONPATH`, `PYTHONSTARTUP`, `PYTHONINSPECT`, `PYTHONWARNINGS`, `PYTHONUSERBASE`, `PYTHONHOME`, `PYTHONPYCACHEPREFIX`, `PYTHONEXECUTABLE`, `BASH_ENV` and `ENV`. It records their names in `env_cleared`.

It then sets `PYTHONNOUSERSITE=1`, so a `.pth` file in the user's own site directory does not load. It also sets `PYTHONSAFEPATH=1`, so `python -m` does not put the working directory first on `sys.path`. The rest are `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, `PYTHONDONTWRITEBYTECODE=1` and `PYTEST_ADDOPTS=-p no:cacheprovider`. These are recorded in `env_set`. A spec that needs one of the cleared variables sets it inside its own command, where the protected spec covers it.

## Test weakening

`run` and the checker both flag these changes between the base and HEAD:

- a deleted test file;
- an added skip, only or xfail form in a test file: `@pytest.mark.skip`, `pytestmark = pytest.mark.skip`, `@unittest.skip*`, `raise SkipTest`, `pytest.importorskip`, `self.skipTest`, a `skip` imported and then used as a decorator, `it.only`, `describe.skip`, `xit`, `t.Skip`, `#[ignore]`, and bats `skip`;
- any change, in any directory, to a file that can configure a test runner: `package.json`, `conftest.py`, every `.ini`, `.toml`, `.cfg` and `.conf` file, and any `*.config.*`, `.mocharc*`, `vitest.workspace*`, `karma.*` or `karma-*`, or `ava.*` file. The whole file counts, not one key or section, so an unrelated `package.json` or `.ini` edit is flagged too. To let the builder add a dependency, name it in `allowed_dependencies`. To forbid any change, list the file in `protected_paths`.
- any change to a `.gitattributes` file, at any depth;
- any change to a lockfile, unless "Allowed lockfiles" above allows it;
- an added or changed file that can shadow a runner or run at its startup. A root entry matches when the part of its name before the first dot names a runner, whatever the extension: `pytest.py`, `pytest.cpython-312-darwin.so`, `pytest.pyd`, `pytest/`, `_pytest/`, `jest.js`, `mocha/`. In any directory, so do `sitecustomize.py`, `usercustomize.py`, `*.pth`, `.npmrc`, `.yarnrc*`, `.pnpmfile.cjs`, `.pnp.cjs`, `.pnp.js`, `.pnp.loader.mjs`, `.pnp.data.json`, `bunfig.toml` and `.bunfig.toml`. So does anything under `node_modules/` or `.yarn/`.

Test-file names, config names and protected paths match regardless of case, so `Conftest.py`, `PyTest.INI`, `Test_Foo.py` and a command's `-c Runner/A.yml` against a committed `runner/a.yml` all count on a case-insensitive filesystem.

A file the spec protects is reported in the protected diff instead.

A flagged change turns every `pass` into `fail`.

## What the checker trusts

`ccgm-verify-receipt` takes the criteria, protected paths, `setup` and `allowed_dependencies` from the file at `--spec` in the `--base` commit, never from the run folder. From `launch.json` it reads only `base_sha`, `spec_sha256` and `spec_path`, and each must agree with the anchors. It fails unless all of the following hold:

- The spec at `--spec` in `--base` exists, passes lint and names the unit being checked.
- The launch base equals `--base`, and the launch `spec_path` equals `--spec`.
- The spec at `--base` hashes to the launch `spec_sha256`.
- `--base` is an ancestor of HEAD.
- The receipt's `unit`, `base_sha`, `head_sha` and `spec_sha256` match the anchors, the launch record and HEAD.
- The protected diff and the weakening scan, recomputed from git, are empty.
- Every log hashes to its recorded `stdout_sha256`.
- With a `setup`, `logs/setup.log` hashes to the receipt's setup entry and its header shows the spec's setup command with exit 0.
- For each criterion, the receipt says `pass` and the log header shows the launched command with an exit equal to `expect_exit`. The checker derives the result from the log and does not take the receipt's word for it.

Known limits:

- **The anchors are only as good as the orchestrator's record.** A builder can rewrite the whole run folder consistently: relaunch after weakening a test, change `base_sha`, or point `spec_path` at a copy of the spec. Each passes every check inside the folder and fails only on `--base` or `--spec`. That is why both are required, and the orchestrator has to record them at launch, not read them back from the folder.
- **The whole run folder can be forged.** Same-user code can write a log with a forged header and record its hash in the receipt. Hashing makes that deliberate rather than accidental. Only an out-of-band record, such as the orchestrator keeping the receipt's sha256, would close it.
- **Code under test can patch the test framework,** for example a committed shadow of `unittest` or a monkeypatched assertion. Such changes show in the diff, and a reviewer has to catch them.
- **The weakening scan reads lines of text.** It does not catch a loosened assertion or an early `return`.
- **`PATH` is kept.** The verifier's own `PATH` picks the `python3` or `node` the commands run. It belongs to whoever starts `run`, not to the branch.
- **A project without a `setup` gets no dependencies.** The fresh worktree holds only the commit, so `npm test` without `npm ci` first reads `unrunnable` or `fail`.

## Run folder

`${CCGM_HOME:-~/.claude}/verify/runs/<unit>/` holds `launch.json`, `spec.json`, `receipt.json`, `logs/<index>.log` and, with a setup, `logs/setup.log`. Nothing in it is committed, so a receipt never has to name its own commit.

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
