---
name: learn-taste
description: >
  Turn a session's design corrections into written rules, with their why, in
  DESIGN.md, a project skill, or a lint check. Proposes first, writes only on
  approval.
  Triggers: learn taste, remember my design preferences, capture these
  corrections, write down my design rules, update DESIGN.md, prune DESIGN.md
disable-model-invocation: true
---

# Learning Taste

Each correction a user makes is taste the agent lacked. Unwritten, the next session repeats the mistake. This skill finds the corrections, turns each into a rule with its reason, and writes it where the next agent reads it.

It writes rules only. It never changes component code.

Personal cross-project preferences go to the learnings store via `/reflect` (if installed); never write them to DESIGN.md. Project design rules go to `DESIGN.md`.

## Hard Rules

1. **Only the user's taste.** Every rule traces to something the user said, edited, or confirmed. General best practice is the agent's taste, which is what the user was correcting.
2. **Never invent a why.** Use the user's words. With no reason given, propose one marked *inferred* and get it confirmed before writing. A wrong why gets extended to cases it does not fit.
3. **Propose, then stop.** Write only what the user approves. A wrong rule repeats every session.
4. **A check beats a sentence.** If matching code can catch the violation (banned value, raw hex instead of a token, forbidden property), propose a lint rule, token restriction, or test. Keep a one-line rule too, so the why survives.
5. **Write for an agent that was not here.** No "like we discussed". Name the component class, value, token, or file.

## Workflow

### Phase 1: Collect

Read the conversation from the first turn. If the user names earlier sessions, mine their transcripts without reading them raw (they are large and mostly tool output). Run each step as its own command: list transcripts newest first with `ls -t ~/.claude/projects/<project>/*.jsonl`, then extract only the user-role text of each with `jq -r 'select(.type == "user") | .message.content | if type == "string" then . else map(select(.type == "text") | .text) | join("\n") end' <file>`. Read the extracted text, and open the raw file only around a hit.

| Signal | Example | What it records |
| --- | --- | --- |
| Explicit correction | "No, semi-transparent shadow, not a border" | The rule, often with the why |
| Silent edit | User changed `duration: 400` to `200` in a file the agent wrote | The user's value is the rule. Detect through file-change notices, or run `git diff` of the working tree against the last agent commit, or compare with the Edit tool result in the transcript |
| Repeated nudge | "Smaller." then "Still too big." then "Ok" | Where the user landed, not each step |
| Revert or rejection | "Undo that", picking variant B over A, deleting an addition | What not to do. The why is usually missing, so ask in Phase 3 |
| Confirmed non-obvious choice | "Yes, keep the icon outside the button" | A choice a fresh agent might not repeat. Record only if it plausibly would |

Capture the exact words or diff, what the agent did, what the user wanted, and any reason given. Skip functional bugs, one-screen content ("the headline should say Pricing"), and corrections to task understanding.

Done when every turn is read and each correction is listed with its quote or diff.

### Phase 2: Filter

```
Would a fresh agent building a DIFFERENT component repeat this mistake?
├── No (one-off: this campaign's color, this page's layout) → Skip
└── Yes
    ├── Does an existing rule cover it? (DESIGN.md, CLAUDE.md, AGENTS.md, project skills)
    │   ├── Same meaning → the rule failed; tighten it (a number, a token, "never"), no duplicate
    │   ├── Contradicts → conflict; show both, the user picks
    │   └── No → continue
    ├── Can matching code find a violation? → check candidate, plus a one-line rule
    └── Did the user say it applies everywhere? → route to `/reflect`; do not write it to DESIGN.md
        Otherwise it is a project rule
```

Done when each correction ends as Skipped, Rewrite, Conflict, Check candidate, or Rule.

### Phase 3: Generalize and find the why

Write at the narrowest level that prevents the next, different mistake.

| Level | Example | Verdict |
| --- | --- | --- |
| Instance | "The pricing card gets a shadow, not a border" | Too narrow |
| Class | "Raised surfaces (cards, popovers, menus) use `shadow-raised`, never a solid border" | Write this |
| Universal | "Never use borders" | Too broad: breaks inputs, dividers, tables |

The same correction on two or more different components is evidence for the class level. If two levels fit, ask.

Use this codebase's values and token names, with "always" or "never". Use softer wording only when the user framed it as a preference.

Self-test: given only the rule and its why, would an agent get the original task right? If it could still produce the wrong version, add the value, token, or exception.

Done when every kept rule has a level and a why marked as the user's or *inferred*.

### Phase 4: Place

```
Check candidate? → lint rule, token restriction, or test, plus a one-line rule in DESIGN.md
Otherwise:
  Section over ~40 lines AND relevant to only some tasks → move into a project skill,
    leave a one-line pointer in DESIGN.md
  Default → DESIGN.md at the repo root, under: Surfaces · Color · Typography ·
    Spacing & layout · Motion · Interaction · Copy
```

Create DESIGN.md or the section if missing. If neither CLAUDE.md nor AGENTS.md points to DESIGN.md, propose adding `Before building or changing UI, read DESIGN.md.` to the one the project uses.

Entry format is the rule, the why, and an HTML comment with the date and the user's quote:

```md
- **Raised surfaces (cards, popovers, menus) use `shadow-raised`, never a solid border.**
  Why: a solid border looks flat and heavy; a semi-transparent shadow adapts to both themes.
  <!-- 2026-11-12: "no, semi-transparent shadow, not a border" -->
```

### Phase 5: Report, then stop

Present the report below and wait.

### Phase 6: Write on approval

Write only approved items and show the diff. For a check, implement it and run it across the codebase. If it flags existing code, report the count and ask whether to make it a warning or fix the violations. Never fix them unasked; that changes component code.

## Report Format

- **Rules to add**: table of # | user's words or diff | rule | why | where.
- **Needs an answer**: each *inferred* why, ambiguous level, and each cross-project preference routed to `/reflect`, one line each with a recommendation.
- **Conflicts**: existing rule, new correction, which to keep.
- **Make it a check**: exact config or test, and what it flags today.
- **Skipped**: one line per skipped correction and why.

End with: "Say `write all` or `write 1, 3`, and answer the questions above." If the session had no taste corrections, say so in one line.

## Invocation

| Invocation | Behavior |
| --- | --- |
| `/learn-taste` | Current session, full workflow, stop at the report |
| `/learn-taste <sessions>` | Also read the named or most recent N transcripts |
| `write all` / `write 1, 3` | Write the approved items from the last report |
| `/learn-taste prune` | Read DESIGN.md; propose merging duplicates, fixing contradictions, tightening vague rules, dropping dead ones. Propose, then stop |

Adapted from Emil Kowalski's skills (MIT), https://github.com/emilkowalski/skills.
