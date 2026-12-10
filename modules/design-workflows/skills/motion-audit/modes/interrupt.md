# Mode: interrupt

Interrupt every animation halfway, find the ones that jump, restart, or block, and fix the cause. Follow `interruption.md` for the symptom table, test matrix, and grep smells.

Hard rules:

- Animate from the element's current state, never from where the last animation would have ended.
- State changes on the click, not on animation end. The animation shows state; it never decides it.
- Never disable, ignore, or queue the trigger to hide a jump.
- Do not delete the animation to fix it. Deletion belongs to `remove`.
- Click through demo data on a local or test environment only.

Report each break as: Where, Interrupted by, What happened, Fix (`file:line`). Add what was tried and did not break, and what needs a real finger on a real phone. State plainly when only the code was read.
