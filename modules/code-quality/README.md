# code-quality

Rules on receiving code review, classifying tasks as in-circuit or out-of-circuit, treating the spec as the artifact, and the menu-gen test.

## What It Does

This module installs rule files that instruct Claude to:

- Verify review feedback before implementing it, push back with evidence, and skip sycophantic agreement
- Classify a task as in-circuit (dense RL training, trust the output) or out-of-circuit (no verifier, slow down) before proceeding
- Treat the spec as the durable artifact and code as regenerable output
- Ask before building an app, script, or feature whether one prompt or multimodal call could replace it

## Manual Installation

Copy the rule files into your Claude configuration:

```bash
# Global (all projects)
mkdir -p ~/.claude/rules
cp rules/receiving-code-review.md ~/.claude/rules/receiving-code-review.md
cp rules/in-the-circuits.md ~/.claude/rules/in-the-circuits.md
cp rules/spec-is-the-artifact.md ~/.claude/rules/spec-is-the-artifact.md
cp rules/menu-gen-test.md ~/.claude/rules/menu-gen-test.md

# Project-level
mkdir -p .claude/rules
cp rules/receiving-code-review.md .claude/rules/receiving-code-review.md
cp rules/in-the-circuits.md .claude/rules/in-the-circuits.md
cp rules/spec-is-the-artifact.md .claude/rules/spec-is-the-artifact.md
cp rules/menu-gen-test.md .claude/rules/menu-gen-test.md
```

## Files

| File | Description |
|------|-------------|
| `rules/receiving-code-review.md` | Rule file on receiving code review feedback: verify before implementing, push back with evidence, no sycophantic agreement |
| `rules/in-the-circuits.md` | Rule file on classifying tasks as in-circuit (dense RL training, trust output) vs out-of-circuit (no verifier, slow down) before proceeding |
| `rules/spec-is-the-artifact.md` | Rule file on treating the spec as the durable artifact and code as regenerable output; write and review the spec before the code runs |
| `rules/menu-gen-test.md` | Rule file on the Menu-Gen Test: before building an app/script/feature, ask whether a single prompt or multimodal call could replace it |
