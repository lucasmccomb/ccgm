---
description: Print the CCGM capability map - which command/skill to use among overlapping clusters (research, review, planning/execution, debugging, knowledge).
allowed-tools: Read, Glob, Grep
argument-hint: "[cluster: research | review | plan | debug | knowledge]"
---

# /capabilities - Which Command Do I Use?

Print the capability map. It lives in the `capability-map` skill, which `lib/gen-docs.py` generates from command and skill frontmatter, so it never drifts from what is installed.

1. Read `~/.claude/skills/capability-map/SKILL.md`.
2. If `$ARGUMENTS` names a cluster (research, review, plan, debug, knowledge), print only the matching section. Otherwise print every section.
3. Check `~/.claude/commands/` and `~/.claude/skills/` and skip any row whose command or skill is not installed.
