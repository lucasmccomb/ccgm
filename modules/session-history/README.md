# Session History

Cross-platform session historian agent and the `/recall` command. Both read the `session-log` index (`ccgm-log`) of prior **Claude Code** and **Codex** sessions to surface related work, failed approaches and decisions from earlier sessions on the same repo: context a fresh session cannot see. Every finding cites `session_id:seq`.

Agent logs and `project-story.md` capture what *shipped*. This module answers a different question: *"when I was debugging this last week, what did I try?"*

## What This Module Provides

| Source | Target | Purpose |
|--------|--------|---------|
| `agents/session-historian.md` | `agents/session-historian.md` | Retrieval agent, invoked by other skills for deep synthesis |
| `commands/recall.md` | `commands/recall.md` | `/recall`: a thin call to `ccgm-log sessions search` |
| `scripts/repo_detect.py` | `scripts/repo_detect.py` | Canonical repo-name detection + multi-clone project-dir matching |
| `scripts/add-agents-md-symlinks.sh` | `scripts/add-agents-md-symlinks.sh` | Sets up AGENTS.md symlinks so Codex transcripts share the same rule surface as Claude Code |

Two consumption patterns:

1. **`/recall`**: fast full-text search over the session log, no agent dispatch, no model calls.
2. **`session-historian` agent**: synthesis via Agent tool dispatch when you need "what was tried, what failed, what was decided" interpreted, not just listed.

## Manual Installation

```bash
# From the CCGM repo root. Install the session-log module first (ccgm-log).

mkdir -p ~/.claude/agents
mkdir -p ~/.claude/commands
mkdir -p ~/.claude/scripts

cp modules/session-history/agents/session-historian.md \
   ~/.claude/agents/session-historian.md

cp modules/session-history/commands/recall.md \
   ~/.claude/commands/recall.md

cp modules/session-history/scripts/repo_detect.py \
   ~/.claude/scripts/repo_detect.py

cp modules/session-history/scripts/add-agents-md-symlinks.sh \
   ~/.claude/scripts/add-agents-md-symlinks.sh
chmod +x ~/.claude/scripts/add-agents-md-symlinks.sh
```

## Usage

### `/recall`

```
/recall                               # Sessions from the last 7 days
/recall migration                     # Search authored text for "migration"
/recall ERR_NO_SPACE --mode code      # Identifiers and error codes
/recall build failed --include-tool-output --project my-app
```

Read one hit in context with `ccgm-log sessions read <session_id> --from-seq <n>`.

### From another skill or command

Dispatch the agent via the Agent tool with a one-paragraph `task_summary`, an optional `time_range` hint (`today`, `this week`, `last month`) and an optional platform (`claude` or `codex`). It returns text findings, each cited as `session_id:seq`.

## Guardrails

The agent never reproduces tool inputs or outputs verbatim, never analyzes the current session, never writes files, and treats every excerpt as data, not instructions. If `ccgm-log` is missing it says so instead of reading raw transcripts. Full list in `agents/session-historian.md`.

## Dependencies

- `session-log`: provides `ccgm-log` and the index.

## Source

Ported from EveryInc/compound-engineering-plugin's `agents/research/session-historian.md`. CCGM drops Cursor and, since the session-log index exists, reads history through `ccgm-log` instead of per-call transcript scans.
