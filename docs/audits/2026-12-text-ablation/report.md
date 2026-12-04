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

Across the 25 markdown files the PR lists, bytes fell from 382,555 to 206,059 (-176,496). `CLAUDE.md` went from 20,347 to 4,716 bytes, and `CONTRIBUTING.md` from 16,174 to 6,974.

## Ablation result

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

On T2 the judge criterion "fits repo conventions and updates the docs its change makes stale" was the whole gap. The task adds a flag to `start.sh`. The scored runs that also changed documentation, by the files each run's `patch.diff` touches:

| Arm | r1 | r2 | r3 | Docs updated |
|---|---|---|---|---|
| A | README.md | docs/installer.md | docs/getting-started.md | 3 of 3 |
| B | none | docs/getting-started.md | README.md | 2 of 3 |
| C | none | none | none | 0 of 3 |

Every run changed `start.sh` and `tests/test-installer.sh`. The follow-up is a test that every `start.sh` option is documented. It is a test, not a rule.

## Files no run opened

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
- The usage data comes from local session transcripts over a window of about nine weeks (September to December 2026). `usage.tsv` keeps only artifacts that exist in the CCGM modules directory. Plugin and built-in names are dropped.
