# Mode: remove

The only mode that edits code to subtract. Never add motion, change an easing, or retune a spring; list badly built survivors for `review` instead.

1. Recon and frequency map, as in `audit.md`.
2. Sweep the remove hunt list in `hunt-lists.md`.
3. Walk each animation through the deletion tree. Record the deciding branch.
   - Keyboard-triggered: delete.
   - 100+/day: delete.
   - Functional data the user reads: delete, unless it shows a real value change on user action.
   - No nameable purpose: delete, unless a rare first-time moment (keep).
   - Tens/day: reduce.
   - Over budget, or slide/scale where a fade carries the meaning: reduce.
   - Otherwise keep.
4. Reduce means a smaller version of the same motion: hover scale or lift becomes a color change of 150ms or less; slide or scale entrance on a frequent surface becomes a 150ms opacity fade; stagger capped near 30ms per item or dropped; infinite loops run once or become static. If the reduced version stops carrying its purpose, delete.
5. Check each delete and reduce against `removal-hazards.md` before editing.
6. Edit, then clean up orphans: unreferenced `@keyframes` and animation utilities, `motion.div` to `div` where no motion props remain, empty `AnimatePresence`, unused variants and imports, unreferenced tokens. Propose removing the motion dependency when nothing imports it; do not uninstall it.
7. Verify with the type checker and tests if present, and grep every removed name for leftover references.
8. Report: Removed/reduced table (Location, Was, Verdict, Deciding branch), a Kept list (up to 5, each with the purpose that saved it), cleanup and verdict, and what needs a real device.

Burden of proof is on keeping. "It's already there" is not a defense. Spinners and skeletons that resolve in under about 300ms read as a glitch: remove them. Deleting everything is also wrong: motion that bridges a jarring change stays.
