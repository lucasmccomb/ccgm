# app-improve

An "Improve this app" box for apps you run in dev. You press a hotkey in the running app and type or say a change. An agent builds it in a git worktree and the app's checks run in a sandbox. The change lands as a draft PR or, if you opt in, as a fast-forward of your dev checkout. Every landed change can be undone.

The module ships a daemon, a Vite dev-server plugin with the widget, and the `app-improve` CLI. It installs the CLI to `~/.claude/bin/app-improve`, the library to `~/.claude/lib/app_improve/`, and the `app-improve-init` skill.

## Setup

There is no key step: the agent signs in with your existing Claude Code login (see [Auth](#auth)).

1. **Add the box to an app.** In the app repo, run `~/.claude/bin/app-improve init --dry-run`, read the plan, then run `~/.claude/bin/app-improve init`. The `app-improve-init` skill does the same steps.
2. **Commit** `.app-improve.json`, the `app-improve/` folder and the Vite config change on the base branch. The daemon reads the config only from the committed branch.
3. **Start the daemon** with `~/.claude/bin/app-improve install-agent`.
4. **Check** with `~/.claude/bin/app-improve doctor`.

## Auth

The agent runs as Claude Code on your own Claude subscription login, the one `claude` already uses on this Mac. app-improve stores no key and passes no token. The runner gives the agent only `PATH`, `HOME`, `LANG`, `TMPDIR` and `USER`; Claude Code needs `USER` to find the login in the keychain. Any `ANTHROPIC_API_KEY` or other token in the daemon's environment is dropped, so the login is the only credential. Each job's budget, wall clock, hourly and daily caps still apply.

The spawn line, confirmed in [the U0 spike](docs/spike-2026-12.md) on Claude Code 2.1.325:

```
claude -p --restricted --tools Bash,Read,Edit,Write,Glob,Grep
  --settings <job>/settings.json --setting-sources project --strict-mcp-config
  --no-session-persistence --output-format stream-json --verbose
  --permission-mode auto --max-budget-usd <remaining>
  --append-system-prompt-file <brief> [--add-dir <job>/attachments]
```

- No `--bare`: it never reads the login.
- `--restricted` keeps the file tools inside the worktree, and ignores your user, project and local settings files. Your user hooks, plugins, commands, `~/.claude/CLAUDE.md` and rules stay out of the agent. It also turns off auto-memory.
- `--setting-sources project` and `--strict-mcp-config` keep user settings and MCP servers out even if `--restricted` changes.
- `--add-dir` appears only when the request has a screenshot; that folder holds nothing else.

## CLI

| Command | What it does |
|---|---|
| `init [--path DIR] [--app-dir DIR] [--id ID] [--dry-run]` | Detects the layout and package manager, writes `.app-improve.json` with `land: "pr-review"`, copies the plugin and widget into `<appDir>/app-improve/`, adds one import and `appImprove()` to the Vite config, and registers the app. Prints what changed. Commits and pushes nothing. `--dry-run` writes nothing. A second run reports `already initialized` |
| `serve` | Runs the daemon in the foreground. The LaunchAgent runs this |
| `install-agent` / `uninstall-agent` | Writes or removes `~/Library/LaunchAgents/com.ccgm.app-improve.plist` and loads or unloads it with `launchctl`. macOS only |
| `status [--app ID] [--limit N]` | Recent jobs: id, app, state, age, cost, PR URL and reason |
| `status --stats [--app ID]` | Per app: job count, landed out of finished, median and p90 duration |
| `undo <job-id>` | Asks the daemon to undo a landed job |
| `doctor [--live]` | One line per check, `ok`, `FAIL`, `warn` or `skip`. Exit 0 when nothing fails. Spends nothing unless `--live` is given |
| `enable-dev-tree <app-id>` | Refuses while `doctor` reports a `FAIL` or `skip`, then prints the one-line config change to commit |

**What init supports.** A Vite app at the repo root, or an npm or pnpm workspace with exactly one Vite app (`vite.config.{ts,mts,js,mjs}`). `--app-dir` picks one when there are several. The package manager comes from the lockfile: `package-lock.json` (npm) or `pnpm-lock.yaml` (pnpm). Init also refuses an app with no `index.html` in its Vite root, such as a Chrome extension built with `@crxjs/vite-plugin`: the widget needs a page served by the Vite dev server. Init refuses anything else, including no Vite app, Yarn, Yarn PnP, Bun, no lockfile and several lockfiles.

**What init writes.** Init copies the plugin, the widget and a type declaration (`app-improve.vite.d.ts`) into `app-improve/` in the app folder. The declaration lets a strict TypeScript `vite.config.ts` import the plugin. JavaScript apps ignore it. Checks come from the app's `lint`, `typecheck` or `type-check`, and `test` scripts. Worktree setup is `npm ci` or `pnpm install --frozen-lockfile`. The dev origin is `http://localhost:<server.port>`, or port 5173 when the config does not set a literal port.

**The Vite config edit.** Init adds `import appImprove from './app-improve/app-improve.vite.js'` after the end of the last import statement and `appImprove()` as the first element of the first `plugins: [` array. The end of an import is its `;` or closing quote, after any `with {...}` or `assert {...}` clause, across several lines if needed. It changes nothing else. A config without a `plugins: [` array is refused, as is a config whose last import init cannot end safely. Init then prints the two lines to add by hand.

**The LaunchAgent.** The plist runs `python3 <cli> serve` with absolute paths, `RunAtLoad` and `KeepAlive`. Its `PATH` holds the folders of the resolved `claude`, `gh`, `git`, `node`, `npm` and `pnpm`, then the system folders, since launchd does not read your shell profile. Logs go to `launchd.out.log` and `launchd.err.log` in the state dir. Run `install-agent` again after you move one of those tools.

**Doctor checks.** Each line below is one check.

- Python is 3.10 or later.
- `claude`, `gh` and `git` resolve to absolute paths under `env -i` with the LaunchAgent's `PATH`.
- `claude auth status` reports a login under the agent's environment. Doctor reads only `loggedIn` and `authMethod` and prints nothing else from it.
- The spawn line has every U0 flag and no `--bare`, and the installed `claude --help` still lists each flag. The agent settings turn off hooks and fail closed on the sandbox.
- The installed `claude --version` matches the version the spike confirmed. A different version gives a `warn`; run `doctor --live` to try it.
- The agent's wall-clock timeout is set, and its environment holds only the allowlisted variable names.
- The sandbox runs a command and denies it a secret folder such as `~/.ssh`.
- The state dir is 0700, the socket is 0600, and a running daemon answers `/health`.
- Each registered app's path exists, its `.app-improve.json` is valid at `HEAD`, and its `origin` is on GitHub.
- A second login account on the Mac gives a `warn`, which does not fail doctor.
- With `--live`, one tiny real request goes through the login on the spawn line, capped at 0.25 USD. It fails if the request errors or used an API key.

**dev-tree.** Every app starts on `pr-review`. `enable-dev-tree` refuses while `doctor` reports any `FAIL` or `skip`; a `warn` does not block it. Once nothing fails or skips, it prints the change from `"land": "pr-review"` to `"land": "dev-tree"`. Commit it on the base branch yourself. The CLI never writes the config, because the daemon trusts only the committed file.

## Widget

Press Cmd+Shift+I on macOS, or Ctrl+Alt+I elsewhere, in the running dev app. Type or dictate the change. The widget shows the job's status, the PR link and an Undo button.

- The plugin is `apply: 'serve'`. The widget is served outside Vite's module graph, so production builds never include it.
- With no daemon running, the plugin injects nothing and its endpoints return 503. CI and other machines build unchanged.
- PR and issue links render only for `https://github.com/<owner>/<repo>/(issues|pull)/<n>`.
- `appImprove({ socketPath })` overrides the daemon socket path. The build sha comes from `VITE_BUILD_SHA` or a `<meta name="build-sha">` tag.

## Security model

The daemon socket is 0600 in a 0700 folder, so only your user can reach it. The dev-server middleware checks the loopback peer, `Host`, `Origin` and the JSON content type. That stops other websites and DNS rebinding. It does not stop:

- scripts running inside your own dev page, such as dependencies and browser extensions;
- other local user accounts on the same machine, which can reach your dev server on localhost.

app-improve assumes a single-user machine, and `doctor` warns when it finds other login accounts. The agent runs sandboxed with no network and cannot push, merge or deploy. Risky paths always go to pr-review. Those limits bound what a forged request can do.

The agent's file tools reach only the worktree. Its Bash commands cannot read `~/.claude`, the keychain or any token; the spike checked each of these. The agent uses your Claude login, so it carries the same risk as your normal Claude Code use. A job spends against your subscription, within the job and daily caps.

## Limits

- The agent has no network, so it cannot add a dependency.
- `--max-budget-usd` is checked after each turn, so one turn can overshoot a job's budget.
- Sandboxed Bash can still write to the system temp folder, which Claude Code's sandbox allows by default.
- macOS first: the LaunchAgent and `doctor`'s account check are macOS only. The daemon and checks also run on Linux with `bwrap`.
- Vite only, with npm or pnpm.
- The owner's own dev apps only. No deployed apps, other users or other machines.

## Core library

Python 3 standard library only, under `lib/app_improve/`. Each file has one job:

| File | Job |
|---|---|
| `config.py` | Load and validate `.app-improve.json` from a git ref of the checkout, never from a working tree |
| `registry.py` | Machine-local `~/.config/app-improve/apps.json`: apps, dev origins, `maxConcurrent`, daily cap. No tokens |
| `queue.py` | sqlite job store with the state machine, cost and attempt counts, hourly rate limit, daily spend |
| `paths.py` | The one list of home secret paths that the agent settings and the check sandbox both deny |
| `risk.py` | Paths that force a change to pr-review (fixed list plus `riskPaths`), matched without regard to case |
| `redact.py` | Mask secrets, emails, and the `value` of password and hidden inputs, then cap length. `mask_query` also masks query values and random-looking path segments (20+ characters, a UUID, hex, or letters mixed with digits). Applied to page captures, check output, and all GitHub and commit text. The owner's own request text is not redacted |
| `prompt.py` | The agent brief, with owner and page data inside a nonce-delimited untrusted block |
| `settings.py` | Per-job Claude Code settings (deny set, sandbox, hooks off) and the spawn argv |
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
| `APP_IMPROVE_SOCKET` | Daemon socket path the Vite plugin connects to (default `<state dir>/daemon.sock`) |
| `APP_IMPROVE_LAUNCHCTL_BIN` | `launchctl` used by `install-agent` and `uninstall-agent` (default `/bin/launchctl`) |
| `APP_IMPROVE_DSCL_BIN` | `dscl` used by `doctor`'s account check (default `/usr/bin/dscl`) |
| `VITE_BUILD_SHA` | Build sha the widget attaches to a request |
| `APP_IMPROVE_TEST_NO_SANDBOX` | **Test-only.** Runs setup and checks without a sandbox, and only when `APP_IMPROVE_TESTING=1` is also set. Never set it outside the test suite |

## Tests

```bash
python3 -m pytest modules/app-improve/tests -q
```

The end-to-end test, `bash tests/e2e/test-app-improve-e2e.sh` at the repo root, runs `init`, the real daemon, Vite and headless Chromium against the fixture apps in `tests/fixtures/app-improve/`, with a fake `claude` and a recording `gh`.

Land and undo tests use real git in temp repos. Runner tests use a fake `claude` script. The `sandbox-exec` tests run on macOS only. CLI tests (`test_cli.py`) run the CLI from a temp copy of the module with fake `launchctl`, `claude` and `dscl` binaries. They never touch launchd or the real Claude login.
