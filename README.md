# CCGM (Claude Code God Mode)

<img width="369" height="135" alt="image" src="https://github.com/user-attachments/assets/29953ee7-3e7c-47cc-9ef7-e8b2e8ccbc89" />

Modular configuration system for [Claude Code](https://docs.anthropic.com/en/docs/claude-code) - pick the modules you want, install in seconds. Works with Claude Code CLI, VS Code, Cursor, the macOS Claude app, and any other editor with Claude Code support.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

## Table of Contents

- [What is CCGM?](#what-is-ccgm)
- [Install via agent (paste this)](#install-via-agent-paste-this)
- [Requirements](#requirements)
- [Install](#install)
- [Module Catalog](#module-catalog)
- [Memory System](#memory-system)
- [Customization](#customization)
- [Manual Installation](#manual-installation)
- [Utilities](#utilities)
- [Documentation](#documentation)
- [Contributing](#contributing)
- [License](#license)

## What is CCGM?

CCGM is a curated collection of <!-- ccgm:generated module-count -->87<!-- /ccgm:generated module-count --> configuration modules for Claude Code. Instead of hand-crafting rules, hooks, commands, and permissions from scratch, you pick modules and install them with a single command.

Each module is self-contained with its own README, so you can also [copy individual files manually](#manual-installation) without the installer.

### What gets installed

CCGM places files into `~/.claude/` (global) or `.claude/` (project-level):

| Directory | What | How Claude Uses It |
|-----------|------|-------------------|
| `rules/*.md` | Behavior rules | Loaded automatically at session start |
| `commands/*.md` | Slash commands | Available as `/commit`, `/pr`, etc. |
| `skills/*/SKILL.md` | Packaged capabilities | Invoked by name, e.g. `/brainstorm`, `/ce-review` |
| `agents/*.md` | Subagent prompts | Reusable prompts invoked by commands and skills via the Task tool |
| `hooks/*.py` | Workflow hooks | Triggered on Claude Code events |
| `settings.json` | Permissions | Controls tool access and auto-approval |

## Install via agent (paste this)

Paste the block below into a fresh Claude Code session. The agent detects your environment, picks a preset, runs the installer, and reports what was installed. No flags, no shell environment to configure first.

```
Install CCGM (Claude Code God Mode) for me.

Steps:
1. Detect my OS (uname -s), shell ($SHELL), and home directory ($HOME).
2. Clone the repo if it does not already exist:
     git clone https://github.com/lucasmccomb/ccgm.git ~/code/ccgm
   If it already exists, pull the latest main:
     cd ~/code/ccgm && git fetch origin && git checkout main && git pull --ff-only origin main
3. Read the available presets: ls ~/code/ccgm/presets/
   Read what each preset is for: cat ~/code/ccgm/docs/preset-descriptions.json
   Based on what you know about my workflow, recommend one preset. Ask me to confirm or pick a different one before continuing. (One question only — do not ask anything else.)
4. Check what is already installed by looking at ~/.claude/rules/, ~/.claude/commands/, ~/.claude/hooks/. List existing CCGM files and inspect ~/.claude/.ccgm-manifest.json. For an existing install, add only the requested missing modules with --add; a preset install can replace selected module-owned files. Preserve unrelated files.
5. Read ~/.claude/settings.json if it exists and note its content. The installer will merge non-destructively — it will not delete keys that are already there.
6. Run from the CCGM repository root. For a new global install:
     cd ~/code/ccgm
     CCGM_NON_INTERACTIVE=1 \
       CCGM_USERNAME="$(gh api user --jq '.login' 2>/dev/null || echo '')" \
       ./start.sh --preset <chosen-preset> --scope global
   For an existing global install, use ./start.sh --add <missing-module> --scope global for each requested addition instead.
7. Verify the install succeeded by checking that these paths exist:
     ~/.claude/rules/
     ~/.claude/CLAUDE.md   (if global-claude-md was in the preset)
   List the files now present in ~/.claude/rules/ and ~/.claude/commands/.
8. Report: which preset was installed, which existing modules were preserved and which requested modules were added or replaced, and any errors.
```

For blocks pre-selecting a specific preset, and for how to dry-run this safely, see [docs/install-via-agent.md](docs/install-via-agent.md).

## Requirements

- [Claude Code](https://docs.anthropic.com/en/docs/claude-code) (`npm install -g @anthropic-ai/claude-code`)
- macOS or Linux
- bash 3.2+ (the installer scripts always run under bash via their shebang, regardless of your login shell)
- git
- python3
- jq

The installer checks for these tools (plus the optional gh CLI) and offers to install any that are missing.

## Install

```bash
git clone https://github.com/lucasmccomb/ccgm.git
cd ccgm
./start.sh
```

The interactive setup handles everything: prerequisite checks, module selection, and configuration. No flags needed.

### Installing from an editor

If you use Claude Code in VS Code, Cursor, or another editor with a built-in terminal, run the install commands in that terminal. If your editor doesn't have one, use Terminal.app (macOS) or any terminal emulator. CCGM installs to `~/.claude/`, which is shared across all Claude Code environments - install once, works everywhere.

### Agent installation

For AI agents installing CCGM programmatically:

```bash
git clone https://github.com/lucasmccomb/ccgm.git ~/ccgm
cd ~/ccgm
CCGM_NON_INTERACTIVE=1 \
  CCGM_USERNAME="$(gh api user --jq '.login' 2>/dev/null || echo 'github-user')" \
  ./start.sh --preset standard
```

| Variable | Description | Default |
|----------|-------------|---------|
| `CCGM_CODE_DIR` | Code workspace directory | `~/code` |
| `CCGM_NON_INTERACTIVE` | Set to `1` to skip all prompts | - |
| `CCGM_TIMEZONE` | Timezone | auto-detected |
| `CCGM_USERNAME` | GitHub username | auto-detected via `gh` |

Restart Claude Code or start a new session after installation.

### Presets

For a quick install with a preset:

```bash
./start.sh --preset standard
```

<!-- ccgm:generated readme-presets -->
| Preset | Modules | Best For |
|--------|---------|----------|
| **minimal** | 3 modules | Trying CCGM for the first time, or environments where you want light-touch guidance with no hooks or settings changes. |
| **standard** | 16 modules | Most individual developers. The recommended starting point. |
| **team** | 22 modules | Teams with shared repositories who want consistent practices across contributors. |
| **cloud-agent** | 56 modules | Running CCGM on headless cloud VMs that dispatch parallel agents to work on GitHub issues. |
| **full** | 82 modules | Power users who want the complete CCGM experience, including multi-agent coordination, brand research, and tech-specific guides. |
<!-- /ccgm:generated readme-presets -->

### Other install options

```bash
/path/to/ccgm/start.sh --scope project  # Run from the project root; target is the current working directory
./start.sh --link             # Symlink instead of copy (for CCGM developers)
./start.sh --add <module>     # Add one module to an existing install (inherits scope + link mode)
./start.sh --help             # Print the options and examples
```

### Update / Uninstall

```bash
./update.sh      # Pull latest changes and re-apply
./uninstall.sh   # Remove only CCGM-installed files
```

### Install as a native plugin marketplace

CCGM is also published as a [Claude Code plugin marketplace](https://docs.claude.com/en/docs/claude-code/plugin-marketplaces). This is an **additive** path — the bash installer above remains canonical.

```bash
claude plugin marketplace add lucasmccomb/ccgm
claude plugin install code-quality@ccgm     # install any module as a plugin
```

**The bash installer is canonical; the marketplace is a projection.** A plugin's `CLAUDE.md` is not auto-loaded and a plugin can only contribute the `agent`/`subagentStatusLine` settings keys, so the marketplace path does **not** perform CCGM's deep `settings.json` merge or write the always-on global `CLAUDE.md` context. Use the bash installer when those matter.

| Component | Bash installer | Marketplace |
|-----------|----------------|-------------|
| Commands / agents / skills / output styles | `~/.claude/` | Native plugin components |
| Rules (`rules/*.md`) | Auto-loaded | Injected by a SessionStart hook, opt-in via `CCGM_PLUGIN_RULE_INJECTION=true` |
| Deep `settings.json` merge + global `CLAUDE.md` | Yes | No |

The marketplace catalog (`.claude-plugin/marketplace.json`) and per-module `plugin.json` files are **generated** from `modules/*/module.json` by `modules/plugin-marketplace/lib/gen_marketplace.py` — never hand-edited. See the [plugin-marketplace module](modules/plugin-marketplace/README.md).

## Module Catalog

<!-- ccgm:generated readme-catalog -->
| Module | Category | Commands | Description | Dependencies |
|--------|----------|----------|-------------|--------------|
| **adversarial-review** | workflow | `/adrev` | Adversarial review of plans and artifacts with personal lead review by default and bounded opposite-provider review on explicit request. | subagent-patterns, cross-agent-review |
| **advisor-mode** | workflow | `/advisor` | Session posture for expensive orchestrator models (Fable/Opus): /advisor puts the main agent into a delegation-only mode - it writes specs, dispatches cheaper implementer agents, personally reviews… | settings, subagent-patterns |
| **agent-manager** [DEPRECATED] | workflow | `/agents` | [DEPRECATED] Go-based terminal UI for managing Claude Code agent processes via tmux panes. | multi-agent |
| **agent-native** | patterns | `/agent-native-audit` | Principles and audit skill for building applications where an agent is a first-class user. | subagent-patterns |
| **app-improve** [BETA] | workflow | `/app-improve-init` | An 'Improve this app' box for the owner's own Vite dev apps: press a hotkey, describe a change, and a sandboxed Claude Code job builds it in a git worktree, runs the app's checks in a sandbox, and… | - |
| **argus** | workflow | `/argus` | /argus - a closed-loop visual-ATDD harness where the agent develops UI against a per-feature design spec and signs off on its own work (functional AND visual) by grounding every judgment in… | subagent-patterns |
| **ask-context** | core | - | Hard PreToolUse gate on AskUserQuestion that blocks questions whose decision context is invisible to the user. | settings |
| **atdd** | workflow | `/atdd` | Spec-driven development where E2E vision specs define target behavior. | - |
| **autoheal** | workflow | `/autoheal`, `/autoheal-apply`, `/autoheal-digest`, `/autoheal-reference`, `/autoheal-review`, `/autoheal-snooze`, `/autoheal-toggle`, `/permission-audit`, `/permission-fix` | Captures permission requests, tool failures (with error text and class), interrupts, and user-correction signals, plus a daily per-tool call counter; aggregates recurring failure signatures with… | hooks |
| **autonomy** | core | - | Configure Claude as a fully autonomous Staff-level engineer who executes tasks end-to-end without asking unnecessary questions. | - |
| **brainstorm** | commands | `/brainstorm` | /brainstorm - hard gate that forbids code, scaffolding, or implementation until a design spec is written and user-approved. | - |
| **branch-guard** | core | - | Hard PreToolUse gate that blocks Edit/Write/NotebookEdit and mutating git commands (commit, add, stage, apply) while HEAD is on the repo's default branch. | settings |
| **brand-naming** | commands | `/brand`, `/brand-check` | Slash commands for brand naming research: /brand (full naming pipeline with word exploration, domain/trademark/app store checks) and /brand-check (single-name deep verification). | - |
| **browser-automation** | patterns | `/browser-automation` | Rules for browser automation tool selection: Chrome extension, Playwright, and WebMCP. | - |
| **capability-router** | commands | `/capabilities` | /capabilities - a decision map for CCGM's overlapping command/skill clusters. | - |
| **ccgm-doctor** | workflow | - | Audit tool for Claude Code installs. | - |
| **ce-review** | commands | `/ce-review` | Unified code-review orchestrator. | compound-knowledge, pr-review-toolkit, subagent-patterns |
| **cloud-dispatch** | workflow | `/dispatch`, `/dispatch-status`, `/dispatch-stop`, `/vm-manage` | Delegate Claude Code agent work to Hetzner Cloud VMs. | - |
| **cloudflare** | tech-specific | - | Cloudflare-specific rules: Pages vs Workers selection, API-first Git integration, Email Service, and token scopes. | - |
| **code-quality** | patterns | - | Code standards, testing requirements, error handling patterns, security practices, build verification, and living documents maintenance. | - |
| **commands-core** | commands | `/commit`, `/cpm`, `/cpm`, `/ghi`, `/gs`, `/pr`, `/pr-description` | Essential slash commands: /commit, /pr, /cpm (commit-PR-merge), /gs (git status), /ghi (create issue). | - |
| **commands-extra** | commands | `/audit`, `/audit`, `/checkpoint`, `/freeze`, `/guard`, `/promote-rule`, `/pwv`, `/unfreeze`, `/walkthrough` | Additional slash commands: /audit (codebase audit), /pwv (Playwright visual verify), /walkthrough (step-by-step guide), /promote-rule (promote repo rules to global), /freeze + /unfreeze + /guard… | - |
| **commands-preamble** | workflow | - | Experimental UserPromptSubmit hook that injects a compact preamble of iron-law principles (Confusion Protocol, Completeness, Evidence Before Claims, Root Cause Before Fix) at the start of… | settings, autonomy, code-quality |
| **commands-utility** | commands | `/ccgm-sync`, `/cws-submit`, `/user-test` | Utility commands and scripts: /cws-submit, /ccgm-sync (reverse-sync local config to CCGM), /user-test, statusline, agent-team launcher. | - |
| **common-mistakes** | patterns | - | 8 battle-tested anti-patterns to avoid: shallow directory exploration, dependency blindness, ESLint Fast Refresh, and more. | - |
| **compound-knowledge** | workflow | `/compound`, `/compound-refresh`, `/compound-reproject` | Team-shared learnings in docs/solutions/. | skill-authoring |
| **copycat** | commands | `/copycat` | /copycat - analyze external Claude Code config repos to find useful patterns, rules, and techniques worth adopting into CCGM | - |
| **cross-agent-review** | workflow | `/cross-agent-review` | Opt-in restricted Claude/Codex review with frozen evidence, bounded exchanges, reusable evidence-bound acknowledgments and reversible Codex skill setup. | - |
| **debugging** | commands | `/debug` | /debug - structured root-cause debugging with Opus delegation. 7-phase workflow: gather context, reproduce, hypothesize, instrument, diagnose, fix, verify. | - |
| **deepresearch** | commands | `/deepresearch` | /deepresearch - Multi-query semantic research using the Exa MCP server. | - |
| **design-review** | commands | `/design-review` | /design-review - visual design review for web pages. | - |
| **design-workflows** | commands | `/break-ui`, `/fix-layout-shift`, `/learn-taste`, `/motion-audit`, `/prototype` | On-demand design workflows that run a check and leave an artifact: prototype (3-5 variants behind a keyboard picker), learn-taste (design corrections into a project DESIGN.md), motion-audit (review… | make-interfaces-feel-better |
| **docs-for-agents** | patterns | - | Rule and template for shipping machine-readable docs alongside human docs. | - |
| **document-review** | workflow | `/document-review` | Seven-lens plan-quality gate. | skill-authoring, subagent-patterns |
| **documentation** | commands | `/docupdate` | /docupdate - comprehensive documentation audit and update. | - |
| **dreaming** [BETA] | workflow | `/dream`, `/dream-apply`, `/dream-digest`, `/dream-review`, `/dream-scorecard`, `/dreaming` | Nightly, cost-capped dreaming service that mines Claude Code session transcripts for cross-session failure patterns and optimistically auto-integrates evidence-tagged memory-store changes… | hooks, self-improving, session-history, session-log |
| **editorial-critique** | commands | `/editorial-critique` | /editorial-critique - deep editorial review of long-form writing. 8 parallel analysis passes: prose craft, AI-tell detection, argument architecture, conciseness, data verification, structure… | - |
| **explainer-video** [BETA] | commands | `/explainer-video` | Turns a topic into a narrated, Manim-rendered .mp4, rendered headless with deterministic checks (one video and one audio stream, duration within 10 percent of the narration, one frame per scene). | - |
| **git-workflow** | core | - | Git workflow rules: sync before history changes, rebase by default, post-merge cleanup, PR template detection, no AI attribution in commits. | - |
| **git-worktrees** | workflow | `/git-worktrees`, `/worktree-finish`, `/worktree-start`, `/worktree-sweep` | Git worktrees as the default isolation for parallel sub-agent delegation on one machine, with a safe janitor that enforces teardown so worktrees never silently fill the disk. | - |
| **githooks** | workflow | - | ccgm-githooks writes pre-commit, commit-msg and pre-push dispatchers into a repo. | - |
| **github-protocols** | workflow | - | GitHub repository management protocols: issue-first workflow, PR conventions, label taxonomy, code review standards. | - |
| **global-claude-md** | core | - | Slim global CLAUDE.md that serves as the root configuration reference. | - |
| **hooks** | core | - | Python hooks that enforce git workflow rules: issue-first workflow, commit message format, branch protection, and auto-approval for file operations. | settings |
| **ideate** | commands | `/ideate` | /ideate - structured ideation framework. | - |
| **identity** | core | - | Two foundational context files that give Claude Code a persistent identity: soul.md (AI personality and philosophy) and human-context.md (who you are, your goals, and how you work). | - |
| **launch** | workflow | `/launch` | A /launch skill that takes a one-page spec and reaches a deployed Cloudflare Pages site without further human input — except a one-time Cloudflare GitHub App install, which the skill stops to ask… | cloudflare, git-workflow, docs-for-agents |
| **live-testing-guard** | core | - | Keeps agent-driven live testing off the machine the operator works on. | - |
| **make-interfaces-feel-better** | patterns | `/make-interfaces-feel-better` | Design-engineering details that compound into polished interfaces. | - |
| **mcp-development** | tech-specific | - | Guide for building Model Context Protocol servers: project structure, tool design, error handling, testing with MCP Inspector, and evaluation patterns. | - |
| **model-vetting** | core | `/model-vetting` | Security vetting gate for new AI models: before any open-weights or hosted model is integrated into the Claude Code harness or local dev system, verify weights provenance and integrity, file-format… | - |
| **multi-agent** | workflow | `/handoff`, `/mawf`, `/workspace-setup` | Multi-clone architecture for parallel agent work with issue claiming, port allocation, and the /mawf workflow command. | startup-dashboard, hooks |
| **onboarding** | commands | `/onboarding`, `/onboarding` | /onboarding - analyzes a repository and generates a structured ONBOARDING.md (architecture, dev setup, key commands, test workflow, glossary). | - |
| **orrery** | commands | `/orrery` | /orrery - deep-dives any codebase with parallel read-only scout agents and generates an interactive, zoomable, embeddable system-design map as one self-contained HTML file: 4 zoom tiers (landscape… | - |
| **output-formatting** | patterns | `/explain`, `/output-medium` | Output formatting for text addressed to the operator: copy-pasteable content goes in fenced code blocks, and a medium ladder (prose, diagram, page, video) picks the lowest medium that carries the… | - |
| **output-styles** | patterns | - | Packages the always-on TONE rules (terse communication, autonomous execution, copy-paste formatting) as Claude Code output styles — a system-prompt layer fixed at session start and prompt-cached —… | - |
| **persist** | workflow | `/persist` | Opt-in Stop hook that keeps the main agent working on a declared task until it is marked done. | settings |
| **plugin-marketplace** [BETA] | core | - | Maintainer tooling that projects CCGM's modules into a native Claude Code plugin marketplace (.claude-plugin/marketplace.json + per-module plugin.json), additively. | - |
| **pr-feedback** | workflow | `/resolve-pr-feedback` | Structured resolver for PR review comments. | skill-authoring, subagent-patterns |
| **pr-review-toolkit** | commands | `/scope-drift` | Augments the external pr-review-toolkit plugin with scope-drift detection (compare stated intent to actual diff) and a Fix-First output format (AUTO-FIXED vs NEEDS INPUT). | - |
| **relevance-injection** [BETA] | workflow | `/rules-scope` | Opt-in, backward-compatible relevance-scoped rule injection plus a tiered always-on safety core. | hooks |
| **remote-server** | workflow | `/onremote` | SSH access to a remote server. | - |
| **research** | commands | `/research` | /research - multi-channel research using parallel agents with WebSearch, WebFetch, GitHub, and Reddit. | - |
| **rule-authoring** | patterns | `/pressure-test` | Discipline for writing rules that hold up under pressure. | - |
| **self-improving** | workflow | `/consolidate`, `/learnings-store`, `/reflect`, `/retro` | Meta-learning system with a structured JSONL learnings store (confidence decay, staleness, prompt-injection-filtered), automated reflection triggers, and hooks that fire at key moments (PR merge… | - |
| **session-history** | workflow | `/recall` | Cross-platform session historian agent and the /recall command. | session-log |
| **session-lifecycle** | workflow | `/sds` | Structured session shutdown via /sds. | multi-agent, self-improving, git-workflow |
| **session-log** [BETA] | workflow | `/session-log` | Append-only, searchable index of every Claude Code and Codex session. ccgm-log ingests transcripts (subagents and tool output included), keeps gzip copies the harness cleanup cannot delete, redacts… | hooks |
| **settings** | core | - | Base settings.json with comprehensive tool permissions (800+ allow entries), deny list for dangerous operations, and plugin configuration. | - |
| **shadcn** | tech-specific | - | shadcn/ui component patterns: composition over custom builds, semantic theming tokens, proper form architecture, accessibility, and CLI workflow. | - |
| **ship-readiness** | commands | `/ship-ready` | /ship-ready command: at-a-glance dashboard of what gates a merge on the current branch (failing tests, open PR count, stale branches, outdated deps, merge velocity, review freshness, unresolved… | - |
| **skill-authoring** | patterns | - | Discipline for writing skills and slash commands that stay efficient, portable, and context-safe. | - |
| **skillify** | workflow | `/skillify` | Slash command that promotes an ad-hoc session capability into a durable skill: a command file with triggers and rules, optional deterministic helper script, a pinning test, and a learnings-store… | - |
| **startup-dashboard** | workflow | `/startup` | Plain-text /startup dashboard for Claude Code sessions. | session-history |
| **statusline** | workflow | - | Compact single-line Claude Code statusline: model + effort, multi-clone identity (.env.clone), dir + git branch, context-used % with a compaction warning, session cost, and 5h/7d rate-limit bars. | - |
| **subagent-patterns** | workflow | - | Subagent dispatch methodology: task decomposition, spec-driven delegation, pass-paths-not-contents, two-stage review (spec compliance then code quality), parallel coordination… | - |
| **supabase** | tech-specific | - | Supabase-specific rules: API key terminology (publishable/secret), environment variable naming, migration validation, and database change workflow. | - |
| **systematic-debugging** | patterns | `/debugging-techniques` | 4-phase root cause investigation methodology: investigate, analyze patterns, test hypotheses, implement fix. | - |
| **tailwind** | tech-specific | - | Tailwind CSS v4 design system patterns: CSS-first configuration, design token hierarchy, CVA component variants, dark mode, and responsive grid systems. | - |
| **test-driven-development** | patterns | - | Strict red-green-refactor TDD discipline. | - |
| **test-vision** | workflow | `/e2e`, `/test-vision` | Vision-driven e2e test suite generation. | browser-automation, multi-agent |
| **todos** | workflow | `/todo-create`, `/todo-resolve`, `/todo-triage` | File-based review-finding tracker. | skill-authoring, subagent-patterns |
| **verification** | patterns | - | Evidence-before-claims methodology. | - |
| **verify** | workflow | - | Executable acceptance criteria and receipts that only the runner writes. | - |
| **writing-system** | patterns | `/rewrite` | Orwell's six writing rules (1946) as an always-on prose standard for docs, PR text, commit messages, reports, and copy, plus a /rewrite command that applies them to existing text. | - |
| **xplan** | workflow | `/etp`, `/xplan`, `/xplan-resume`, `/xplan-status`, `/xplana` | Research, planning and execution with an upfront choice of 1–3 adversarial reviews, default one. | multi-agent, adversarial-review, cross-agent-review |
| **youtube-transcripts** | commands | `/transcript` | /transcript <url> grabs a YouTube transcript via yt-dlp AND dispatches a subagent to produce an opinionated implications doc against your project memory. | - |
<!-- /ccgm:generated readme-catalog -->

*\* `/research` works out of the box with no setup. For higher-quality results, install [/deepresearch](#companion-module-deepresearch) - the same fan-out backed by Exa semantic search with full page contents. Needs a free Exa API key.*

### Companion module: /deepresearch

`/deepresearch` is the bundled `deepresearch` module: multi-query semantic research over the Exa MCP server. Claude generates diverse queries from your topic, fans them out as parallel Exa tool calls, and synthesizes a structured `research.md` from the full page contents Exa returns. `/xplan` delegates its research phase to it.

**Setup:** an Exa account (free tier: 1000 searches/mo at [exa.ai](https://exa.ai)), `EXA_API_KEY` in your shell, and the Exa MCP server registered once:

```bash
claude mcp add --scope user --env EXA_API_KEY="$EXA_API_KEY" -- exa npx -y exa-mcp-server
```

Then restart Claude Code and verify with `claude mcp get exa`. Full walkthrough: [modules/deepresearch/README.md](modules/deepresearch/README.md).

**History:** this module supersedes the standalone [lem-deepresearch](https://github.com/lucasmccomb/lem-deepresearch) repo (Ollama + self-hosted SearXNG, fully local). That pipeline degraded as SearXNG's scraped engines hit CAPTCHAs and rate limits; Exa's neural search returns reliable results without scraping.

## Memory System

CCGM has a durable, cross-session memory: a store that learns from your work and surfaces what it knows at the start of each new session. It comes in two halves that share one store:

| Half | Module | What it does | Cost |
|------|--------|--------------|------|
| **Read path** | `self-improving` | Stores learnings and injects the project's top-ranked ones into each fresh session, ranked by confidence with time-decay and staleness. | Local, free, no network |
| **Write path** | `dreaming` | A nightly analyzer mines your session transcripts into evidence-tagged *proposals* for new learnings, which an opt-in engine integrates or discards on its own. | Opt-in; spends Anthropic API tokens |

The read path is the valuable, always-safe half and works on its own — you never need the write path to benefit from memory. A learning is captured (via `/reflect` or the CLI), stored as an append-only op-event, injected at the *next* fresh session start, and reinforced when it pays off again (`verify`). Dreaming has no human review queue: an opt-in `optimistic_integration` mode (default off) integrates or discards every proposal, behind a 24h dwell window, per-slug blast caps, an eval gate and a self-healing circuit breaker, with post-hoc review and rollback via `/dream-review`. With it off, proposals are held and `/dream-apply` applies one by hand.

Activate it with the idempotent setup script, which enables session-start injection, initializes the learnings git store, and (if `dreaming` is installed) offers to configure the nightly analyzer and, separately, optimistic auto-integration:

```bash
bash ~/.claude/bin/memory-setup.sh
```

**→ See [docs/memory-system.md](docs/memory-system.md) for the comprehensive technical reference** — the op-event data model, the projection and confidence-decay math, the integrity/quarantine layers, cross-machine git sync, the full dreaming pipeline, and the safety gates. A visual overview lives in [docs/memory-system.html](docs/memory-system.html).

## Customization

| What | How |
|------|-----|
| Personal rules | Create `~/.claude/rules/personal.md` - CCGM won't overwrite it |
| Settings overrides | Use `~/.claude/settings.local.json` (native Claude Code feature) |
| MCP servers | Add via `claude mcp add --scope user ...` (writes to `~/.claude.json`, not managed by CCGM) |

### Template variables

Config files use placeholders that are expanded during installation:

| Variable | Description | Used By |
|----------|-------------|---------|
| `__CODE_DIR__` | Code workspace directory | settings |
| `__DEFAULT_MODE__` | Permission mode: `default`, `acceptEdits`, `plan`, `auto`, `dontAsk` or `bypassPermissions` (install default `bypassPermissions`) | settings |
| `__HOME__` | Home directory path | settings |
| `__TIMEZONE__` | Your timezone | - |
| `__USERNAME__` | GitHub username | hooks |

## Manual Installation

Every module has its own README with copy-paste instructions. Browse `modules/` and copy what you want:

```bash
# Example: install the autonomy module
mkdir -p ~/.claude/rules
cp modules/autonomy/rules/autonomy.md ~/.claude/rules/

# Example: install core commands
mkdir -p ~/.claude/commands
cp modules/commands-core/commands/*.md ~/.claude/commands/
```

## Utilities

### Statusline - Claude Code Session Monitor

Display live session metrics at the bottom of your Claude Code terminal: model + effort, multi-clone identity, directory + git branch, context usage, session cost, and rate limits with reset countdowns.

**Usage:**

```bash
./start.sh --add statusline
```

This installs `~/.claude/statusline.sh` and wires the `statusLine` setting in `~/.claude/settings.json` automatically - no manual editing needed.

**Display Example:**

```
🧠 O-4.8 Max | ⛓ agent-2 | ccgm main | ctx:42% | $1.23 | 5h:62% ███░░ 2h26m | 7d:79% ████░ 3d8h
```

**Features:**
- Model with tier emoji (🧠 flagship - Opus ≥4.6 or Fable, 🐢 Sonnet, ⚠️ Haiku) and abbreviation (O-4.8, S-4.6, H-4.5, F-5, etc.), plus a color-coded effort-level suffix (L/M/H/XH/Max)
- Multi-clone identity (`⛓ agent-N`, read from `.env.clone`) when present
- Current directory and git branch
- Context usage measured against the auto-compact budget (`ctx:42%`), with a `⚠ COMPACT SOON` warning near the threshold
- Session cost in USD
- 5-hour and 7-day rate limit bars with reset countdowns
- Color-coded by usage: green <60%, yellow <85%, red 85%+
- Every field is optional - a missing JSON key drops its section, so the bar degrades gracefully on older Claude Code versions

## Documentation

The `docs/` directory contains comprehensive documentation:

| Document | Description |
|----------|-------------|
| [Getting Started](docs/getting-started.md) | Installation walkthrough, first session, prerequisites |
| [Install via Agent](docs/install-via-agent.md) | Per-preset paste-blocks and how to dry-run them safely |
| [Module Catalog](docs/modules.md) | Detailed reference for all <!-- ccgm:generated module-count -->87<!-- /ccgm:generated module-count --> modules |
| [Commands Reference](docs/commands.md) | All <!-- ccgm:generated command-count -->111<!-- /ccgm:generated command-count --> slash commands and skills |
| [Hooks Reference](docs/hooks.md) | All <!-- ccgm:generated hook-count -->40<!-- /ccgm:generated hook-count --> hooks explained - what they do and when they fire |
| [Presets](docs/presets.md) | Preset breakdowns and recommendations |
| [Installer](docs/installer.md) | How the installer works, updating, uninstalling |
| [Configuration](docs/configuration.md) | Customization, template variables, settings overrides |
| [Multi-Agent System](docs/multi-agent.md) | Parallel agent coordination, port allocation, issue tracking |
| [Session Memory](docs/session-memory.md) | Native JSONL transcripts, `/recall`, `CLAUDE.md`/`MEMORY.md`, retired agent-log-repo |
| [Memory System](docs/memory-system.md) | Durable cross-session memory: read path (learnings store + injection) and opt-in `dreaming` write path, activation, safety posture, troubleshooting |
| [Project Story](docs/project-story.md) | Living knowledge base: development history, major systems, engineering decisions, incidents and lessons, iteration case studies |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines on creating modules, which module.json fields change install behavior, and how to submit changes.

## License

[MIT](LICENSE)
