---
name: app-improve-init
description: >
  Add the app-improve "Improve this app" box to the Vite app in the current repo: dry-run init, show the plan, run init, run doctor, report.
  Triggers: add the improve box, set up app-improve, app-improve init, add an improvements box to this app.
---

# app-improve init

Set up app-improve in the current git repo. Init supports a Vite app at the repo root, or an npm or pnpm workspace with one Vite app. It refuses anything else and writes nothing.

## Steps

1. Check the CLI is installed: `test -x "$HOME/.claude/bin/app-improve"`. If it is not, say the `app-improve` module is not installed and stop.
2. Run `"$HOME/.claude/bin/app-improve" init --dry-run` from the repo root.
3. If init refuses, report its message as is and stop. A repo with several Vite apps needs `--app-dir <folder>`: ask the user which folder. A Vite config without a `plugins: [` array needs the two printed lines added by hand.
4. Show the user the planned changes and the generated `.app-improve.json`.
5. Run `"$HOME/.claude/bin/app-improve" init` with the same flags.
6. Run `"$HOME/.claude/bin/app-improve" doctor` and report each `FAIL` and `warn` line with its fix.

## Report

- The files init wrote or changed, and the app id it registered.
- The doctor result.
- What is left for the user: commit `.app-improve.json`, the `app-improve/` folder and the Vite config change on the base branch; start the daemon with `app-improve install-agent`; sign in to Claude Code with `claude` and `/login` if doctor reported `FAIL claude login`.

Init never commits, pushes or starts anything, and it always sets `land` to `pr-review`. Do not commit for the user unless asked, and do not run `install-agent` on a machine where live testing is not allowed.
