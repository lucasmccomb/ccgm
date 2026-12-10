# Contributing to CCGM

Thanks for your interest in contributing to CCGM. This guide covers how modules work, how to create new ones, and how to submit changes.

## How Modules Work

Each module is a self-contained directory under `modules/` with a `module.json` manifest and one or more content files. The installer reads the manifest to know what to install, where to put it, and what configuration to prompt for.

Modules install files into `~/.claude/` (global scope) or `.claude/` (project scope). The target location is determined by the `target` field in each file entry.

## Creating a New Module

### 1. Create the module directory

```bash
mkdir -p modules/{your-module-name}
```

Use lowercase with hyphens for the directory name.

### 2. Create module.json

Every module needs a `module.json` manifest. Copy an existing one (for example `modules/autonomy/module.json`); `bash tests/test-modules.sh` validates its fields, category, scope, file paths and dependencies.

### 3. Add content files

Create the files referenced in `module.json`. Place them in subdirectories that match the target location:

- `rules/*.md` for rule files
- `commands/*.md` for slash commands
- `agents/*.md` for reusable subagent prompts
- `hooks/*.py` for event hooks

### When to use `agents/`

Use `agents/` for reusable subagent definitions that are invoked by multiple commands or skills (for example, a `code-reviewer` or `adversarial-reviewer` prompt that several review pipelines share). Keep one-off prompts inline in the command or skill that uses them — promote to `agents/` only when the second caller appears.

### 4. Write a README.md

Every module must have a README.md that explains:

- What the module does
- What files it installs
- Manual installation instructions (copy commands)
- Dependencies, if any
- Template variables, if any

`tests/test-modules.sh` checks the Manual Installation block against `module.json`. If your module's install is genuinely not a flat copy (templated files, merge steps), add the reason to the guard's documented skip list rather than writing a misleading block.

Look at `modules/autonomy/README.md` for a minimal example and `modules/hooks/README.md` for a full-featured example.

### 5. Add to relevant presets

If your module is broadly useful, add its name to the appropriate preset arrays in `presets/`:

- `minimal.json` - Only essential modules
- `standard.json` - Modules most users will want
- `full.json` - All stable modules (your module belongs here unless its `module.json` status is `beta` or `deprecated`)
- `team.json` - Modules useful for team workflows
- `cloud-agent.json` - Modules needed for remote/cloud agent VMs (includes `cloud-dispatch`; the deprecated `agent-manager` is not bundled)

### 6. Run tests

```bash
bash tests/run-all.sh
```

If a module ships code (scripts under `bin/`, libraries under `lib/`, or
hooks), put unit tests under `modules/{name}/tests/`:

- `test_*.py` — runs under `python3 -m pytest`; both `unittest.TestCase`
  and pytest assertion-style tests are discovered.
- `test_*.sh` — runs under `bash`; exit non-zero on any failure.

The runner discovers these automatically, so no registration is needed.

## module.json Fields

### Top-Level Fields

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `name` | string | yes | Module identifier, matches directory name. Lowercase with hyphens. |
| `displayName` | string | yes | Human-readable name shown during installation. |
| `description` | string | yes | One-line description of what the module provides. |
| `category` | string | yes | Module category (see categories below). |
| `scope` | string[] | yes | Where the module can be installed: `"global"`, `"project"`, or both. |
| `dependencies` | string[] | yes | Module names that must be installed first. Use `[]` for no dependencies. |
| `status` | string | no | Gates whether the module is offered. Omit for a stable module; set to `"beta"` or `"deprecated"` otherwise. Recognized by the installer's module menu and by the preset-coverage test (a `beta`/`deprecated` module is auto-excluded from the "every stable module belongs in a preset" check). |
| `files` | object | yes | Map of source paths to file descriptors (see below). |
| `tags` | string[] | yes | Searchable tags for discovery. |
| `configPrompts` | object[] | yes | Configuration questions asked during installation. Use `[]` for none. |

### Categories

| Category | Description |
|----------|-------------|
| `core` | Foundational modules that most users will want |
| `commands` | Slash command collections |
| `workflow` | Development workflow automation |
| `patterns` | Coding patterns, standards, and anti-patterns |
| `tech-specific` | Rules for specific technologies (Cloudflare, Supabase, etc.) |

### File Descriptor Fields

Each entry in the `files` object maps a source path (relative to the module directory) to a descriptor:

| Field | Type | Required | Behavior-bearing | Description |
|-------|------|----------|:----------------:|-------------|
| `target` | string | yes | yes | Destination path relative to the install root (`~/.claude/` or `.claude/`). This alone determines where the file lands. |
| `template` | boolean | yes | yes | Whether the file contains `__PLACEHOLDER__` template variables to expand at install time. |
| `merge` | boolean | no | yes | If `true`, the file is merged into the target rather than replacing it (used for settings partials). The installer derives copy/link/merge from this flag plus `--link` mode, not from `type`. |
| `type` | string | yes | no (advisory) | A label describing the kind of file: `rule`, `command`, `agent`, `skill`, `skill-reference`, `hook`, `lib`, `script`, `config`, `doc`, or `content`. Documentation only; see below. |

### Config Prompts

Each entry in `configPrompts` defines a question asked during installation:

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `key` | string | yes | The template variable name (e.g., `__LOG_REPO__`) or a config key. |
| `prompt` | string | yes | The question shown to the user. |
| `default` | string | yes | Default value if the user presses Enter. |
| `options` | string[] | no | If provided, restricts answers to these values (shown as a select menu). |

### Functional vs advisory fields

Not every manifest field changes what the installer does. Knowing which is which prevents you from assuming behavior that does not exist:

- **Behavior-bearing fields** drive installation: `name`, `scope`, `dependencies`, `configPrompts`, and each file's `target`, `template`, and `merge`. `status` gates whether a module is offered (`deprecated` and `beta` are recognized). `displayName` and `description` are shown to the user.
- **Advisory fields** are catalog/documentation metadata only and do **not** change install behavior:
  - **`category`** — used for grouping in the human-readable module listing. It is required and validated by `tests/test-modules.sh`, but the installer never branches on it.
  - **`files[].type`** — a descriptive label for the kind of file. The install location is set by `target` and copy/link/merge is set by `merge` plus link mode; `type` is not consumed by the installer and is not validated against an enum. Set it accurately for readers, but do not expect it to control where or how a file installs.
  - **`postInstall`** — present in one legacy (deprecated) manifest but **not executed by the installer**. There is no post-install hook mechanism in `start.sh` or `lib/`. Do not add `postInstall` to a manifest expecting it to run; if a module needs a binary fetched or a build step, document a manual step in its README instead.

## Template Variables

Template variables (`__DOUBLE_UNDERSCORE__`, listed in `lib/template.sh`) expand at install time in files with `"template": true`. Use them only in config files (settings.json, hook scripts) that need user-specific paths or usernames; never in rule files.

## Rule File Conventions

Rule files (`rules/*.md`) are the most common file type. Follow these conventions:

1. **Use generic language.** Rules must work for any user without template variable substitution. Write "your home directory" instead of a specific path.

2. **Be prescriptive.** Rules should clearly state what Claude should and should not do. Use imperative language.

3. **Include examples.** Show concrete examples of correct and incorrect behavior when helpful.

4. **Keep scope narrow.** Each rule file should cover one coherent topic. If a rule file grows beyond a few hundred lines, consider splitting it into a separate module.

5. **No personal data.** Never include specific usernames, paths, repo names, or API endpoints. Run `tests/test-no-personal-data.sh` to verify.

6. **Scope stack-specific rules with `paths:` frontmatter.** A rule that only matters for one stack (Tailwind, Supabase, Cloudflare, test files) should start with a `paths:` block listing the globs it applies to; Claude Code then loads it only after a matching file is read, and it costs nothing at session start. Every rule without `paths:` loads into every session and every subagent, so keep those to one plain-sentence rule, the mechanism, and the facts (see `modules/rule-authoring/rules/rule-authoring.md`).

7. **Make activity-specific guidance a skill.** Guidance that applies only while doing one thing (reviewing a diff, project intake, agent-facing design, advisor mode) belongs in a skill under `skills/<name>/SKILL.md`, whose description says when to load it. Claude Code reads only the description until the skill is needed.

## Module unit-test CI

`.github/workflows/test.yml` runs `bash tests/run-all.sh`, every test in the repo, on both `ubuntu-latest` and `macos-latest`; macOS is ground truth, so green locally is not green on the runner.

## Commit Message Format

All commits must follow this format:

```
#{issue_number}: {description}
```

Examples:

```
#12: Add Redis module with connection rules
#5: Fix template variable expansion in hooks
```

## Pull Request Process

1. Create a feature branch from `main` (e.g., `12-add-redis-module`).
2. Make your changes and ensure all tests pass.
3. Push and create a PR. PRs are squash-merged into `main`.
4. Reference the issue number in the PR description with `Closes #N`.

## Questions?

Open an issue on the repository if anything is unclear.
