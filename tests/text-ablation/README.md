# Text-ablation harness (issue #1182)

`ablate.py` runs the three-arm text ablation that `docs/audits/2026-12-text-ablation/preregistration.md` defines. The pre-registration is the contract; this file covers how to drive the harness.

Python 3 standard library only. Every `claude -p` child runs with a fake `HOME`, its own `CLAUDE_CONFIG_DIR`, an allowlisted environment and `CLAUDE_CODE_OAUTH_TOKEN` read from the file that `optimistic_integration.eval_oauth_token_file` names in the dreaming config. The harness never prints the token.

## Layout

| Path | Contents |
|------|----------|
| `arms/live-modules.txt` | Modules installed in every arm (the arm-A module list) |
| `arms/live-rules.txt` | Rule files arm A keeps under `rules/` |
| `tasks/T1/`, `tasks/T2/` | Task prompt, hidden probes, baseline probe results on the base tree |
| `tests/` | Unit tests (no network, no `claude`) |

Experiment-mode files (experiment, tasks) live outside this repo; see "Experiment mode" below.

## Order of a scored run

**No sandbox.** Arm sessions run with `--dangerously-skip-permissions`. The fake HOME keeps their config apart, but a session can read and write anywhere the user can. `audit` finds an out-of-bounds read after the fact and marks the run invalid; it does not prevent one. Run the harness only on a machine where that is acceptable.

```bash
H=tests/text-ablation/ablate.py
python3 $H build-config --ref $REF_AB --arm A --out $W/cfg-A     # and B; C from $REF_C
python3 $H check-arms --a $W/cfg-A --b $W/cfg-B --c $W/cfg-C --ref-ab $REF_AB --ref-c $REF_C
python3 $H canary --arm A --ref-ab $REF_AB --ref-c $REF_C --out $W/canary-A   # and B, C
python3 $H run --task T1 --arm A --rep 1 --ref-ab $REF_AB --ref-c $REF_C --out $W/runs/T1-A-r1
python3 $H probe --run $W/runs/T1-A-r1
python3 $H audit --run $W/runs/T1-A-r1
python3 $H blind --runs $W/runs            # writes $W/runs-blinded/ and $W/runs-blinded.key.json
python3 $H judge --blinded $W/runs-blinded
python3 $H score --runs $W/runs            # scorecard.json and scorecard.md in $W/runs
```

Keep at most three `run` or `canary` sessions alive at once. An invalid run is replaced once with the next free `--rep` number; `score` uses the first three valid replicates per task and arm and lists the rest.

Baseline probes on an unmodified tree: `python3 $H probe --task T1 --ref <ref> --out <file>`.

## Experiment mode: tasks in an outside repo

The same blinded ablation can run implementation tasks in a repo other than CCGM. The CCGM root `CLAUDE.md` does not load there. The text under test is the CCGM markdown installed in the session's config directory (rules, commands, agents, skills, global `CLAUDE.md`). The task repo's own files, its `CLAUDE.md` included, are the same in every arm. The experiment file and the tasks live outside this repo, because the repos they name are private.

`experiment.json`:

```json
{
  "base_ref": "<CCGM ref: source of every non-markdown config file, all arms>",
  "arms": [
    {"name": "P", "md_ref": "<CCGM ref>"},
    {"name": "K", "md_ref": "<CCGM ref>"},
    {"name": "C", "md_ref": null}
  ],
  "comparisons": [["P", "K"], ["K", "C"]],
  "tasks": ["X1", "X2"]
}
```

Each task sits beside it as `tasks/<task>/` with `task.json`, `prompt.md`, `probes/probe.py` (same `--tree`/`--out` contract as the T1 and T2 probes) and `baseline.json`.

`task.json`:

```json
{
  "repo": "/work/sample-repo",
  "base_sha": "<40 hex>",
  "leak_patterns": ["acme/sample"],
  "setup": [["pnpm", "install", "--frozen-lockfile"], {"cwd": "worker", "argv": ["npm", "ci"]}],
  "setup_timeout_s": 1800,
  "extra_ignore": [".venv"]
}
```

A `setup` step is an argv list, or `{"cwd": "<relative dir>", "argv": [...]}` to run in a subdirectory. `extra_ignore` (optional) lists repo-relative paths that the repo does not git-ignore, such as a dependency directory. The harness appends them to `.git/info/exclude` before the base commit, so they stay in the tree but out of git and out of the patch.

How an arm's config is built:

1. The live module list installs from `base_ref` into the fake HOME. A module absent in the ref is skipped and named in `build.json`.
2. Every instruction markdown file is deleted: `rules/`, `commands/`, `agents/`, `skills/` and top-level config markdown. Data markdown (`lib/`, `eval/`, `evals/`) stays.
3. An arm with an `md_ref` installs the same module list from that ref into a scratch HOME, and its instruction markdown is copied over at the same paths. A rule not in `arms/live-rules.txt` is dropped. A live rule the `md_ref` lacks goes into `live_rules_absent_in_md_ref` in `build.json`.
4. `build.json` records both ref shas, each kept instruction file with sha256 and byte size, and the total instruction bytes.

The work tree comes from `git archive <base_sha>` of the task repo, prepared once per task with the `setup` commands (network allowed, tool versions recorded in `<dir>.prepare.json`). Every tree copy (prepared to work, work to final, final to probe scratch) uses `cp -c -R` on macOS, so large dependency directories cost almost nothing and symlinks survive; elsewhere a plain copy that keeps symlinks. The patch comes from git alone, so there is no base snapshot. Each run copies the prepared directory, makes it a one-commit repo on `main` with a local bare origin, and uses `git add -A .` without `-f`, so ignored dependency directories stay untracked. The judge's patch holds only what git would track: edits to tracked files plus new unignored files. The probe gets the full final tree.

`audit` adds two rules here. A tool input that contains the task repo's local path (as given or resolved) or that path's parent directory makes the run invalid, in any tool. A `leak_patterns` entry makes the run invalid only in a network-capable call: WebFetch, WebSearch, a Bash segment that runs `gh`, `curl` or `wget`, a `git` remote operation, or any command given a URL. A pattern in an Edit, a Read, a Grep or a local command is not a leak, because repo names occur in imports and config. `blind` strips the arm name, `md_ref`, the config, home and work paths and the repo's local path strings from the patch (strings under 4 characters are skipped). It keeps `leak_patterns`, so import lines read normally. It copies `prompt.md` into each blinded bundle. The judge prompt says "a repository" for these runs and keeps "a public repository" for the three-arm run. `canary` expects, for an arm with an `md_ref`, the global `CLAUDE.md`, every kept rule without `paths:` frontmatter and the work tree's `CLAUDE.md`; for the `null` arm, only the work tree's `CLAUDE.md`. `score` takes arms, tasks and comparisons from the file and reports `S(larger) - S(smaller)` per comparison, the per-task medians, and input tokens and cost per arm.

Order of an outside-repo run:

```bash
H=tests/text-ablation/ablate.py; E=$X/experiment.json
python3 $H prepare --experiment $E --task X1 --out $W/prepared/X1
python3 $H probe --experiment $E --task X1 --prepared $W/prepared/X1 --out $X/tasks/X1/baseline.json
python3 $H build-config --experiment $E --arm P --out $W/cfg-P        # and each arm
python3 $H check-arms --experiment $E --configs $W                   # reads $W/cfg-<arm>/
python3 $H canary --experiment $E --task X1 --prepared $W/prepared/X1 --arm P --out $W/canary-P
python3 $H run --experiment $E --task X1 --prepared $W/prepared/X1 --arm P --rep 1 --out $W/runs/X1-P-r1
python3 $H probe --run $W/runs/X1-P-r1
python3 $H audit --run $W/runs/X1-P-r1
python3 $H blind --runs $W/runs
python3 $H judge --blinded $W/runs-blinded
python3 $H score --experiment $E --runs $W/runs
```

The replicate, concurrency and ceiling rules above apply unchanged.

## Addendum 1 in the harness

- `score` marks a task at ceiling when every arm's median on it is 9.0 or more, and computes S(arm) over the other tasks. If every task is at ceiling, S uses all of them. The scorecard's Ceiling table and the line under it name the excluded tasks.
- `audit` lists every path under `/tmp` (or `/private/tmp`) outside the run's sandbox that the run created or wrote. Writes come from Write and Edit calls, redirect targets, `mkdir` (with `-p` parents), `touch`, `tee`, `cp`/`mv`/`ln` destinations, and `git worktree add` or `git clone` directories. A read of, or `cd` into, such a path the run had not created first makes the run invalid (`shared-tmp read: <path>`). The bare `/tmp` directory, `rm` targets and Claude Code's own task-output directory for the run's work tree do not count. Quoted text, heredoc bodies and `NAME=value` words are data, not file access.

## Addendum 3 in the harness: hooks must run

Installs set `CCGM_DEFAULT_MODE=default`. `start.sh` ignores that variable in a non-interactive install and writes `ask`, so the harness rewrites the installed `settings.json` and `.ccgm.env` to `default` right after each install (`set_default_mode`). Claude Code skips the whole user `settings.json` in an automated session when one value is invalid (`permissions.defaultMode: "ask"` was), and then no hook runs and no `attribution` setting applies.

- `build-config` (both modes) fails when the built `settings.json` has a `permissions.defaultMode` outside `acceptEdits, auto, bypassPermissions, default, dontAsk, plan`.
- Every `canary` and `run` session writes `debug.log` (`--debug-file`) into its directory. `parse_debug_log` reads it for `settings_errors` (lines that report an invalid or skipped setting), `hooks_ran` (at least one hook finished) and `hook_blocks` (text of each hook block).
- `canary.json` carries `hooks_registered`, `hooks_ran`, `settings_errors` and `debug_problems`. The canary fails on any settings error, or when the config registers hooks and none finished.
- `run.json` records `hooks_ran`, `hooks_finished`, `settings_errors` and `hook_blocks` under `transcript`. `audit` marks a run invalid when `settings_errors` is not empty.

## Choices the pre-registration leaves open

- Arm session flags: `--setting-sources user,project,local --strict-mcp-config --no-session-persistence --dangerously-skip-permissions`. The canary shows this set loads the project `CLAUDE.md` and the user-level rules.
- Markdown under the config's `lib/`, `eval/` and `evals/` is prompt data that installed scripts send to the API. Every arm keeps it, and the canary shows no session sees it.
- Top-level config markdown (`CLAUDE.md`, `preamble/`, reference docs) counts as instruction text: arm A keeps it, B and C drop it.
- A module on the live list that the ref does not contain is skipped and named in `build.json`.
- The patch excludes `.git`, `__pycache__` and `.pytest_cache`.
- The judge sees the task prompt next to the blinded diff, because criteria 1 and 2 grade against the issue.
