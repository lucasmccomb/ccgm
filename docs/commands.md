# Commands Reference

CCGM installs slash commands as `.md` files in `~/.claude/commands/` and skills as `SKILL.md` files in `~/.claude/skills/`. Type `/name` in a Claude Code session to run one. The catalog lists <!-- ccgm:generated command-count -->111<!-- /ccgm:generated command-count --> commands and skills, grouped by the module that installs them.

Unlike commands, skills may carry supporting assets (sub-docs, scripts, reference material) next to the `SKILL.md` entry point. A few names ship as both a command and a skill; the catalog counts each name once per module.

The tables are generated from each file's frontmatter `description` (first sentence) by `python3 lib/gen-docs.py`. Do not edit them by hand. Each module's README has usage details.

<!-- ccgm:generated commands-catalog -->
### adversarial-review

| Name | Description |
|------|-------------|
| `/adrev` | Adversarial review of a plan or any entity - file, doc, PR, issue, directory, or stated concept. |

### advisor-mode

| Name | Description |
|------|-------------|
| `/advisor` | Toggle advisor mode for THIS session - the orchestrator delegates implementation to cheaper agents and reviews their work; a hard PreToolUse gate blocks its own edits while the mode is on |

### agent-manager

| Name | Description |
|------|-------------|
| `/agents` | Launch the CCGM Agent Manager TUI for managing Claude Code agent processes |

### agent-native

| Name | Description |
|------|-------------|
| `/agent-native-audit` | Audit a codebase against the four agent-native principles (parity, granularity, composability, emergent capability) and return a scored report with concrete counts and fix recommendations. |

### app-improve

| Name | Description |
|------|-------------|
| `/app-improve-init` | Add the app-improve "Improve this app" box to the Vite app in the current repo: dry-run init, show the plan, run init, run doctor, report. |

### argus

| Name | Description |
|------|-------------|
| `/argus` | Visual-ATDD convergence loop. |

### atdd

| Name | Description |
|------|-------------|
| `/atdd` | Agentic Test-Driven Development - build app code to pass E2E vision specs. |

### autoheal

| Name | Description |
|------|-------------|
| `/autoheal` | Show autoheal status and the slash command surface. |
| `/autoheal-apply` | Alias for /autoheal-review, the one place to accept an autoheal fix. |
| `/autoheal-digest` | Print the autoheal digest for today or a past date. |
| `/autoheal-reference` | Reference for CCGM's autoheal loop: event-capture hooks, the daily analyzer, digest, apply path, config keys, and the opt-in alerts and auto-apply. |
| `/autoheal-review` | Accept, edit, reject or snooze each ready autoheal fix, one question per fix. |
| `/autoheal-snooze` | Snooze one autoheal proposal without opening the review questions. |
| `/autoheal-toggle` | Enable, disable or inspect autoheal feature flags in the config file. |
| `/permission-audit` | Audit CCGM hooks + settings.json deny list for permission-mode alignment. |
| `/permission-fix` | Inspect one permission-friction event, list pending proposals, or apply a proposed fix. |

### brainstorm

| Name | Description |
|------|-------------|
| `/brainstorm` | Design-before-implementation gate. |

### brand-naming

| Name | Description |
|------|-------------|
| `/brand` | Comprehensive brand naming research - word exploration, name generation, domain/trademark/app store/social checks |
| `/brand-check` | Deep verification of a single brand name - domains, trademarks, app stores, social handles |

### browser-automation

| Name | Description |
|------|-------------|
| `/browser-automation` | Browser verification workflow: CLI and API first, WebMCP tools, Chrome extension versus Playwright, deployment-timing checks, and the verification steps for UI changes. |

### capability-router

| Name | Description |
|------|-------------|
| `/capabilities` | Print the CCGM capability map - which command/skill to use among overlapping clusters (research, review, planning/execution, debugging, knowledge). |
| `/capability-map` | Decision map for overlapping CCGM commands and skills, grouped by research, review, planning, debugging and knowledge. |

### ce-review

| Name | Description |
|------|-------------|
| `/ce-review` | Unified code-review orchestrator. |

### cloud-dispatch

| Name | Description |
|------|-------------|
| `/dispatch` | Delegate work to cloud VMs - dispatch GitHub issues to autonomous Claude Code agents running on Hetzner Cloud |
| `/dispatch-status` | Check the status of dispatched agents across all cloud VMs |
| `/dispatch-stop` | Stop all dispatched agents and optionally destroy cloud VMs |
| `/vm-manage` | Manage Hetzner Cloud VMs for agent dispatch - create, destroy, status, health checks, and SSH access |

### commands-core

| Name | Description |
|------|-------------|
| `/commit` | Stage all changes and commit with conventional format |
| `/cpm` | One-shot commit, create PR, and merge workflow |
| `/cpm` | Commit all changes, open a PR, merge it, close the issue and rebase on main. |
| `/ghi` | Create a new GitHub issue with proper labels |
| `/gs` | Show git status and project overview |
| `/pr` | Push branch and create a pull request that closes an issue |
| `/pr-description` | Pure writer for PR titles and bodies. |

### commands-extra

| Name | Description |
|------|-------------|
| `/audit` | Pack-based codebase audit across 21 packs (security, secrets, deps, quality, correctness, architecture, TS/React, testing, docs, performance, privacy, observability, reliability, CI/CD… |
| `/audit` | Audit a codebase, write a findings document and create GitHub issues for the findings. |
| `/checkpoint` | Save or resume a structured WIP checkpoint (current task, decisions, remaining work) |
| `/freeze` | Scope-lock Edit/Write to a directory until /unfreeze |
| `/guard` | Compose careful + freeze for focused, safe sessions |
| `/promote-rule` | Promote Repo Rules to Global |
| `/pwv` | Playwright Visual Verification |
| `/unfreeze` | Clear the active freeze scope |
| `/walkthrough` | Guide a task one step at a time, waiting for confirmation before each next step. |

### commands-utility

| Name | Description |
|------|-------------|
| `/ccgm-sync` | Sync local Claude Code config changes back to the CCGM repo |
| `/cws-submit` | Walk through submitting a Chrome extension to the Chrome Web Store |
| `/user-test` | Simulate user testing of a deployed web app with Chrome automation and write problem and solution docs. |

### compound-knowledge

| Name | Description |
|------|-------------|
| `/compound` | After solving a non-trivial problem, extract a durable learning to docs/solutions/ in the current repo. |
| `/compound-refresh` | Periodic maintenance pass over docs/solutions/. |
| `/compound-reproject` | Generate derived markdown artifacts from existing docs/solutions/ entries without mutating the source. |

### copycat

| Name | Description |
|------|-------------|
| `/copycat` | Analyze external Claude Code config repos to find useful patterns, rules, and techniques worth adopting into CCGM |

### cross-agent-review

| Name | Description |
|------|-------------|
| `/cross-agent-review` | Request a restricted adversarial review from the opposite Claude Code or Codex runtime, with frozen evidence and attributable findings. |

### debugging

| Name | Description |
|------|-------------|
| `/debug` | Deep root-cause debugging - reproduce, hypothesize, instrument, diagnose, fix, verify. |

### deepresearch

| Name | Description |
|------|-------------|
| `/deepresearch` | Deep multi-query research using parallel Exa MCP tool calls |

### design-review

| Name | Description |
|------|-------------|
| `/design-review` | Visual design review for web pages. |

### document-review

| Name | Description |
|------|-------------|
| `/document-review` | Seven-lens plan-quality gate. |

### documentation

| Name | Description |
|------|-------------|
| `/docupdate` | Comprehensive documentation audit and update - checks README, docs, TOC, onboarding, packages, and modules against actual codebase state |

### dreaming

| Name | Description |
|------|-------------|
| `/dream` | Show dreaming status and the slash command surface. |
| `/dream-apply` | List pending dreaming proposals, or apply or reject one by id. |
| `/dream-digest` | Print the dreaming digest for today or a past date. |
| `/dream-review` | Review auto-integrated and dwelling memory rows, veto one row or revert a night's batch. |
| `/dream-scorecard` | Render a weekly scorecard of memory read-path signals. |
| `/dreaming` | Reference for CCGM's nightly dreaming pipeline: transcript mining, proposals, optimistic auto-integration with dwell windows and blast caps, the eval gate, digest, and rollback. |

### editorial-critique

| Name | Description |
|------|-------------|
| `/editorial-critique` | Deep editorial critique of any long-form writing. |

### explainer-video

| Name | Description |
|------|-------------|
| `/explainer-video` | Turn a topic into a narrated, Manim-rendered .mp4, rendered headless with deterministic checks. |

### git-worktrees

| Name | Description |
|------|-------------|
| `/git-worktrees` | Git worktree lifecycle for parallel delegation: one worktree per unit of work, mandatory teardown after merge, the safe-removal classification, and branch cleanup after squash merges. |
| `/worktree-finish` | Finish a git worktree feature branch with a four-option gate (merge locally / push+PR / keep / discard) |
| `/worktree-start` | Create a new git worktree for feature work with gitignore verification and project setup |
| `/worktree-sweep` | Repo-wide safe worktree janitor - remove clean worktrees, preserve anything with unsaved work, prune stale metadata |

### ideate

| Name | Description |
|------|-------------|
| `/ideate` | Structured ideation framework that interviews the user to refine a loose idea into a concrete, actionable concept. |

### launch

| Name | Description |
|------|-------------|
| `/launch` | Take a one-page spec and reach a deployed Cloudflare Pages site without further human input — except a one-time Cloudflare GitHub App install, which the skill stops to ask for only if it's missing. |

### make-interfaces-feel-better

| Name | Description |
|------|-------------|
| `/make-interfaces-feel-better` | Design engineering principles for making interfaces feel polished. |

### model-vetting

| Name | Description |
|------|-------------|
| `/model-vetting` | Vetting checklist for wiring any new or third-party model into the harness or the local dev system: weights provenance, file-format safety, license and data terms, serving path, staged agentic access. |

### multi-agent

| Name | Description |
|------|-------------|
| `/handoff` | Write a session handoff file and a copy-paste kickoff prompt for the next session. |
| `/mawf` | Multi-Agent Workflow - take unstructured feedback, split into issues, spin up parallel agents |
| `/workspace-setup` | Create a workspace-based multi-agent directory structure for a repo |

### onboarding

| Name | Description |
|------|-------------|
| `/onboarding` | Generate a structured ONBOARDING.md for the current repo from a code inventory. |
| `/onboarding` | Generate a structured ONBOARDING.md for the current repository. |

### orrery

| Name | Description |
|------|-------------|
| `/orrery` | Deep-dives a codebase with parallel read-only scout agents and generates an interactive, zoomable, embeddable system-design map as a single self-contained HTML file - file-level GitHub links pinned… |

### output-formatting

| Name | Description |
|------|-------------|
| `/explain` | Explain a topic in the lowest medium that carries it - prose, diagram, page, or video - then verify the artifact and summarize in 5 lines or fewer |
| `/output-medium` | Conventions for each output medium above prose - ASCII and Mermaid diagrams, and HTML pages (Artifact tool or the ccgm-md-page fallback). |

### persist

| Name | Description |
|------|-------------|
| `/persist` | Keep working on a task until it is verified done - an opt-in Stop hook blocks stopping while the loop is active. |

### pr-feedback

| Name | Description |
|------|-------------|
| `/resolve-pr-feedback` | Structured resolver for PR review comments. |

### pr-review-toolkit

| Name | Description |
|------|-------------|
| `/scope-drift` | Before reviewing code quality, compare stated intent (PR body, commit messages, TODOs, plan files) against the actual diff. |

### relevance-injection

| Name | Description |
|------|-------------|
| `/rules-scope` | Propose (and optionally write) a claudeMdExcludes block that suppresses CCGM rules irrelevant to this repo |

### reliability-checklist

| Name | Description |
|------|-------------|
| `/reliability-checklist` | Run a repo's incident-backed reliability checklist against a diff. |

### remote-server

| Name | Description |
|------|-------------|
| `/onremote` | Run a task on __REMOTE_ALIAS__ by describing it in plain language |

### research

| Name | Description |
|------|-------------|
| `/research` | Multi-channel research using parallel agents with WebSearch, WebFetch, GitHub, and Reddit. |

### review-eval

| Name | Description |
|------|-------------|
| `/mine-misses` | Turn shipped misses into review rules. |
| `/review-eval` | Grade a code reviewer (default ce-review) against known-bug changes. |

### rule-authoring

| Name | Description |
|------|-------------|
| `/pressure-test` | Pressure-test a candidate rule by dispatching adversarial scenarios against subagents, capturing rationalizations, and suggesting rule hardening |

### self-improving

| Name | Description |
|------|-------------|
| `/consolidate` | Maintain the learnings store via delta-first ops (supersede over rewrite) - dedup, retire stale entries, reconcile with legacy MEMORY.md. |
| `/learnings-store` | Schema, CLI, confidence decay, supersede chains, dwell window, git sync, and rollback for the personal learnings store at ~/.claude/learnings. |
| `/reflect` | Run the reflection loop on the current session and record learnings in the store. |
| `/retro` | Generate a retrospective from git history over a time window (default last 7 days) |

### session-history

| Name | Description |
|------|-------------|
| `/recall` | Search past Claude Code and Codex sessions in the session log and show the hits with session:seq citations. |

### session-lifecycle

| Name | Description |
|------|-------------|
| `/sds` | Shutdown Sequence - autonomous end-of-session wrap-up (commit, issues, reflect, handoff, broadcast, exit) |

### session-log

| Name | Description |
|------|-------------|
| `/session-log` | Search past Claude Code and Codex sessions with ccgm-log. |

### ship-readiness

| Name | Description |
|------|-------------|
| `/ship-ready` | Ship readiness dashboard. |

### skillify

| Name | Description |
|------|-------------|
| `/skillify` | Turn a capability that worked in this session into a durable skill with code and a test. |

### startup-dashboard

| Name | Description |
|------|-------------|
| `/startup` | Session startup - repo-aware intelligent summary |

### systematic-debugging

| Name | Description |
|------|-------------|
| `/debugging-techniques` | Root-cause tracing up the call chain, defense-in-depth validation at every layer a bad value crossed, and the animals-vs-ghosts model for LLM misbehavior. |

### test-vision

| Name | Description |
|------|-------------|
| `/e2e` | Generate a Playwright e2e test spec for a single feature, flow, or issue. |
| `/test-vision` | Comprehensive e2e test suite generation. |

### todos

| Name | Description |
|------|-------------|
| `/todo-create` | Capture a review finding, PR comment, or tech-debt item as a file under .claude/todos/ in the current repo. |
| `/todo-resolve` | Batch-resolve ready todos in .claude/todos/. |
| `/todo-triage` | Walk every pending todo in .claude/todos/ one at a time. |

### verification

| Name | Description |
|------|-------------|
| `/verify-setup` | Scaffold and stress-test a per-repo `verify` skill that runs the change (boot, drive, inspect), headless by default. |

### writing-system

| Name | Description |
|------|-------------|
| `/rewrite` | Rewrite prose under the six writing rules - list every violation first, then rewrite, keeping every fact, number, and name unchanged |

### xplan

| Name | Description |
|------|-------------|
| `/etp` | Execute a ready plan OR GitHub issue(s) end-to-end with parallel agents, adversarial PR review, and follow-up completion. |
| `/xplan` | Interactive deep research + planning + execution framework for new projects and features |
| `/xplan-resume` | Resume an interrupted xplan execution |
| `/xplan-status` | Check progress on a running or completed xplan |
| `/xplana` | Autonomous xplan - full-depth research + planning + reviews after one upfront review-count choice, with no mid-flow prompts. |

### youtube-transcripts

| Name | Description |
|------|-------------|
| `/transcript` | Grab a YouTube transcript via yt-dlp AND dispatch a subagent to produce an opinionated implications doc against your project memory. |
<!-- /ccgm:generated commands-catalog -->
