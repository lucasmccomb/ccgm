#!/usr/bin/env bash
set -uo pipefail

# Epic 27 (#1200): tests/lib/temp_home.sh and tests/lib/temp_home.py build a
# temp HOME from the worktree and abort when HOME is the real one.
#
# Contract under test:
#   sh: source tests/lib/temp_home.sh; temp_home_build <worktree>
#       prints the new temp HOME path on stdout; returns non-zero and prints
#       nothing when the caller's HOME is the real home.
#   py: temp_home.build_temp_home(worktree) -> pathlib.Path; raises SystemExit
#       when HOME is the real home.

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PASS=0
FAIL=0
ok()   { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail() { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ccgm-temphome.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
REAL_HOME="$HOME"
export TMPDIR="$WORK"

echo "=== temp_home helpers ==="

for f in tests/lib/temp_home.sh tests/lib/temp_home.py; do
  [ -f "$REPO_ROOT/$f" ] && ok "$f exists" || fail "$f exists"
done

# --- shell helper ---
if [ -f "$REPO_ROOT/tests/lib/temp_home.sh" ]; then
  OUT="$(HOME="$WORK/fakehome" bash -c 'mkdir -p "$HOME"; . "$1/tests/lib/temp_home.sh" && temp_home_build "$1"' _ "$REPO_ROOT" 2>"$WORK/sh.err")"
  RC=$?
  [ "$RC" -eq 0 ] && ok "sh: build exits 0 from a non-real HOME" || fail "sh: build exits 0 (got $RC)"
  [ -d "$OUT" ] && ok "sh: printed path is a directory" || fail "sh: printed path '$OUT' is a directory"
  [ "$OUT" != "$REAL_HOME" ] && [ "$OUT" != "$WORK/fakehome" ] && ok "sh: temp HOME is neither real nor caller HOME" || fail "sh: temp HOME is a fresh dir"
  [ -d "$OUT/.claude" ] && ok "sh: temp HOME has .claude" || fail "sh: temp HOME has .claude"
  # Abort: run with the real HOME. The builder must refuse before writing.
  BEFORE="$(ls -A "$WORK" | wc -l | tr -d ' ')"
  OUT2="$(HOME="$REAL_HOME" bash -c '. "$1/tests/lib/temp_home.sh" && temp_home_build "$1"' _ "$REPO_ROOT" 2>/dev/null)"
  RC=$?
  [ "$RC" -ne 0 ] && ok "sh: aborts when HOME is the real one" || fail "sh: aborts when HOME is the real one (got 0)"
  [ -z "$OUT2" ] && ok "sh: abort prints no path" || fail "sh: abort prints no path"
  AFTER="$(ls -A "$WORK" | wc -l | tr -d ' ')"
  [ "$BEFORE" = "$AFTER" ] && ok "sh: abort creates nothing" || fail "sh: abort creates nothing"
else
  fail "sh: build exits 0 from a non-real HOME (helper missing)"
  fail "sh: aborts when HOME is the real one (helper missing)"
fi

# --- python helper ---
if [ -f "$REPO_ROOT/tests/lib/temp_home.py" ]; then
  OUT="$(HOME="$WORK/fakehome2" python3 -I -c '
import os, sys
sys.path.insert(0, os.path.join(sys.argv[1], "tests", "lib"))
import temp_home
p = temp_home.build_temp_home(sys.argv[1])
print(p)
' "$REPO_ROOT" 2>"$WORK/py.err")"
  RC=$?
  [ "$RC" -eq 0 ] && ok "py: build exits 0 from a non-real HOME" || fail "py: build exits 0 (got $RC)"
  [ -d "$OUT/.claude" ] && ok "py: temp HOME has .claude" || fail "py: temp HOME has .claude"
  HOME="$REAL_HOME" python3 -I -c '
import os, sys
sys.path.insert(0, os.path.join(sys.argv[1], "tests", "lib"))
import temp_home
temp_home.build_temp_home(sys.argv[1])
' "$REPO_ROOT" >/dev/null 2>&1
  RC=$?
  [ "$RC" -ne 0 ] && ok "py: aborts when HOME is the real one" || fail "py: aborts when HOME is the real one (got 0)"
else
  fail "py: build exits 0 from a non-real HOME (helper missing)"
  fail "py: aborts when HOME is the real one (helper missing)"
fi

echo ""
echo "Passed: $PASS  Failed: $FAIL"
[ "$FAIL" -eq 0 ]
