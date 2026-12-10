# verification

Evidence-before-claims methodology for task completion.

`rules/config-change-detection.md` is path-scoped (#1061): it carries `paths:` frontmatter and loads only after Claude reads a file matching one of `.github/workflows/**`, `**/.github/workflows/**`, `**/wrangler.toml`, `**/wrangler.json`, `**/wrangler.jsonc`, `**/.env*`, `**/supabase/migrations/**`, `**/vercel.json`, `**/fly.toml`, `**/Dockerfile*`, `**/docker-compose*`. It costs no context at session start otherwise.

## What It Does

Installs a rules file that requires fresh proof before asserting anything works:

1. **Identify** the command that proves the claim
2. **Execute** it fresh (no cached results)
3. **Read** the full output including exit codes
4. **Verify** the output actually supports the claim
5. **Report** with evidence attached

Covers tests, linting, builds, bug fixes, deployments, and type checking. Prevents common failures like proxy claims, stale results, and partial verification.

`/verify-setup` scaffolds a per-repo `verify` skill (`.claude/skills/verify/SKILL.md`, or `verify-<area>` in a monorepo) that boots the app, drives the changed path, and inspects an artifact. It tags each step `headless` or `live` per `live-testing-guard`, defaults to headless paths, and stress-tests the result with three cold runs and a deliberate-break check. The rule tells agents to run the nearest `verify` skill before claiming a behavior change works.

## Manual Installation

```bash
# Global (all projects)
mkdir -p ~/.claude/rules
cp rules/verification.md ~/.claude/rules/verification.md
cp rules/config-change-detection.md ~/.claude/rules/config-change-detection.md
mkdir -p ~/.claude/bin && cp bin/ccgm-verify-baseline ~/.claude/bin/ && cp bin/ccgm-verify-stamps ~/.claude/bin/ && chmod +x ~/.claude/bin/ccgm-verify-baseline ~/.claude/bin/ccgm-verify-stamps
mkdir -p ~/.claude/commands ~/.claude/lib
cp commands/verify-setup.md ~/.claude/commands/verify-setup.md
cp lib/verify-setup-platforms.md ~/.claude/lib/verify-setup-platforms.md

# Project-level
mkdir -p .claude/rules
cp rules/verification.md .claude/rules/verification.md
cp rules/config-change-detection.md .claude/rules/config-change-detection.md
mkdir -p .claude/commands
cp commands/verify-setup.md .claude/commands/verify-setup.md
# The command reads its platform reference from the global lib path
mkdir -p ~/.claude/lib
cp lib/verify-setup-platforms.md ~/.claude/lib/verify-setup-platforms.md
```

## Files

| File | Description |
|------|-------------|
| `rules/verification.md` | 5-step verification process with evidence requirements table |
| `rules/config-change-detection.md` | Hash-of-config pattern for re-verifying expensive automation when config drifts |
| `commands/verify-setup.md` | `/verify-setup`: detect the platform, write and stress-test the repo's `verify` skill |
| `lib/verify-setup-platforms.md` | Per-platform templates (web, backend, CLI, iOS/Android/desktop) that `/verify-setup` reads on demand |
| `bin/ccgm-verify-baseline` | Records which checks fail before work starts, then gates on new failures by exit code (0 none new, 1 new, 2 setup error). Checks come from `--check NAME=COMMAND`, `package.json` scripts, or `.ccgm-verify.json`. The baseline lives in the repo's git directory, per worktree. Failures are compared by test identifier when the output matches vitest/jest, pytest, bats or `FAIL:` formats, otherwise by exit code only. |
| `bin/ccgm-verify-stamps` | Lists commits whose `Verified:` trailer is `none` or missing (`--repo PATH`, `--since DATE`) and summarizes the gate log, including how many commits would be blocked. The trailer and the log come from the commit verification hook in the `hooks` module; see its README. |
