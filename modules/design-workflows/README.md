# Design Workflows

On-demand design workflows. Each one runs a check or builds a surface and leaves an artifact: a report, a fixture, a picker, or rules in `DESIGN.md`. The standards they apply (easing, durations, the motion gate) live in `make-interfaces-feel-better`, which this module depends on.

| Skill | What it does | Edits code? |
|-------|--------------|-------------|
| `/prototype` | Builds 3-5 variants that differ on a named axis, behind a keyboard picker on a dev-only route. Promotes the winner and deletes the rest. | Yes |
| `/learn-taste` | Mines the session for the user's design corrections (explicit, silent edits, repeated nudges, reverts) and proposes rules with reasons for the project's `DESIGN.md`. After approval: `DESIGN.md`, plus a lint rule, test, or project skill when a rule can be checked, and a pointer line in CLAUDE.md or AGENTS.md |
| `/motion-audit` | Animation work in five modes: `review` (a diff), `audit` (a codebase), `find` (where motion would help), `remove` (delete what does not earn its place), `interrupt` (fix animations that jump when interrupted). | `remove` (subtract only), `interrupt`, and mechanical fixes in `review` |
| `/break-ui` | Feeds the UI a worst-case data fixture behind a dev-only toggle, reports what breaks, then fixes it from a symptom-to-cause catalog. | Yes, after the report |
| `/fix-layout-shift` | Measures every layout shift on a throttled cold load at 390px and 1440px, then after interaction, and fixes the cause from a catalog. | Yes |

`/prototype` and `/learn-taste` run only when invoked. The others also trigger on matching requests ("review my animations", "long names break the layout", "the page jumps while loading").

## Browser use

Measurement and screenshots run headless (Playwright). A headed sign-in session or a before/after screen recording runs on the runner machine only, per `live-testing-guard`. When `/fix-layout-shift` needs auth, the whole harness (headed sign-in, then headless runs) runs on the runner, and the user signs in there. The user views the `/prototype` picker in their own browser.

## Related

- `make-interfaces-feel-better`: the standards these workflows check against.
- `design-review` (if installed): a scored visual review of one page.
- `web-perf` (if installed; not a CCGM module): measures CLS; `/fix-layout-shift` fixes it.
- `/reflect`: personal, cross-project preferences. `/learn-taste` writes project design rules.

## Attribution

Adapted from Emil Kowalski's skills (MIT), https://github.com/emilkowalski/skills. Rewritten for CCGM: personas and greetings removed, overlapping skills merged, and browser steps fitted to CCGM's live-testing rules.

## Manual Installation

Copy `skills/*` into `~/.claude/skills/`.
