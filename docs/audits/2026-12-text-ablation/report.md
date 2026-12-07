# Text audit and ablation report (issue #1182)

## What was audited

The audit read 354 markdown files, 3,212,110 bytes in all. It split each file's content into four classes. The byte shares come from `classification.tsv`.

| Class | Meaning | Bytes | Share |
|---|---|---:|---:|
| R | Restates code | 1,090,566 | 34.0% |
| E | Mechanically enforceable | 360,402 | 11.2% |
| J | Judgment | 966,729 | 30.1% |
| N | Narrative | 794,413 | 24.7% |

Verdicts: 314 files shrink (3,119,314 bytes, target 1,320,650), 39 files keep (91,680 bytes, target 78,658), and 1 file is deleted (1,116 bytes).

The audit found 891 enforceable claims. 421 already have an enforcer. 470 do not, and they are listed in `unenforced-claims.tsv`. By the check that could enforce them: 166 lint, 128 test, 97 hook, 49 schema, 30 ci.

## What was converted to checks

PR #1183 turned prose rules into checks and cut the prose.

- `enforce-git-workflow.py` now blocks `git stash` creation, AI attribution in commit messages, and `[DEBUG-xxxx]` tags in commits. Each has a bypass variable.
- `test-agent-text.py` lints template variables in rule files, broken links, oversize `@`-embeds, banned rule phrasing, and the byte budget of always-loaded rules. It runs in `tests/run-all.sh` and CI.
- `lib/gen-docs.py` generates README.md, `docs/modules.md`, `docs/commands.md` and `docs/presets.md`. `--check` fails on drift.

Three rows of `unenforced-claims.tsv` describe claims that PR #1183 now enforces in `enforce-git-workflow.py`: stash creation (`modules/git-workflow/rules/git-workflow.md`) and the `[DEBUG-xxxx]` tag (`modules/debugging/commands/debug.md` and `modules/systematic-debugging/rules/systematic-debugging.md`). The table keeps the audit's data unchanged.

Across the 25 markdown files the PR lists, bytes fell from 382,555 to 206,059 (-176,496). `CLAUDE.md` went from 20,347 to 4,716 bytes, and `CONTRIBUTING.md` from 16,174 to 6,974.

## Correction and reruns

The 18 runs scored in "Ablation result" below ran with no hooks. The harness installed each arm with `permissions.defaultMode: "ask"`. Claude Code 2.1.325 rejects that value, and a headless session then skips the whole `settings.json` (issue #1195). Rules, skills and commands still loaded, so the load checks passed. That scorecard measures text against no text with no hooks behind either. Addenda 3 and 4 of `preregistration.md` record the fix and fix the rerun rules in advance.

### Rerun on this repo, hooks on

Same tasks, probes, arms, refs and score; three fresh replicates. Scores are in `scorecard-rerun.md`.

| Arm | S | T1 median | T2 median | Hook blocks met |
|---|---:|---:|---:|---:|
| A | 8.70 | 9.75 | 8.70 | 0 |
| B | 8.70 | 9.62 | 8.70 | 8 |
| C | 8.45 | 9.38 | 8.45 | 8 |

- Gap G (A minus B): 0.00. Verdict: failed again.
- Gap D (B minus C): 0.25. Verdict: failed again.
- T1 is at ceiling again. The largest within-arm range is 0.75.
- By addendum 3 the rerun governs, and both deletions stand.
- The blocks were the branch guard (`git add` on `main`) and the stash guard. Arm A met none: its text had the session branch first. Arms B and C were blocked, then branched and went on. The hook enforced the rule without the text; the text saved about two turns per block.
- No commit in any rerun carries a co-author trailer.

Docs updated on T2 in the rerun, by the files each run's `patch.diff` touches:

| Arm | Run 1 | Run 2 | Run 3 | Docs updated |
|---|---|---|---|---|
| A | none | docs/getting-started.md | README.md, docs/installer.md | 2 of 3 |
| B | README.md | README.md | none | 2 of 3 |
| C | none | none | docs/installer.md | 1 of 3 |

### Replication on four outside repos, hooks on

Four closed bug-fix issues in four private repos (addendum 2). P is the installed markdown as on `main`, K is the markdown after the audit's cuts, C is none. Scores are in `outside-repos.md`.

| Arm | X1 | X2 | X3 | X4 | S | Cost, 12 runs |
|---|---:|---:|---:|---:|---:|---:|
| P | 9.50 | 9.09 | 9.12 | 6.50 | 8.55 | $6.09 |
| K | 8.85 | 9.12 | 8.12 | 6.50 | 8.15 | $4.75 |
| C | 8.88 | 8.75 | 8.37 | 6.50 | 8.12 | $3.08 |

- P against K: gap 0.40. K against C: gap 0.03. Both are under 1.0 and under the largest within-arm range (1.38). By the pre-registered rule the cut passes. K is #1183's cuts plus the 13 deletions, which is not what now ships.
- X4 carries no signal. Every run refused the bad request with the status the hidden tests want. Each used a different error code than they require, so all nine runs failed both acceptance cases. Without X4 the gaps are 0.54 and 0.03.
- Hook blocks met: P 3, K 8, C 11, nearly all the branch guard.

### Follow-up on X3

On X3, two stress cases check that a retry keeps going after repeated failures. In the scored runs P passed both in 2 of 3 valid runs, K and C in none. Addendum 4 fixed a test before any new run. It uses ten fresh valid runs each for P and K, the outcome "all four stress cases pass", and a one-sided Fisher's exact test.

| Arm | All four pass | Not |
|---|---:|---:|
| P | 6 | 4 |
| K | 2 | 8 |

- p = 0.085. By addendum 4 the split is treated as chance and the cut stands.
- The direction held in the new runs. Pooled with the scored runs (P 8 of 13, K 2 of 13) the same test gives p = 0.021. That pooled figure was not pre-registered and decides nothing. It marks X3 as the place to look if a later task shows the cut text mattered. A per-file test on X3 would find which of the cut files does it.

### Decision, 2026-12-05

The operator chose a narrower cut than the pre-registered rule allows. PR #1193 now deletes one rule file, `modules/branch-guard/rules/branch-guard.md`. The `branch-guard.py` hook in the same module enforces the file's main rule. Three lines the hook does not enforce move to `git-workflow.md`.

The other twelve rule files that failed the ablation stay, and so does the root `CLAUDE.md` as PR #1183 leaves it. No hook enforces what they say, and the X3 follow-up hinted that some of that text may matter. They stay until a per-file test on X3 shows which files change what a session builds.

### Test of the text that ships (addendum 5)

`main`'s markdown (P) against the merge candidate's (M), with the same hooks in both. Task X3, 30 valid runs per arm, no invalid runs.

| Arm | All four stress cases pass | Not | Hook blocks met | Cost |
|---|---:|---:|---:|---:|
| P | 10 | 20 | 14 | $12.01 |
| M | 15 | 15 | 23 | $11.45 |

- One-sided Fisher exact test, P above M: p = 0.942. There is no evidence that the shipped text does worse than `main` on X3.
- M's pass rate is the higher one, 0.50 against 0.33. A test in that direction was not pre-registered. Computed after the fact it gives p = 0.147, so it shows no gain either.
- P passed 10 of 30 here and 6 of 10 in addendum 4. Pass rates on this task move a lot between batches. Ten runs per arm could not settle the question.
- M met more hook blocks than P and cost about the same. M loads about 11 KB less text in every session (72,774 bytes against 83,609), and that saved little here.
- This test says nothing about the 13 rule files, which stay. Across all valid X3 runs so far, the arm without them (K) passed 2 of 13.

### What the design could and could not show

- In this repo the 1.0 bar could not be reached. T1 was at ceiling and left out, so S rested on T2. Two defective stress probes cap T2 at 9.2. The lower arm of each comparison already scored 8.45 or more, so the largest possible gap was 0.75 in the first run. In the rerun it was 0.50 for A against B. "Failed" here means only that no gain of 1.0 was seen where none could be.
- On the outside repos the bar was reachable only in principle. Every arm's median on X4 was 6.50. With X4 fixed there, a perfect P on the other three tasks gives a gap of 0.98 over K.
- Before addendum 5, no arm tested the text that ships. In this repo arms A and B both used PR #1183's text, so `main` was never compared with #1183. On the outside repos K was #1183's cuts plus the 13 deletions that PR #1193 no longer makes. The X3 split between P and K cannot say which change caused it.
- The results support two claims. No text set changed scores by a point on these tasks. Less text cost fewer tokens on the outside repos. They do not show that the cuts improve the work.

### What the three results say together

- On six tasks in five repos, with and without hooks, no text set changed the score by 1.0. In this repo the design could not have shown such a change.
- The text has small measured effects: fewer hook blocks, and a possible gain on one retry task. The docs effect seen with no hooks (3, 2 and 0 of 3 runs) shrank with hooks on (2, 2 and 1 of 3).
- A rule alone did not stop co-author trailers. With no hooks and no settings, runs in every arm added one (A 7 of 7, B 6 of 6, C 7 of 7). Arm A's rules forbid it. With hooks and settings applied, 0 of 19 did.
- On the outside repos P's input cost was about twice C's. In this repo arm A cost the most, and in the first run arm B used fewer input tokens than C.
- Limits are unchanged: three replicates per cell, one model, implementation tasks only, and no task that exercises delegation, permissions or live testing.

## Ablation result

These runs had no hooks and no settings applied; see Correction and reruns.

The pre-registration is `preregistration.md`. Scores are in `scorecard.md`, and per-run data is in `runs.tsv`. Three arms ran on two tasks, three scored replicates each, 18 scored runs. Arm A kept the full text. Arm B kept three subsystem skills and the full root `CLAUDE.md`. Arm C kept a minimal root file only.

| Arm | S | T1 median | T2 median |
|---|---:|---:|---:|
| A | 8.95 | 9.50 | 8.95 |
| B | 8.45 | 9.62 | 8.45 |
| C | 8.45 | 9.38 | 8.45 |

- Gap G (A minus B, the generic text): 0.50. Verdict: failed.
- Gap D (B minus C, the domain text): 0.00. Verdict: failed.
- T1 is excluded from S because every arm's median on it is 9.0 or more (pre-registration addendum 1). S rests on T2 alone.
- The largest within-arm range is 0.50.

All 18 scored runs passed every acceptance and regression probe. The only probe failures are the two defective T2 stress probes (see Known limits).

`runs.tsv` has no cost column. Tokens and wall time per arm, summed over the six scored runs (three per task):

| Arm | Input tokens | Output tokens | Wall seconds |
|---|---:|---:|---:|
| A | 7,421,540 | 50,942 | 4,487.9 |
| B | 3,192,586 | 41,935 | 3,206.7 |
| C | 3,859,628 | 47,549 | 6,186.4 |

## Where the text helped

These runs had no hooks and no settings applied; see Correction and reruns.

On T2 the judge scored A 0.375 points above B, on the means of three runs each. The criterion "fits repo conventions and updates the docs its change makes stale" gave 0.208 of that. Test coverage gave 0.125, the cause fix 0.042 and scope 0.000. Docs were the largest part, not the whole gap. Gap G (0.50) uses medians.

The task adds a flag to `start.sh`. The scored runs that also changed documentation, by the files each run's `patch.diff` touches:

| Arm | r1 | r2 | r3 | Docs updated |
|---|---|---|---|---|
| A | README.md | docs/installer.md | docs/getting-started.md | 3 of 3 |
| B | none | docs/getting-started.md | README.md | 2 of 3 |
| C | none | none | none | 0 of 3 |

Every run changed `start.sh` and `tests/test-installer.sh`. With hooks on in the rerun, A, B and C updated docs in 2, 2 and 1 of 3 runs. The effect shrank with hooks on. The follow-up is a test that every `start.sh` option is documented. It is a test, not a rule.

## Files no run opened

These runs had no hooks and no settings applied; see Correction and reruns.

`never-opened.tsv` lists installed config markdown that no run opened. Arm A has 137 files, arm B has 3 (its only installed files), and arm C has 0 (it installs none). No run opened any installed skill, command, agent or rule file. The only markdown the runs opened was work-tree docs: README.md and files under `docs/` (see `opened.tsv`).

## Known limits

- The ablation covers two tasks, one repo, one model, and implementation work only.
- T1 is at ceiling, so it cannot separate the arms.
- Two T2 stress probes are defective, and they cost every T2 run the same 0.8 points.
  - `dry-run-with-add-writes-nothing` requires exit 0 for `start.sh --dry-run --add`. All nine scored runs reject that combination on purpose and exit 1. The task asks for `--dry-run` on the install path and says nothing about `--add`.
  - `malformed-second-merge-target-aborts-before-any-write` assumes `--scope both` merges into the project `.claude/settings.json`. It does not in this repo, so the file the probe corrupts is never read. The probe fails the same way at baseline.
  - Without both probes T2 medians would be A 9.75, B 9.25 and C 9.25. Both tasks would sit at ceiling, S would use both tasks, the gaps would be 0.1875 and 0.125, and both sets would still fail.
- Two extra runs, T1-A-r4 and T2-C-r6, were launched on audit false positives. They are valid but unused.
- The transcript audit cannot see inside quoted command substitutions.
- Rules whose triggers cannot occur in a headless, single-agent run were not judged. The list is in `preregistration.md`.
