# Module Catalog

CCGM contains <!-- ccgm:generated module-count -->87<!-- /ccgm:generated module-count --> modules across <!-- ccgm:generated category-count -->5<!-- /ccgm:generated category-count --> categories. Each module is self-contained in `modules/{name}/` with a `module.json` manifest, a `README.md`, and its content files.

The tables below are generated from the manifests by `python3 lib/gen-docs.py`. Do not edit them by hand. Each module name links to the module's README, which holds its full behavior and setup. For commands and skills, see the [Commands Reference](commands.md). For preset membership, see [Presets](presets.md).

## How modules work

A module installs one or more of these file types:

| File type | Location | How Claude uses it |
|-----------|----------|-------------------|
| **Rules** (`rules/*.md`) | `~/.claude/rules/` | Loaded automatically at session start, unless the rule carries `paths:` frontmatter, in which case it loads only after Claude reads a matching file. Guides Claude's behavior. |
| **Commands** (`commands/*.md`) | `~/.claude/commands/` | Available as `/command-name` slash commands. |
| **Agents** (`agents/*.md`) | `~/.claude/agents/` | Reusable subagent prompts invoked by commands or skills via the Task tool. Use for prompts shared by multiple callers; keep one-off prompts inline. |
| **Hooks** (`hooks/*.py`) | `~/.claude/hooks/` | Triggered by Claude Code events (tool calls, session start, etc.). |
| **Settings** (`settings.*.json`) | `~/.claude/settings.json` | Deep-merged into the permissions configuration. |
| **Docs** (`*.md` reference files) | `~/.claude/` | Reference documentation accessible to Claude. |
| **Config** (`*.json` config files) | `~/.claude/` | Configuration data read by hooks or commands. |

<!-- ccgm:generated modules-catalog -->
## Category: core

These modules form the foundation. The **standard** preset includes all of them.

| Module | Status | Description | Dependencies | Rules | Commands | Skills | Agents | Hooks |
|--------|--------|-------------|--------------|-------|----------|--------|--------|-------|
| [ask-context](../modules/ask-context/README.md) | stable | Hard PreToolUse gate on AskUserQuestion that blocks questions whose decision context is invisible to the user. | settings | 1 | 0 | 0 | 0 | 1 |
| [autonomy](../modules/autonomy/README.md) | stable | Configure Claude as a fully autonomous Staff-level engineer who executes tasks end-to-end without asking unnecessary questions. | - | 2 | 0 | 0 | 0 | 0 |
| [branch-guard](../modules/branch-guard/README.md) | stable | Hard PreToolUse gate that blocks Edit/Write/NotebookEdit and mutating git commands (commit, add, stage, apply) while HEAD is on the repo's default branch. | settings | 0 | 0 | 0 | 0 | 1 |
| [git-workflow](../modules/git-workflow/README.md) | stable | Git workflow rules: sync before history changes, rebase by default, post-merge cleanup, PR template detection, no AI attribution in commits. | - | 1 | 0 | 0 | 0 | 0 |
| [global-claude-md](../modules/global-claude-md/README.md) | stable | Slim global CLAUDE.md that serves as the root configuration reference. | - | 0 | 0 | 0 | 0 | 0 |
| [hooks](../modules/hooks/README.md) | stable | Python hooks that enforce git workflow rules: issue-first workflow, commit message format, branch protection, and auto-approval for file operations. | settings | 0 | 0 | 0 | 0 | 15 |
| [identity](../modules/identity/README.md) | stable | Two foundational context files that give Claude Code a persistent identity: soul.md (AI personality and philosophy) and human-context.md (who you are, your goals, and how you work). | - | 2 | 0 | 0 | 0 | 0 |
| [live-testing-guard](../modules/live-testing-guard/README.md) | stable | Keeps agent-driven live testing off the machine the operator works on. | - | 1 | 0 | 0 | 0 | 0 |
| [model-vetting](../modules/model-vetting/README.md) | stable | Security vetting gate for new AI models: before any open-weights or hosted model is integrated into the Claude Code harness or local dev system, verify weights provenance and integrity, file-format… | - | 0 | 0 | 1 | 0 | 0 |
| [plugin-marketplace](../modules/plugin-marketplace/README.md) | beta | Maintainer tooling that projects CCGM's modules into a native Claude Code plugin marketplace (.claude-plugin/marketplace.json + per-module plugin.json), additively. | - | 1 | 0 | 0 | 0 | 0 |
| [settings](../modules/settings/README.md) | stable | Base settings.json with comprehensive tool permissions (800+ allow entries), deny list for dangerous operations, and plugin configuration. | - | 0 | 0 | 0 | 0 | 1 |

## Category: commands

Slash commands that extend Claude Code with new capabilities.

| Module | Status | Description | Dependencies | Rules | Commands | Skills | Agents | Hooks |
|--------|--------|-------------|--------------|-------|----------|--------|--------|-------|
| [brainstorm](../modules/brainstorm/README.md) | stable | /brainstorm - hard gate that forbids code, scaffolding, or implementation until a design spec is written and user-approved. | - | 0 | 0 | 1 | 0 | 0 |
| [brand-naming](../modules/brand-naming/README.md) | stable | Slash commands for brand naming research: /brand (full naming pipeline with word exploration, domain/trademark/app store checks) and /brand-check (single-name deep verification). | - | 0 | 2 | 0 | 0 | 0 |
| [capability-router](../modules/capability-router/README.md) | stable | /capabilities - a decision map for CCGM's overlapping command/skill clusters. | - | 1 | 1 | 0 | 0 | 0 |
| [ce-review](../modules/ce-review/README.md) | stable | Unified code-review orchestrator. | compound-knowledge, pr-review-toolkit, subagent-patterns | 0 | 0 | 1 | 10 | 0 |
| [commands-core](../modules/commands-core/README.md) | stable | Essential slash commands: /commit, /pr, /cpm (commit-PR-merge), /gs (git status), /ghi (create issue). | - | 0 | 5 | 2 | 0 | 0 |
| [commands-extra](../modules/commands-extra/README.md) | stable | Additional slash commands: /audit (codebase audit), /pwv (Playwright visual verify), /walkthrough (step-by-step guide), /promote-rule (promote repo rules to global), /freeze + /unfreeze + /guard… | - | 0 | 8 | 1 | 0 | 0 |
| [commands-utility](../modules/commands-utility/README.md) | stable | Utility commands and scripts: /cws-submit, /ccgm-sync (reverse-sync local config to CCGM), /user-test, statusline, agent-team launcher. | - | 0 | 3 | 0 | 0 | 0 |
| [copycat](../modules/copycat/README.md) | stable | /copycat - analyze external Claude Code config repos to find useful patterns, rules, and techniques worth adopting into CCGM | - | 0 | 1 | 0 | 0 | 0 |
| [debugging](../modules/debugging/README.md) | stable | /debug - structured root-cause debugging with Opus delegation. 7-phase workflow: gather context, reproduce, hypothesize, instrument, diagnose, fix, verify. | - | 0 | 1 | 0 | 0 | 0 |
| [deepresearch](../modules/deepresearch/README.md) | stable | /deepresearch - Multi-query semantic research using the Exa MCP server. | - | 0 | 1 | 0 | 0 | 0 |
| [design-review](../modules/design-review/README.md) | stable | /design-review - visual design review for web pages. | - | 0 | 0 | 1 | 0 | 0 |
| [design-workflows](../modules/design-workflows/README.md) | stable | On-demand design workflows that run a check and leave an artifact: prototype (3-5 variants behind a keyboard picker), learn-taste (design corrections into a project DESIGN.md), motion-audit (review… | make-interfaces-feel-better | 0 | 0 | 5 | 0 | 0 |
| [documentation](../modules/documentation/README.md) | stable | /docupdate - comprehensive documentation audit and update. | - | 0 | 1 | 0 | 0 | 0 |
| [editorial-critique](../modules/editorial-critique/README.md) | stable | /editorial-critique - deep editorial review of long-form writing. 8 parallel analysis passes: prose craft, AI-tell detection, argument architecture, conciseness, data verification, structure… | - | 0 | 0 | 1 | 0 | 0 |
| [explainer-video](../modules/explainer-video/README.md) | beta | Turns a topic into a narrated, Manim-rendered .mp4, rendered headless with deterministic checks (one video and one audio stream, duration within 10 percent of the narration, one frame per scene). | - | 0 | 0 | 1 | 0 | 0 |
| [ideate](../modules/ideate/README.md) | stable | /ideate - structured ideation framework. | - | 0 | 0 | 1 | 0 | 0 |
| [onboarding](../modules/onboarding/README.md) | stable | /onboarding - analyzes a repository and generates a structured ONBOARDING.md (architecture, dev setup, key commands, test workflow, glossary). | - | 0 | 1 | 1 | 0 | 0 |
| [orrery](../modules/orrery/README.md) | stable | /orrery - deep-dives any codebase with parallel read-only scout agents and generates an interactive, zoomable, embeddable system-design map as one self-contained HTML file: 4 zoom tiers (landscape… | - | 0 | 0 | 1 | 1 | 0 |
| [pr-review-toolkit](../modules/pr-review-toolkit/README.md) | stable | Augments the external pr-review-toolkit plugin with scope-drift detection (compare stated intent to actual diff) and a Fix-First output format (AUTO-FIXED vs NEEDS INPUT). | - | 1 | 0 | 1 | 0 | 0 |
| [research](../modules/research/README.md) | stable | /research - multi-channel research using parallel agents with WebSearch, WebFetch, GitHub, and Reddit. | - | 0 | 1 | 0 | 0 | 0 |
| [ship-readiness](../modules/ship-readiness/README.md) | stable | /ship-ready command: at-a-glance dashboard of what gates a merge on the current branch (failing tests, open PR count, stale branches, outdated deps, merge velocity, review freshness, unresolved… | - | 0 | 1 | 0 | 0 | 0 |
| [youtube-transcripts](../modules/youtube-transcripts/README.md) | stable | /transcript <url> grabs a YouTube transcript via yt-dlp AND dispatches a subagent to produce an opinionated implications doc against your project memory. | - | 0 | 1 | 0 | 0 | 0 |

## Category: workflow

Development workflow patterns and coordination systems.

| Module | Status | Description | Dependencies | Rules | Commands | Skills | Agents | Hooks |
|--------|--------|-------------|--------------|-------|----------|--------|--------|-------|
| [adversarial-review](../modules/adversarial-review/README.md) | stable | Adversarial review of plans and artifacts with personal lead review by default and bounded opposite-provider review on explicit request. | subagent-patterns, cross-agent-review | 0 | 0 | 1 | 1 | 0 |
| [advisor-mode](../modules/advisor-mode/README.md) | stable | Session posture for expensive orchestrator models (Fable/Opus): /advisor puts the main agent into a delegation-only mode - it writes specs, dispatches cheaper implementer agents, personally reviews… | settings, subagent-patterns | 1 | 1 | 0 | 0 | 4 |
| [agent-manager](../modules/agent-manager/README.md) | deprecated | [DEPRECATED] Go-based terminal UI for managing Claude Code agent processes via tmux panes. | multi-agent | 0 | 1 | 0 | 0 | 0 |
| [app-improve](../modules/app-improve/README.md) | beta | An 'Improve this app' box for the owner's own Vite dev apps: press a hotkey, describe a change, and a sandboxed Claude Code job builds it in a git worktree, runs the app's checks in a sandbox, and… | - | 0 | 0 | 1 | 0 | 0 |
| [argus](../modules/argus/README.md) | stable | /argus - a closed-loop visual-ATDD harness where the agent develops UI against a per-feature design spec and signs off on its own work (functional AND visual) by grounding every judgment in… | subagent-patterns | 0 | 0 | 1 | 1 | 0 |
| [atdd](../modules/atdd/README.md) | stable | Spec-driven development where E2E vision specs define target behavior. | - | 0 | 1 | 0 | 0 | 0 |
| [autoheal](../modules/autoheal/README.md) | stable | Captures permission requests, tool failures (with error text and class), interrupts, and user-correction signals, plus a daily per-tool call counter; aggregates recurring failure signatures with… | hooks | 0 | 8 | 1 | 0 | 6 |
| [ccgm-doctor](../modules/ccgm-doctor/README.md) | stable | Audit tool for Claude Code installs. | - | 0 | 0 | 0 | 0 | 0 |
| [cloud-dispatch](../modules/cloud-dispatch/README.md) | stable | Delegate Claude Code agent work to Hetzner Cloud VMs. | - | 1 | 4 | 0 | 0 | 0 |
| [commands-preamble](../modules/commands-preamble/README.md) | stable | Experimental UserPromptSubmit hook that injects a compact preamble of iron-law principles (Confusion Protocol, Completeness, Evidence Before Claims, Root Cause Before Fix) at the start of… | settings, autonomy, code-quality | 0 | 0 | 0 | 0 | 1 |
| [compound-knowledge](../modules/compound-knowledge/README.md) | stable | Team-shared learnings in docs/solutions/. | skill-authoring | 0 | 0 | 3 | 1 | 0 |
| [cross-agent-review](../modules/cross-agent-review/README.md) | stable | Opt-in restricted Claude/Codex review with frozen evidence, bounded exchanges, reusable evidence-bound acknowledgments and reversible Codex skill setup. | - | 0 | 0 | 1 | 0 | 0 |
| [document-review](../modules/document-review/README.md) | stable | Seven-lens plan-quality gate. | skill-authoring, subagent-patterns | 0 | 0 | 1 | 7 | 0 |
| [dreaming](../modules/dreaming/README.md) | beta | Nightly, cost-capped dreaming service that mines Claude Code session transcripts for cross-session failure patterns and optimistically auto-integrates evidence-tagged memory-store changes… | hooks, self-improving, session-history, session-log | 0 | 5 | 1 | 0 | 1 |
| [git-worktrees](../modules/git-worktrees/README.md) | stable | Git worktrees as the default isolation for parallel sub-agent delegation on one machine, with a safe janitor that enforces teardown so worktrees never silently fill the disk. | - | 0 | 3 | 1 | 0 | 0 |
| [githooks](../modules/githooks/README.md) | stable | ccgm-githooks writes pre-commit, commit-msg and pre-push dispatchers into a repo. | - | 0 | 0 | 0 | 0 | 0 |
| [github-protocols](../modules/github-protocols/README.md) | stable | GitHub repository management protocols: issue-first workflow, PR conventions, label taxonomy, code review standards. | - | 1 | 0 | 0 | 0 | 0 |
| [launch](../modules/launch/README.md) | stable | A /launch skill that takes a one-page spec and reaches a deployed Cloudflare Pages site without further human input — except a one-time Cloudflare GitHub App install, which the skill stops to ask… | cloudflare, git-workflow, docs-for-agents | 0 | 0 | 1 | 0 | 0 |
| [multi-agent](../modules/multi-agent/README.md) | stable | Multi-clone architecture for parallel agent work with issue claiming, port allocation, and the /mawf workflow command. | startup-dashboard, hooks | 1 | 3 | 0 | 0 | 0 |
| [persist](../modules/persist/README.md) | stable | Opt-in Stop hook that keeps the main agent working on a declared task until it is marked done. | settings | 0 | 1 | 0 | 0 | 1 |
| [pr-feedback](../modules/pr-feedback/README.md) | stable | Structured resolver for PR review comments. | skill-authoring, subagent-patterns | 0 | 0 | 1 | 1 | 0 |
| [relevance-injection](../modules/relevance-injection/README.md) | beta | Opt-in, backward-compatible relevance-scoped rule injection plus a tiered always-on safety core. | hooks | 1 | 1 | 0 | 0 | 2 |
| [remote-server](../modules/remote-server/README.md) | stable | SSH access to a remote server. | - | 0 | 1 | 0 | 0 | 0 |
| [self-improving](../modules/self-improving/README.md) | stable | Meta-learning system with a structured JSONL learnings store (confidence decay, staleness, prompt-injection-filtered), automated reflection triggers, and hooks that fire at key moments (PR merge… | - | 1 | 3 | 1 | 0 | 3 |
| [session-history](../modules/session-history/README.md) | stable | Cross-platform session historian agent and the /recall command. | session-log | 0 | 1 | 0 | 1 | 0 |
| [session-lifecycle](../modules/session-lifecycle/README.md) | stable | Structured session shutdown via /sds. | multi-agent, self-improving, git-workflow | 0 | 1 | 0 | 0 | 0 |
| [session-log](../modules/session-log/README.md) | beta | Append-only, searchable index of every Claude Code and Codex session. ccgm-log ingests transcripts (subagents and tool output included), keeps gzip copies the harness cleanup cannot delete, redacts… | hooks | 0 | 0 | 1 | 0 | 1 |
| [skillify](../modules/skillify/README.md) | stable | Slash command that promotes an ad-hoc session capability into a durable skill: a command file with triggers and rules, optional deterministic helper script, a pinning test, and a learnings-store… | - | 0 | 1 | 0 | 0 | 0 |
| [startup-dashboard](../modules/startup-dashboard/README.md) | stable | Plain-text /startup dashboard for Claude Code sessions. | session-history | 0 | 1 | 0 | 0 | 1 |
| [statusline](../modules/statusline/README.md) | stable | Compact single-line Claude Code statusline: model + effort, multi-clone identity (.env.clone), dir + git branch, context-used % with a compaction warning, session cost, and 5h/7d rate-limit bars. | - | 0 | 0 | 0 | 0 | 0 |
| [subagent-patterns](../modules/subagent-patterns/README.md) | stable | Subagent dispatch methodology: task decomposition, spec-driven delegation, pass-paths-not-contents, two-stage review (spec compliance then code quality), parallel coordination… | - | 1 | 0 | 0 | 3 | 2 |
| [test-vision](../modules/test-vision/README.md) | stable | Vision-driven e2e test suite generation. | browser-automation, multi-agent | 0 | 2 | 0 | 0 | 0 |
| [todos](../modules/todos/README.md) | stable | File-based review-finding tracker. | skill-authoring, subagent-patterns | 0 | 0 | 3 | 0 | 0 |
| [verify](../modules/verify/README.md) | stable | Executable acceptance criteria and receipts that only the runner writes. | - | 0 | 0 | 0 | 2 | 0 |
| [xplan](../modules/xplan/README.md) | stable | Research, planning and execution with an upfront choice of 1–3 adversarial reviews, default one. | multi-agent, adversarial-review, cross-agent-review | 0 | 5 | 0 | 0 | 0 |

## Category: patterns

Reusable development patterns and methodologies.

| Module | Status | Description | Dependencies | Rules | Commands | Skills | Agents | Hooks |
|--------|--------|-------------|--------------|-------|----------|--------|--------|-------|
| [agent-native](../modules/agent-native/README.md) | stable | Principles and audit skill for building applications where an agent is a first-class user. | subagent-patterns | 2 | 0 | 1 | 1 | 0 |
| [browser-automation](../modules/browser-automation/README.md) | stable | Rules for browser automation tool selection: Chrome extension, Playwright, and WebMCP. | - | 0 | 0 | 1 | 0 | 0 |
| [code-quality](../modules/code-quality/README.md) | stable | Code standards, testing requirements, error handling patterns, security practices, build verification, and living documents maintenance. | - | 8 | 0 | 0 | 0 | 0 |
| [common-mistakes](../modules/common-mistakes/README.md) | stable | 8 battle-tested anti-patterns to avoid: shallow directory exploration, dependency blindness, ESLint Fast Refresh, and more. | - | 1 | 0 | 0 | 0 | 0 |
| [docs-for-agents](../modules/docs-for-agents/README.md) | stable | Rule and template for shipping machine-readable docs alongside human docs. | - | 1 | 0 | 0 | 0 | 0 |
| [make-interfaces-feel-better](../modules/make-interfaces-feel-better/README.md) | stable | Design-engineering details that compound into polished interfaces. | - | 0 | 0 | 1 | 0 | 0 |
| [output-formatting](../modules/output-formatting/README.md) | stable | Output formatting for text addressed to the operator: copy-pasteable content goes in fenced code blocks, and a medium ladder (prose, diagram, page, video) picks the lowest medium that carries the… | - | 2 | 1 | 1 | 0 | 0 |
| [output-styles](../modules/output-styles/README.md) | stable | Packages the always-on TONE rules (terse communication, autonomous execution, copy-paste formatting) as Claude Code output styles — a system-prompt layer fixed at session start and prompt-cached —… | - | 0 | 0 | 0 | 0 | 0 |
| [rule-authoring](../modules/rule-authoring/README.md) | stable | Discipline for writing rules that hold up under pressure. | - | 2 | 1 | 0 | 0 | 0 |
| [skill-authoring](../modules/skill-authoring/README.md) | stable | Discipline for writing skills and slash commands that stay efficient, portable, and context-safe. | - | 1 | 0 | 0 | 0 | 0 |
| [systematic-debugging](../modules/systematic-debugging/README.md) | stable | 4-phase root cause investigation methodology: investigate, analyze patterns, test hypotheses, implement fix. | - | 2 | 0 | 1 | 0 | 0 |
| [test-driven-development](../modules/test-driven-development/README.md) | stable | Strict red-green-refactor TDD discipline. | - | 2 | 0 | 0 | 0 | 0 |
| [verification](../modules/verification/README.md) | stable | Evidence-before-claims methodology. | - | 2 | 0 | 0 | 0 | 0 |
| [writing-system](../modules/writing-system/README.md) | stable | Orwell's six writing rules (1946) as an always-on prose standard for docs, PR text, commit messages, reports, and copy, plus a /rewrite command that applies them to existing text. | - | 1 | 1 | 0 | 0 | 0 |

## Category: tech-specific

Guides for specific technologies and platforms.

| Module | Status | Description | Dependencies | Rules | Commands | Skills | Agents | Hooks |
|--------|--------|-------------|--------------|-------|----------|--------|--------|-------|
| [cloudflare](../modules/cloudflare/README.md) | stable | Cloudflare-specific rules: Pages vs Workers selection, API-first Git integration, Email Service, and token scopes. | - | 1 | 0 | 0 | 0 | 0 |
| [mcp-development](../modules/mcp-development/README.md) | stable | Guide for building Model Context Protocol servers: project structure, tool design, error handling, testing with MCP Inspector, and evaluation patterns. | - | 1 | 0 | 0 | 0 | 0 |
| [shadcn](../modules/shadcn/README.md) | stable | shadcn/ui component patterns: composition over custom builds, semantic theming tokens, proper form architecture, accessibility, and CLI workflow. | - | 1 | 0 | 0 | 0 | 0 |
| [supabase](../modules/supabase/README.md) | stable | Supabase-specific rules: API key terminology (publishable/secret), environment variable naming, migration validation, and database change workflow. | - | 1 | 0 | 0 | 0 | 0 |
| [tailwind](../modules/tailwind/README.md) | stable | Tailwind CSS v4 design system patterns: CSS-first configuration, design token hierarchy, CVA component variants, dark mode, and responsive grid systems. | - | 2 | 0 | 0 | 0 | 0 |
<!-- /ccgm:generated modules-catalog -->
