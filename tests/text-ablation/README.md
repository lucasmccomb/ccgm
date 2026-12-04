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

## Order of a scored run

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

## Addendum 1 in the harness

- `score` marks a task at ceiling when every arm's median on it is 9.0 or more, and computes S(arm) over the other tasks. If every task is at ceiling, S uses all of them. The scorecard's Ceiling table and the line under it name the excluded tasks.
- `audit` lists every path under `/tmp` (or `/private/tmp`) outside the run's sandbox that the run created or wrote. Writes come from Write and Edit calls, redirect targets, `mkdir` (with `-p` parents), `touch`, `tee`, `cp`/`mv`/`ln` destinations, and `git worktree add` or `git clone` directories. A read of, or `cd` into, such a path the run had not created first makes the run invalid (`shared-tmp read: <path>`). The bare `/tmp` directory, `rm` targets and Claude Code's own task-output directory for the run's work tree do not count. Quoted text, heredoc bodies and `NAME=value` words are data, not file access.

## Choices the pre-registration leaves open

- Arm session flags: `--setting-sources user,project,local --strict-mcp-config --no-session-persistence --dangerously-skip-permissions`. The canary shows this set loads the project `CLAUDE.md` and the user-level rules.
- Markdown under the config's `lib/`, `eval/` and `evals/` is prompt data that installed scripts send to the API. Every arm keeps it, and the canary shows no session sees it.
- Top-level config markdown (`CLAUDE.md`, `preamble/`, reference docs) counts as instruction text: arm A keeps it, B and C drop it.
- A module on the live list that the ref does not contain is skipped and named in `build.json`.
- The patch excludes `.git`, `__pycache__` and `.pytest_cache`.
- The judge sees the task prompt next to the blinded diff, because criteria 1 and 2 grade against the issue.
