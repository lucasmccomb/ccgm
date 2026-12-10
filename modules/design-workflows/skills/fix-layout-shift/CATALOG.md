# Layout Shift Catalog

Causes of layout shift, grouped by what arrives or changes late. Each row gives the symptom in the report or recording, the cause, and the fix. Every fix follows one rule: make the final size known before the content arrives.

The report names the element that moved. The cause is usually something above or beside it that changed size. Look up the cause, not the element that moved.

## Fonts

| Symptom | Cause | Fix |
| --- | --- | --- |
| Every page shifts a few pixels early in the load; lines break in different places | Web font swaps over a fallback with different metrics (`font-display: swap`) | Fallback `@font-face` matching the web font's metrics (below). `next/font` does this automatically; `fontaine` and Capsize generate it elsewhere |
| Headings shift, body text does not | Display font loads later than the body font or is not preloaded | `<link rel="preload" as="font" type="font/woff2" crossorigin>` for the one or two fonts above the fold, plus a matched fallback |
| Text appears late, then pushes content | `font-display: block` or a long invisible-text period | Matched fallback with `swap`, or `font-display: optional` where any swap is unacceptable (the first visit may show the fallback for the whole page; that is the trade) |
| Bold or italic text jumps separately from regular text | Only the regular weight is preloaded; other weights are synthesized, then swapped | One variable font file for all weights, or preload every weight used above the fold |
| Icons render as letters, squares, or nothing, then pop in | Icon font | Inline SVG icons with `width` and `height` attributes |

A matched fallback changes the letterforms but not the layout:

```css
@font-face {
  font-family: "Inter Fallback";
  src: local("Arial");
  size-adjust: 107%;      /* generated values; do not guess them */
  ascent-override: 90%;
  descent-override: 22%;
  line-gap-override: 0%;
}

body {
  font-family: Inter, "Inter Fallback", system-ui, sans-serif;
}
```

Generate the numbers from the actual font files. Guessed overrides move the shift instead of removing it.

## Images, video, and embeds

| Symptom | Cause | Fix |
| --- | --- | --- |
| Content below an image jumps down when it loads | `<img>` without `width` and `height` | `width` and `height` attributes with the intrinsic size, plus `height: auto; max-width: 100%` in CSS. The browser derives the aspect ratio before the first byte arrives |
| Same, for user-uploaded or CMS images | Dimensions unknown at render | Store width and height at upload and render them. For Markdown or rich text, add dimensions when rendering |
| Avatar slot is 0x0, then 32x32 | Avatar `<img>` with no size, or size only on the loaded image | Size the wrapper, not the image; the fallback (initials, icon) takes the same box |
| `next/image` with `fill` collapses | Parent has no size | Explicit parent size or `aspect-ratio` |
| Video or iframe jumps from 300x150 to its real size | Default replaced-element size | `aspect-ratio: 16 / 9; width: 100%` on the element or wrapper |
| Tweet, Instagram, or map embed grows in steps | Embed script injects content of unknown height | Wrapper with a `min-height` matching the typical rendered height, with the embed loaded inside |
| SVG renders huge, then shrinks | Inline SVG with no `width` and `height` attributes renders at 300x150 or full width until CSS arrives | `width` and `height` attributes on every inline SVG |
| Carousel height changes between slides | Slides differ in height | Fix the height to the tallest slide, or `aspect-ratio` on the track |

## Async data

| Symptom | Cause | Fix |
| --- | --- | --- |
| A section appears between existing ones after load, pushing everything down | Conditional block rendered only when data says it exists ("3 pending invites", an upsell, a warning) | Decide placement before knowing whether it exists: reserve its space, move it where it pushes nothing (end of page, overlay), or render it on the server |
| List area is a small spinner, then a tall list | Loading state much smaller than the content | Skeleton at the content's size (see Skeletons) |
| Filtering, sorting, or paginating collapses the list to a spinner and back | Data cleared while refetching | Keep the previous data on screen while the next loads (`placeholderData: keepPreviousData` in TanStack Query, `keepPreviousData` in SWR) with a quiet pending indicator |
| `<Suspense fallback={null}>` pops content in | Fallback with no size | Fallback at the content's size |
| `React.lazy` or `dynamic()` component appears late and pushes content | Lazy chunk with no placeholder | `loading` fallback at the component's size; do not lazy-load what sits above the fold |
| Table columns re-flow when rows arrive or sort changes | Auto table layout recomputes widths from content | `table-layout: fixed` with explicit column widths, and `tabular-nums` on numeric columns |
| A header count ("Members (12)") appears and shifts its siblings | Count renders only once loaded | Reserve its width, or place it where growth pushes nothing |

## Skeletons

A wrong-size skeleton is a layout shift with extra steps.

| Symptom | Cause | Fix |
| --- | --- | --- |
| Rows grow slightly when real content replaces the skeleton | Text skeleton sized to `font-size` instead of `line-height` (a 14px bar for 14px/20px text is 6px short per line) | Skeleton bars sit inside a box of the line's full `line-height` |
| List grows or shrinks on load | Skeleton shows a fixed 3 rows, data has 10 or 1 | Skeleton count from the page size, or the count from the last visit |
| Spacing between items changes on load | Skeleton has different padding, margins, or gaps than the real component | Render the real component in a loading state (`<Row loading />`) so the skeleton cannot drift |
| Card heights change on load | Skeleton lacks an optional line the real card has (description, tags) | Include every line the typical item has |

## Text and numbers

| Symptom | Cause | Fix |
| --- | --- | --- |
| Text next to a number jitters on update (timers, prices, counters, progress) | Proportional digits: "1" is narrower than "0" | `font-variant-numeric: tabular-nums` |
| A count going from 9 to 10, or "9m" to "10m", pushes neighbors | The string gets longer | `min-width` in `ch` for the realistic maximum, or place it where growth pushes nothing (right-aligned at the end of a row) |
| A button resizes when its label changes (Save to Saving..., Copy to Copied!, Follow to Following) | Button width follows the current label | Stack every label in one grid cell and hide inactive ones with `visibility: hidden`, so the button is always as wide as its longest label (below) |
| A button resizes when a spinner replaces its label | Spinner is narrower than the text | Keep the text in place with `visibility: hidden` and lay the spinner over it |
| Text shifts when it turns bold on hover or selection | Bold text is wider | Reserve the bold width with a hidden bold copy (below) |
| A line reflows while a variable font's weight animates | Weight changes width | Reserve the bold width, or animate something that does not change width |

Widest-label button:

```css
.button-labels {
  display: inline-grid;
}

.button-labels > * {
  grid-area: 1 / 1;
}

.button-labels > [data-hidden] {
  visibility: hidden;
}
```

Hidden bold copy for tabs and nav links:

```css
.tab::after {
  content: attr(data-text);
  font-weight: 600;
  visibility: hidden;
  display: block;
  height: 0;
  overflow: hidden;
}
```

## Interaction states

| Symptom | Cause | Fix |
| --- | --- | --- |
| A card or tab nudges 1 to 2px on hover, focus, or selection | A border appears only in that state | Transparent border in every state, colored in the active one; or `box-shadow` or `outline` instead of `border` |
| Submit button moves down when an error appears | Error message rendered into the flow under the input | Reserve one line per input for the message, or show errors where they push nothing (a summary above the form) |
| A "Saved" or "Copied" label appears beside a button and pushes it | Inline status inserted into the flow | Reserve its space, or show it as a tooltip or toast |
| A toast pushes page content | Toast rendered in the document flow | Toasts are fixed-position overlays |
| A row of items rearranges when one expands | Inline expansion | Expected when the user clicked it. If it happens on its own (an auto-expanding preview), reserve the space or use an overlay |
| Content moves a second after a click, not during it | The click's result arrived late and was inserted | Late results are not expected movement: show the pending state at its final size immediately, then fill it |

## Scrollbars and overlays

Test with scrollbars always visible (macOS: System Settings, Appearance, Show scroll bars, Always). Overlay scrollbars hide this whole class of bug from the developer, not from Windows users. Headless Chrome in Playwright passes `--hide-scrollbars` by default, which hides this class from the harness; launch with `ignoreDefaultArgs: ["--hide-scrollbars"]`.

| Symptom | Cause | Fix |
| --- | --- | --- |
| The whole page shifts left by about 15px when data arrives | The page became long enough to scroll, so a scrollbar appeared | `scrollbar-gutter: stable` on `html` |
| The page shifts right when a dialog or menu opens | Scroll lock sets `overflow: hidden` on `body`, removing the scrollbar | `scrollbar-gutter: stable` on `html`, or compensate with `padding-right` equal to the scrollbar width (Radix and React Aria do this; check fixed headers get it too) |
| A cookie banner or announcement bar slides in at the top and pushes the page | Banner inserted in flow after load | Render it on the server so it exists at first paint, or make it a fixed overlay at the bottom |
| A "new version available" bar pushes content mid-session | Same, after load | Fixed overlay or toast |

## Viewport units on mobile

| Symptom | Cause | Fix |
| --- | --- | --- |
| Full-height sections resize while scrolling on a phone | `dvh` tracks the browser toolbar as it collapses, so layout recomputes mid-scroll | `svh` for layout heights (the small, stable viewport); `dvh` only for full-screen overlays that should follow the toolbar |
| The bottom of a `100vh` hero hides behind the toolbar | `vh` is the large viewport on mobile | `svh` |
| Content shifts sideways by the scrollbar's width | `100vw` includes the scrollbar | `width: 100%` |

## Server rendering and hydration

The server renders one layout, the client renders another, and the user watches the swap.

| Symptom | Cause | Fix |
| --- | --- | --- |
| Header shows "Sign in", then swaps to an avatar and menu | Auth state read only on the client | Read the session on the server. Where that is impossible, render a placeholder at the signed-in layout's size |
| Sidebar renders open, then collapses (or the reverse) | Collapsed state stored in `localStorage` | Store it in a cookie and read it on the server |
| Theme toggle icon, logo, or theme-dependent layout swaps after load | Theme resolved on the client | Blocking inline script in `<head>` that sets a `data-theme` attribute before paint, with CSS keyed off it |
| Mobile layout renders, then desktop (or the reverse) | `useMediaQuery` returns a default on the server | CSS media queries for layout; JS media queries for behavior only |
| Component renders nothing, then appears | `if (!mounted) return null` | Render the server-safe version at the same size, not nothing |
| Dates or numbers change length after hydration | Server and client format with different locale or time zone | Pass the user's locale and time zone to the server, or render a fixed-width placeholder |
| Unstyled content flashes, then reflows | Route CSS arrives after the HTML (late chunk, runtime CSS-in-JS) | Critical CSS in `<head>`; server-side style extraction for CSS-in-JS |

## Scroll position

| Symptom | Cause | Fix |
| --- | --- | --- |
| Content being read moves when something loads above it | Items, images, or ads inserted above the viewport | Scroll anchoring: `overflow-anchor: auto` is the default where supported, but Safari support has lagged, so check it. Better: never insert above the reader; show a "3 new posts" pill and insert on click |
| Loading older messages at the top of a chat jumps the view | Content prepended without preserving position | Measure `scrollHeight` before inserting and add the difference to `scrollTop` after |
| A link to `#section` lands in the wrong place | Content above the target loaded after the scroll | Reserve space for content above (the other fixes here), and `scroll-margin-top` for sticky headers |
| Back navigation restores the wrong position | The list was not loaded when the position was restored | Restore after data is ready, or cache the list so it renders at once |
| Infinite scroll jumps when the next page appends | Sentinel or footer re-measured, or items above the viewport re-render | Append below only; fixed item heights or reserved placeholders; no reordering of loaded items |

## Third-party content

| Symptom | Cause | Fix |
| --- | --- | --- |
| Ad slot collapses, expands, or changes size | Ad size unknown until filled | `min-height` for the most common size served in that slot; never collapse an empty slot after load |
| Chat widget, consent manager, or feedback tab pushes content | Widget injected into the flow | Fixed-position overlay |
| Embedded third-party content shifts internally | Shifts inside cross-origin iframes are not reported to the page | Inspect the recording; reserve the iframe's size from outside |

## Animation

| Symptom | Cause | Fix |
| --- | --- | --- |
| Elements around an animating element move during the animation | Animating `height`, `width`, `top`, `margin`, or `padding` moves neighbors | `transform` and `opacity` for motion that should not affect layout. If the neighbors should move (an accordion), that is expected movement, not a shift |
| A sticky header changes height when it becomes sticky, shifting content under it | Header shrinks or grows on scroll | Keep the in-flow height constant; scale its contents with `transform` |

## What the measurement misses

The Layout Instability API reports elements whose start position changed between frames. It does not report:

- movement done with `transform` (by design: transforms do not affect layout),
- shifts inside cross-origin iframes,
- an element that grows without moving anything (a box growing at the bottom of the page),
- shifts entirely outside the viewport,
- any shift in Safari, which lacks the API (step through a screen recording frame by frame).

It also hides shifts within 500 ms of input from the CLS total (`hadRecentInput`). Read the all-entries list, not only the CLS number.

Text whose width changes in place is the most common miss: if nothing beside it moves, the API sees nothing, but the user sees the text jitter. Check numbers, timers, and labels by inspecting recordings or by comparing element widths before and after each update.
