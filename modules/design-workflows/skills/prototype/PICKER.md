# The Picker

The picker is harness chrome. Its look is not a design decision and stays identical across projects, so it never reads as part of the design being judged. Do not restyle it with project tokens, fonts, or colors. Only the variant names and count change per run.

## Look

- Fixed pill, bottom-center, 24px from the edge, highest z-index.
- Dark glass (`rgba(10, 10, 10, 0.82)`, backdrop blur) so it works on light and dark pages. Not theme-aware.
- Small system-font text (13px), 28px-tall items with 12px side padding.
- Inactive items at 55% white, active at full white. A highlight pill (12% white) sits behind the active item.
- `data-position="top"` moves it to the top. Set it only when a variant occupies bottom-center (toast stack, bottom sheet, dock). Nothing else about the picker moves.
- Replay button (`↻`) and its divider render only when at least one variant has an entrance or state animation to re-trigger.

## Markup

```html
<nav class="proto-picker" aria-label="Prototype variants">
  <span class="proto-picker-highlight" aria-hidden="true"></span>
  <button class="proto-picker-item" data-active aria-current="true">Quiet</button>
  <button class="proto-picker-item">Editorial</button>
  <span class="proto-picker-divider" aria-hidden="true"></span>
  <button class="proto-picker-item proto-picker-replay" aria-label="Replay animation (R)">↻</button>
</nav>
```

In a framework, keep the class names and structure; only the rendering syntax changes.

## Minimal CSS

```css
.proto-picker {
  position: fixed; bottom: 24px; left: 50%; transform: translateX(-50%);
  z-index: 2147483647; display: flex; align-items: center; gap: 2px; padding: 4px;
  border-radius: 999px; background: rgba(10, 10, 10, 0.82);
  backdrop-filter: blur(12px) saturate(1.4);
  font: 13px/1 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  user-select: none;
}
.proto-picker[data-position="top"] { bottom: auto; top: 24px; }
.proto-picker-highlight {
  position: absolute; top: 4px; left: 0; height: 28px;
  border-radius: 999px; background: rgba(255, 255, 255, 0.12);
}
/* Slide only after first paint (data-ready), so load does not animate. */
.proto-picker[data-ready] .proto-picker-highlight {
  transition: transform 250ms cubic-bezier(0.23, 1, 0.32, 1),
              width 250ms cubic-bezier(0.23, 1, 0.32, 1);
}
@media (prefers-reduced-motion: reduce) {
  .proto-picker[data-ready] .proto-picker-highlight { transition: none; }
}
.proto-picker-item {
  position: relative; height: 28px; padding: 0 12px; border: 0; border-radius: 999px;
  background: transparent; color: rgba(255, 255, 255, 0.55); font: inherit; cursor: pointer;
}
.proto-picker-item[data-active] { color: #fff; }
.proto-picker-item:focus-visible { outline: 2px solid rgba(255, 255, 255, 0.4); outline-offset: 2px; }
.proto-picker-divider { width: 1px; height: 16px; margin: 0 4px; background: rgba(255, 255, 255, 0.12); }
```

The `width` transition on the highlight is a deliberate exception to the transform-and-opacity preference: the element is absolutely positioned with no layout dependents.

## Behavior Contract

- Keys `1` to `N` and `←` / `→` switch variants; `R` replays. Ignore key events when focus is in an input, textarea, select, or contenteditable, or when a modifier is held.
- Clicking an item switches to it. Exactly one item carries `data-active` and `aria-current="true"` at any time, and the highlight slides to it.
- The selection persists across reload in the URL (`?v=2`), falling back to variant 1. The highlight takes its first position without animating; add `data-ready` after first paint.
- Switching re-mounts the variant, so entrance animations re-run. Replay re-mounts without switching.
- The variant swap is instant. Only the highlight slides.

## Wiring Sketch

For the standalone HTML branch. In a framework, use state and a keyed re-mount instead.

```js
// `variants`: array of render functions in picker order. Needs a #stage element.
function setActive(i) {
  current = i;
  items.forEach((el, j) => el.toggleAttribute('data-active', j === i));
  highlight.style.width = items[i].offsetWidth + 'px';
  highlight.style.transform = `translateX(${items[i].offsetLeft}px)`;
  const url = new URL(location); url.searchParams.set('v', i + 1);
  history.replaceState(null, '', url);
  mount(i);
}
function mount(i) { // clear, then render next frame so entrance animations re-run
  stage.innerHTML = '';
  requestAnimationFrame(() => { stage.innerHTML = variants[i](); });
}
```

Add `aria-current` handling, the click and keydown listeners from the contract, a `resize` listener that repositions the highlight, and a double `requestAnimationFrame` that sets `data-ready`.
