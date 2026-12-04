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
