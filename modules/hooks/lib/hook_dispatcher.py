"""In-process hook composition dispatcher with declarative precedence.

Problem this solves
-------------------
Today every Claude Code event fans out into one OS process per registered
hook script (see modules/*/settings.partial.json). A single PreToolUse:Bash
tool call spawns six python interpreters in sequence, each re-importing
hook_utils, each re-parsing stdin. There is also no explicit, testable
ordering contract: precedence is an emergent property of the array order in
settings.json across several modules that do not know about each other.

This module provides a *backward-compatible* alternative: a single dispatcher
per event that runs a DECLARATIVE manifest of checks in-process, by priority,
with an explicit precedence resolution that exactly mirrors the behavior the
separate-process chain produces today:

    hard_block (exit 2)  >  deny  >  allow  >  ask  >  (advisory / pass)

Precedence guarantees (the safety contract — preserved bit-for-bit):

  * The FIRST hard_block wins and is emitted via hook_utils.hard_block()
    (exit 2). This is the only signal Claude Code honors regardless of
    permission_mode (GitHub issue #39344), so it survives bypass mode.
  * A `deny` beats any `allow`. If any check denies and none hard-block,
    the dispatcher emits deny.
  * An `allow` is emitted only if some check allows and nothing denies or
    hard-blocks.
  * `ask` is the weakest decision; it is emitted only if nothing above it
    fired.
  * Advisory output (stderr warnings) NEVER affects the decision and is
    flushed for every matching check whose result carries it, regardless
    of which decision ultimately wins.
  * Bypass-mode short-circuit: a check may declare `runs_in_bypass=False`.
    Such checks are skipped when hook_utils.is_bypass_mode() is true. Checks
    that must survive bypass (the curated destructive set, data-integrity
    hard blocks, protected-branch enforcement) declare `runs_in_bypass=True`
    and run ABOVE the short-circuit — exactly the current arrangement in
    auto-approve-bash.py and check-careful.py.

Per-segment evaluation (issue #1217): a manifest may carry a `segmenter`
that splits the envelope into one envelope per command segment. Each segment
gets its own verdict from the precedence above; the chain's verdict is then
the STRICTEST segment verdict:

    hard_block  >  deny  >  ask  >  pass  >  allow

so one allowed segment never approves the rest of a chain, and a chain is
allowed only when every segment is. Checks marked `per_segment=False` (the
advisory ones) run once on the whole envelope.

A segmenter may mark a segment envelope ADVISORY_SEGMENT (a piece only a
coarse safety split found while the lexer read the command cleanly). How it
counts comes from shell_segments.advisory_decision, the one rule every Bash
gate shares: outside bypass mode its deny or hard_block becomes ask and its
allow or pass counts for nothing; in bypass mode it is ignored.

The dispatcher does NOT replace hook_utils; it composes its primitives.
redact_secrets-before-truncation, fcntl file locking, and bypass detection
all continue to live in hook_utils and are reused unchanged.

Coexistence
-----------
This is additive. Installing the dispatcher does not remove or rewrite any
existing hook. A module may migrate onto the dispatcher by registering a
single entry hook that calls dispatch(); modules not yet migrated keep their
own settings.partial.json entries and run on the legacy per-process path.
The two paths produce identical decisions because the dispatcher's precedence
rules are derived from the legacy chain's observed behavior.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from typing import Callable, Optional

sys.path.insert(0, os.path.expanduser("~/.claude/lib"))
import hook_utils  # noqa: E402
from shell_segments import advisory_decision  # noqa: E402

__all__ = [
    "ALLOW",
    "DENY",
    "ASK",
    "HARD_BLOCK",
    "PASS",
    "DECISION_RANK",
    "CHAIN_RANK",
    "ADVISORY_SEGMENT",
    "Result",
    "Check",
    "Manifest",
    "dispatch",
    "tool_matcher",
]

# ─── Decision vocabulary ─────────────────────────────────────────────
# Ranked weakest → strongest. A larger rank wins precedence.
PASS = "pass"            # check did not fire; no opinion
ASK = "ask"              # request a permission prompt (suppressible in bypass)
ALLOW = "allow"          # auto-approve
DENY = "deny"            # block (overridable by hard_block, beats allow)
HARD_BLOCK = "hard_block"  # bypass-proof block via exit 2

DECISION_RANK = {
    PASS: 0,
    ASK: 1,
    ALLOW: 2,
    DENY: 3,
    HARD_BLOCK: 4,
}

# Envelope key a segmenter sets on a segment that may only prompt (ask).
ADVISORY_SEGMENT = "advisory_segment"

# Ranks segment verdicts against each other: the strictest segment wins, and
# a segment no check approved (PASS) keeps the chain from being allowed.
CHAIN_RANK = {
    ALLOW: 0,
    PASS: 1,
    ASK: 2,
    DENY: 3,
    HARD_BLOCK: 4,
}


@dataclass
class Result:
    """What a single check decided.

    `decision` is one of the decision-vocabulary constants. `reason` is the
    human-readable explanation surfaced to Claude / the user. `advisory` is
    optional stderr text that is ALWAYS printed (it never participates in the
    decision) — this is how port-check / agent-tracking-style warnings are
    represented without giving them blocking power.
    """

    decision: str = PASS
    reason: str = ""
    advisory: str = ""
    # A rewritten Bash command. Sent as updatedInput only when the final
    # verdict is allow or ask (or pass in bypass mode), so a rewrite never
    # approves a command nothing else approved.
    updated_command: str = ""

    def __post_init__(self) -> None:
        if self.decision not in DECISION_RANK:
            raise ValueError(f"unknown decision: {self.decision!r}")


# A handler receives the full hook envelope (the parsed stdin dict) and
# returns a Result. It must be pure with respect to the decision (no
# sys.exit, no printing of permission JSON) — the dispatcher owns emission.
Handler = Callable[[dict], "Result"]


def tool_matcher(*tool_names: str) -> Callable[[dict], bool]:
    """Build a matcher that fires only for the named tools.

    Mirrors settings.json `matcher` semantics: a check registered for "Bash"
    only runs when tool_name == "Bash". An empty matcher (no names) matches
    every tool, mirroring a settings.json block with no `matcher` key.
    """
    wanted = frozenset(tool_names)

    def _match(data: dict) -> bool:
        if not wanted:
            return True
        return data.get("tool_name", "") in wanted

    return _match


@dataclass
class Check:
    """A declarative entry in a dispatcher manifest.

    Fields:
      priority      Lower runs first. Hard-block-capable checks that must beat
                    a downstream allow are given a smaller number so they are
                    evaluated before it. (Precedence resolution does NOT rely
                    on priority alone — DECISION_RANK is authoritative — but
                    priority fixes a deterministic, documented run order and
                    decides ties between same-rank decisions: first wins.)
      name          Stable identifier (used in tests + audit).
      matches       Predicate over the hook envelope; True ⇒ run the handler.
      handler       Callable returning a Result.
      runs_in_bypass  If False, the check is SKIPPED in bypass mode. Safety
                    checks that must survive bypass set this True.
      short_circuit If True, a decisive (non-PASS) result from this check
                    settles its SEGMENT without consulting later checks. A
                    hard_block is emitted at once (nothing is stricter); any
                    other decision becomes the segment's verdict and still
                    goes through the chain rule, so the reset-to-remote
                    smart-rule's allow approves only its own segment. A PASS
                    never short-circuits (a check with no opinion yields).
      per_segment   If True (default) and the manifest has a segmenter, the
                    check runs once per segment. If False, it runs once on
                    the whole envelope (advisory checks).
    """

    priority: int
    name: str
    matches: Callable[[dict], bool]
    handler: Handler
    runs_in_bypass: bool = True
    short_circuit: bool = False
    per_segment: bool = True
    rewrites: bool = False
    # `rewrites` marks a check that may return Result.updated_command. It is
    # skipped when the dispatcher re-evaluates the rewritten command.


@dataclass
class Manifest:
    """An ordered set of checks for one event (optionally one tool).

    `segmenter`, when set, maps the envelope to one envelope per command
    segment (see CHAIN_RANK). None evaluates the envelope as one segment.
    """

    event: str
    checks: list = field(default_factory=list)
    segmenter: Optional[Callable[[dict], list]] = None

    def add(self, check: "Check") -> "Manifest":
        self.checks.append(check)
        return self

    def ordered(self) -> list:
        # Stable sort by priority; registration order breaks ties.
        return sorted(self.checks, key=lambda c: c.priority)


def _emit_and_exit(decision: str, reason: str, updated_input: Optional[dict] = None,
                   allow_rewrite_on_pass: bool = False) -> None:
    """Emit a decision through the hook_utils primitives and terminate.

    hard_block → exit 2 (bypass-proof). deny/allow/ask → JSON on stdout,
    exit 0. The dispatcher routes EVERY winning decision through these same
    primitives so behavior is identical to a standalone hook calling them.
    """
    if decision == HARD_BLOCK:
        hook_utils.hard_block(reason or "hard-blocked")
    if updated_input is not None:
        if decision in (ALLOW, ASK):
            hook_utils.emit_decision(decision, reason, updated_input)
        if decision == PASS and allow_rewrite_on_pass:
            # Only bypassPermissions: in auto and dontAsk Claude Code still
            # judges the command, and a hook allow would skip that judgment.
            hook_utils.emit_decision(ALLOW, "command rewritten by a hook", updated_input)
    if decision in (ALLOW, DENY, ASK):
        hook_utils.emit_decision(decision, reason)
    # PASS: no output, exit 0.
    sys.exit(0)


def _stricter(decision: str, than: Optional[str]) -> bool:
    return than is None or CHAIN_RANK[decision] > CHAIN_RANK[than]


def dispatch(manifest: "Manifest", data: Optional[dict] = None) -> None:
    """Run the manifest's checks in-process and emit the winning decision.

    This function does not return on a decisive outcome — it calls
    hook_utils.hard_block() (exit 2) or hook_utils.emit_decision() (exit 0),
    exactly as a standalone hook would. On PASS it exits 0.

    Execution model:

      1. Read the envelope once (data is read here if not supplied).
      2. Determine bypass mode once.
      3. Split the envelope into segments (manifest.segmenter; else one).
      4. For each segment, run the per-segment checks in priority order:
           a. Skip if its matcher does not match the tool.
           b. Skip if bypass mode is active AND the check is not bypass-safe.
           c. Run the handler; flush any advisory text to stderr.
           d. A short_circuit check's hard_block is emitted at once; its
              allow or deny settles the segment (later checks skipped). Its
              ask does not: later checks still run, and only their deny or
              hard_block replaces it, so a certain block always beats an
              uncertain ask.
           e. Otherwise keep the segment's strongest decision by
              DECISION_RANK (ties keep the earlier check).
         An ADVISORY_SEGMENT counts per advisory_decision: skipped in
         bypass mode, else ask when it would deny or hard-block.
      5. Run the whole-envelope checks (per_segment=False) once; a decisive
         result counts like one more segment.
      6. Emit the strictest segment verdict by CHAIN_RANK.
    """
    if data is None:
        data = hook_utils.read_hook_input()

    bypass = hook_utils.is_bypass_mode(data)
    decision, reason, rewritten = _evaluate(manifest, data, bypass, final=True)
    updated_input = None
    if rewritten:
        updated_input = {**(data.get("tool_input") or {}), "command": rewritten}
        # A rewrite must not change the verdict: judge the rewritten command
        # by every check again (the checks that rewrite are skipped). A
        # different verdict, a new block included, drops the rewrite.
        again = {**data, "tool_input": updated_input}
        if _evaluate(manifest, again, bypass, final=False)[0] != decision:
            updated_input = None
    _emit_and_exit(decision, reason, updated_input,
                   hook_utils.permission_mode(data) == "bypassPermissions")


def _evaluate(manifest: "Manifest", data: dict, bypass: bool, final: bool) -> tuple:
    """Verdict of the manifest on one envelope: (decision, reason, rewritten).

    final=True is the real run: a hard_block exits at once and advisories go
    to stderr. final=False is the re-check of a rewritten command: nothing is
    emitted, a hard_block is returned like any other verdict, and checks
    marked `rewrites` are skipped.
    """
    segmented = manifest.segmenter is not None
    units = (manifest.segmenter(data) if segmented else None) or [data]

    def runnable(check: "Check") -> bool:
        return (check.matches(data) and not (bypass and not check.runs_in_bypass)
                and (final or not check.rewrites))

    rewritten = [""]

    def run(check: "Check", unit: dict) -> "Result":
        result = check.handler(unit)
        if result.updated_command and final:
            rewritten[0] = result.updated_command
        if result.advisory and final:
            sys.stderr.write(result.advisory.rstrip("\n") + "\n")
            sys.stderr.flush()
        return result

    chain_decision: Optional[str] = None
    chain_reason = ""

    for unit in units:
        advisory = bool(unit.get(ADVISORY_SEGMENT))
        ceiling = advisory_decision(bypass) if advisory else None
        if advisory and ceiling is None:
            continue
        seg_decision, seg_reason = PASS, ""
        pending_ask: Optional[str] = None
        for check in manifest.ordered():
            if (segmented and not check.per_segment) or not runnable(check):
                continue
            result = run(check, unit)
            if result.decision == PASS:
                continue
            if check.short_circuit:
                if result.decision == HARD_BLOCK and not advisory and final:
                    _emit_and_exit(result.decision, result.reason)
                if result.decision == ASK:
                    pending_ask = pending_ask or result.reason
                    continue
                seg_decision, seg_reason = result.decision, result.reason
                break
            if DECISION_RANK[result.decision] > DECISION_RANK[seg_decision]:
                seg_decision, seg_reason = result.decision, result.reason
        if pending_ask is not None and seg_decision not in (DENY, HARD_BLOCK):
            seg_decision, seg_reason = ASK, pending_ask
        if advisory:
            if CHAIN_RANK[seg_decision] < CHAIN_RANK[ASK]:
                continue
            seg_decision = ceiling
            seg_reason = (
                "Part of this command, read without its quoting, looks like a "
                "blocked command, so it is not auto-approved:\n" + seg_reason
            )
        if _stricter(seg_decision, chain_decision):
            chain_decision, chain_reason = seg_decision, seg_reason

    if segmented:
        for check in manifest.ordered():
            if check.per_segment or not runnable(check):
                continue
            result = run(check, data)
            if result.decision != PASS and _stricter(result.decision, chain_decision):
                chain_decision, chain_reason = result.decision, result.reason

    return chain_decision or PASS, chain_reason, rewritten[0]
