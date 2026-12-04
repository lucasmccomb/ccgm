# writing-system

A `/rewrite` command that applies Orwell's six writing rules (1946) to existing text, and `ccgm-prose-lint`, a linter for sentence and paragraph length.

## What It Does

The six rules:

1. Never use a metaphor, simile or other figure of speech which you are used to seeing in print.
2. Never use a long word where a short one will do.
3. If it is possible to cut a word out, always cut it out.
4. Never use the passive where you can use the active.
5. Never use a foreign phrase, a scientific word or a jargon word if you can think of an everyday English equivalent.
6. Break any of these rules sooner than say anything outright barbarous.

- **`commands/rewrite.md`** adds `/rewrite [file] [mode:landing] [--apply]`: lists every violation (stale phrase, long word with its short replacement, cuttable word, passive construction, jargon), then rewrites, keeping every fact, number, and name unchanged. `mode:landing` adds the swap test for marketing copy: if a competitor could paste the line unchanged onto their page, rewrite or delete it. `/rewrite --ste` rewrites to full Simplified Technical English.
- **`bin/ccgm-prose-lint`** (library `lib/prose_lint.py`, Python standard library only) measures the STE-lite limits: `ccgm-prose-lint [FILE|-] [--json] [--strict]`. It checks sentence length and paragraph length (errors) and two-action steps (warnings). `--strict` exits 1 on any error. Tools in `~/.claude/bin` are not on `PATH`; call `"$HOME/.claude/bin/ccgm-prose-lint"`.

The rules never touch code, identifiers, API names, or technical terms whose plain-word swap would change the meaning.

## Relationship to editorial-critique

`/editorial-critique` is the deep review: 8 parallel lenses over long-form writing. `/rewrite` is the cheap pass: one read, one violations list, one rewrite.

## Manual Installation

```bash
# Global (all projects)
mkdir -p ~/.claude/commands
cp commands/rewrite.md ~/.claude/commands/rewrite.md
mkdir -p ~/.claude/bin ~/.claude/lib
cp lib/prose_lint.py ~/.claude/lib/prose_lint.py
cp bin/ccgm-prose-lint ~/.claude/bin/ccgm-prose-lint && chmod +x ~/.claude/bin/ccgm-prose-lint
```

## Files

| File | Description |
|------|-------------|
| `commands/rewrite.md` | `/rewrite`: violations list, then rewrite; `mode:landing` for copy; `--ste` for full STE |
| `lib/prose_lint.py` | `lint(text)` and `stats(text)`: the STE-lite measurements |
| `bin/ccgm-prose-lint` | CLI over `prose_lint`: text, `--json`, `--strict` |
| `tests/test_prose_lint.py` | pytest suite for the linter and CLI |
