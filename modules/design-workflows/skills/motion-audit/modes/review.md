# Mode: review

Review motion in a diff against the standards. Do not review non-motion code.

1. Get the input: the named files or diff. With none given, run `git diff origin/main...HEAD`.
2. Read the diff and the standards.
3. Flag every violation. Order fixes by remediation order: delete, reduce, easing, origin, interruptible, GPU-friendly properties (`transform`, `opacity`), asymmetric timing, polish, accessibility.
4. Sort each finding into one bucket (`fix-first-review` rule, if installed):
   - **AUTO-FIXED** (one obvious fix, applied): `transition: all` (list the exact properties), `ease-in` on UI (swap to the repo's ease-out token), ungated `:hover` motion (wrap in `@media (hover: hover) and (pointer: fine)`).
   - **NEEDS INPUT** (a choice or behavior change): `scale(0)` (which start value), `transform-origin` on a trigger-anchored popover (needs trigger geometry), missing `prefers-reduced-motion` (what to keep), layout properties to `transform` (changes behavior), keep-or-delete calls, personality and cohesion, durations over budget with a possible reason, keyframes versus transition.
5. Output the AUTO-FIXED list as a single table, one row per change, no severity tiers:

   | Before | After | Why |
   | --- | --- | --- |

6. Put every NEEDS INPUT item in one batched question: `file:line`, finding, why it needs input, proposed direction. When invoked headless, list them in the report instead of asking.
7. Close with **Block** (feel-breaking regression, motion on a keyboard or 100+/day action, `scale(0)` or `ease-in` on UI, non-GPU animation with an easy fix) or **Approve**.
