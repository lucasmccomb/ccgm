---
paths:
  - "**/.env.clone"
  - "**/.claude/multi-agent-system.md"
  - "**/.claude/port-registry.json"
---
# Parallel Work Preference

When a task involves multiple independent issues or work items, spawn parallel agents. On a single machine, isolate each agent in its own git worktree (`isolation: "worktree"`): created per unit of work, torn down when that unit merges. Worktrees share the parent `.git`, reclaim disk on teardown, and each has its own index and HEAD, so parallel builds and commits never collide. See the `git-worktrees` skill and `subagent-patterns.md`.

Reserve separate clones for the cases a worktree cannot serve: several long-lived independent agents each owning the repo for days, per-branch dev-server ports (worktrees share `.env`; clones get a per-clone `.env.clone` with pre-computed `FRONTEND_PORT` and `BACKEND_PORT`), hook-driven per-branch `tracking.csv` issue tracking, and cross-machine or cloud dispatch.

- **Parallelize** when multiple independent GitHub issues need completion or a project's issues do not block each other.
- **With worktrees**: launch agents with `isolation: "worktree"`, each on its own feature branch off `origin/main`. Remove each worktree when its PR merges and run `/worktree-sweep` for orphans; a worktree an agent built in does not auto-remove.
- **With clones**: when a reserved case applies and a multi-clone setup exists, point agents at different clone directories. `~/.claude/multi-agent-system.md` has the clone models, issue tracking, and coordination guide.
- **Cap peak concurrency**: keep simultaneous heavy agents to 4 and launch in waves; the defaults, the 429 error, and the recovery procedure are in `subagent-patterns.md` under Concurrency and Rate Limits.

# Dev Server Port Allocation (Multi-Clone)

Never run `pnpm dev` or `wrangler dev` in a multi-clone repo without the clone's `FRONTEND_PORT` and `BACKEND_PORT` from `.env.clone`. The `port-check.py` hook warns about mismatches and conflicts and names the right port.
