---
paths:
  - "**/SKILL.md"
  - "**/commands/*.md"
  - "**/agents/*.md"
  - "**/.claude/skills/**"
---
# Skill Authoring

Every byte a skill loads at trigger time is carried in every later message of the session. A skill that feels small when written taxes every turn that follows, so author with that cost in mind.

## Scope

This rule governs authoring of:

- Slash commands in `modules/{name}/commands/*.md`
- Skill definitions (`SKILL.md`) where modules ship them
- Reusable subagent prompts in `modules/{name}/agents/*.md`
- Any file that is loaded into an agent context on invocation

It does NOT govern rule files (`rules/*.md`), which are loaded once at session start and follow separate conventions in CONTRIBUTING.md.

## The RED Baseline (Watch It Fail First)

Write no skill before capturing a baseline failure.

A skill exists to change an agent's behavior. If the behavior was already correct without the skill, the skill is dead weight that taxes every future invocation. The only proof that a skill is needed is a baseline run where an agent *without* the skill produces the wrong behavior. Watch it fail, capture exactly how it failed, then write the minimal skill that targets those failures - and only those.

This is red-green-refactor applied to skills:

1. **RED** - Run a representative task with an agent that does NOT have the skill. Capture the failure modes and the rationalizations it produces.
2. **GREEN** - Write the smallest skill that targets the captured failures. Re-run the same task with the skill loaded. Confirm the behavior changed.
3. **REFACTOR** - Trim the skill to context-efficient form (the rest of this rule) while keeping the GREEN result.

A skill written without watching the baseline fail is a guess about what an agent gets wrong. Guesses produce skills full of advice the agent never needed and missing the corrections it did.

### RED: Capture the Baseline Failure

Before writing any skill content:

1. **Pick a representative task** - a concrete instance of the situation the skill is meant to handle. Not a toy; the real kind of task the trigger will match.
2. **Run an agent without the skill** - a fresh subagent that does not have the skill loaded. Give it the task and nothing else.
3. **Record the failure modes** - what specifically did it get wrong? Wrong tool, skipped step, bad default, unsafe action, missing verification?
4. **Record the rationalizations** - the phrases the agent used to justify the wrong behavior ("this is too small to test," "I'll just chain these commands," "the happy path is enough"). These become the left column of the skill's "Rationalizations" table.

If the baseline agent does the task correctly with no skill, **stop**. There is no skill to write. A skill that does not change behavior is bloat, not discipline.

### GREEN: Write the Minimal Skill, Then Confirm

1. **Target only the captured failures** - each section of the skill should correct a specific failure mode or rationalization observed in RED. Do not add advice for failures the baseline agent never produced.
2. **Re-run the same representative task** with the skill loaded.
3. **Confirm the behavior changed** - the failure modes from RED no longer appear. If a failure persists, the skill text did not target it sharply enough; revise and re-run, do not declare done.

GREEN is the gate. A skill is not finishable until a skill-loaded run on the RED task demonstrably differs from the baseline.

### Rationalizations That Mean You Are About to Skip the RED Baseline

| You are about to say... | The reality is... |
|-------------------------|-------------------|
| "I already know what the agent gets wrong" | If you knew, the baseline run confirms it in two minutes. If you are wrong, you just avoided shipping a skill that targets the wrong failure. |
| "Running a baseline is slower than just writing the skill" | Writing a skill the agent did not need is the slow path - it taxes every future invocation forever. |
| "The skill is obviously needed" | "Obvious" is the word that precedes most unnecessary skills. Watch it fail first. |
| "I'll verify the skill works after I write it" | Verifying against a skill-loaded run with no recorded baseline proves nothing - you cannot see what changed. |

## Reference File Inclusion

### Use Backticks for CWD-Relative Reads

When a skill needs to point an agent at a reference file, use plain backticks around the path:

```
See `references/schema.yaml` for the full shape.
```

The agent treats this as a reference it can read on demand with its file tool. The bytes are NOT loaded until the agent chooses to read them.

### Use `@` Only for Small Structural Files

Use `@path/to/file` inline embedding only for a structural file (a schema, a short template, a checklist) that every invocation needs, where skipping the embed forces an extra tool call for trivial content. Embeds load at trigger time and stay in context forever. `tests/test-agent-text.py` fails an embed over 150 lines.

### Keep Referenced Files Inside the Skill Directory

A skill is installed on its own, so a link out of it breaks. `tests/test-agent-text.py` fails relative links that leave the skill directory or do not resolve. Point at a well-known project path (e.g., `.claude/todos/`) only when it is documented as stable.

## Conditional Content Extraction

Any block loaded at trigger time is carried in every subsequent message. Extract a block to `references/{name}.md` when both conditions hold:

1. The block is used conditionally (only some invocations need it)
2. The block is roughly 20% or more of the skill's total length

Examples of content that should almost always live in `references/`:

- Long YAML/JSON schemas
- Per-category lookup tables (e.g., "for bug fixes do X; for features do Y; for docs do Z")
- Multi-step procedures that only apply in a specific mode
- Example outputs or fixtures

The skill body points at them:

```
If the invocation is a bug fix, follow `references/bug-fix-procedure.md`.
If it is a feature, follow `references/feature-procedure.md`.
```

The agent loads only the file that matches its path.

## Tool Selection

### Which Tool Does the Work

Edits to files inside a repository go through the agent's native edit and write tools (Edit, Write, NotebookEdit). CCGM's branch-guard, freeze, and advisor gates key on those tool calls; a shell write (`sed -i`, `tee`, a heredoc) passes them unseen. Reads and searches may use either the native tools (Glob, Grep, Read) or the shell; pick whichever gives the smaller, cleaner output for the task. A skill that hard-codes `cat` or `find` where a native tool would stream less is spending tokens for nothing, and one that hard-codes the native tool where a one-line pipeline would do is spending turns for nothing.

### Describe Tools by Capability Class

When a skill references a specific tool, describe it by capability first and name it parenthetically:

```
Use the native file-search tool (e.g., Glob in Claude Code) to enumerate test files.
```

This keeps the skill portable across agent runtimes while still giving the current runtime a concrete hint.

## Bash Invocation Discipline

### One Simple Command Per Call

Each Bash invocation from a skill or subagent prompt should be a single, readable command. Do not chain with `&&`, `;`, or pipelines unless the chain is the action (e.g., `curl ... | jq ...` where jq is the whole point).

Bad:

```
cd foo && git fetch && git checkout -b bar && npm install && npm test
```

Good: five separate calls, each independently verifiable and retryable.

Rationale: chained failures are hard to attribute; the agent loses granular exit codes; and the runtime shell does not preserve state between calls, so `cd` at the front of a chain often does not do what the author expects.

### Pre-Resolution `!` Backticks for Environment Probes

When a skill needs an environment value that is stable for the whole invocation (current branch, repo root, today's date), use a pre-resolution `!` backtick so the value is resolved once at skill load and inlined as a literal:

```
Current branch: !`git branch --show-current`
Repo root: !`git rev-parse --show-toplevel`
Today: !`date +%Y-%m-%d`
```

The agent sees the resolved value in its instructions, not a command it has to re-run in every turn. Use this for probes only - never for actions or anything with side effects.

## Writing Style

### Imperative / Infinitive Voice

Write instructions in imperative or infinitive form. Avoid second-person "you."

| Avoid | Prefer |
|-------|--------|
| "You should read the file first." | "Read the file first." |
| "You will need to run the tests." | "Run the tests." |
| "Make sure you check the logs." | "Check the logs." |

This makes the skill feel like a spec the agent is executing, not a letter addressed to a human.

### No AI Attribution

Include no AI attribution in skill content, commit templates, or PR body templates a skill generates. The human is the author.

### Concrete Over Abstract

Skills that describe behavior in the abstract ("handle errors appropriately") are parsed as vague license. Name the specific tool, file, or pattern. If the skill cannot name it, extract the decision to a reference file with enumerated cases.

## Authoring Checklist

Before committing a new skill or command file:

- [ ] A RED baseline was captured: a no-skill agent run on a representative task that demonstrably failed
- [ ] The skill targets only the failure modes and rationalizations observed in RED
- [ ] A GREEN run (skill loaded, same task) confirmed the behavior changed
- [ ] Every reference file lives inside the skill's directory
- [ ] Backticks are used for on-demand reads; `@` is used only for small structural files
- [ ] Conditional content (~20%+ of the skill, used by some invocations) is extracted to `references/`
- [ ] Native tools are named; shell-invoked equivalents are not substituted
- [ ] Each Bash instruction is one simple command
- [ ] Environment probes use `!` backticks, not instructions to re-run commands
- [ ] Voice is imperative/infinitive; second-person "you" is absent
- [ ] No AI-attribution footers in any template the skill generates

## Rationalizations That Mean You Are About to Bloat a Skill

| You are about to say... | The reality is... |
|-------------------------|-------------------|
| "I'll `@`-embed it so the agent does not have to read it" | Every invocation pays for that embed forever. Backtick it. |
| "It is simpler to chain these commands in one call" | Simpler to write, harder to debug. Split them. |
| "The agent probably has this tool, but I'll tell it to use `grep` just in case" | Telling it to use `grep` means it will use `grep`. Name the native tool. |
| "This reference file is in the sibling skill; I'll point at it" | The moment that skill moves or is removed, your skill breaks. Copy or extract to a shared location. |
| "The block is only needed half the time, but it is short, so I'll inline it" | Short blocks add up across dozens of skills. Extract if the conditional-use rule applies. |
| "I'll write 'you should...' because it reads naturally" | It reads naturally to a human. The agent is parsing it as part of its spec. Use imperative voice. |

## Red Flags

Stop and restructure the skill if you catch yourself:

- Writing skill content before running a no-skill baseline that failed
- Declaring a skill done without a GREEN run that differs from the baseline
- Embedding a schema or long table inline at the top of the skill body
- Writing a branched procedure (if X do this, if Y do this, if Z do this) where each branch is more than a paragraph
- Chaining more than two Bash actions in a single instruction
- Referencing a file path that starts with `..` or points outside the skill directory
- Telling the agent to run `find`, `grep`, or `cat` when the native tool exists
- Addressing the agent as "you" throughout the file
