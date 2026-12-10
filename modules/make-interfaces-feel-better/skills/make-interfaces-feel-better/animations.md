# Animations

Motion gate, easing and duration tokens, interruptible animations, enter/exit transitions, and contextual icon animations.

## Should It Animate?

Answer before writing any motion.

| Question | Answer | Result |
| --- | --- | --- |
| How often does the user trigger it? | 100+ times a day, or from the keyboard (command palette on Cmd+K, list navigation, shortcuts) | No animation, not even a fade |
| Does the motion explain something (origin, state change, spatial relation)? | No | No animation |
| Is it a deliberate action (open modal, expand panel) or a system response (hover, validation, tooltip)? | Deliberate: slower, up to 500ms for modals, drawers, and sheets. System response: snap, under about 200ms. Toasts are their own case (see the duration table) | Match speed to kind |

## Easing and Duration Tokens

Never use `ease-in` for UI: it starts slow and delays the response the user is waiting for. Enters and exits both use ease-out. Use `ease-in-out` only for on-screen movement. Built-in CSS curves are weak; use the custom curves.

```css
:root {
  --ease-out: cubic-bezier(0.23, 1, 0.32, 1);
  --ease-in-out: cubic-bezier(0.77, 0, 0.175, 1);
  --ease-drawer: cubic-bezier(0.32, 0.72, 0, 1);
}
```

Tailwind v4 exposes the same tokens as `ease-out`, `ease-in-out`, and `ease-drawer` utilities (this overrides the built-in `ease-out` and `ease-in-out`):

```css
@theme {
  --ease-out: cubic-bezier(0.23, 1, 0.32, 1);
  --ease-in-out: cubic-bezier(0.77, 0, 0.175, 1);
  --ease-drawer: cubic-bezier(0.32, 0.72, 0, 1);
}
```

| Element | Duration |
| --- | --- |
| Press feedback | 100-160ms |
| Tooltip | 125-200ms |
| Dropdown, popover | 150-250ms |
| Toast (enters from an edge) | 300-400ms |
| Modal, drawer, sheet | 200-500ms |

System responses (hover, validation, tooltip) stay under about 200ms. Everything else stays under 300ms, except toasts and large surfaces (modals, drawers, sheets) as in the table. Exits run roughly 75% of the enter duration.

Asymmetric timing: deliberate actions (a hold-to-confirm, opening a large panel) may run slower; the release or cancel snaps back fast (about 150-200ms).

Springs: describe them by duration and bounce (motion: `{ type: "spring", duration: 0.3, bounce: 0 }`). Keep bounce at 0 by default. Use 0.1-0.3 only after a gesture release (drag, flick), seeded with the release velocity so the motion continues from the finger. Springs carry velocity through an interruption, which a fixed-duration tween cannot.

## Interruptible Animations

Users change intent mid-interaction. If animations aren't interruptible, the interface feels broken.

### CSS Transitions vs. Keyframes

| | CSS Transitions | CSS Keyframe Animations |
| --- | --- | --- |
| **Behavior** | Interpolate toward latest state | Run on a fixed timeline |
| **Interruptible** | Yes — retargets mid-animation | No — restarts from beginning |
| **Use for** | Interactive state changes (hover, toggle, open/close) | Staged sequences that run once (enter animations, loading) |
| **Duration** | Adapts to remaining distance | Fixed regardless of state |

```css
/* Good — interruptible transition for a toggle */
.drawer {
  transform: translateX(-100%);
  transition: transform 200ms ease-out;
}
.drawer.open {
  transform: translateX(0);
}

/* Clicking again mid-animation smoothly reverses — no jank */
```

```css
/* Bad — keyframe animation for interactive element */
.drawer.open {
  animation: slideIn 200ms ease-out forwards;
}

/* Closing mid-animation snaps or restarts — feels broken */
```

**Rule:** Always prefer CSS transitions for interactive elements. Reserve keyframes for one-shot sequences. The one exception is mount/unmount motion with Radix (see "Popover and Dropdown Origin"): Radix Presence waits for CSS animations, not transitions, so those use keyframes keyed on `data-state`.

## Enter Animations: Split and Stagger

Stagger only first-load group entrances (a page hero, an onboarding step, an initial list). The blur + translate enter below suits occasional or decorative entrances, not frequent UI.

- 30-80ms per item in product UI; keep the total under ~300ms.
- No stagger on high-frequency or keyboard-triggered UI (see "Should It Animate?").
- Animate a parent or its children, never both.

### Step by Step

1. **Split** into logical groups (title, description, buttons)
2. **Stagger** with 30-80ms delay between groups
3. **Combine** `opacity`, `blur`, and `translateY` for the enter effect

### Code Example

```tsx
// Motion (Framer Motion) — staggered enter
function PageHeader() {
  return (
    <motion.div
      initial="hidden"
      animate="visible"
      variants={{
        visible: { transition: { staggerChildren: 0.06 } },
      }}
    >
      <motion.h1
        variants={{
          hidden: { opacity: 0, y: 12, filter: "blur(4px)" },
          visible: { opacity: 1, y: 0, filter: "blur(0px)" },
        }}
      >
        Welcome
      </motion.h1>

      <motion.p
        variants={{
          hidden: { opacity: 0, y: 12, filter: "blur(4px)" },
          visible: { opacity: 1, y: 0, filter: "blur(0px)" },
        }}
      >
        A description of the page.
      </motion.p>

      <motion.div
        variants={{
          hidden: { opacity: 0, y: 12, filter: "blur(4px)" },
          visible: { opacity: 1, y: 0, filter: "blur(0px)" },
        }}
      >
        <Button>Get started</Button>
      </motion.div>
    </motion.div>
  );
}
```

### CSS-Only Stagger

```css
.stagger-item {
  opacity: 0;
  transform: translateY(12px);
  filter: blur(4px);
  animation: fadeInUp 250ms var(--ease-out) forwards;
}

.stagger-item:nth-child(1) { animation-delay: 0ms; }
.stagger-item:nth-child(2) { animation-delay: 60ms; }
.stagger-item:nth-child(3) { animation-delay: 120ms; }

@keyframes fadeInUp {
  to {
    opacity: 1;
    transform: translateY(0);
    filter: blur(0);
  }
}
```

## Exit Animations

Exit animations should be softer and less attention-grabbing than enter animations. The user's focus is moving to the next thing — don't fight for attention.

### Subtle Exit (Recommended)

```tsx
// Small fixed translateY — indicates direction without drama
<motion.div
  exit={{
    opacity: 0,
    y: -12,
    filter: "blur(4px)",
    transition: { duration: 0.15, ease: [0.23, 1, 0.32, 1] },
  }}
>
  {content}
</motion.div>
```

### Edge Exit (Components That Entered From an Edge)

```tsx
// Toasts, drawers, and sheets exit the way they came
<motion.div
  exit={{
    opacity: 0,
    x: "-100%",
    transition: { duration: 0.2, ease: [0.23, 1, 0.32, 1] },
  }}
>
  {content}
</motion.div>
```

### Good vs. Bad

```css
/* Good — subtle exit */
.item-exit {
  opacity: 0;
  transform: translateY(-12px);
  transition: opacity 150ms var(--ease-out), transform 150ms var(--ease-out);
}

/* Bad — dramatic exit that steals focus */
.item-exit {
  opacity: 0;
  transform: translateY(-100%) scale(0.5);
  transition: all 400ms ease-out;
}

/* Bad — no exit animation at all (element just vanishes) */
.item-exit {
  display: none;
}
```

**Key points:**
- In-place content (list items, swapped text, inline panels): small fixed `translateY` (e.g., `-12px`), not the full container height
- Components that entered from an edge (toasts, drawers, sheets): exit toward that edge
- Always ease-out on exits, never `ease-in`
- Exit duration is roughly 75% of the enter duration (225ms enter, ~170ms exit); the samples above round to 150-200ms
- Don't remove exit animations entirely — subtle motion preserves context

## Contextual Icon Animations

When icons appear or disappear contextually (on hover, on state change), animate them with `opacity`, `scale`, and `blur` rather than just toggling visibility.

### Motion Example

```tsx
import { AnimatePresence, motion } from "motion/react";

function IconButton({ isActive, icon: Icon }) {
  return (
    <button>
      <AnimatePresence mode="popLayout">
        <motion.span
          key={isActive ? "active" : "inactive"}
          initial={{ opacity: 0, scale: 0.25, filter: "blur(4px)" }}
          animate={{ opacity: 1, scale: 1, filter: "blur(0px)" }}
          exit={{ opacity: 0, scale: 0.25, filter: "blur(4px)" }}
          transition={{ type: "spring", duration: 0.3, bounce: 0 }}
        >
          <Icon />
        </motion.span>
      </AnimatePresence>
    </button>
  );
}
```

### CSS Transition Approach (No Motion)

If the project doesn't use Motion (Framer Motion), keep both icons in the DOM and cross-fade them with CSS transitions. Because neither icon unmounts, both enter and exit animate smoothly.

The trick: one icon is absolutely positioned on top of the other. Toggling state cross-fades them — the entering icon scales up from `0.25` while the exiting icon scales down to `0.25`, both with opacity and blur.

```tsx
function IconButton({ isActive, ActiveIcon, InactiveIcon }) {
  return (
    <button>
      <div className="relative">
        <div
          className={cn(
            "absolute inset-0 flex items-center justify-center",
            "transition-[opacity,filter,scale] duration-300",
            "ease-[cubic-bezier(0.2,0,0,1)]",
            isActive
              ? "scale-100 opacity-100 blur-0"
              : "scale-[0.25] opacity-0 blur-[4px]"
          )}
        >
          <ActiveIcon />
        </div>
        <div
          className={cn(
            "transition-[opacity,filter,scale] duration-300",
            "ease-[cubic-bezier(0.2,0,0,1)]",
            isActive
              ? "scale-[0.25] opacity-0 blur-[4px]"
              : "scale-100 opacity-100 blur-0"
          )}
        >
          <InactiveIcon />
        </div>
      </div>
    </button>
  );
}
```

The non-absolute icon (InactiveIcon) defines the layout size. The absolute icon (ActiveIcon) overlays it without affecting flow.

### Choosing Between Motion and CSS

| | Motion (Framer Motion) | CSS transitions (both icons in DOM) |
| --- | --- | --- |
| **Enter animation** | Yes | Yes |
| **Exit animation** | Yes (via `AnimatePresence`) | Yes (cross-fade — icon never unmounts) |
| **Spring physics** | Yes | No — use `cubic-bezier(0.2, 0, 0, 1)` as approximation |
| **When to use** | Project already uses `motion/react` | No motion dependency, or keeping bundle small |

**Rule:** Check the project's `package.json` for `motion` or `framer-motion`. If present, use the Motion approach. If not, use the CSS cross-fade pattern — don't add a dependency just for icon transitions.

### When to Animate Icons

| Animate | Don't animate |
| --- | --- |
| Icons that appear on hover (action buttons) | Static navigation icons |
| State change icons (play → pause, like → liked) | Decorative icons |
| Icons in contextual toolbars | Icons that are always visible |
| Loading/success state indicators | Icon labels (text next to icon) |

**Important:** Always use exactly these values for contextual icon animations — do not deviate:
- `scale`: `0.25` → `1` (never use `0.5` or `0.6`)
- `opacity`: `0` → `1`
- `filter`: `"blur(4px)"` → `"blur(0px)"`
- `transition`: `{ type: "spring", duration: 0.3, bounce: 0 }` — **bounce must always be `0`**, never `0.1` or any other value

## Scale on Press

A subtle scale-down on click gives buttons tactile feedback. Always use `scale(0.96)`. Never use a value smaller than `0.95` — anything below feels exaggerated. Use CSS transitions for interruptibility — if the user releases mid-press, it should smoothly return.

Not every button needs this. Add a `static` prop to your button component that disables the scale effect when the motion would be distracting.

### CSS Example

```css
.button {
  transition-property: scale;
  transition-duration: 150ms;
  transition-timing-function: ease-out;
}

.button:active {
  scale: 0.96;
}
```

### Tailwind Example

```tsx
<button className="transition-transform duration-150 ease-out active:scale-[0.96]">
  Click me
</button>
```

### Motion Example

```tsx
<motion.button whileTap={{ scale: 0.96 }}>
  Click me
</motion.button>
```

### Static Prop Pattern

Extract the scale class into a variable and conditionally apply it based on a `static` prop:

```tsx
const tapScale = "active:not-disabled:scale-[0.96]";

function Button({ static: isStatic, className, children, ...props }) {
  return (
    <button
      className={cn(
        "transition-transform duration-150 ease-out",
        !isStatic && tapScale,
        className,
      )}
      {...props}
    >
      {children}
    </button>
  );
}

// Usage
<Button>Click me</Button>           {/* scales on press */}
<Button static>Submit</Button>       {/* no scale */}
```

## Popover and Dropdown Origin

Popovers and dropdowns scale from the trigger. Radix exposes the transform origin as a CSS variable, e.g. `origin-(--radix-dropdown-menu-content-transform-origin)` in Tailwind v4 (`--radix-popover-content-transform-origin` for popovers). Modals stay centered.

Never animate from `scale(0)`. Start at `0.9`-`0.97` with `opacity: 0`.

Radix keeps a closing element mounted only while a CSS animation runs, and a transition cannot run on mount, so popovers use `@keyframes` keyed on `data-state`. This is the one exception to "prefer transitions".

```css
.popover {
  transform-origin: var(--radix-popover-content-transform-origin);
}
.popover[data-state="open"] {
  animation: popover-in 150ms var(--ease-out);
}
.popover[data-state="closed"] {
  animation: popover-out 120ms var(--ease-out) forwards;
}
@keyframes popover-in {
  from { opacity: 0; transform: scale(0.95); }
}
@keyframes popover-out {
  to { opacity: 0; transform: scale(0.95); }
}
```

## Hover Gating

Touch devices fire hover on tap and the state sticks. Gate hover styles:

```css
@media (hover: hover) and (pointer: fine) {
  .card:hover { box-shadow: var(--shadow-border-hover); }
}
```

Tailwind v4's `hover:` variant gates on `(hover: hover)` only, so Android touch devices that report hover can still stick. Where that matters, define a custom variant and use `hover-fine:` in place of `hover:`:

```css
@custom-variant hover-fine {
  @media (hover: hover) and (pointer: fine) {
    &:hover { @slot; }
  }
}
```

## Reduced Motion

Reduced motion means gentler, not zero. Keep opacity and color transitions; remove movement (translate, scale, press-shrink, blur-in travel).

```css
@media (prefers-reduced-motion: reduce) {
  .stagger-item { transform: none; filter: none; }
  .button:active { scale: 1; }
}
```

Do not blanket-disable with `animation: none` or `transition: none`; that removes the state feedback that opacity and color carry.

## Skip Animation on Page Load

Use `initial={false}` on `AnimatePresence` to prevent enter animations from firing on first render. Elements that are already in their default state shouldn't animate in on page load — only on subsequent state changes.

### When It Works

```tsx
// Good — icon doesn't animate in on mount, only on state change
<AnimatePresence initial={false} mode="popLayout">
  <motion.span
    key={isActive ? "active" : "inactive"}
    initial={{ opacity: 0, scale: 0.25, filter: "blur(4px)" }}
    animate={{ opacity: 1, scale: 1, filter: "blur(0px)" }}
    exit={{ opacity: 0, scale: 0.25, filter: "blur(4px)" }}
  >
    <Icon />
  </motion.span>
</AnimatePresence>
```

Works well for: icon swaps, toggles, tabs, segmented controls — anything that has a default state on page load.

### When It Breaks

Don't use `initial={false}` when the component relies on its `initial` prop to set up a first-time enter animation, like a staggered page hero or a loading state. In those cases, removing the initial animation skips the entire entrance.

```tsx
// Bad — initial={false} would skip the staggered page enter entirely
<AnimatePresence initial={false}>
  <motion.div initial="hidden" animate="visible" variants={...}>
    ...
  </motion.div>
</AnimatePresence>
```

Verify the component still looks right on a full page refresh before applying this.

Motion guidance adapted from Emil Kowalski's skills (MIT), https://github.com/emilkowalski/skills
