Try to disprove a candidate review rule. The current directory is the repo it came from. Do not edit files.

The candidate rule, as JSON. `prs` are the PRs that showed the miss (reverted, rejected, or human review comments). `trigger` is what a reviewer would match on in a diff (`paths` globs, `added` and `removed` regexes), or `review_line` is a focus line for a reviewer.

{{PATTERN}}

A rule is disproved if either holds:

1. Counterexample. Find at least 2 merged PRs, other than those in `prs`, whose diff matches the trigger (or the situation `review_line` describes) and which were clean: not reverted, no later fix PR for the same code, no review comment raising this concern. Search with `git log`, `git show`, `gh pr list --state merged` and `gh pr diff`. Cite PR numbers. One counterexample is not enough; the rule may be right with one exception.
2. Not diff-identifiable. Read the diffs of the PRs in `prs` (`gh pr diff N`). If the trigger would not fire on them, or a reviewer could not see the problem from the diff alone (it depends on runtime data, other repos, or history outside the diff), argue it with the PR numbers and what the diff lacks.

Do not rely on how plausible the rule sounds. Check the history. If you find neither, the rule is not disproved.

End your answer with one line of JSON and nothing after it. The line has exactly these keys, no braces inside the strings:

{"disproved": true or false, "reason": "one sentence with PR numbers"}
