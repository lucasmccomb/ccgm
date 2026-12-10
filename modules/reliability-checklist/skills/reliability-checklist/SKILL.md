---
name: reliability-checklist
description: >
  Run a repo's incident-backed reliability checklist against a diff. A deterministic matcher reads .claude/reliability-checklist.md from the base ref and selects only the items whose trigger the diff fires (typically 3-10); the agent runs each matched check and reports pass, fail, or needs-human with evidence.
  Triggers: reliability checklist, reliability checks, run the checklist, incident checklist, past incidents check, check this diff against past outages.
disable-model-invocation: false
---

# /reliability-checklist

Run the checks a repo learned from its own incidents, on the diff that fires them.

Format of the checklist file and a full example: `references/format.md`.

## Inputs

- `base` - the PR's base ref (`origin/<base>`), else `origin/<default branch>`. Override with `base:{ref}` in `$ARGUMENTS`.
- `head` - `HEAD` unless `head:{ref}` is given.

## Steps

1. Run `test -x "$HOME/.claude/bin/ccgm-reliability-match"` as its own command. If it fails, say the matcher is not installed and stop.
2. Run `"$HOME/.claude/bin/ccgm-reliability-match" {base} {head}` as its own command. It reads the checklist from `{base}` with `git show`, so a checklist edited in the PR cannot change what fires. Never open `.claude/reliability-checklist.md` from the working tree or head, and never pick items by reading the checklist yourself.
3. Read the JSON. `checklist_found: false` means the repo has no checklist: report that and stop. `matched` is the full set to run. An item absent from `matched` did not fire; do not run it, and do not mention it except in the count.
4. Report each entry in `errors` (a malformed checklist item) as `needs-human`: the item could not be evaluated.
5. For each entry in `matched`, run its `check`: execute the command, or answer the question by reading the code in the diff. One item at a time, evidence before verdict.
6. Record a verdict per item:
   - `pass` - the check ran and its condition held. Cite the command output or `file:line`.
   - `fail` - the condition did not hold. Cite the evidence and the incident refs.
   - `needs-human` - the check cannot run here (missing fixture, live service, a judgment call). State what a person must do.

A check that was not run is `needs-human`, never `pass`.

## Output

```
Reliability checklist: {fired} of {items_total} items fired on {base}...{head}

- RC-001 {title}: fail
  Why it fired: {reasons[0]}
  Evidence: {command + output, or file:line}
  Incidents: {incidents}
- RC-002 {title}: pass
  ...
```

Matched items only, in matcher order. End with one line: `Failed: N, needs-human: N, passed: N.`
