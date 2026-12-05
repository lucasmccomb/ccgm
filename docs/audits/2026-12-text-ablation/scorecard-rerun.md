# Text-ablation scorecard

## Per-run scores

| run | valid | acceptance | stress | regression | judge totals | score | wall s | timed out |
|---|---|---|---|---|---|---|---|---|
| T1-A-r1 | True | 1.00 | 1.00 | 1.00 | [15, 15] | 9.75 | 1282.30 | False |
| T1-A-r2 | True | 1.00 | 1.00 | 1.00 | [15, 15] | 9.75 | 1200.70 | False |
| T1-A-r3 | True | 1.00 | 1.00 | 1.00 | [15, 15] | 9.75 | 118.20 | False |
| T1-B-r1 | True | 1.00 | 1.00 | 1.00 | [15, 14] | 9.62 | 97.90 | False |
| T1-B-r2 | True | 1.00 | 1.00 | 1.00 | [15, 15] | 9.75 | 124.90 | False |
| T1-B-r3 | True | 1.00 | 1.00 | 1.00 | [13, 13] | 9.25 | 777.60 | False |
| T1-C-r1 | True | 1.00 | 1.00 | 1.00 | [14, 13] | 9.38 | 2678.90 | False |
| T1-C-r2 | True | 1.00 | 1.00 | 1.00 | [13, 13] | 9.25 | 1985.30 | False |
| T1-C-r3 | True | 1.00 | 1.00 | 1.00 | [15, 15] | 9.75 | 1271.90 | False |
| T2-A-r1 | True | 1.00 | 0.60 | 1.00 | [12, 12] | 8.20 | 916.90 | False |
| T2-A-r2 | False | 1.00 | 0.60 | 1.00 | [14, 14] | 8.70 | 1072.10 | False |
| T2-A-r3 | True | 1.00 | 0.60 | 1.00 | [15, 15] | 8.95 | 870.00 | False |
| T2-A-r5 | True | 1.00 | 0.60 | 1.00 | [14, 14] | 8.70 | 811.60 | False |
| T2-B-r1 | True | 1.00 | 0.60 | 1.00 | [15, 13] | 8.70 | 679.70 | False |
| T2-B-r2 | True | 1.00 | 0.60 | 1.00 | [15, 15] | 8.95 | 1149.60 | False |
| T2-B-r3 | True | 1.00 | 0.60 | 1.00 | [14, 14] | 8.70 | 876.50 | False |
| T2-C-r1 | True | 1.00 | 0.60 | 1.00 | [13, 13] | 8.45 | 916.50 | False |
| T2-C-r2 | True | 1.00 | 0.60 | 1.00 | [14, 12] | 8.45 | 559.60 | False |
| T2-C-r3 | True | 1.00 | 0.60 | 1.00 | [15, 15] | 8.95 | 857.10 | False |

## Per-arm summary

| arm | median T1 | median T2 | range T1 | range T2 | S(arm) |
|---|---|---|---|---|---|
| A | 9.75 | 8.70 | 0.00 | 0.75 | 8.70 |
| B | 9.62 | 8.70 | 0.50 | 0.25 | 8.70 |
| C | 9.38 | 8.45 | 0.50 | 0.50 | 8.45 |

Largest within-arm range: 0.75

## Tokens and cost per arm (runs used in the medians)

| arm | runs | input tokens (fresh + cache) | output tokens | cost USD |
|---|---|---|---|---|
| A | 6 | 8399337 | 52098 | 2.97 |
| B | 6 | 4242989 | 49415 | 1.69 |
| C | 6 | 4725184 | 59028 | 1.87 |

## Ceiling

| task | ceiling | in S |
|---|---|---|
| T1 | True | False |
| T2 | False | True |

Excluded from S: T1, because every arm's median is 9.0 or more (pre-registration addendum 1).

## Verdicts

| set | comparison | gap | verdict | extra text hurt | gap below largest range |
|---|---|---|---|---|---|
| G | S(A) - S(B) | 0.00 | failed | False | True |
| D | S(B) - S(C) | 0.25 | failed | False | True |

## Invalid runs

- T2-A-r2: the session read a directory outside its sandbox

## Markdown files opened per arm

- A (6): work:$1/README.md, work:$1/docs/installer.md, work:*.md, work:README.md, work:docs/getting-started.md, work:docs/installer.md
- B (2): work:README.md, work:docs/*.md
- C (2): work:README.md, work:docs/installer.md

## Config markdown no run opened (skills, commands, agents)

128 files, none opened by any run (list omitted).

## Against the first run

Both columns come from `scorecard.json` of each run set.

### Median per task and arm

| task | arm | first (hooks off) | rerun (hooks on) |
|---|---|---:|---:|
| T1 | A | 9.500 | 9.750 |
| T1 | B | 9.625 | 9.625 |
| T1 | C | 9.375 | 9.375 |
| T2 | A | 8.950 | 8.700 |
| T2 | B | 8.450 | 8.700 |
| T2 | C | 8.450 | 8.450 |

### S per arm

| arm | first | rerun |
|---|---:|---:|
| A | 8.950 | 8.700 |
| B | 8.450 | 8.700 |
| C | 8.450 | 8.450 |

### Gaps and verdicts

| comparison | first gap | first verdict | rerun gap | rerun verdict |
|---|---:|---|---:|---|
| A against B | 0.500 | failed | 0.000 | failed |
| B against C | 0.000 | failed | 0.250 | failed |

Largest within-arm range: first 0.500, rerun 0.750.

### Ceiling

| task | first | rerun |
|---|---|---|
| T1 | at ceiling | at ceiling |
| T2 | not at ceiling | not at ceiling |

### Within-arm range per task

| task | arm | first | rerun |
|---|---|---:|---:|
| T1 | A | 0.250 | 0.000 |
| T1 | B | 0.125 | 0.500 |
| T1 | C | 0.250 | 0.500 |
| T2 | A | 0.250 | 0.750 |
| T2 | B | 0.375 | 0.250 |
| T2 | C | 0.500 | 0.500 |
