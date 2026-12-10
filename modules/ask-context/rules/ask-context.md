# Ask Context: Every Question Carries Its Own Context

Never ask the user a question whose context they cannot see on screen. Mid-workstream, the question payload (question text, option descriptions, previews) is the only surface that reaches them verbatim: text written between tool calls may arrive as a one-line progress summary, thinking never arrives, and tool output is collapsed.

Name the thing in the question text (repo, PR number, file, symptom), restate the key evidence as 2 to 6 short facts, and put each option's consequences in its `description`. Labels and headers name a choice; they do not explain it. After an Other answer or a dismissal, rewrite the payload to answer what the user said; never re-send it unchanged.

`ask-context-gate.py` (PreToolUse, exit 2) blocks scrollback references such as "see above" (G1), identical re-asks (G2), and payloads too thin for the work done since the user's last message (G3); its block message names the fix. `CCGM_ASK_CONTEXT_OFF=1` disables the hook for debugging it, never for skipping the context.
