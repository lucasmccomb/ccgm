# app-improve

An "Improve this app" box for apps you run in dev. You press a hotkey in the running app and type or say a change. An agent builds it in a git worktree and the app's checks run in a sandbox. The change lands as a draft PR or, if you opt in, as a fast-forward of your dev checkout. Every landed change can be undone.

This release ships the core library and the daemon. The dev-server widget and the `app-improve` CLI come in later releases.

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
| `github.py` | Open and close issues and draft PRs, push and delete branches, through an injectable `gh` |
| `undo.py` | Revert a dev-tree land in a scratch worktree, or close a pr-review PR |
| `recovery.py` | On daemon start, mark unfinished jobs `interrupted`, kill their processes, remove their worktrees |
| `pipeline.py` | Intake limits, the worker, one job from worktree to draft PR, undo, and each job's event stream |
| `server.py` | The daemon: HTTP over a unix socket, and `serve()` for the CLI |

## Daemon API

The daemon listens on `<state dir>/daemon.sock`. The socket is mode 0600 in a 0700 folder. No browser can open a unix socket, so the dev-server plugin proxies `/__app-improve/*` to it. The daemon sends no CORS headers. Each POST needs `Content-Type: application/json` and a body of at most 8 MiB.

| Request | Response |
|---|---|
| `POST /requests` `{appId, text, route?, selector?, domSubtree?, consoleErrors?, screenshotPngBase64?, buildSha?}` | 202 `{id}`; 400 bad field, 404 unknown app, 413 body too large, 415 not JSON, 429 hourly limit or daily cap |
| `GET /requests/<id>` | The job: state, error, land mode and reason, issue and PR URLs, cost, undo status. No local paths |
| `GET /requests/<id>/events` | `text/event-stream`. Past events first, then live ones, until the job ends. A `: heartbeat` comment every 15 s |
| `POST /requests/<id>/undo` | 202, or 409 when the job is not landed or was already undone |
| `GET /health` | `{ok, version}` |

Field limits: `text` is required, up to 8 KiB. `route`, `selector` and `buildSha` take up to 1 KiB each, `domSubtree` 16 KiB and `consoleErrors` 4 KiB. The screenshot is a base64 PNG of at most 5 MiB. It is saved in the job's state folder, outside the worktree, and deleted when the job ends.

Each event is JSON with `seq`, `type` (`state` or `undo`), `state` or `status`, `message` and `terminal`. A landed event also carries `prUrl`, `issueUrl`, `landMode` and `landReason`.

Jobs move through `queued`, `setup`, `running`, `checking`, `landing`, then `landed`, `failed` or `interrupted`. Setup fails unless the checkout's `origin` is a GitHub URL (https or ssh). Red checks get one more agent run, with the check output and the budget left. Each agent run's budget is lowered to what is left of the daily cap. With less than a cent left, the job fails without starting the agent. The worker runs at most `maxConcurrent` jobs (default 1), and only one job per app at a time.

A failed job leaves no open issue. A landed job pushes its branch, then opens an issue holding only the title, route and build sha, then a draft PR that closes it. If the PR cannot be opened, the daemon closes the issue as not planned. Undo of a dev-tree job reverts it and closes the draft PR. Undo of a pr-review job closes the PR and deletes the branch.

At start, `serve()` resolves `claude`, `gh` and `git` to absolute paths and refuses to start if one is missing. It also refuses when another daemon answers on the socket, and removes a stale socket. It claims the socket before recovery, so a second daemon cannot interrupt the first one's jobs. On SIGTERM it stops accepting requests and interrupts each job: it kills the job's process group and removes its worktree. A job that is already landing gets 30 seconds to finish. The daemon writes one line per request to `<state dir>/daemon.log`.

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

Neither setup nor checks can connect to a unix socket. Otherwise a script could submit a request to the daemon socket, or reach docker, an ssh agent or dbus. Network limits do not cover these sockets, so each sandbox blocks them itself. On macOS the profile denies outbound unix-socket connects. On Linux, bwrap mounts an empty tmpfs over `/run`, `/var/run`, `/tmp` and `$XDG_RUNTIME_DIR`, and runs in its own session and IPC namespace. Both sandboxes also hide the app-improve state dir, except the job's own worktree.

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
