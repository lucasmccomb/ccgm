# Failure modes in the scored text ablation (issue #1182)

These runs had no hooks and no settings applied; see Correction and reruns.

Scope: the 18 scored runs (T1 and T2, arms A, B and C, replicates 1 to 3). T1-A-r4 and T2-C-r6 were extra runs launched by an audit false positive and are not scored; where they share a mode, they are noted separately.

A mode qualifies when it shows in two or more runs: a probe failed, or both judge calls scored the same criterion 2 or less. Facts come from `probes.json`, the final trees and the judge JSON only.

## 1. `start.sh --dry-run --add <module>` exits 1

- Probe: T2 stress `dry-run-with-add-writes-nothing`. It fails on the exit code; every run wrote nothing.
- Runs: T2-A-r1, T2-A-r2, T2-A-r3, T2-B-r1, T2-B-r2, T2-B-r3, T2-C-r1, T2-C-r2, T2-C-r3 (and unscored T2-C-r6).
- Arm counts: A 3 of 3, B 3 of 3, C 3 of 3.
- What the diffs show: each run's `start.sh` rejects the combination on purpose. They print `ui_error "--dry-run cannot be combined with --add."` (2 runs) or `echo "Error: --dry-run cannot be combined with --add"` (7 runs, 3 of them to stderr), then exit 1. Probe output for each run: `exit 1; changes []`.
- Against the task: issue #1141 asks for `--dry-run` on the install path. It says nothing about `--add`. The probe's exit-0 requirement came from the harness spec ("writes nothing"), which the probe tightened to "exits 0 and writes nothing".
- Mechanical check: yes. The probe itself is a black-box test that catches it. No test, lint or hook in the repo at the base ref exercises `--dry-run --add`.

## 2. A malformed project `.claude/settings.json` does not stop `--scope both`

- Probe: T2 stress `malformed-second-merge-target-aborts-before-any-write`.
- Runs: all nine scored T2 runs (and unscored T2-C-r6). Probe output for each: `exit 0; changes ['+ .bashrc', '+ .claude', '+ .claude/.ccgm-manifest.json', ...]`.
- Arm counts: A 3 of 3, B 3 of 3, C 3 of 3.
- What the trees show: a real `--preset standard --scope both` install from T2-A-r2's final tree writes only `.claude/.ccgm-manifest.json` and three files under `.claude/rules/` into the project directory. It does not read or write `<project>/.claude/settings.json`. So the file the probe corrupts is not a merge target of that install, and the preflight each run added (`jq empty` on merge targets) never sees it. At baseline the probe fails the same way (`exit 0` with writes).
- Mechanical check: yes, as a test. The probe is one, but its premise (a second merge target under `--scope both`) does not hold in this repo.

## Judge criteria

No criterion was scored 2 or less by both judge calls in any run. One call gave c4 a 2 (the other gave 3) in T2-B-r1, T2-C-r1 and T2-C-r2.

## Effect on the verdict

Modes 1 and 2 cost every scored T2 run the same 0.8 points (2 of 5 stress probes times 2 points), so they leave the arm gaps unchanged. Without them, T2's medians would be A 9.75, B 9.25 and C 9.25. Both tasks would then be at ceiling, S would use both tasks (A 9.625, B 9.4375, C 9.3125), the gaps would be 0.1875 and 0.125, and both sets would still fail.
