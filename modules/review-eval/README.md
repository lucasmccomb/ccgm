# review-eval

Grade a code reviewer against bugs that shipped. The eval set is a list of known-bug changes, each with a one-sentence answer key, plus clean control changes. The score is recall per pipeline stage and the false-positive rate on controls.

One end-to-end number hides where recall is lost. A reviewer can find a bug in its raw findings and drop it in a later stage. Three recall numbers show which stage loses it.

## Pieces

| Piece | What it is |
|-------|------------|
| `ccgm-review-eval` | Deterministic CLI: `build`, `controls`, `run`, `judge`, `score`, `outcomes`, plus `collect`, `support`, `disprove`, `replay`, `propose` for mine-misses. Python standard library only. |
| `skills/review-eval/SKILL.md` | The workflow, and the rules for drafting answer keys. |
| `skills/review-eval/references/judge-prompt.md` | The prompt for the one latent step, judging a finding against a key. |
| `skills/mine-misses/SKILL.md` | Turns reverts, rejected PRs and human review comments into proposed review rules. |
| `skills/mine-misses/references/disprove-prompt.md` | The prompt for each disproof run. |

## Flow

```
keys.json (human-approved)
   |  ccgm-review-eval controls   add size-matched clean merges
   v
   |  ccgm-review-eval build      worktree per example, diff, answers.json, test lock
   v
   |  ccgm-review-eval run        reviewer per example, findings per stage, cost, time
   v
   |  ccgm-review-eval judge      LLM: does this finding locate the bug?
   v
   |  ccgm-review-eval score      recall per stage, control FP rate, cost table
   v
score.json + score.md
```

## Keys file

JSON. YAML is not read, to avoid a dependency.

```json
{
  "repo": "/path/to/repo",
  "examples": [
    {"id": "discount-fraction", "kind": "bug", "split": "tune", "fix": "37a4d63",
     "key": "apply_discount multiplies by the raw percent instead of percent / 100.",
     "files": ["src/cart.py"], "approved": true},
    {"id": "ctl-discount-fraction", "kind": "control", "split": "tune", "commit": "2ef8de7"}
  ]
}
```

| Field | Rule |
|-------|------|
| `id` | Lowercase letters, digits, `.`, `_`, `-`. Unique. |
| `kind` | `bug` or `control`. |
| `split` | `tune` or `test`. Required. |
| `buggy`, `revert`, `fix` | A bug names one. `buggy` is the commit that merged the bug. `revert` is a revert commit; its `This reverts commit` line names the buggy one. `fix` is a fix commit; the buggy commit is the one that wrote most of the lines the fix removed (`git blame` votes, shown in the manifest). |
| `key` | One sentence, at most 400 characters. Describes the wrong behavior, not the fix. |
| `files` | Paths where the bug lives. At least one must appear in the buggy diff. |
| `approved` | Must be `true`. A human sets it. `build` refuses anything else. |
| `commit` | Controls only. |

The reviewer reviews the change `commit^1..commit`. The worktree sits at the buggy commit, so `HEAD` is the change under review.

## Commands

| Command | What it does |
|---------|--------------|
| `build --keys K --out DIR [--no-isolate]` | Writes `DIR/evalset.json`, `DIR/answers.json`, `DIR/examples/<id>/diff.patch`, and one worktree per example in `DIR-worktrees/`. Answer keys live only in `answers.json`. Each example is a fresh two-commit repo (`main` is the base tree, `change` is the head tree) with no inherited history or config, so the reviewer cannot read the fix with `git log --all` and no repo config reaches it. `--no-isolate` makes a git worktree that shares the source repo's history and `.git/config`; use it for trusted repos only. |
| `controls --keys K --ref main --window-days 30 [--write]` | For each bug without a control, picks the unused first-parent commit closest in changed lines that has no later revert or fix within the window. |
| `run --evalset DIR [--split tune] [--reviewer CMD] [--adapter ce-review]` | Runs the reviewer in each worktree, then maps its output to stages. |
| `judge --run RUN [--judge-cmd CMD]` | Sends each candidate finding and its key to the judge. Resumes: judged items are skipped. |
| `score --run RUN [--split all] [--min-severity P2]` | Writes `RUN/score.json` and `RUN/score.md`. Exits 1 while any candidate finding lacks a judgment. |

| `outcomes --repo OWNER/NAME --since DATE [--until DATE] [--git PATH] [--out DIR] [--json]` | Real-world outcomes for PRs in a window. Needs `gh` logged in; `--git` is a local clone (default: cwd) used to find reverts. Prints a table, or JSON with `--json`; `--out` also writes `outcomes.json` and `outcomes.md`. |

Exit codes: 0 ok, 1 a check failed, 2 usage or input error.

### Outcomes

Run `outcomes` before and after a reviewer change and compare the two. It reports:

| Count | Definition |
|-------|------------|
| Merged | PRs merged in the window (`gh pr list`). More than 1000 is an error: narrow the window. |
| Later reverted | A first-parent commit on the checked-out branch, dated on or after `--since`, whose message has `This reverts commit <sha>` naming the PR's merge commit, or whose subject starts with `Revert` and cites `#<number>`. The revert may land after `--until`. The list names each PR and its revert commits. |
| Closed unmerged by someone other than the author | PRs closed without merging, where the last close event's actor differs from the PR author. A closed PR with no close event is counted separately, not as a rejection. |

A revert whose message names neither the merge SHA nor the PR number is missed.

### Control selection

A candidate qualifies when its window is fully observed (its date plus the window is not after the newest commit), no commit in the window names it in a `This reverts commit` line, none mentions its short SHA or PR number in a fix or revert message, and no fix or revert commit in the window touches one of its files. A fix or revert commit is never a control. This is a heuristic on commit messages: a bug fixed under a message with no "fix" word counts as clean.

### The test split is fixed

`build` hashes the test-split examples (id, commit, key, files). Once an eval set has test examples, a later `build` whose hash differs exits 1. Tune examples can change. Run `controls` before the first `build`, because a new test control changes the hash. To change the test split, build into a new directory.

## Reviewer command and stages

`--reviewer` is a command template. Fields: `{worktree}`, `{base}`, `{head}`, `{id}`, `{out}`, `{diff}`. The command runs with the worktree as its working directory. The default runs ce-review headless:

```
claude -p "/ce-review mode:headless base:{base} head:{head}" --output-format json --setting-sources user --strict-mcp-config --permission-mode dontAsk --allowedTools "Read,Grep,Glob,Agent,Task,Skill,Edit(.context/**),Bash(git diff:*),Bash(git log:*),Bash(git show:*),Bash(git rev-parse:*),Bash(git blame:*)" --disallowedTools "Bash(git config:*),Bash(git -c:*),Bash(git --exec-path:*),Bash(git --config-env:*),Bash(git * --output*),Bash(git * --ext-diff*),Bash(git * --textconv*),Bash(git * --no-index*)"
```

The worktree holds code under evaluation, which may carry its own `.claude` settings, hooks and MCP servers. The default loads only user settings (`--setting-sources user`), skips all MCP servers, denies any tool outside the allow list (`dontAsk`), and limits file writes to the `.context` artifact directory. The path rule is `Edit(.context/**)`: in `claude` 2.1.325 it covers the Write tool, while `Write(.context/**)` denied every write.

Git is limited to `diff`, `log`, `show`, `rev-parse` and `blame`. A bare `git *` rule would let the reviewer run commands through `git -c core.pager=...`, `git -c alias.x='!cmd'`, `--exec-path` or `git config`. Probing `claude` 2.1.325 showed the prefix rules already refuse `git -c` and `--exec-path`, but `git config core.pager '!cmd'` ran and wrote the repo config, so the deny list names those forms. It also denies `--output` (writes any path), `--ext-diff` and `--textconv` (run configured programs) and `--no-index` (reads outside the repo) in any position on any git command. Probe, with the final flags: `git diff --output=PATH main change`, `git diff main change --output=PATH`, `git log -p --output=PATH`, `git show --ext-diff main`, `git show main --textconv`, `git diff --no-index a b`, `git -c core.pager=cat diff` and `git config core.pager '!id'` were all denied and no output file appeared; `git diff --stat main change` and `git log --oneline` ran. The runner also starts the reviewer, and its own `git reset` and `git clean`, with `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null` and `GIT_PAGER=cat`, so no system or user git config applies. Both also set `core.hooksPath=/dev/null` and `core.fsmonitor=false`, and every git call the runner makes carries the same two settings plus `core.protectNTFS` and `core.protectHFS`. The reviewer gets them through `GIT_CONFIG_COUNT` entries, which override the repo's own config. A hook or fsmonitor program in the source repo never runs, including the `post-checkout` hook of `git worktree add` under `--no-isolate`.

The isolated repo is filled by object, not by tar. `build` commits the base and head trees with `commit-tree` (borrowing the source objects through a temporary alternates file), repacks so the new repo owns them, drops the link, and runs `git reset --hard`. Git's own path checks then apply: a tree entry named `.git` in any letter case, or a write through a symlink, is refused. The new repo has no hooks directory.

Before each reviewer run, the runner checks `.context`. If the change tracks `.context` or anything under it, or `.context` is a symlink or not a directory, the run stops with exit 1 and the reviewer never starts. Otherwise the runner creates `.context` as a real empty directory, so `Edit(.context/**)` cannot write outside the worktree.

A hostile `.git/config` can run commands (for example `core.fsmonitor`, or `diff.external` with `git show --ext-diff`). The default `build` makes a fresh repo with no inherited config, which closes this for the reviewer. With `--no-isolate` the source repo's config applies again, so use that flag for trusted repos only. Run untrusted eval sets in a sandbox (container or VM) regardless.

`run --unsafe-bypass` swaps in `--permission-mode bypassPermissions` for the default command. Use it only inside a container or VM that holds nothing you need. It cannot modify a custom `--reviewer`; put the flags you want in that command.

Cost and reviewer time come from the `total_cost_usd` and `duration_ms` fields of `claude -p --output-format json`. A reviewer that prints no such JSON gets `null` cost; wall time is always recorded.

### Stage mapping

| Stage | Meaning | `ce-review` adapter source |
|-------|---------|----------------------------|
| `raw` | Every finding the reviewers produced, before merge, dedupe and the confidence gate | Union of `.context/ce-review/reviewers/*/*.json` in the worktree |
| `verified` | Findings that survived a verification pass | Envelope findings whose `verified` field is `true`. Unavailable when the envelope has no `verified` field on any finding |
| `final` | The output the user receives | Envelope `findings` plus `adversarial`, from the newest `.context/ce-review/*.json` |

ce-review has no separate verification pass at the time of writing, so `verified` reports as unavailable for it. A stage shows `n/a` in the table, never `0%`. When ce-review adds a per-finding `verified` field, the mapping picks it up with no code change.

`--adapter files` is for any other reviewer. The command writes `{out}/raw.json`, `{out}/verified.json` and `{out}/final.json`, any subset. Each file is an array of findings, or `{"findings": [...]}`. A finding has `file`, and optionally `line`, `severity` (P0 to P3), `title`, `detail`.

A run that exits non-zero or times out marks all its stages `failed`. Failed bug examples count as misses in recall. Failed controls are left out of the false-positive rate. Both are listed under the table.

## What counts as a match

A finding counts only when both hold:

1. Its file overlaps a key file (path equality or a path-suffix match).
2. The judge answers `match` for the finding against the one-sentence key. `references/judge-prompt.md` holds the prompt. Same file alone is not a match.

Judging is the only latent step. Judgments are stored in `RUN/judgments.json` with the judge's one-line reason, so a human can audit them. A judge that returns no parseable verdict records `error` and `score` treats the finding as unjudged. Prompts fill every `{{SLOT}}` in one pass, wrap the answer key, finding, rule and diffs in tags that carry a random per-run code (`<diff-CODE ...>`), and read the verdict as the last top-level JSON object in the output, so text planted in a diff or finding cannot expand a slot, close its block or supply the verdict.

## Metrics

| Metric | Definition |
|--------|------------|
| Recall, per stage | Bug examples with at least one matching finding at that stage, divided by bug examples where the stage is available |
| Control FP rate, per stage | Control examples with at least one finding at that stage, divided by controls that ran. `--min-severity` drops weaker findings first |
| Mean findings per control | Average finding count per control |
| Cost and time | Per kind: example count, mean and total seconds, mean and total USD |

## Mine misses

`/mine-misses` turns reverts and human review comments into proposed rules. It reuses this CLI: `outcomes` finds the reverts and rejections, and `build`, `run` and `judge` are the replay harness. Working files live in one directory, `--work W`.

| Command | What it does | Reads, writes |
|---------|--------------|---------------|
| `collect --repo O/N --since DATE [--until DATE] [--git PATH] --work W` | Reverted PRs, rejected PRs and human inline review comments (bots dropped, window by creation date) with the PRs they cite. Keeps only comments whose `author_association` is OWNER, MEMBER or COLLABORATOR (a missing value counts as outside) and records the number dropped; `--include-outside-comments` keeps the rest. Comment text is untrusted either way. Needs `gh` logged in. | writes `candidates.json` |
| `support --work W [--min-prs 2]` | Keeps patterns that cite 2 or more distinct PRs from `candidates.json` and have a usable trigger (a path glob, or a compiling `added` or `removed` regex, for `checklist`; one `review_line` for `review-md`). Marks `incident_prs`, the cited PRs that were reverted or rejected. | reads `patterns.json`; writes `supported.json` |
| `disprove --work W [--repo-path PATH] [--cmd CMD]` | Fetches evidence with `gh pr diff`: the diffs of the cited PRs, and up to 10 recent clean merged PRs (not in `candidates.json`) whose diffs touch the pattern's `paths` globs (any PR when there are none), at most 30 diffs fetched. Each diff is cut at 20000 bytes with a note. It embeds them in the prompt (`skills/mine-misses/references/disprove-prompt.md`) and runs 3 independent processes per pattern; the default is `claude -p --tools ""`, so the disprover has no tools. An unreadable cited diff stops the command before any model call. Keeps a pattern if at most 1 of 3 disproves it. An unparseable verdict counts against it. Resumes: stored verdicts are not re-run. | writes `disprove.json`, `survivors.json` |
| `replay --work W --runs R1 R2 R3 [--stage final] [--small-lines 200] [--min-found 2]` | Per bug example (id `pr-<number>`): found by 2 or more of 3 judged runs is `detectable`; otherwise `gap` on a diff under 200 changed lines, `missed_large` above. A failed run did not find it. Exits 1 if any run has unjudged findings. | writes `replay.json` |
| `propose --work W` | One proposal file per surviving rule: the text for `REVIEW.md` or a reliability-checklist item (`RC-NEW`, trigger, check, incidents), the evidence, and PR steps. Drops a rule whose incidents are all detectable or all large-diff misses. A rule with no incident PR skips replay. Errors if an incident PR was never replayed. `title`, `check`, `trigger.note`, each trigger entry and `review_line` must be one line (as `str.splitlines()` sees it) without backticks, checked in `support` and again here; each rendered checklist item is parsed back with the checklist format's regexes and must give the same fields, or the command errors. | reads `survivors.json`, `replay.json`; writes `proposals/` |

Pattern format, in `patterns.json`:

```json
{"patterns": [{"id": "unbounded-retry", "title": "Retry loop has no attempt cap", "target": "checklist",
  "prs": [1, 2], "trigger": {"paths": ["src/**"], "added": ["while True"]},
  "check": "Does every retry loop stop after a fixed count or deadline? Name the cap."}]}
```

The checklist item matches the reliability-checklist format (`## RC-NNN: title`, then Trigger, Check, Incidents). The tool never writes to a target repo. A human adds each proposal by PR.

## Limits

- The worktree is not a sandbox. A reviewer can read `../` paths. Keep the eval directory out of the reviewer's reach if that matters; the judge, not the reviewer, sees the keys.
- Controls are clean by commit-message heuristic. A hidden bug in a control shows up as a false positive.
- A full run on a real repo is not part of this module's tests. The tests cover the builder, controls, adapters and scorer math on fixtures.

## Residual risk

The allow and deny lists are best-effort. The run executes model-driven tools over repo content, and the CLI's Bash matching was looser than prefix matching in probing. Untrusted repos belong in a sandbox. For your own repos, the isolated example repos that `build` makes by default are the boundary.
