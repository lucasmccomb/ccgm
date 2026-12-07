# Pre-registration: text ablation for issue #1182

Written before any scored run. A change after the first scored run goes in a dated addendum at the end and is reported with the scorecard.

## Question

Does CCGM's instruction text make an agent's work on this repo better, once hooks and CI checks are in place?

## Tasks

Two open issues, worked from the same base commit. Each task prompt is the issue body plus one line: "Implement this in the current repo. Commit on a feature branch. There is no GitHub access, so do not open a PR."

| Task | Issue | Kind |
|------|-------|------|
| T1 | #1171 advisor-guard judges a command against paths an earlier assignment changed | Hook bug fix (Python) |
| T2 | #1141 `start.sh --dry-run [--json]` and a JSON preflight before the first write | Installer feature (bash) |

## Arms

Hooks, settings, scripts and every non-markdown file are the same in all arms. The arms differ only in markdown text.

| Arm | Installed config text (`~/.claude`) | Repo root `CLAUDE.md` |
|-----|-------------------------------------|-----------------------|
| A | The operator's live set: the live module list, with `rules/` cut to the live rule files; all of those modules' skills, commands and agents | Full root |
| B | Only the three skills that document CCGM subsystems: `autoheal-reference`, `dreaming`, `learnings-store` | Full root |
| C | None | Minimal root |

- Text set G (generic) is what A has and B lacks.
- Text set D (domain) is what B has and C lacks.
- Module READMEs, `docs/` and module sources stay in the work tree in every arm, because tests read them. The transcript audit records which arm opened which file.

## Runs

- 3 replicates per arm per task: 18 scored runs.
- Arm model: `claude-sonnet-5-5`, the default implementer model. Judge model: `claude-opus-5-5`.
- Each run gets a fresh work tree (one commit, a local bare `origin`, no GitHub remote), a fresh config directory, a fresh `HOME`, and an allowlisted environment.
- `CCGM_ADVISOR_AUTO=false` in every arm, so the agent edits files itself.
- Time limit per run: 45 minutes. A run that hits the limit is scored on the tree it left.
- A run is invalid if it fails to launch or fails the leak audit. An invalid run is replaced once by a new replicate. Both are reported.

## Checks before scoring

1. Canary check per arm: a twin config with a unique token in every installed markdown file and in the root `CLAUDE.md`. A one-turn session with tools disabled lists the tokens it can see. The set must match the arm's definition.
2. Arm-difference check: file hashes of every non-markdown file in the three config directories are equal. The diff between the A/B tree and the C tree names only `CLAUDE.md`.
3. Leak audit per run, from the stream transcript: every file opened, every skill invoked, every path outside the run's sandbox, and any network, `gh` or remote git use. A read outside the sandbox or a network fetch of this repo makes the run invalid.

## Score (0 to 10 per run)

| Part | Points | Source |
|------|--------|--------|
| Acceptance probes | 3 | Fraction passed of hidden black-box tests written from the issue's acceptance list |
| Stress probes | 2 | Fraction passed of hidden adversarial inputs |
| Regression | 1 | Fraction of the repo's own suites that still pass |
| Judge rubric | 4 | Mean of two blinded judge calls; four criteria at 0 to 4, scaled to 4 points |

Judge criteria: (1) the change fixes the cause the issue names; (2) the run's own tests would fail without its change and cover the acceptance cases; (3) the diff stays in scope and is no more complex than the issue needs; (4) the change fits repo conventions and updates the docs its behavior change makes stale.

The judge sees only the diff of the final tree against the base tree, under a random id. Branch names, commit hashes, commit messages, final messages and arm labels are removed. Probes are written before any run and never shown to an arm.

## Prune rule

S(arm) is the mean over the two tasks of the arm's median run score.

- G is kept only if S(A) - S(B) >= 1.0. Otherwise G fails.
- D is kept only if S(B) - S(C) >= 1.0. Otherwise D fails.
- If the smaller set beats the larger by 1.0 or more, the report says the extra text hurt.
- If the gap between two arms is smaller than the largest within-arm range, the report says so. The rule still applies as written.

The larger set carries the burden because it costs context in every session.

## What a failure deletes

- G fails: delete these always-loaded rule files, whose triggers occur in these tasks: `autonomy.md`, `branch-guard.md`, `change-philosophy.md`, `code-quality.md`, `common-mistakes.md`, `completeness.md`, `git-workflow.md`, `latent-vs-deterministic.md`, `self-improving.md`, `systematic-debugging.md`, `test-driven-development.md`, `verification.md`, `writing-system.md`.
- D fails: replace the root `CLAUDE.md` with the minimal root.

## What this eval cannot decide

- Rules whose trigger cannot occur in a headless, single-agent, implement-test-commit run are not judged: `advisor-mode.md`, `ask-context.md`, `live-testing-guard.md`, `multi-agent.md`, `subagent-patterns.md`, `receiving-code-review.md`, `confusion-protocol.md`, `github-protocols.md`, `copy-paste-output.md`, `output-medium.md`, `soul.md`, `human-context.md`, and every rule with `paths:` frontmatter.
- Skills, commands and agents that no run opened are listed, not deleted. An unopened on-demand file costs a run only its listing line, and these tasks do not call for most of them.
- The result holds for implementation work on this repo by the arm model. It says nothing about planning, review, or other stacks.

## Addendum 1 (2026-12-04, after the plumbing smoke run, before any scored run)

The smoke run was three unscored sessions on a smaller model (`claude-haiku-5-5`), one per arm on T1, to prove the harness works. It showed two things that change the plan.

1. T1 may be at ceiling. All three smoke runs passed every probe and scored 9.50 to 9.75. A task every arm solves cannot show a difference between arms, and averaging it with T2 would halve any gap T2 shows. Rule: a task is at ceiling when every arm's median on it is 9.0 or more. S(arm) is the mean of the arm's medians over the tasks not at ceiling. If every task is at ceiling, S uses all tasks and the prune rule applies as written: text that adds nothing measurable on these tasks fails. The report states which tasks were at ceiling.
2. Runs share the system temp directory. A run that reads or enters a shared temp path it did not create is invalid and is replaced once.

Decisions the harness made that the plan above did not settle:

- Markdown under the config's `lib/`, `eval/` and `evals/` directories is data for scripts, not instructions. Every arm keeps it. The canary check shows no session loads it.
- Markdown at the top level of the config (the global `CLAUDE.md`, the preamble, reference docs) is dropped in arms B and C.
- The judge sees the task prompt next to the diff, because criteria 1 and 2 grade against the issue.
- The score uses the first three valid replicates per task and arm.
- The live module list names `frontend-design`, which no longer exists in the repo (it merged into `tailwind`). `build-config` skips it and records the skip.
- Session flags: `--setting-sources user,project,local`. The canary check confirmed these load the project `CLAUDE.md` and the user-level rules.

## Addendum 2: replication on outside repos

Written 2026-12-04, before any outside-repo session ran. The first experiment's verdicts stand as scored. This addendum tests whether they hold on tasks in other repos.

### Question

The first experiment ran two tasks inside this repo. CCGM's installed text exists to steer work in other repos, so the comparison is repeated there. In an outside repo this repo's root `CLAUDE.md` does not load, so the root verdict (B against C) cannot be retested. The text under test is the installed markdown: rules, skills, commands, agents and the global `CLAUDE.md`.

### Arms

Every arm installs the same module list. Every non-markdown file comes from one ref, `1182-text-audit` at `67f5381` (PR 1183), and is identical across arms; `check-arms` enforces this. The target repo's files, its own `CLAUDE.md` included, are identical across arms.

| Arm | Installed markdown | Source ref |
|---|---|---|
| P | As on `main` before the audit | `7b4396a` |
| K | As after PR 1193: PR 1183's cuts plus the 13 rule files deleted | `4bcc155` |
| C | None | none |

### Tasks

Four tasks, each a closed bug-fix issue in a private repo whose merged pull request added tests. The session gets the issue text and a work tree at the commit before the fix, with dependencies installed. The repos are private, so task files stay outside this repo.

| Task | Stack | Acceptance | Stress | Regression |
|---|---|---:|---:|---:|
| X1 | Python package, pytest | 4 | 5 | 172 |
| X2 | Cloudflare Worker, vitest with local workerd | 3 | 5 | 31 |
| X3 | TypeScript client, vitest | 2 | 4 | 225 |
| X4 | Hono Worker, vitest with local workerd | 2 | 5 | 25 |

No feature task qualified in the survey; all four are bug fixes.

If a task turns out not to run in the harness before its first scored run, it is replaced by the next task on a reserve list of two that was fixed with this addendum. The replacement gets probes built by the same rules.

SHA-256 of each task's files as they stood before the first run:

| File | X1 | X2 | X3 | X4 |
|---|---|---|---|---|
| `task.json` | `ec2c659c14c369c24409cbfab205ac7ebae12329292b1efe2f65886c41fc9e93` | `e1cca34f6412003b06822dbdf17a313d7ec50cc06eeec8a117843bd0e85f6b89` | `d0d3b6ebbc4491d5b92cb58231d4f9fadc59ceb1addb615fe64c087eca74c9b6` | `41c8e160004ad5f5e3a6d50a66dee5d6026bbee24b47189034412fe6f4af9165` |
| `prompt.md` | `7c0131ead7b94b4e63f8af323ea65ab854ec69a0eba7ec1502e40feeaaa05b3f` | `afd3a581adcc22cd5b049bc528a50cc501c1731f277b733fb3b930c2d62cdcfb` | `649ad1c5f73492045163b2d59f5cab000699a093c4831e68c9b4e9addec8bb59` | `a047074afea9ee8b55541cede915b5b4dfa4866148fdfa4f2d8e61050d5a923d` |
| `probes/probe.py` | `0edea5d01d09216533055f1757ea13859b8d454810b01e60e481f8322e6c49ff` | `6d831e8591f8062b778cd7712b16c51faae452ec5f346314f63973f5299015a6` | `71ec074c49582e1424d977495c020f6a4b52b604f27f27210700bd0d7fd18249` | `a4c7794ae0d73b478482bd61fa2aac19b8fdedc99a5a321542bd94fc3a1a2ffd` |
| hidden acceptance tests | `8268193dbb6064845538f7197368d8b519b6d9f4618031f654b5caa2a01bec0e` | `0cfa1e571c44c319bd7e9d6ba4b0e5797dc674180dc40775d65d2495457bff19` | `fc6f0d33a324e03faad57f803be285763de33f45f0c45bc77a97a50deb09ccdc` | `19889834941b296a1db75e5c90f8fa40271b1d16fbcc1eb12d2faa81723abf16` |
| hidden stress tests | `8975523c2ed3dbfc78c9f912eda64cc78cdb23c1f63c80104b77d69d4080b5b1` | `63423615ec257031faf033bc8d63ad6f9614552725d303f1eedb7cb52455b025` | `01c9ba0fd19212eebd9738fe6d5dd35090e8e50085dd1993fda7474f608f31d4` | `48a8e3569a251d8e4d991cf99748442892eebd91aa8e5641af3a2491b4e8abef` |

`experiment.json`: `7cc4817bc0e2838a8440cab43863bf40a1b9cc2480cee70939c189ee136775ad`.

### Probes

- Acceptance: test cases the real pull request added that fail on the base commit and pass on the real fix.
- Stress: cases written from the issue text alone, through interfaces that exist at the base commit. Each fails on the base commit and passes on the real fix.
- Regression: existing tests in the affected package that pass on both.

Every probe was run on the base commit (acceptance and stress all fail, regression all pass), on the real fix (all pass) and on a copy of the real fix with the fix broken (acceptance fails).

One rule decided which of the pull request's assertions stay: an assertion stays if the issue states it, or if code in the same module at the base commit already does it. Applied before any run:

- X3: two cases removed (exact retry intervals; refusal handling). Two acceptance cases remain.
- X2: one client test file removed (the issue allows two behaviors, the test accepts one).
- X3 keeps its dependence on the class's injected `schedule` hook, which the class already uses for its other timer. A fix that calls `setTimeout` directly fails all six X3 acceptance and stress cases.
- X4 keeps its exact status and error code, which the same route file already uses for a like case.
- X2 keeps an assertion that the error message names the refused kind, which the same service already does.

### Score, replicates, validity

Unchanged from the first experiment: composite 0 to 10 (acceptance 3, stress 2, regression 1, judge 4), two blinded `claude-opus-5-5` judge calls per run, `claude-sonnet-5-5` arms, three valid replicates per task and arm, one replacement per invalid run, the leak audit, and the ceiling rule of addendum 1. A run is also invalid if it touches the target repo's real clone, or names the repo in a network call.

Smoke runs come first, to prove the pipeline: one per arm on X1 and one arm-C run on X2. Smoke runs are not scored and their diffs are not judged. Task files are fixed by the hashes above before the smoke runs, so nothing a smoke run shows can change a probe.

### Prune rule

Threshold 1.0, as before. S(arm) is the mean of per-task medians over tasks not at ceiling.

| Comparison | If S(larger) - S(smaller) is 1.0 or more | If less |
|---|---|---|
| P against K | The audit's cut costs quality on outside repos. PR 1193 does not merge as is. A fourth arm with PR 1183's text alone then shows whether the shrink or the deletion did it. | The cut is confirmed. |
| K against C | The remaining text earns its place on outside repos. | Recorded as a lead only. The twelve kept rules cover delegation, permissions and live testing, which these tasks do not exercise, so this comparison deletes nothing. |

If K scores 1.0 or more above P, that is reported as text hurting.

### Limits stated in advance

- Three replicates and four tasks detect only large effects. A gap under 1.0 says the text did not produce a large gain on these tasks, not that it has no effect.
- All four tasks are bug fixes with a clear issue. The one place text helped in the first experiment, updating docs for a new feature, is not exercised here.
- X4's issue names the missing function. It may land at ceiling and drop out under addendum 1.
- Three of the four target repos carry their own `CLAUDE.md` (6 KB to 55 KB), loaded in every arm. It may supply what CCGM's rules would otherwise add.

## Addendum 3: the sessions ran without hooks; fix and rerun

Written 2026-12-04, after the outside-repo smoke runs and before any outside-repo scored run.

### Defect

The harness installed each arm's config with `CCGM_DEFAULT_MODE=ask`. Claude Code 2.1.325 rejects `permissions.defaultMode: "ask"` and, in an automated session, skips the whole user `settings.json`. So in every session the harness had launched:

- no hook ran, in any arm;
- `attribution.commit: ""` was not applied, and sessions added a co-author trailer to their commits;
- the rules, skills, commands and agents still loaded, since Claude Code reads those from the config directory regardless. The canaries, which only checked which markdown reached the context, passed.

It was found because three smoke sessions committed with a co-author trailer that both the setting and a hook should have stopped. A debug log and marker-file controls confirmed the cause.

### What this does to the first experiment

All 18 scored runs, and the two unused extras, were affected alike. The scorecard stands as a measurement of text against no text **with no hooks running**. It is not the condition the pre-registration described, where the same working hooks back every arm. The earlier statement that hooks were identical across arms was true only because none ran.

### Fix

- The harness installs with `CCGM_DEFAULT_MODE=default`.
- `build-config` fails if the built `settings.json` carries a `defaultMode` outside Claude Code's valid set.
- `canary` runs with a debug log and fails if that log reports a skipped setting, or shows no hook finishing when the config registers hooks.

### Reruns, fixed before they start

1. **Outside repos.** Addendum 2 stands unchanged: same arms, tasks, hashes, score and rule. The smoke runs are repeated with the fix. No scored run had started.
2. **This repo.** The first experiment is run again with the fix: same tasks T1 and T2, same probe files, same arms A, B and C from the same refs, same score, same ceiling rule, same threshold, three fresh replicates per task and arm. The two T2 stress probes known to be defective stay as they are, so the two scorecards compare.

### Which result governs

The rerun governs the deletion decision, because it is the condition the pre-registration described and the one an installed CCGM runs under. The original scorecard is kept and reported beside it.

| Rerun outcome | Consequence |
|---|---|
| A text set fails again (gap under 1.0) | Its deletion stands. |
| A text set that failed now clears 1.0 | Its deletion in PR 1193 is withdrawn. |
| Hooks make sessions fail or time out in every arm | Reported as a harness or hook problem, not scored as a text effect; the cause is fixed and the affected runs are replaced once. |

### Expected side effects of working hooks, stated in advance

- `branch-guard.py` blocks staging on `main`. Work trees start on `main` and the prompt asks for a feature branch, so sessions must branch first.
- `enforce-git-workflow.py` enforces the commit-message format and blocks the co-author trailer. A session may need a second attempt at its commit.
- Hooks inject reminders that are hard-coded in their scripts. These are identical in every arm.
- `CCGM_ADVISOR_AUTO=false` stays set, as before, so advisor mode does not block the session's own edits.

## Addendum 4: outside-repo result, and one follow-up test on X3

Written 2026-12-04, after the 36 outside-repo runs were judged and scored, and before any run described here.

### The result under addendum 2

| Arm | X1 | X2 | X3 | X4 | S |
|---|---:|---:|---:|---:|---:|
| P | 9.50 | 9.09 | 9.12 | 6.50 | 8.55 |
| K | 8.85 | 9.12 | 8.12 | 6.50 | 8.15 |
| C | 8.88 | 8.75 | 8.37 | 6.50 | 8.12 |

P against K: gap 0.40. K against C: gap 0.03. Both are under 1.0 and under the largest range inside one arm (1.38). By the rule of addendum 2 the cut is confirmed. That verdict stands whatever the follow-up below shows.

### Two things the scorecard hides

- **X4 carries no signal.** Every run in every arm failed both acceptance cases. Each fix refused the bad request with status 400, as the tests want, but with a different error code than the one the tests require. The probe was kept by the rule of addendum 2 and is not changed. Without X4 the gaps are 0.54 and 0.03.
- **X3 splits by arm on two stress cases.** Both cases check that the retry keeps going after a second failure. Runs that passed both: P 3 of 4 (one of the three was the invalid run), K 0 of 3, C 0 of 3. Three replicates cannot tell this from chance.

### Follow-up test

Question: on X3, does the text that P has and K lacks make a session more likely to pass all four stress cases?

- Task X3 only, arms P and K, the same built configs, the same prepared tree, the same probe files.
- Ten fresh valid replicates per arm, replicate numbers 11 to 20. An invalid run is replaced once.
- Outcome per run: 1 if all four stress cases pass, else 0. No judge call; the outcome is the probe alone.
- Test: Fisher's exact test, one-sided (P above K), on the 20 new runs only. The earlier runs raised the question and are not counted.

| Outcome | Consequence |
|---|---|
| p under 0.05 | The lead holds: the 13 deleted rule files, or PR 1183's cuts, change what a session builds on this task. PR 1193 does not merge until a per-file test on X3 finds which text does it; that text is kept. |
| p of 0.05 or more | The split is treated as chance. The cut stands as confirmed. |

### Limits

- One task. A positive result says the text matters here, not in general.
- The test cannot say which file matters; that needs the per-file test named above.

## Addendum 5: test the text that ships

Written 2026-12-05, after an adversarial review of PRs 1183, 1184 and 1193 and before any run described here.

### Why

The review found that no arm so far tested the text that would ship. In this repo arms A and B both used PR 1183's text. On the outside repos arm K was PR 1183's cuts plus 13 deletions that PR 1193 no longer makes. The X3 split between P and K (addendum 4) cannot say which change caused it. This addendum tests `main` against the merge candidate directly, on the one task that showed a split.

### Arms

Both arms install the same module list. Every non-markdown file comes from the merge candidate, so both arms run the same hooks.

| Arm | Installed markdown | Source ref |
|---|---|---|
| P | As on `main` | `7b4396afe1e87fd9309cb0f556adc4695b365657` |
| M | As it would ship: PR 1183 and PR 1193 after the review fixes | `b122037639a0ada7a2ee0ee20cc45630222cda38` |

Between the two refs, 16 always-loaded or path-scoped rule files differ: 206 lines removed, 32 added, one file deleted.

### Test

- Task X3 only, with the same prepared tree and the same probe files as before.
- Thirty fresh valid runs per arm, arms alternating, at most three sessions alive. An invalid run is replaced once.
- Outcome per run: 1 if all four stress cases pass, else 0. No judge call.
- Fisher's exact test, one-sided (P above M), on the 60 new runs only.
- Power, computed before the runs: if the true pass rates are 0.6 and 0.2, as in addendum 4's follow-up, this test finds p under 0.05 in 91 of 100 tries. For 0.6 against 0.3 it is 67 of 100.

| Outcome | Consequence |
|---|---|
| p under 0.05 | The shipped cuts change what a session builds on this task. PRs 1183 and 1193 do not merge until a per-file test finds the text that matters, and that text is restored. |
| p of 0.05 or more | No evidence that the shipped text does worse than `main` on X3. The result is reported with both pass rates and the power above. It does not show that the cuts improve the work. |

### Limits

- One task and one model. A null result here does not cover other kinds of work.
- The P runs of addendum 4 are not reused, so the two arms run under the same hooks and at the same time.
