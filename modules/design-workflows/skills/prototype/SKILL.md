---
name: prototype
description: >
  Build several genuinely different versions of one UI piece behind a visual
  picker, so the user can flip through them live and promote the winner.
  Triggers: prototype, try variants, show me options for this component,
  explore designs, compare versions, A/B this UI, a few directions for this card
disable-model-invocation: true
---

# Prototyping Variants

Take one described piece of UI ("a toast", "the pricing card", "a hold-to-delete button"), build several genuinely different versions, and put them behind a picker. The user flips through them live and chooses.

This skill does not review existing UI, plan fixes, or choose dependencies. For UI choices, run it after an approach is chosen with the `brainstorm` skill (if installed).

## Hard Rules

1. **Isolate the prototypes.** Everything lives in a dev-only surface (Phase 4). Production code changes only in Phase 6, only for the picked variant.
2. **Diverge on a named axis**: layout, density, personality, motion, or interaction model. State each variant's axis in a phrase before building. Two variants that differ only in tint, accent, or copy are one variant. Sharing the project's tokens is not convergence; variants should feel native to the product.
3. **Each variant meets the craft bar alone.** Correct easing (`ease-out` on entrances), system responses under about 200ms and other motion under 300ms (toasts, modals, drawers, sheets excepted), correct `transform-origin`, `transform` and `opacity` preferred, reduced motion handled. A sloppy variant teaches nothing about its direction.
4. **Each variant fully works.** Real interactions, real motion, product-shaped copy and numbers. No lorem ipsum, no dead buttons.
5. **The picker is harness chrome, not a contestant.** Build it to the contract in `PICKER.md`. Its look never adapts to the project.
6. **No pre-picked favorite.** Present every variant with equal weight.
7. **Clean up after the choice.** Delete the prototype surface once a winner is promoted, unless the user asks to keep it.

## Workflow

### Phase 1: Scope

One piece per run. If the request spans several components ("the dashboard"), pick the single highest-leverage piece, say which and why, and offer the rest as follow-up runs. Restate the brief in one sentence: what it is, where it lives, what it must do.

### Phase 2: Recon

Map the ground the variants stand on:

- **Stack**: framework, styling system, motion library if any.
- **Tokens**: colors, radii, spacing, fonts, easing and duration variables. Every variant should look shippable in this product tomorrow.
- **Personality**: playful consumer app or crisp dashboard. This bounds how far the boldest variant goes.
- **Context**: background, neighbors, and sizes where the piece renders.

With no project (empty directory, pure exploration), take the standalone branch in Phase 4 and use a restrained default look: neutral grays, one accent, system font stack.

### Phase 3: Choose directions

Default to 3 variants. Go up to 5 when the user asks or the design space is wide. More than 5 dilutes the comparison.

Before any code, list each variant's name and axis. Names describe the direction ("Quiet", "Editorial", "Dense"), never "Option A". If two directions differ only in accent or copy, replace one with a real alternative.

Done when every variant has a name and axis, and no two share an axis position.

### Phase 4: Build the harness

- **Project with a dev server**: an isolated route (`/prototypes/<slug>` or the framework equivalent), one file per variant, one small harness file. Nothing in production imports from it. Gate the route so it never ships: check a dev flag (`import.meta.env.DEV` or `process.env.NODE_ENV !== "production"`) and return a 404 otherwise, or exclude the path from the build.
- **No project**: one self-contained HTML file (inline CSS and JS) that opens directly in a browser.

Render one variant at a time, full size, in realistic context: a toast needs a page behind it, a card needs siblings, a button needs a form. Side-by-side thumbnails distort spacing and scale. Variant swaps are instant, with no transition.

### Phase 5: Verify and hand off

Flip through every variant and confirm each renders, each interaction responds, and the console is clean. Run self-checks (console errors, screenshots) headless with Playwright, or on the runner machine. Never drive a visible browser on the dev machine (live-testing-guard, if installed). The user views the picker in their own browser.

Present the set, then stop. The choice belongs to the user.

| # | Variant | Axis | When it wins | What it costs |
| --- | --- | --- | --- | --- |
| 1 | Quiet | Minimal motion, borders over shadows | Daily-use tool | Least memorable |
| 2 | Editorial | Large type, generous whitespace | The moment deserves weight | Eats vertical space |

Close with the picker's URL or file path and the keys to flip.

Done when every variant is reachable from the picker, none logs console errors, and the table states each tradeoff honestly.

### Phase 6: Promote

Integrate the picked variant where it belongs, following the project's file layout, naming, and tokens. Then delete the prototype surface (Hard Rule 7).

If the user wants another round, keep the harness and rerun Phase 3, diverging around the direction they favored.

Done when the winner runs in its production location on the project's tokens, the project's checks pass, and nothing imports from the deleted surface.

## Invocation

| Invocation | Behavior |
| --- | --- |
| `<description>` | Full workflow with 3 variants, stop at the picker |
| `<description> x5` | Same, with that many variants (capped at 5) |
| `riff <variant>` | New round: keep the harness, build a fresh set diverging around that variant |
| `keep <variant>` | Promote that variant and delete the prototype surface |
| `keep <variant>, leave the picker` | Promote, keep the prototype surface |

If asked which variant to choose, answer with a reason rooted in the product's personality and how often the UI is used. If two variants converged during the build, cut one and say so: two distinct directions beat three padded ones.

Adapted from Emil Kowalski's skills (MIT), https://github.com/emilkowalski/skills.
