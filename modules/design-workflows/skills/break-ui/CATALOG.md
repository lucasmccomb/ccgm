# Break UI Catalog

Realistic values that break UI, grouped by value kind, followed by the failure-signature table. Use the rows that match the fields in the Phase 1 table. Each value is something a real user can produce.

Use `example.com`, `example.org`, or `.test` domains for emails and URLs so the fixture never points at a real inbox or site.

## People and names

| Value | Breaks |
| --- | --- |
| `Aleksandra Wiśniewska-Kowalczyk` | Long, hyphenated, diacritics; wraps to two lines, and the hyphen is a line-break point |
| `Christopher Alexander Montgomery III` | Long with a suffix; naive first + last initials give `CI` |
| `Konstantin Oberhauser-Wettstein` | Long compound; overflows single-line rows |
| `Jo` | Two letters; leaves the name column mostly empty |
| `J` | One letter; single-character initials, tiny click target if the name is the link |
| `Ólafur Darri Ólafsson` | Leading accented capital; uppercase and sort logic, initials `ÓÓ` |
| `Đặng Thị Ngọc Hân` | Stacked Vietnamese diacritics; clipped by tight `line-height` with `overflow: hidden` |
| `王秀英` | CJK, no spaces; "first + last word" initials find one word, and CJK text breaks anywhere or nowhere without word-break rules |
| `نور الهدى عبد الرحمن` | RTL; punctuation and icons land on the wrong side without `dir="auto"` |
| `Seán O'Brien-Ó Súilleabháin` | Apostrophe and accents; escaping, initials, search |
| `María José de la Cruz y Fernández` | Lowercase particles; initials `Md` or `MF`, last-name sorting |
| `dana` | All lowercase; initials should still be uppercase |
| `🦊 Fox` | Emoji first; `.charAt(0)` returns half a surrogate pair (`�`) |
| `👩🏽‍💻 Priya` | ZWJ emoji sequence; `.length` is 7 or more, slicing splits it into pieces |
| `  Sam   Lee ` | Leading, trailing, and repeated spaces; initials from empty words |
| `Zoë` typed as `Zoe` + combining diaeresis | Decomposed Unicode; `.length` and slicing split the accent from the letter |
| *(missing)* | No name, only an email; the UI needs a fallback |

## Emails, URLs, identifiers

Unbreakable strings have no spaces, so the browser has nowhere to wrap them.

| Value | Breaks |
| --- | --- |
| `bartholomew.fitzgerald@northwind-industries-holdings.example.com` | Pushes every sibling off the row without `overflow-wrap: anywhere` |
| `a@b.test` | Shortest realistic; a layout built for long emails looks empty |
| `first.last+billing-notifications@example.com` | Plus-addressing; validation rejecting `+`, truncation hiding the meaningful part |
| `ops@sub.department.region.example.test` | Many subdomains; domain extraction logic |
| `https://example.com/workspaces/acme/projects/q3-launch/docs/9f8e7d6c5b4a?tab=comments&filter=unresolved` | Long URL; overflow, and end-truncation hides the part that differs |
| `9f8e7d6c-5b4a-4c3d-8e2f-1a0b9c8d7e6f` | UUID; monospace width, middle-truncation candidate |
| `Q3 Board Deck — FINAL (revised) v12 [approved by legal].pdf` | File name; end-truncation hides version and extension; brackets and dashes in paths |
| `IMG_20250914_183022_HDR_portrait_edited_edited.HEIC` | Camera file name; unbreakable, uppercase extension |
| `@a` and `@thisisaverylongusernamethatisallowed` | Handle extremes |

## Labels, titles, and copy from data

| Value | Breaks |
| --- | --- |
| `Senior Product Design Engineer, Platform Infrastructure` | Long job title; wraps to three lines in a secondary slot |
| `Invitation expired 12 days ago` | Long status badge; wraps or squeezes the name column |
| `Benachrichtigungseinstellungen` | German compound (30 characters, no spaces); label overflow, unbreakable |
| `Paramètres de confidentialité et de sécurité` | French expansion of "Privacy & security"; translated UI copy runs about 30% longer |
| Twelve tags on one item (`design`, `frontend`, `q3`, `urgent`, `needs-review`, ...) | Tag rows wrap into a wall; needs a `+8` overflow |
| A tag named `customer-feedback-from-enterprise-onboarding` | One tag wider than its container |
| `Untitled`, empty string, `   ` | Missing title; collapsed heading, zero-height row |
| `<script>alert(1)</script>`, `&amp;`, `**bold**` | Escaping; must render as literal text |
| `Line one` + newline + `Line two` | Newline in a single-line field; doubles row height or is silently dropped |
| A 2,000-character pasted description | Clamps, "show more", textarea growth |

## Numbers and money

| Value | Breaks |
| --- | --- |
| `0` | Zero states: "0 members", empty progress bar, division by zero in percentages |
| `1` | Plurals: "1 members", "1 days ago" |
| `1284` | Needs a thousands separator: `1,284` |
| `1000000` | Count badge width; use compact form `1M` where precision does not matter |
| `12345678.9` as currency | `$12,345,678.90`; overflows total columns |
| `-42.5` | Negative sign, red-color logic, parentheses in accounting formats |
| `0.1 + 0.2` | `0.30000000000000004` rendered raw (float sums) |
| `142%` and `-3%` | Progress bars and meters past their bounds |
| `null`, `undefined`, `NaN` | Rendered literally |
| `1.284` in `de-DE` vs `1,284` in `en-US` | Hardcoded separators are wrong for half the world |
| A value that changes live (`99` to `100`) | Width jump and jitter without `tabular-nums` |

## Collections

| Value | Breaks |
| --- | --- |
| 0 items | The empty state, and whether one exists at all |
| 1 item | Grids that look broken with one card; "1 of 1" |
| Exactly page size, and page size + 1 | Off-by-one in "Showing 40 of 40"; pagination showing an empty page 2 |
| 1,000+ items, unpaginated | Scroll performance, render time, memory; "Showing 40 of 1,284" copy |
| One item 10x the size of the others | Masonry and grid rows stretching to the tallest item |
| Items with identical names | Lists where the name is the only distinguishing field |

## Time

| Value | Breaks |
| --- | --- |
| Now | "0 seconds ago" instead of "just now" |
| 12 days ago, 11 months ago, 3 years ago | Relative-time thresholds; switch to an absolute date after 7 days |
| A future date | "in 3 days" vs "-3 days ago" |
| `1970-01-01` (epoch 0) | A zero timestamp shown as a real date |
| `2025-12-31T23:30:00-08:00` | A different day in UTC and the user's timezone (timezone day flip) |
| `2025-03-09T02:30:00` in a DST-observing zone | Nonexistent local time; parsing and display shift by an hour |
| A very long duration (`1,284 hours`) | Duration formatting that never rolls up to days |

Use `Intl.RelativeTimeFormat` and `Intl.DateTimeFormat`, not hand-built strings.

## Images and media

| Value | Breaks |
| --- | --- |
| Avatar URL that 404s | Broken-image icon instead of the initials fallback |
| No avatar | The fallback itself: initials, color, size parity with real avatars |
| 4000x200 panorama as avatar or cover | Distortion without `object-fit: cover` |
| 200x4000 tall image | Same on the other axis; can blow out a card's height |
| Transparent PNG logo; dark logo in dark mode | Invisible on the background |
| Slow-loading image | Layout shift without fixed dimensions or `aspect-ratio` |

## States

| Value | Breaks |
| --- | --- |
| Loading | Skeletons that do not match the final layout; spinners that shift content |
| API error | No error state, or a raw message (`TypeError: Cannot read properties of undefined`) |
| Partial data | Some optional fields filled and others not in the same list; misaligned rows |
| Every status at once | All enum values in one list (`active`, `invited`, `expired`, `suspended`); badge widths vary |
| No permission | Disabled actions; does the row keep its layout? |
| The current user in the list | "You" labels; actions that should not apply to oneself |

## Environment

Not data, but checked the same way: flip to the worst case, then change these.

| Condition | Breaks |
| --- | --- |
| 320px width | Every overflow above, at once |
| Narrow sidebar placement | Components designed full-width, reused in a 280px column |
| 2560px wide | Lines too long to read, content stranded on one side |
| 200% browser zoom or large text setting | Fixed heights that clip growing text |
| Dark mode | Hardcoded colors, invisible borders and logos |
| `dir="rtl"` | Icons, chevrons, padding, order of trailing actions |
| Touch device | Hover-only actions (a menu button that appears on hover) are unreachable; emulate with `hasTouch` in Playwright or reason from `@media (hover: none)` |

## Failure signatures

Match each visible symptom to its cause and fix.

| Symptom | Cause | Fix |
| --- | --- | --- |
| Avatar or icon squished into an oval or pill | Flex child shrinking | `flex-shrink: 0` on the avatar, icon, and any fixed-size box |
| Text overflows its box instead of wrapping or truncating | Flex or grid child has `min-width: auto` | `min-width: 0` on the text column (`minmax(0, 1fr)` in grid) |
| Email or URL runs past the edge | No break opportunities in the string | `overflow-wrap: anywhere` on that element (not `word-break: break-all`) |
| Trailing action (menu, button) pushed off-screen or clipped | Middle content took all the space | `min-width: 0` on the middle, `flex-shrink: 0` on the action |
| Badge wraps onto two lines | Badge allowed to shrink | `white-space: nowrap; flex-shrink: 0` on the badge; decide what yields instead |
| Avatar centered against a three-line name looks adrift | `align-items: center` on rows of varying height | `align-items: flex-start` once text can wrap |
| Last row cut mid-glyph at a hard edge | Fixed-height container with no fade or scroll affordance | Visible scrollbar or fade mask; confirm `overflow` is intended |
| Long word breaks mid-word in a heading | `word-break: break-all` | `overflow-wrap: anywhere` breaks only when it has to |
| Wrong initials (`CI` for "... Montgomery III", `�` for an emoji-first name) | `.split(' ')[0][0]` style code | Initials from grapheme clusters (`Intl.Segmenter`), first and last word skipping suffixes (Jr, Sr, II, III), fallback icon |
| Orphaned dash or empty line where the role was | Placeholder rendered for a missing optional field | Omit the line, or reserve its height on purpose |
| "1 members", "0 member" | Hardcoded plural | `Intl.PluralRules`, or separate strings per count |
| Numbers jitter on update, columns misalign | Proportional figures | `font-variant-numeric: tabular-nums` |
| `1284`, `1,284.000000001`, `NaN`, `undefined` | Raw number rendered | `Intl.NumberFormat` with the user's locale; guard null |
| Long translated button label overflows | Fixed-width button | Width from content with `min-width`, never a fixed `width` |
| Diacritics or tall scripts (Vietnamese, Thai) clipped top or bottom | Tight `line-height` with `overflow: hidden` | Looser `line-height`, or no clipping on text boxes |
| CJK text overflows or breaks mid-phrase | No spaces, so no word-break opportunities | `overflow-wrap: anywhere`; `word-break: auto-phrase` where supported |
| Punctuation or icons on the wrong side for RTL names | Direction inherited from the page | `dir="auto"` on user-supplied text; logical properties (`margin-inline-start`) |
| Broken-image icon in the avatar | No `onError` fallback | Fall back to initials; `object-fit: cover` for any aspect ratio |
| Truncated text with no way to read it | `text-overflow: ellipsis` and nothing else | `title` attribute or tooltip, and the full value in a detail view |
| Action only appears on hover and cannot be reached on touch | Hover-only reveal | Show it by default and hide-until-hover only under `@media (hover: hover) and (pointer: fine)` (some Android touchscreens report `hover: hover`), or put it in a tap-reachable menu |
| Scrolling 1,000 rows stutters | Every row rendered | Virtualize or paginate, and say which |
| Content renders raw `<b>`, `&amp;`, or `**text**` | Wrong escaping layer | Escape once, at render; never `dangerouslySetInnerHTML` on user data |
