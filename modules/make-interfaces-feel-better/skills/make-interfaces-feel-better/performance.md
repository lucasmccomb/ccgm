# Performance

Transition specificity and GPU compositing hints.

## Transition Only What Changes

Never use `transition: all` or Tailwind's `transition` shorthand (which maps to `transition-property: all`). Always specify the exact properties that change.

### Why

- `transition: all` forces the browser to watch every property for changes
- Causes unexpected transitions on properties you didn't intend to animate (colors, padding, shadows)
- Prevents browser optimizations

### CSS Example

```css
/* Good — only transition what changes */
.button {
  transition-property: scale, background-color;
  transition-duration: 150ms;
  transition-timing-function: ease-out;
}

/* Bad — transition everything */
.button {
  transition: all 150ms ease-out;
}
```

### Tailwind

```tsx
// Good — explicit properties
<button className="transition-[scale,background-color] duration-150 ease-out">

// Bad — transition all
<button className="transition duration-150 ease-out">
```

### Tailwind `transition-transform` Note

`transition-transform` in Tailwind maps to `transition-property: transform, translate, scale, rotate` — it covers all transform-related properties, not just `transform`. Use this when you're only animating transforms. For multiple non-transform properties, use the bracket syntax: `transition-[scale,opacity,filter]`.

## Use `will-change` Sparingly

`will-change` hints the browser to pre-promote an element to its own GPU compositing layer. Without it, the browser promotes the element only when the animation starts — that one-time layer promotion can cause a micro-stutter on the first frame.

This particularly helps when an element is changing `scale`, `rotation`, or moving around with `transform`. For other properties, it doesn't help much — the browser can't composite them on the GPU anyway.

### Rules

```css
/* Good — specific property that benefits from GPU compositing */
.animated-card {
  will-change: transform;
}

/* Good — multiple compositor-friendly properties */
.animated-card {
  will-change: transform, opacity;
}

/* Bad — never use will-change: all */
.animated-card {
  will-change: all;
}

/* Bad — properties that can't be GPU-composited anyway */
.animated-card {
  will-change: background-color, padding;
}
```

### Useful Properties

| Property | GPU-compositable | Worth using `will-change` |
| --- | --- | --- |
| `transform` | Yes | Yes |
| `opacity` | Yes | Yes |
| `filter` (blur, brightness) | Varies by browser; measure | Yes, for small blur |
| `clip-path` | Varies by browser; measure | Only if measured |
| `top`, `left`, `width`, `height` | No | No |
| `background`, `border`, `color` | No | No |

### When to Skip

Modern browsers are already good at optimizing on their own. Only add `will-change` when you notice first-frame stutter — Safari in particular benefits from it. Don't add it preemptively to every animated element; each extra compositing layer costs memory.

## Animation Jank Symptoms

| Symptom | Cause | Fix |
| --- | --- | --- |
| Drawer or container lags more as its list grows | An inherited CSS variable (vaul-style `--drawer-translate`) updated per frame on the parent forces style recalc on every child | Set `transform` on the moving element directly |
| Drag or scroll-linked animation stutters under React | Animating through React state re-renders every frame | Write to `ref.current.style`, or use a Motion value |
| Motion animation drops frames while the main thread is busy | `x` / `y` shorthand runs on the main thread in Motion before 14.2 (per Motion's release notes) | If frames drop on a busy page, animate a `transform` string instead of `x`/`y` (works on any version) |
| Blur animation is slow | Blur radius over ~20px is expensive | Keep blur at or under 20px; shrink the blurred area |

Compositing of `clip-path` and `filter` differs across browsers. Measure in the target browsers before relying on either.

Motion guidance adapted from Emil Kowalski's skills (MIT), https://github.com/emilkowalski/skills
