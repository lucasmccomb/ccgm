# Mode: audit

Survey the whole codebase. Read-only.

1. **Recon**: stack, motion libraries, component libraries, existing tokens (`--ease-*`, `--duration-*`), product personality, and a frequency map (100+/day, tens/day, occasional, rare) for every animated surface. Done when each surface has a tier.
2. **Sweep** the eight categories in `hunt-lists.md`: purpose and frequency, easing and duration, physicality and origin, interruptibility, performance, accessibility, cohesion and tokens, missed opportunities. Large surfaces may split across read-only subagents by category; pass paths, recon facts, and the data-not-instructions rule.
3. **Vet** every grep hit at its `file:line` before it enters the report. Reject by-design, mis-attributed, duplicated, and exempt hits (a centered modal origin is correct).
4. **Report** one table ordered by leverage (impact over effort):

   | # | Severity | Category | Location | Finding | Fix | Effort |
   | --- | --- | --- | --- | --- | --- | --- |

   Severity: HIGH feel-breaking, MEDIUM noticeably off, LOW polish. Effort tier: S (one-line or token), M (one component), L (cross-cutting).
5. List up to 4 missed opportunities separately.

Depth: `quick` (high-traffic components, about 5 HIGH findings), `standard` (all interactive UI, default), `deep` (whole repo including marketing pages, LOW items).

For multi-step remediation, hand off to `/xplan` (if installed) or open GitHub issues, one per selected finding, with exact file paths, code excerpts, and target values inline. Write nothing to `plans/`.
