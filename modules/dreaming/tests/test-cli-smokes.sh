#!/usr/bin/env bash
set -uo pipefail

# The three dreaming commands the old CI workflows ran as named steps. Nothing
# else calls them: the transcript miner self-check, the disabled-mode offline
# chain smoke, and the offline eval harness. Temp HOME and temp state dirs, so
# an offline run never writes a live ~/.claude/dreaming (#1098).

REPO_ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
FIXTURES="modules/dreaming/tests/fixtures/offline-responses"
PASS=0; FAIL=0

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ccgm-dream-smokes.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
export HOME="$WORK/home"
mkdir -p "$HOME"
export GIT_AUTHOR_NAME="${GIT_AUTHOR_NAME:-CCGM CI}" GIT_AUTHOR_EMAIL="${GIT_AUTHOR_EMAIL:-ci@ccgm.invalid}"
export GIT_COMMITTER_NAME="${GIT_COMMITTER_NAME:-CCGM CI}" GIT_COMMITTER_EMAIL="${GIT_COMMITTER_EMAIL:-ci@ccgm.invalid}"
cd "$REPO_ROOT" || exit 1

run() { # label command...
  local label="$1"; shift
  if "$@" >"$WORK/out" 2>&1; then
    PASS=$((PASS + 1)); echo "  PASS: $label"
  else
    FAIL=$((FAIL + 1)); echo "  FAIL: $label"; sed 's/^/    | /' "$WORK/out"
  fi
}

echo "=== dreaming CLI smokes ==="

run "transcript_miner.py --self-check" \
  python3 modules/dreaming/lib/transcript_miner.py --self-check

run "dream-daily.sh --offline (disabled-mode smoke)" \
  env CCGM_DREAMING_DIR="$(mktemp -d "$WORK/dream.XXXXXX")" CCGM_LEARNINGS_DIR="$(mktemp -d "$WORK/learn.XXXXXX")" \
    bash modules/dreaming/bin/dream-daily.sh --offline "$FIXTURES" --force-day 2026-01-02

run "dream-eval.sh --offline" \
  env CCGM_DREAMING_DIR="$(mktemp -d "$WORK/dream.XXXXXX")" CCGM_LEARNINGS_DIR="$(mktemp -d "$WORK/learn.XXXXXX")" \
    bash modules/dreaming/bin/dream-eval.sh --offline "$FIXTURES"

echo ""
echo "Passed: $PASS  Failed: $FAIL"
[ "$FAIL" -eq 0 ]
