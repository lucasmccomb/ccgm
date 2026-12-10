---
description: Scaffold and stress-test a per-repo `verify` skill that runs the change (boot, drive, inspect), headless by default.
allowed-tools: Bash, Read, Write, Edit, Glob, Grep
argument-hint: "[area-path]"
---

# /verify-setup

Write `.claude/skills/verify/SKILL.md` for the current repo so an agent can run a change and read the evidence before claiming it works. For `[area-path]`, or a monorepo area with its own stack, write `<area>/.claude/skills/verify-<area>/SKILL.md` instead. The root skill stays `verify`.

Lint, type-check, and unit tests prove the code builds. They do not run the change. The skill boots the app, drives the changed path, and inspects an artifact. CI-mirroring commands may follow as a final gate, never in place of the run.

Repo root: !`git rev-parse --show-toplevel`

## 1. Detect

Read what the repo already says: `package.json` scripts, framework and `playwright.config.*`, `wrangler.toml`, `Package.swift`, `*.xcodeproj`, `build.gradle*`, `Dockerfile`, server entry points, `CLAUDE.md`, CI config. Pick the platform and read `~/.claude/lib/verify-setup-platforms.md` for its template. Ask the user only for what detection cannot find (a login fixture, a seed command). Never ask whether a thing exists when a file read answers it.

## 2. Write the skill

Frontmatter: `name: verify` (or `verify-<area>`) and a `description` that says to run it before committing a behavior change. Sections, in order:

- **Boot**: exact commands, the port, and a readiness check that polls a condition (HTTP 200, a log line) with a timeout. Never a fixed sleep.
- **Drive**: the feature paths to exercise, as commands or a short script. Cover the area the change touches, not only the home page.
- **Inspect**: the artifact that proves the claim (screenshot path, step trace, HTTP status and body, log line) and the exact assertion on it. A step that exits 0 without asserting on output is not an inspection.
- **Teardown**: stop every process Boot started and delete the artifacts. Name the port to confirm it is free.

Rules for the written skill:

1. Tag every step `[headless]` or `[live]`. Live means it opens a window, takes focus, posts input, drives a simulator or device, or claims the mic or camera. Headless Chromium through Playwright or CDP is headless. The default path for every platform is headless: browser via Playwright or CDP for web, local service plus HTTP requests for backend.
2. Put `[live]` steps in a separate section that says they run only on the test runner under a recorded grant, and that identity is checked as `live-testing-guard.md` describes. Do not copy the identity check. Simulator, device, and desktop flows are live.
3. One command per Bash call in the skill's steps. No `&&` chains.
4. The headless path must pass on a clean tree. Never document a known failing step ("that is missing config, not a regression"). Replace it with a local stub or fixture, or list it under **Not covered** with the reason.
5. Mark UI as covered, not out of scope, when a headless browser can reach it.

## 3. Stress-test

Run the headless path three times in a row, each from a cold start (nothing running, build output and caches as a fresh checkout would have them). Record boot-to-pass seconds for each run. A skill never run is unverified: do not report done from reading it. Run its steps in order as written; a private wrapper that differs from the skill does not count. When deleting build output is denied, move it aside with `mv` instead of stopping.

- Boot over 60 seconds, or any run that differs from the others: find the cause (readiness check, port clash, shared state, leftover process), fix the skill, and rerun all three.
- Break check: change one route or rendered string the Drive step covers, run the skill, confirm it fails on that change with a readable message, revert with the edit tool, and confirm a clean pass again.

## 4. Report

Do not commit in the target repo. Report the skill path, the three timings, the broken-change failure excerpt, the clean-pass excerpt, any `[live]` steps and why, and what is under **Not covered**. Finish with the pointer line for the repo's `CLAUDE.md` (do not edit it): "Run the `verify` skill before committing a behavior change."
