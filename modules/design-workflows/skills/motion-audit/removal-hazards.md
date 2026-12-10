# Removal Hazards

Check each before deleting or reducing an animation. Removal is not find-and-replace.

- **Hidden start states.** Keyframes with `animation-fill-mode: forwards` from `opacity: 0`, Motion `initial={{ opacity: 0 }}`, or a reveal class that stays at `opacity: 0` until an observer fires. Deleting the animation without the start state leaves the element invisible forever. Remove both together.
- **Code that waits for the animation.** `onAnimationEnd`, `transitionend` listeners, `onExitComplete`, and `setTimeout` sized to a duration. Delete the wait with the animation, or the UI keeps pausing for motion that no longer exists.
- **Exit animations that delay unmount.** `AnimatePresence` holds a component in the DOM until its exit finishes, and `onExitComplete` fires after. With the exit gone the component unmounts at once. Move work that ran in `onExitComplete` to the point where the component closes.
- **Layout animations hiding a jump.** Motion's `layout` prop or a FLIP animation can mask a layout shift. Remove it and the jump appears. If it does, keep the animation and list the shift as a finding; fixing layout is out of scope.
- **Focus timed after motion.** Focus moved in an animation callback must move immediately once the animation is gone.
- **Tests and selectors.** Tests that wait for animation classes or durations need the same removal.

Record the hazards that applied to each delete and reduce, or "none".
