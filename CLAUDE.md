# CLAUDE.md - CCGM Repository

Instructions for Claude Code when working on the CCGM (Claude Code God Mode) repository itself.

## What This Repo Is

CCGM is a modular Claude Code configuration system. It contains modules that users can selectively install to configure Claude Code's behavior, hooks, commands, and permissions.

## Key Rules

### No Personal Data

This is a public repo: never commit GitHub usernames, personal directory paths, service project IDs, or personal repo names. `bash tests/test-no-personal-data.sh` enforces it.

### Template Variables

Rule files (rules/*.md) use generic language, NOT template variables; only config files (hooks, settings) may use `__PLACEHOLDER__` variables (`lib/template.sh`); `tests/test-agent-text.py` enforces it.

### Testing

`bash tests/run-all.sh` runs every suite.

### Shared Prompt Sections

Passages repeated across `modules/*/agents/` and `modules/*/commands/` live once in `prompts/sections/<name>.md`, inlined between `<!-- ccgm:section <name> -->` markers. Edit the section, then run `python3 lib/compose-sections.py`; CI fails on drift. Rule files are out of scope.

### Editing Module Files via Symlinks

Installed files under `~/.claude/` are symlinks into the canonical clone, and the Edit tool does NOT follow symlinks. Always Read the workspace `modules/` path before any Edit, even if you read the installed copy first; never edit the canonical clone.

## Autoheal Module

`modules/autoheal/` is the self-healing observability loop; its README and `skills/autoheal-reference/SKILL.md` hold the config keys, commands and bring-up. It captures, counts and drafts by default; alerts, auto-apply, email and the webhook are opt-in.

## Dreaming Module

`modules/dreaming/` mines session transcripts into learnings-store proposals; its README holds the config keys, commands and bring-up. Rollback for a bad auto-integrated batch is `ccgm-learnings-sync revert <sha>`, not a raw `git revert`, which is unsound against the store's `merge=union` shard files.

### Eval harness (`bin/dream-eval.sh`)

`dream-eval.sh --gate` is the nightly regression gate. For seven weeks (2026-07-15 to 2026-09-02) every run scored 100% format errors because the LaunchAgent's PATH lacked `~/.local/bin`, so:

- The `claude` binary is resolved to an absolute path before any task runs; an unresolvable binary fails the run at once.
- A run where **every** agent run failed to execute aborts with exit 1 and records `evals/<date>.harness-broken`, so `--gate` reports `harness broken` instead of reading the previous run's file as `open`.
- **A launch failure may only move a row toward a closed gate, never toward an open one.** `downgrade_bucket_for_launch_failures()` is the single place that decides this.

The judge call sends no sampling parameters (current judge models 400 on them), `thinking: {"type": "disabled"}`, and `output_config.format` pinning the `{pass, score}` schema. When reading a red gate, check the run wrote rows at all before treating it as a memory result.

## Output Ladder

The output ladder makes agent output easy for the operator to read. An agent uses the lowest rung that carries the content: prose, then a diagram, then a page, then video. It lives in `modules/writing-system`, `modules/output-formatting`, and `modules/xplan`.

Each CLI installs to `~/.claude/bin/` and is called as `test -x "$HOME/.claude/bin/<tool>"`, then `"$HOME/.claude/bin/<tool>" ...`, as two plain commands, because advisor mode cannot resolve variables or compounds.

- **Dropped checks.** A precision audit on 38 real final messages removed the noun-cluster check (16% precise) and the bare-reference check (35%). Sentence length held at 94%. Their rule lines stay as guidance.
- **Checks must report.** Dry runs showed that a check whose result the output does not report gets skipped. Each surface now ends with a reported line (`Prose check:`, `Check:`, `Page:`).
- **Rung 4.** `explainer-video` (beta, opt-in, `full` preset only) renders a narrated Manim video, voiced by macOS `say` unless an ElevenLabs key is set. Kokoro was rejected at vetting.
- **Advisor guard.** `advisor-guard.py` allows the four CLIs only as the whole command, and denies on any internal error.

## Commit Message Format

```
#{issue_number}: {description}
```

## Branch Workflow

Feature branches from main. PRs with squash merge.

## Post-Merge: Always Run /docupdate

**After every PR merge to this repo**, and after a `/ccgm-sync` that changed files, run `/docupdate` before moving on. The docs describe the modules themselves, so stale counts or command descriptions silently mislead users. `python3 lib/gen-docs.py` regenerates the catalog docs, and CI fails on drift.
