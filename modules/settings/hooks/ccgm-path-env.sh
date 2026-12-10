#!/usr/bin/env bash
# SessionStart hook: put ~/.claude/bin on PATH for Bash tool calls (#1163).
# Claude Code reads export lines from the file named by CLAUDE_ENV_FILE and
# applies them to later Bash calls. An env.PATH entry in settings.json would
# replace the user's PATH instead of extending it, so this appends one line.
# With CLAUDE_ENV_FILE unset (older Claude Code, hook run by hand) it does nothing.
[ -n "${CLAUDE_ENV_FILE:-}" ] || exit 0
printf '%s\n' 'export PATH="$HOME/.claude/bin:$PATH"' >> "$CLAUDE_ENV_FILE"
exit 0
