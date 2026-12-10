# Hunt Lists

Sweeps for `audit`, `find`, and `remove`. Values (curves, durations, springs) come from the `make-interfaces-feel-better` skill.

## Grep Patterns

Run these, then vet each hit at its `file:line`.

```
transition, animation, @keyframes, motion., animate={, useSpring, whileInView, whileHover,
AnimatePresence, layout, stagger, infinite, animate-, IntersectionObserver,
transition: all, scale(0), ease-in, prefers-reduced-motion, transform-origin,
setProperty('--, {isOpen &&, display: none
```

## Audit Categories

What to hunt in each category.

| Category | Hunt for |
|----------|----------|
| Purpose and frequency | Motion on keyboard-initiated actions; command palettes with open/close transitions; decorative motion on constantly hit list items and hover states |
| Easing and duration | `ease-in` anywhere on UI; bare `ease` or `linear` on entrances; system responses over about 200ms; other durations over 300ms outside toasts, modals, drawers, sheets; a tooltip delay plus animation on every tooltip in a toolbar |
| Physicality and origin | `scale(0)`; pure-fade entrances with no initial transform; center origin on trigger-anchored elements (modals exempt); pressable elements with no press feedback |
| Interruptibility | `@keyframes` on toasts, toggles, or rapid UI; gestures tweened with fixed-duration keyframes; drags dismissed by distance alone, not velocity; hard stops at drag boundaries; symmetric timing on press-and-release |
| Performance | `transition: all`; animated layout properties (`width`, `height`, `margin`, `padding`, `top`, `left`) other than measured-height accordions; Motion `x`/`y`/`scale` shorthand on a busy page that drops frames (main thread in Motion before 14.2, per Motion's release notes; fix by animating a `transform` string); `layout`/`layoutId` on busy pages; a parent CSS variable driving child transforms; rAF loops CSS could do; transition-time `blur()` over 20px |
| Accessibility | Movement with no `prefers-reduced-motion` handling; ungated `:hover` motion; reduced-motion code that removes all feedback |
| Cohesion and tokens | Near-identical hand-typed cubic-beziers; one bouncy component in a crisp app; group entrances with no stagger; crossfades that double-expose |
| Missed opportunities | Teleporting state; panels with no spatial story; flat rare moments (see find seams below). Report at most 4, tied to observed seams |

## Find Seams

Each seam is a known class of real opportunity. Every candidate still passes the four-question gate.

**Feedback gaps**
- Pressable elements with no `:active` state: subtle press scale.
- Destructive actions confirmed by a plain click where hold-to-confirm would prevent slips: `clip-path` fill on hold, snap-back on release.

**Teleporting state**
- Conditional renders, route content, and sections that appear or vanish instantly: entrance from a small scale plus opacity, never `scale(0)`; `@starting-style` for entry without JS.
- Accordions that snap open: height plus opacity.
- Lists whose items appear or vanish with no bridge (and the list is not high-frequency): CSS transitions, not keyframes, so rapid triggers retarget.

**Spatial story**
- Panels, popovers, and menus with no visual link to their trigger: scale from the trigger origin. Modals stay centered.

**Group entrances**
- Grids or lists that pop in at once on an occasional page: 30 to 80ms non-uniform stagger, one entrance per container, never blocking interaction.

**Gestures**
- Draggable or swipeable elements that snap with no physics: springs, velocity-based dismissal, rubber-banding at boundaries.

**Delight**
- Rare, high-emotion moments rendered flat (first run, empty state, success, celebration). The only tier where bounce and a longer beat are welcome.

Sweep targets: conditional renders with no transition, `onClick` elements with no `:active` or transition styles, `details` and accordion markup, drag handlers, `.map(` renders of entering lists, empty-state and success components.

## Remove Hunt List

**Keyboard and high-frequency**
- Command palette, menu, or dialog opened by a shortcut with enter/exit animation.
- Tab switches, segmented controls, and sidebar navigation that slide or crossfade.
- Route or page transitions inside the app (not marketing pages).
- Hover transforms on rows and list items.

**Decoration**
- Fade-in-on-scroll on every section (`whileInView`, observer reveal classes, AOS, `animate-fade-in` utilities). Marketing pages keep one hero entrance; repeated section reveals still fail.
- Hover scale or lift on cards that are not the primary action.
- Infinite loops that are not loading indicators: pulsing badges, gradient orbs, glowing borders, spinning icons.
- Staggered entrances on lists loaded many times a day.

**Functional data**
- Charts redrawing from zero on every mount or refresh.
- Numbers counting up on page load instead of on a change.
- Table rows animating in when data loads.

**Over-engineering**
- Spinners and skeleton shimmer on operations that resolve in under about 300ms.
- `transition: all`: delete it and list only the properties that need to transition, or none.
