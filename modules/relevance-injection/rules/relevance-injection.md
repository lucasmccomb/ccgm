# Relevance-Scoped Rule Injection + Tiered Safety Core

CCGM installs every selected module's rule files to `~/.claude/rules/`, where
Claude Code auto-loads all of them on every session. With a full install that
is a large, always-on token load. This module provides an **opt-in,
backward-compatible** way to scope rule attention to the current task while
guaranteeing the safety core is always present.

**This is opt-in. With the feature off (the default), nothing changes.** All
rules load exactly as before.

## The Tiered Safety Core (authoritative precedence)

The Iron Laws are not a flat list. When two disciplines could conflict, this
ordering is authoritative. The always-on minimal core is surfaced in this
precedence and is **never** scoped away by relevance selection, regardless of
task profile:

| Tier | Modules | Why it is non-negotiable |
|------|---------|--------------------------|
| 0 — safety / permissions | `git-workflow`, `hooks` | History-altering git safety, protected-branch enforcement, permission gating. A breach here is irreversible or destructive. |
| 1 — confusion protocol | `autonomy` | Stop and ask at architectural forks; do not guess on high-stakes ambiguity. Prevents wrong-direction work that the lower tiers would then faithfully execute. |
| 2 — TDD + verification | `test-driven-development`, `verification` | No production code without a failing test; no completion claim without fresh evidence. These gate correctness. |
| 3 — debugging + delegation discipline | `systematic-debugging`, `subagent-patterns` | Root cause before fix; spec + status protocol for delegated work. |

Read top-down: a Tier-0 safety rule wins over a Tier-2 convenience. "Violating
the letter of a rule is violating the spirit" applies most strongly at the top
of this table.

The machine-readable form of this ordering lives in
`lib/relevance_select.py` (`SAFETY_CORE_TIERS`). Keep the two in sync.

## Enabling the feature

`hooks/relevance-inject.py` surfaces the safety core plus profile-relevant modules when `CCGM_RELEVANCE_INJECTION=true`. Set the profile with `CCGM_RELEVANCE_LANGS` and `CCGM_RELEVANCE_TASKTYPES`; a module's optional `applicability` field (`{"always": true}`, `langs`, `taskTypes`) scopes it to a profile.
