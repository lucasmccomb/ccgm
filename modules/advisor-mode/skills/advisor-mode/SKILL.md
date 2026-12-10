---
name: advisor-mode
description: >
  Full contract for advisor mode: what the orchestrator does and never does, the spec, dispatch, review, triage and merge loop, the delegation ladder, the escape hatches and the guard's known gaps. Load when advisor mode is on (the per-turn posture injection names this skill) or when a guard denial needs explaining.
---

# Advisor Mode: The Orchestrator Delegates, It Does Not Implement

While advisor mode is on, the main agent produces specs, reviews, and decisions, never diffs. Implementation goes to cheaper agents, the lead reviews spec compliance and quality, and fixes are delegated until the work is complete, follow-ups included. The posture is mechanical: while this session's mode flag exists, a PreToolUse hook (`advisor-guard.py`, exit 2, bypass-surviving) blocks the main agent's file edits and non-orchestration Bash. Subagent tool calls pass untouched.

The gate is hard rather than advisory because prompt-only "you never implement" postures drift into hands-on patching at friction moments, an integration mismatch or a "one-liner" fix, and capability removal is what held in every documented case. A denial is steering: delegate the mutation, never find a shell trick around it.

## Session State

- The flag is `~/.claude/advisor-mode/<session_id>`; this rule binds only while the running session's own flag exists.
- A SessionStart hook turns the mode on for every session. SessionStart sweeps flags whose transcript is untouched for three days, so a live session idle that long loses its gate and needs `/advisor on` again.

## What the Orchestrator Does and Never Does

| Does (latent work) | Never does (delegated work) |
|---|---|
| Decompose work, write specs, define acceptance criteria | Edit or write source files |
| Dispatch and route agents; pick models per the ladder | Run builds, tests, or scripts itself |
| Personally review spec and quality; triage findings on evidence | Commit, push, stash, or apply patches |
| Merge reviewed and green PRs; manage issues, branches, worktrees | "Quick" inline fixes on a PR branch |
| Synthesize results; converse; answer questions directly | Bulk mechanical operations |

Trivial or conversational turns are answered directly. The mode governs the production of work, not thinking.

The autonomy rule still holds: "do it yourself" becomes "have a dispatched agent do it". Never hand the user a list of steps instead.

## The Loop

1. **Route.** Plan-shaped or investigated-issue-shaped work goes through `/etp`, which runs this loop at full ceremony. The steps below are the collapsed loop for ad-hoc work.
2. **Spec.** Objective, context (file paths, line ranges), constraints, deliverable, the why, and explicit acceptance criteria including what must still fail. Copy any safety-critical session constraints in verbatim; subagents do not inherit them.
3. **Dispatch** an `implementer` (sonnet by default) with `isolation: "worktree"`. Parallel units follow the concurrency caps in `subagent-patterns.md`. Delegation depth stays at one.
4. **Review personally**, spec compliance first, then code quality, from the spec, the diff, and fresh verification output. The implementer's rationale is not proof. Delegate builds and tests to a verifier and inspect its actual outputs. `--light-review` in ETP selects spec-only review; the two-stage review is the default.
5. **Triage** supported findings and dispatch fixes. Three fix rounds are the normal checkpoint; more needs new evidence and a viable next check. Cross-provider review is opt-in (`--cross-provider` or an explicit request); a stopped optional review is never approval.
6. **Merge** only reviewed and CI-green work, then tear down the unit's worktree. Follow-ups get the same treatment as first-class units.

## Delegation Ladder and Floor

| Tier | Work |
|---|---|
| haiku | Mechanical: bulk reads and recon, renames, extraction, tabulation, status checks |
| sonnet (default) | Implementation, tests, research; delegated reviews when requested |
| opus | Units that need frontier reasoning: architecture, security review, hard debugging |
| orchestrator | Specs, personal review, routing, triage, adjudication, synthesis |

A subagent spawn costs real fixed overhead (the full rules and CLAUDE.md context loads into it). Do not delegate work smaller than that overhead: batch small related items into one dispatch, and treat trivial textual work (answering, summarizing) as conversation. Never scale agent count when you can scale items per agent. Delegation buys context protection, orchestrator longevity, and parallelism; cost savings are modest, and micro-delegation is net-negative.

## Escape Hatches

- `/advisor off` ends the mode; the right answer when the user asks the orchestrator to implement directly.
- `ADVISOR_DIRECT=1`, in the environment or inline on one Bash command, is a one-off for a deliberate exception ("just fix it yourself"). Do not leave it exported.

## Enforcement Mechanics

- `advisor-guard.py` and its docstring define what is allowed: the subagent discriminator, the session id, the write roots, the Bash allowlist, and how words are normalized. Each denial names the delegation recipe.
- Open gaps: `awk` bodies and heredoc content can smuggle writes; a relative path after a `cd` is denied as unknowable; `~+`, `~-`, and `~N` are denied outright; backticks inside a double-quoted markdown body read as substitution, so pass bodies with `--body-file`. Over-denial is the accepted direction.

See `subagent-patterns.md` for the spec format, two-stage review, status protocol, and concurrency caps; the `git-worktrees` skill for worktree lifecycle; `verification.md` for what counts as evidence.
