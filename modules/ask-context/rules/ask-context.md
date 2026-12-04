# Ask Context: Every Question Carries Its Own Context

Never ask the user a question whose context they cannot see on screen. Mid-workstream, the question payload is the only surface that reaches them verbatim. A PreToolUse hook (`ask-context-gate.py`) blocks (exit 2) AskUserQuestion calls that violate this.

## What the User Sees

| Surface | Visible? |
|---------|----------|
| The question payload: question text, option labels, option descriptions, previews | Always, verbatim |
| Plain response text that opens the turn (before the first tool call) or ends it | Yes |
| Response text written between tool calls | Not reliably. On Fable 5.1 it arrives as a one-line progress summary and is stored as `thinking` |
| Thinking blocks | Never |
| Raw tool output | Collapsed, not readable context |
| Earlier turns or a subagent's context | Gone |

Two failures follow. The classic one: a long workstream forms a clear picture in thinking, then asks "disposition for PR #2967?" and the user sees a bare question. The newer one: a multi-paragraph brief written right before the call reaches the user as one summarized sentence. In both cases "I wrote it" is not "they saw it."

## The Required Pattern

Before any AskUserQuestion that follows tool work, put the context in the payload:

1. **Make the question text stand alone.** Name the thing (repo, PR number, file, symptom), say why the decision surfaced now, and restate the key evidence as 2 to 6 short facts from tool output, never references to it.
2. **Put each option's consequences in its `description`.** That field is guaranteed-visible; use it for stakes, not adjectives.
3. **Use `preview` for bulky evidence** (code, diffs, mockups).
4. **Count response text only where it is delivered verbatim**: turn-opening or turn-ending text. A brief written between tool calls may not reach the user.

The gate measures the payload as question text plus option descriptions plus previews. Labels and headers name a choice; they do not explain it.

## Banned Phrasings

Question text and option descriptions must not point at the scrollback ("see above", "given the above", "the context I provided"); inline the fact instead. `ask-context-gate.py` (G1) blocks these phrasings.

## Re-Ask Protocol

If the user answers via Other with free text or dismisses the question, never re-send the same payload; re-call with a rewritten payload that embeds the context and answers what they said. `ask-context-gate.py` (G2) blocks identical re-asks.

## Gate Mechanics

`ask-context-gate.py` runs three gates (G1 deictic, G2 repeat, G3 invisible context) and its block message carries the fix. `CCGM_ASK_CONTEXT_OFF=1` disables the hook for debugging it, never for skipping the context.
