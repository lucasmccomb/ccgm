# Interruption

An animation is interruptible when the user can change course halfway and it turns around from where it is. Agents usually click once, wait, and screenshot, so they never see the break.

## Find Candidates

List everything that opens, closes, moves, or switches: dialogs, menus, popovers, drawers, toasts, accordions, tabs, toggles.

Grep smells: `@keyframes`, `animation:`, `animate-`, `transition`, `AnimatePresence`, `animate(`, `isAnimating`, `onAnimationEnd`, `onTransitionEnd`.

## Test Matrix

Run each at full speed, then slowed, with `prefers-reduced-motion` on and off. To slow headless, open a CDP session (`const cdp = await context.newCDPSession(page)`) and call `cdp.send("Animation.enable")` then `cdp.send("Animation.setPlaybackRate", { playbackRate: 0.1 })` (10x slower). This covers CSS animations and transitions; it does not slow rAF-driven or JS-spring motion.

| Test | Pass condition |
|------|----------------|
| Interrupt at about 30% and about 70% of duration | Turns around from the current value |
| Close while opening, open while closing | Same |
| Toggle 5 times in a second | Ends in the state of the last click |
| Switch to a third tab before the second settles | No stale content or stuck state |
| Press Escape halfway | Closes; focus returns to the trigger |
| Click behind a closing overlay | Click reaches the page |
| Grab a moving drawer, then let go | Follows the pointer and keeps its speed |

Measure headless: with Playwright, inject an in-page `requestAnimationFrame` sampler that pushes `getComputedStyle(el).transform` and `opacity` for each frame into an array on `window`. Trigger the interrupt at a chosen frame (click from the page or from Playwright), then read the array. A Node-side `page.evaluate` loop cannot sample per frame. A jump is a value that changes far more in the frame after the click than in the frames around it. Record video with Playwright for before and after. Never drive a visible browser on the dev machine; use headless or the runner machine.

## Symptom, Cause, Fix

| Symptom | Cause | Fix |
|---------|-------|-----|
| Jumps to fully open, then closes | `@keyframes` always start from their first frame | CSS transition between two states; `@starting-style` or a `data-mounted` attribute for the entry |
| Restarts from zero on every click | A changing `key`, or `initial` values applied again | Keep the element mounted and change its state |
| Clicks do nothing until it finishes | An `isAnimating` guard or a disabled trigger | Delete the guard |
| New content waits for the old to leave | `AnimatePresence mode="wait"` | `mode="popLayout"` or `"sync"` so both move at once |
| Page stays blocked after closing | Overlay catches clicks while fading out | `pointer-events: none` as the close starts |
| Disappears or stays after quick toggles | An old timeout or `animationend` still fires | Cancel it on every change; check current state before unmounting |
| Drawer stops dead on grab or release | Fixed-duration tween starting from zero speed | Spring that starts from the current position and velocity |

Keyframes stay for what cannot be reversed: spinners, marquees, one-time entrances.

For library components, use the library's mechanism first. Base UI sets `data-starting-style` and `data-ending-style` for CSS transitions. Motion's `animate` continues from the current value.

## Hard Rules

- State changes on the click, not on animation end.
- Never disable or queue the trigger to hide a jump; that trades a jump for a slower app.
