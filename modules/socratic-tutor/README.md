# Socratic Tutor

Teaches a topic to mastery by asking questions instead of lecturing.

## `/socratic-tutor`

Triggers when you ask to be taught, tutored, quizzed, or drilled ("teach me Rust lifetimes", "quiz me on TCP"). A one-off "what is X" gets a normal answer; an unclear request gets one question first.

**What it does:**
- Splits the topic into 4 to 10 subskills and places you with a short diagnostic
- Tracks each subskill on a 0 to 5 skill map, shown after every level change
- Asks one question at a time; when you are wrong, it asks a narrower question instead of giving the answer
- Raises a level only after two independent checks, one of them unprompted recall
- Re-tests earlier subskills without warning, and ends with a mixed final assessment
- Saves course state to `~/.claude/tutor/<topic>.md`, so you can resume in a later session

**Commands during a session:** `show progress`, `harder`, `easier`, `just tell me`, `save state`, `resume <topic>`.

## Credit

Adapted from the `socratic-tutor` skill in [janestreet/agent_skills](https://github.com/janestreet/agent_skills) (MIT). CCGM adds the on-disk state file and forbids multiple-choice widgets for tutoring questions, since listed options turn recall into recognition.

## Manual Installation

```bash
mkdir -p ~/.claude/skills/socratic-tutor
cp skills/socratic-tutor/SKILL.md ~/.claude/skills/socratic-tutor/SKILL.md
```
