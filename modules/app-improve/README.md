# app-improve

An "Improve this app" box for apps you run in dev. You press a hotkey in the running app and type or say a change. An agent builds it in a git worktree and the app's checks run in a sandbox. The change lands as a draft PR or, if you opt in, as a fast-forward of your dev checkout. Every landed change can be undone.

This release ships the core library only. The daemon, the dev-server widget and the `app-improve` CLI come in later releases.

## Core library

Python 3 standard library only, under `lib/app_improve/`. Each file has one job:

| File | Job |
|---|---|
| `config.py` | Load and validate `.app-improve.json` from a git ref of the checkout, never from a working tree |
| `registry.py` | Machine-local `~/.config/app-improve/apps.json`: apps, dev origins, `maxConcurrent`, daily cap. No tokens |
| `queue.py` | sqlite job store with the state machine, cost and attempt counts, hourly rate limit, daily spend |
| `paths.py` | The one list of home secret paths that the agent settings and the check sandbox both deny |
| `risk.py` | Paths that force a change to pr-review (fixed list plus `riskPaths`), matched without regard to case |
| `redact.py` | Mask secrets and emails, then cap length. Applied to page captures, check output, and all GitHub and commit text. The owner's own request text is not redacted |
| `prompt.py` | The agent brief, with owner and page data inside a nonce-delimited untrusted block |
| `settings.py` | Per-job Claude Code settings (deny set, sandbox, `apiKeyHelper`) and the spawn argv |
| `runner.py` | Run `claude -p` in its own process group with a reset env, timeout and budget |
| `checks.py` | Job worktrees and branch names; setup and checks under `sandbox-exec` (macOS) or `bwrap` (Linux); the daemon-side commit of the agent's edits |
| `land.py` | dev-tree land (fast-forward only, under a lock) or the pr-review branch |
| `github.py` | Issue, draft PR, close PR, push and delete branch, through an injectable `gh` |
| `undo.py` | Revert a dev-tree land in a scratch worktree, or close a pr-review PR |
| `recovery.py` | On daemon start, mark unfinished jobs `interrupted`, kill their processes, remove their worktrees |

## `.app-improve.json`

Committed in the app repo. Commands are argv lists, never shell strings.

```json
{ "version": 1, "id": "example-app", "modes": ["local"],
  "appDir": "apps/web", "packageManager": "npm",
  "worktreeSetup": [["npm", "ci"]], "copyEnvFiles": ["apps/web/.env.local"],
  "checks": [["npm", "run", "lint"], ["npm", "test"]],
  "land": "pr-review", "budgetUsd": 3, "allowWeb": false,
  "deny": ["supabase/migrations/**"], "riskPaths": [] }
```

## Sandboxes

Checks run with no network, writes only in the worktree and a private temp dir, and no reads of secret folders in the home directory. They also cannot run `open`, `osascript` or `osacompile`, or send Apple events. Setup gets the same limits plus network and package-cache writes so installs work. With no sandbox available, the command is refused.

The agent has no network either. Setup, which runs before the agent, is the only step with network. So in v1 an agent cannot add a dependency: the install never happens and the checks fail. A `package.json` change would go to pr-review anyway.

The agent never commits. It leaves its edits in the worktree, and the daemon commits them after the checks pass. That commit runs outside the sandbox, with hooks off and a fixed `app-improve` author, and never stages `.env*` files or the job's copied env files.

The agent can rewrite any file in its worktree, `.git` included. So the daemon records the worktree's real git dir when it creates the worktree, stored on the job as `git_dir` and `git_file`. Every daemon git call on a worktree passes `--git-dir` and `--work-tree` explicitly, with fsmonitor, hooks, system and global config off. Before a commit it checks that `.git` is still the same regular file; if not, the job fails with "worktree .git was tampered with".

A `.git` anywhere else in the worktree also fails the job, since git would load a nested repo's config. A staged env file, secret-looking file or submodule entry fails the commit. Removal first kills the job's processes, then deletes the folder without running git in it or following symlinks.

The agent's Edit deny rules match case exactly. The risk gate ignores case, so a change to `.Claude/settings.json` or `Package.JSON` still forces pr-review.

## Environment variables

| Variable | Use |
|---|---|
| `APP_IMPROVE_STATE_DIR` | State dir (default `~/.local/state/app-improve`) |
| `APP_IMPROVE_CONFIG_DIR` | Config dir (default `~/.config/app-improve`) |
| `APP_IMPROVE_CLAUDE_BIN` | Absolute path to `claude` (default: resolved from PATH) |
| `APP_IMPROVE_GH_BIN` | Absolute path to `gh` (default: resolved from PATH) |
| `APP_IMPROVE_GIT_BIN` | Path to `git` (default: `git` from PATH) |
| `APP_IMPROVE_TEST_NO_SANDBOX` | **Test-only.** Runs setup and checks without a sandbox, and only when `APP_IMPROVE_TESTING=1` is also set. Never set it outside the test suite |

## Tests

```bash
python3 -m pytest modules/app-improve/tests -q
```

Land and undo tests use real git in temp repos. Runner tests use a fake `claude` script. The `sandbox-exec` tests run on macOS only.
