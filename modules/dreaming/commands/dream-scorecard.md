---
description: Render a weekly scorecard of memory read-path signals.
---
# /dream-scorecard - Weekly Observability Scorecard

Render a deterministic weekly scorecard over the memory system's read-path
signals — the honest answer to "how do I know the memory system is working?"

## Usage

```
/dream-scorecard             # last 7 days, ending today (UTC)
/dream-scorecard 2026-06-30  # the 7 days ending 2026-06-30 (inclusive)
```

## What it does

1. Resolve the week-ending date. With no argument, use today (UTC). With an
   argument, validate the `YYYY-MM-DD` shape. The window is the 7 calendar
   days ending on (and including) that date.
2. Run `bash ~/.claude/bin/dream-scorecard.sh {week-ending}`, which aggregates
   the existing on-disk read-path telemetry (read-only) and writes
   `~/.claude/dreaming/scorecards/{week-ending}.md`.
3. Print the rendered scorecard.
4. **Report page step.** If the harness Artifact tool is available, load the
   `artifact-design` and `dataviz` skills, chart the weekly series with
   `dataviz`, follow the Artifact publish guidance, and print the link.
   Otherwise run `test -x "$HOME/.claude/bin/ccgm-md-page"` as its own command.
   If it exits non-zero, print
   `ccgm-md-page not installed; the report is at <path>` and continue.
   Otherwise run `"$HOME/.claude/bin/ccgm-md-page" <scorecard.md>` as its own
   command, giving the absolute path of the scorecard file from step 2, and print the exact absolute path it printed, not a relative description of it.
   Never open the page. The terminal scorecard stays. End with one line:
   `Page: <that path>` (or the not-installed note).

## Sections

- **Recurrence** (the headline) — recurrence reduction across measured
  learnings, split into dreamed and observed, with learning and exposed-session
  counts: how much less often a learning's trigger fires in sessions it was
  injected into, against its 30-day pre-integration baseline (#1098 4.3, read
  from `state/recurrence.json`). Also: auto-verify, auto-deprecate and dormant
  totals, spikes reported to the breaker, and learnings with no trigger
  (unmeasured). Cumulative over the metric's 120-day session window.
- **Captured** — new learnings added in the window (store JSONL `add`/legacy
  op-events), grouped by type + project. In-window `supersede` refinements are
  surfaced as a separate sub-line (they are refinements, not new captures).
- **Injected** — sessions that received injected memory (#782 injection-log
  telemetry): session count, total learnings injected, top injected learnings.
- **Reused** — `verify` op-events in the window. This is the key value signal:
  a reuse means a stored learning paid off across sessions.
- **Applied** — proposals applied to the store in the window (apply-audit +
  proposals-dir funnel), by kind.
- **Optimistic integration** — the optimistic-memory model's own safety
  signals, so "is it working AND is it safe" is answerable at a glance:
  - **auto-integrated** — proposals the optimistic engine itself applied this
    window (apply-audit `method: "auto_apply"`), grouped by posture
    (`optimistic-immediate` / `optimistic-dwell` / `dwell-quarantine`).
  - **mid-dwell** — learnings currently inside their dwell window (written,
    but not yet read-eligible) — a live snapshot as of report generation, not
    window-scoped, mirroring Store health's own always-current framing.
  - **reverted after review** — rows vetoed or batch-reverted this window
    (apply-audit `outcome: "reverted"`). `/dream-review` (#823) writes this
    record via `apply_dream_proposal.record_review_reversal`, which
    `scorecard.py`'s `_aggregate_optimistic` counts.
  - **circuit-breaker trips** — how many times the windowed anomaly breaker
    tripped this window (apply-audit `outcome: "circuit_breaker_tripped"`),
    plus whether the breaker is currently suspended
    (`state/optimistic.json`).
- **Shadow integration** — only when `optimistic_integration.enabled` has run
  in `"shadow"` (the log `state/shadow-optimistic.jsonl` exists). All-time, not
  window-scoped. Shows decisions logged (the latest record per proposal), how
  many would integrate and how many would skip (`rollout_mode.shadow_tally`).
  It does not score them: the old agreement statistic and promotion bar
  compared decisions with `/dream-apply` outcomes, which the no-human-queue
  design (#1098 2.3) no longer produces.
- **Store health** — total active learnings, effective-confidence bands, and
  deprecated/superseded counts.

## When to invoke

- A weekly check on whether the durable-memory system is capturing, injecting,
  and (most importantly) reusing learnings.
- Before deciding whether to enable an opt-in (auto-apply, injection): the
  scorecard shows whether there is enough signal yet to trust it.

## When NOT to invoke

- To act on a specific proposal — use `/dream-apply <id>`.
- For a per-day proposal digest — use `/dream-digest [date]`.
- For dates older than the retention window — older injection-log/proposals
  artifacts are swept by `dream-daily.sh`'s retention step, so an old window
  will under-count.

## How it interacts with state

Strictly **read-only** over the learnings store, proposals, apply-audit,
injection-log, and `state/optimistic.json` (the circuit-breaker state file —
read for the "currently suspended" line; a sibling of apply-audit.jsonl under
`state/`, so no new path is threaded through the `.sh` wrapper). The one
write is the rendered markdown at
`~/.claude/dreaming/scorecards/{week-ending}.md`. All counting lives in
`lib/scorecard.py` (deterministic, unit-tested); the `.sh` only resolves the
window + wall clock. The library never reads the wall clock itself.

## Cross-references

- Generator: `~/.claude/bin/dream-scorecard.sh` → `lib/scorecard.py`
- `/dream-digest [date]` — per-day proposal digest.
- `/dream-apply [id|list]` — the manual write path for proposals.
- Injection telemetry: `~/.claude/dreaming/injection-log/*.jsonl` (#782).
