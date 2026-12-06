# Branch Guard: No Work on the Default Branch

No edits, staging, or commits while HEAD is on a repo's default branch (main/master, or whatever `origin/HEAD` names). Branch first, then work. A PreToolUse hook (`branch-guard.py`) hard-blocks (exit 2, bypass-proof) these operations, before the first edit rather than at commit time, because uncommitted work on main is destroyed the next time main is synced to origin.

## When the Guard Denies

Do not retry the blocked call and do not reach for the escape hatch. Branch, then retry; the denial prints the branch command.

## Escape Hatch

`ALLOW_MAIN_COMMIT=1` is only for main-only operations the user explicitly requested. Never leave it exported after the intentional operation.

## Known Gaps

- Raw shell writes (`echo > file`, `sed -i`, `tee`) are not detectable from the command string, so edits to tracked repo files go through Edit/Write/NotebookEdit, where this guard (and the freeze and advisor gates) can see them. Read-only work may use any tool.
- `cd <other-repo> && git add .` is checked against the session cwd, not the `cd` target; use `git -C <path>` for another repo.
