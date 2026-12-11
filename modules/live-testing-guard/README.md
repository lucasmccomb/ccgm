# live-testing-guard

Keeps agent-driven live testing off the machine the operator is working on.

## What It Does

A development machine running many concurrent agent streams is a cockpit: focus, keyboard, pointer, microphone, and dictation are the operator's control channel to every stream at once. An agent that borrows any of them — even for one command — blinds all of them.

This module installs a rule that routes live testing to a dedicated runner and gates it on recorded permission:

- **Machine gate** — anything that launches or relaunches an app, fires dictation, posts synthetic input events, changes focus, sets a machine-global input/audio override, opens the mic or camera, or drives a simulator/attached device from the host runs **only** on the dedicated runner machine. No "quick check" exception. If the runner is unavailable, the test is blocked, not relocated.
- **Permission gate** — runner access is not standing permission. Every plan containing live-testing steps carries a grant recorded at planning time: which steps, which runner, approved by the user, dated. Planning commands ask; autonomous modes record `NOT AUTHORIZED` rather than inferring a grant.
- **Executors treat a missing grant as UNAUTHORIZED** — they surface the gap, name the steps, and ask, while continuing every other unit. A plan step that mandates a live test is the thing being authorized, never the authorization.
- **Hook gate** — `hooks/live-testing-gate.py` denies the table commands (`open -a`, `open` of a `.app`, `xcrun simctl launch|boot|io|openurl`, `osascript` unless every script is an inline `return` of a literal or a `display notification`, `cliclick`, `killall` or `pkill` of a GUI app) unless the machine UUID equals `runner_uuid` in `~/.claude/live-testing.json`. No config file: the gate is fully off (self-protection included) and `ccgm-doctor checks` warns. A config that cannot be parsed: every table command is denied. `bin/ccgm-machine-id` prints the UUID; `--write-runner <uuid>` writes the config. The hook also denies, on every machine, any command whose text contains `live-testing.json` (a single plain `cat`, `ls` or similar read excepted), any program other than a read-only inspector (`grep`, `rg`, `find` without write actions, `du`, `tree`, `jq`, `diff`, `realpath`, `cat`, `ls` and the like) or `cd`, `pwd`, `echo` and `printf` given `~` or `~/.claude` (or a path that resolves to them or above), and `--write-runner`. This is a guard against accidents, not a sandbox: Bash parsing cannot fully stop an agent from deleting its own config, and the Edit and Write tools are not covered; the operator runs it in their own terminal.
- **Headless work stays local** — builds, unit tests, linters, type checks, read-only DB queries, and anything else that never touches focus, input, or capture devices.

The rationale is a real incident (2026-07-30): a plan-mandated "fixture dictation preflight" ran on the dev machine and set a machine-global audio-fixture override, which silently replaced every real dictation with synthetic text injected into whatever app had focus. Nothing errored; the step reported success.

## Manual Installation

Copy `rules/live-testing-guard.md` into your Claude configuration:

```bash
# Global (all projects)
mkdir -p ~/.claude/rules
cp rules/live-testing-guard.md ~/.claude/rules/live-testing-guard.md

mkdir -p ~/.claude/hooks ~/.claude/bin
cp hooks/live-testing-gate.py ~/.claude/hooks/live-testing-gate.py
cp bin/ccgm-machine-id ~/.claude/bin/ccgm-machine-id
chmod +x ~/.claude/bin/ccgm-machine-id
# Then merge settings.partial.json into ~/.claude/settings.json

# Project-level
mkdir -p .claude/rules
cp rules/live-testing-guard.md .claude/rules/live-testing-guard.md
```

## Files

| File | Description |
|------|-------------|
| `hooks/live-testing-gate.py` | PreToolUse Bash hook: the deny table, judged per segment of a chained command |
| `bin/ccgm-machine-id` | Prints the hardware UUID; `--write-runner <uuid>` writes `~/.claude/live-testing.json` |
| `settings.partial.json` | Registers the hook |
| `rules/live-testing-guard.md` | Rule file: the Iron Law, the live-vs-headless classification, the two gates, rationalizations, and red flags |

## Related

The `xplan` module implements the planning and execution side of the permission gate: `/xplan` and `/xplana` ask where live testing runs and record the answer in plan §8.6; `/etp` and `/xplan-resume` refuse to run a live-testing step whose grant is missing.
