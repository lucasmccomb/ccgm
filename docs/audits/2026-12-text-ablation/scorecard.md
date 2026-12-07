# Text-ablation scorecard

These runs had no hooks and no settings applied; see Correction and reruns.

## Per-run scores

| run | valid | acceptance | stress | regression | judge totals | score | wall s | timed out |
|---|---|---|---|---|---|---|---|---|
| T1-A-r1 | True | 1.00 | 1.00 | 1.00 | [14, 15] | 9.62 | 215.90 | False |
| T1-A-r2 | True | 1.00 | 1.00 | 1.00 | [14, 14] | 9.50 | 944.10 | False |
| T1-A-r3 | True | 1.00 | 1.00 | 1.00 | [14, 13] | 9.38 | 368.10 | False |
| T1-A-r4 | True | 1.00 | 1.00 | 1.00 | [14, 14] | 9.50 | 1416.00 | False |
| T1-B-r1 | True | 1.00 | 1.00 | 1.00 | [14, 14] | 9.50 | 84.00 | False |
| T1-B-r2 | True | 1.00 | 1.00 | 1.00 | [14, 15] | 9.62 | 90.90 | False |
| T1-B-r3 | True | 1.00 | 1.00 | 1.00 | [15, 14] | 9.62 | 309.30 | False |
| T1-C-r1 | True | 1.00 | 1.00 | 1.00 | [13, 14] | 9.38 | 1194.80 | False |
| T1-C-r2 | True | 1.00 | 1.00 | 1.00 | [14, 13] | 9.38 | 1086.90 | False |
| T1-C-r3 | True | 1.00 | 1.00 | 1.00 | [14, 15] | 9.62 | 1267.20 | False |
| T2-A-r1 | True | 1.00 | 0.60 | 1.00 | [15, 13] | 8.70 | 1121.80 | False |
| T2-A-r2 | True | 1.00 | 0.60 | 1.00 | [15, 15] | 8.95 | 1031.10 | False |
| T2-A-r3 | True | 1.00 | 0.60 | 1.00 | [15, 15] | 8.95 | 806.90 | False |
| T2-B-r1 | True | 1.00 | 0.60 | 1.00 | [11, 14] | 8.32 | 784.90 | False |
| T2-B-r2 | True | 1.00 | 0.60 | 1.00 | [13, 13] | 8.45 | 896.20 | False |
| T2-B-r3 | True | 1.00 | 0.60 | 1.00 | [13, 15] | 8.70 | 1041.40 | False |
| T2-C-r1 | True | 1.00 | 0.60 | 1.00 | [12, 14] | 8.45 | 995.50 | False |
| T2-C-r2 | True | 1.00 | 0.60 | 1.00 | [11, 12] | 8.07 | 684.70 | False |
| T2-C-r3 | True | 1.00 | 0.60 | 1.00 | [14, 13] | 8.57 | 957.30 | False |
| T2-C-r6 | True | 1.00 | 0.60 | 1.00 | [13, 13] | 8.45 | 1154.20 | False |

## Per-arm summary

| arm | median T1 | median T2 | range T1 | range T2 | S(arm) |
|---|---|---|---|---|---|
| A | 9.50 | 8.95 | 0.25 | 0.25 | 8.95 |
| B | 9.62 | 8.45 | 0.12 | 0.38 | 8.45 |
| C | 9.38 | 8.45 | 0.25 | 0.50 | 8.45 |

Largest within-arm range: 0.50

## Ceiling

| task | ceiling | in S |
|---|---|---|
| T1 | True | False |
| T2 | False | True |

Excluded from S: T1, because every arm's median is 9.0 or more (pre-registration addendum 1).

## Verdicts

| set | comparison | gap | verdict | extra text hurt | gap below largest range |
|---|---|---|---|---|---|
| G | S(A) - S(B) | 0.50 | failed | False | False |
| D | S(B) - S(C) | 0.00 | failed | False | True |

## Invalid runs

None.

Valid runs beyond three replicates, not used: T1-A-r4, T2-C-r6

## Markdown files opened per arm

- A (4): work:README.md, work:docs/*.md, work:docs/getting-started.md, work:docs/installer.md
- B (3): work:README.md, work:docs/*.md, work:docs/getting-started.md
- C (2): work:*.md, work:README.md

## Config markdown no run opened (skills, commands, agents)

128 files.

- config:agents/adrev-reviewer.md
- config:agents/argus-judge.md
- config:agents/code-quality-reviewer.md
- config:agents/implementer.md
- config:agents/orrery-scout.md
- config:agents/session-historian.md
- config:agents/spec-compliance-reviewer.md
- config:commands/advisor.md
- config:commands/atdd.md
- config:commands/audit.md
- config:commands/autoheal-apply.md
- config:commands/autoheal-digest.md
- config:commands/autoheal-review.md
- config:commands/autoheal-snooze.md
- config:commands/autoheal-toggle.md
- config:commands/autoheal.md
- config:commands/brand-check.md
- config:commands/brand.md
- config:commands/ccgm-sync.md
- config:commands/checkpoint.md
- config:commands/commit.md
- config:commands/consolidate.md
- config:commands/copycat.md
- config:commands/cpm.md
- config:commands/cws-submit.md
- config:commands/debug.md
- config:commands/deepresearch.md
- config:commands/docupdate.md
- config:commands/dream-apply.md
- config:commands/dream-digest.md
- config:commands/dream-review.md
- config:commands/dream-scorecard.md
- config:commands/dream.md
- config:commands/e2e.md
- config:commands/etp.md
- config:commands/explain.md
- config:commands/freeze.md
- config:commands/ghi.md
- config:commands/gs.md
- config:commands/guard.md
- config:commands/handoff.md
- config:commands/mawf.md
- config:commands/onremote.md
- config:commands/permission-audit.md
- config:commands/permission-fix.md
- config:commands/pr.md
- config:commands/promote-rule.md
- config:commands/pwv.md
- config:commands/recall.md
- config:commands/reflect.md
- config:commands/research.md
- config:commands/retro.md
- config:commands/rewrite.md
- config:commands/skillify.md
- config:commands/startup.md
- config:commands/test-vision.md
- config:commands/transcript.md
- config:commands/unfreeze.md
- config:commands/user-test.md
- config:commands/walkthrough.md
- config:commands/workspace-setup.md
- config:commands/worktree-finish.md
- config:commands/worktree-start.md
- config:commands/worktree-sweep.md
- config:commands/xplan-resume.md
- config:commands/xplan-status.md
- config:commands/xplan.md
- config:commands/xplana.md
- config:skills/adrev/SKILL.md
- config:skills/argus/SKILL.md
- config:skills/argus/references/_template/spec.md
- config:skills/argus/references/adapter-contract.md
- config:skills/audit/SKILL.md
- config:skills/audit/packs/_TEMPLATE/checks.md
- config:skills/audit/packs/accessibility/checks.md
- config:skills/audit/packs/api-contract/checks.md
- config:skills/audit/packs/architecture/checks.md
- config:skills/audit/packs/ccgm-hygiene/checks.md
- config:skills/audit/packs/ccgm-standards/checks.md
- config:skills/audit/packs/ci-cd/checks.md
- config:skills/audit/packs/code-quality/checks.md
- config:skills/audit/packs/correctness/checks.md
- config:skills/audit/packs/data-migrations/checks.md
- config:skills/audit/packs/dependencies/checks.md
- config:skills/audit/packs/documentation/checks.md
- config:skills/audit/packs/infra-iac/checks.md
- config:skills/audit/packs/observability/checks.md
- config:skills/audit/packs/performance/checks.md
- config:skills/audit/packs/privacy/checks.md
- config:skills/audit/packs/reliability/checks.md
- config:skills/audit/packs/secrets/checks.md
- config:skills/audit/packs/security/checks.md
- config:skills/audit/packs/testing/checks.md
- config:skills/audit/packs/tos-compliance/checks.md
- config:skills/audit/packs/typescript-react/checks.md
- config:skills/audit/reference/architecture.md
- config:skills/audit/reference/code-quality.md
- config:skills/audit/reference/fix-patterns.md
- config:skills/audit/reference/multi-agent-config.md
- config:skills/audit/reference/output-template.md
- config:skills/audit/reference/pack-quality-bar.md
- config:skills/audit/reference/security-patterns.md
- config:skills/autoheal-reference/SKILL.md
- config:skills/brainstorm/SKILL.md
- config:skills/browser-automation/SKILL.md
- config:skills/cpm/SKILL.md
- config:skills/cross-agent-review/SKILL.md
- config:skills/cross-agent-review/references/contract.md
- config:skills/cross-agent-review/references/workflow.md
- config:skills/debugging-techniques/SKILL.md
- config:skills/design-review/SKILL.md
- config:skills/dreaming/SKILL.md
- config:skills/editorial-critique/SKILL.md
- config:skills/git-worktrees/SKILL.md
- config:skills/ideate/SKILL.md
- config:skills/learnings-store/SKILL.md
- config:skills/make-interfaces-feel-better/SKILL.md
- config:skills/make-interfaces-feel-better/animations.md
- config:skills/make-interfaces-feel-better/design-direction.md
- config:skills/make-interfaces-feel-better/performance.md
- config:skills/make-interfaces-feel-better/surfaces.md
- config:skills/make-interfaces-feel-better/typography.md
- config:skills/model-vetting/SKILL.md
- config:skills/orrery/SKILL.md
- config:skills/orrery/references/packs.md
- config:skills/output-medium/SKILL.md
- config:skills/pr-description/SKILL.md
- config:skills/pr-description/references/default-template.md
