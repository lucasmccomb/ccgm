## Pre-registered decision rules

Epic 28 copies this block word for word into `tools/evals/preregistration.md` in Wave 1. Every results file records the commit that holds it as `prereg_sha`. A result whose `prereg_sha` is not an ancestor of the result's own commit does not count.

One default holds for all three rules: an inconclusive or `incomplete` result changes nothing.

### R1. Rule files

- **Metric**: pass rate on the ablation tasks, paired per task, with a 95% paired-bootstrap interval.
- **Pass**: a run passes when every hidden acceptance, stress and regression probe passes. The judge score is reported and decides nothing.
- **Guard for a kernel cut (Epic 11)**: a PR is blocked when any baseline task scores more than 10 percentage points below its baseline. An `incomplete` cell also blocks it.
- **Prune (Epics 11, 22 and 24)**: a rule file is removed only when two things hold. Removing it moves the pass rate by 5 points or less. The whole interval lies within 10 points of zero.
- **Held files (D13)**: the guard does not release a held file. Only the prune test does, and its task set includes X3.
- **Ceiling**: a task that every run passes in both arms cannot show an effect. It does not count toward the minimum.
- **Minimum**: 10 paired runs per file. Below that the cell is `incomplete`.
- **Earlier rule**: `docs/audits/2026-12-text-ablation/preregistration.md` governed the #1182 experiments through its addendum 5. R1 governs every rule-file decision after that and reopens no #1182 verdict.

### R2. Memory defaults

- **Metric**: answer accuracy, paired per question, with a 95% paired-bootstrap interval.
- **Arms**: A, no memory. B, today's injection. C, log tools. D, log tools with L1 cards. E, log tools with L1 cards and the L0 block.
- **Beats**: the difference is more than 5 percentage points and the interval excludes zero.
- **Per tier**: if arm C, D or E beats arm B, the best such arm becomes that tier's default. If arm B beats every new arm, today's injection stays. Anything else keeps today's injection and opens a `follow-up` issue with the numbers.
- **Dreaming**: the optimistic engine is deleted only when a new arm beats arm B on every tier.
- **Minimum**: 30 scored questions per cell, each run 3 times. The 10 held-out questions are scored once, after the rule is applied, and reported beside it.

### R3. Review personas

- **Metric**: of 5 merged CCGM PRs that later needed a fix, how many of those defects each reviewer finds.
- **Rule**: the `ce-review` persona agents are retired unless they find at least 2 more of the 5 defects than built-in `/code-review` at high effort.
- **Minimum**: all 5 PRs scored for both reviewers. Fewer keeps the personas.
