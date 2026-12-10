---
name: review-eval
description: >
  Grade a code reviewer (default ce-review) against known-bug changes. Drafts answer keys from fix PRs or reverts for human approval, builds the eval set and a size-matched clean control set with ccgm-review-eval, runs the reviewer headless, judges findings against the keys, and reports recall at three stages (raw, verified, final) plus the control false-positive rate.
  Triggers: review-eval, eval the reviewer, reviewer recall, does this review change help, grade ce-review, known-bug eval, review false positive rate.
disable-model-invocation: false
---

# /review-eval

Measure whether a reviewer finds bugs that shipped, and whether it over-flags clean changes. `ccgm-review-eval` does every deterministic step. Two steps need judgment: drafting answer keys (below) and judging findings (`ccgm-review-eval judge`, prompt in `references/judge-prompt.md`).

## Workflow

1. **Collect known bugs.** Fix PRs, reverts, incident fixes in one repo. Aim for 10 or more. Run `gh pr view` and `git show` on each.
2. **Draft the keys** into a keys file (JSON, format in the module README). Rules for each key:
   - Exactly one sentence naming the wrong behavior and where it lives. No second sentence for examples or side effects. No fix, no remedy, no "should be".
   - Do not write: "apply_discount multiplies by percent instead of dividing by 100". The "instead of dividing by 100" half is the fix. Write: "apply_discount treats a 0-100 percent as a fraction, so a 10 percent discount removes ten times the amount."
   - Write it so a reviewer who never saw the fix would recognize the finding. Do not quote the fix diff.
   - `files` lists the paths where the bug lives, from the buggy diff.
   - Set `approved: false`. Only the user sets `approved: true`; `build` refuses unapproved keys.
   - Give `fix` or `revert` and let the script find the buggy commit, or give `buggy` when known.
3. **Splits.** Put about a third of the bugs in `test`, the rest in `tune`; ask the user which if they have a preference. The test split cannot change after the first `build`.
4. **Add controls**, then build:
   `ccgm-review-eval controls --keys K --ref main --window-days 30 --write`, then
   `ccgm-review-eval build --keys K --out EVAL`. Examples are isolated repos by default; pass `--no-isolate` only for a trusted repo. Run `controls` before the first `build`; later controls change the frozen test split.
5. **Run on tune** while changing the reviewer: `ccgm-review-eval run --evalset EVAL --split tune`, then `judge --run RUN`, then `score --run RUN`.
6. **Run on test** once, after tuning is done. Do not tune against test results.
7. **Track outcomes.** Run `ccgm-review-eval outcomes --repo OWNER/NAME --since DATE` before and after a reviewer change. It counts merged PRs, later reverts and maintainer rejections.
8. **Report** the table from `score.md` as is. A stage shown as n/a means the reviewer did not expose it. Do not fill it in.

Each run costs real money (ce-review fans out to many agents per example). State the example count and ask before a run of 10 or more examples.

## Do not

- Do not write an answer key into any file inside a worktree. The keys live in the eval directory.
- Do not read a failed or unjudged score as zero recall. `score` exits 1 on unjudged findings; run `judge` first.
- Do not run the reviewer by hand on an example; the runner resets the worktree and records cost and time.
