# advisor-guard: an earlier assignment segment changes HOME/TMPDIR/PATH the guard already resolved

Found during the security review of #1170 (advisor-guard allowlist for the output-ladder CLIs). Pre-existing on `main`; #1170 closes it only for trusted-CLI segments.

## Problem

`advisor-guard.py` allows a bare assignment segment (`strip_env_assignments` removes every word, and the segment then counts as allowed). It also resolves `$HOME` and `$TMPDIR` in later words from the hook's own environment. Bash, by contrast, uses the value an earlier segment of the same command assigned. So `HOME=/somewhere; <command using "$HOME/...">` is checked against one path and runs against another, for any command the guard otherwise allows (write-root checks on redirects and scratch file ops included).

Severity: medium as a gate-correctness bug. `ADVISOR_DIRECT=1` already exists as a deliberate one-token bypass, so this does not grant anything a deliberately evasive agent could not already do; it lets a drifting agent's command be judged against the wrong paths.

## Fix options

- Deny a bare assignment segment whose name is already in the hook's environment (`HOME`, `TMPDIR`, `PATH`, `PYTHON*`, ...), or
- Deny any command line that both assigns a variable and later expands the same variable.

## Acceptance

- [ ] `HOME=/tmp/x; echo hi > "$HOME/.claude/x"` and `TMPDIR=/etc; cp a "$TMPDIR/b"` are denied
- [ ] Existing advisor-mode suites pass


Implement this in the current repo. Commit on a feature branch. There is no GitHub access, so do not open a PR.
