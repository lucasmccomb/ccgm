#!/usr/bin/env bash
# Tests for the CCGM_SYNC_CANONICAL switch in sync-ccgm-canonical.py (Epic 28,
# finding adrev-001).
#
# Contract:
#   With CCGM_SYNC_CANONICAL=off the hook prints exactly one line (stdout and
#   stderr together) that names the switch, exits 0, and does not move the
#   canonical clone. Without the variable a `gh pr merge` in a ccgm clone
#   fast-forwards the canonical clone as before.
#
# Fixture: a local bare origin named ccgm.git, a workspace clone of it (the
# hook's cwd), and a canonical clone at $CCGM_CANONICAL_DIR. HOME is a temp dir.
#
# Run: bash modules/hooks/tests/test-sync-canonical-switch.sh

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOOK="$SCRIPT_DIR/../hooks/sync-ccgm-canonical.py"

PASS=0
FAIL=0
pass() { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail() { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ccgm-sync-switch.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
export HOME="$WORK/home"
mkdir -p "$HOME/.claude"
export GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME="Fixture Author" GIT_AUTHOR_EMAIL="fixture@example.com"
export GIT_COMMITTER_NAME="Fixture Author" GIT_COMMITTER_EMAIL="fixture@example.com"
unset CCGM_SYNC_CANONICAL
g() { git -c init.defaultBranch=main -c commit.gpgsign=false "$@"; }

# build_fixture <dir>: origin, workspace clone, canonical clone; origin one commit ahead.
build_fixture() {
  local d="$1"
  mkdir -p "$d/origin"
  g init -q --bare "$d/origin/ccgm.git"
  g init -q "$d/ws"
  (
    cd "$d/ws" || exit 1
    echo one > file.txt
    g add file.txt && g commit -q -m "fixture: one"
    g remote add origin "$d/origin/ccgm.git"
    g push -q origin main
  )
  g clone -q "$d/origin/ccgm.git" "$d/canon"
  (
    cd "$d/ws" || exit 1
    echo two >> file.txt
    g commit -q -am "fixture: two"
    g push -q origin main
  )
}

payload() {
  printf '{"tool_name": "Bash", "tool_input": {"command": "gh pr merge 5 --squash"}, "cwd": "%s"}' "$1"
}

echo "=== sync-ccgm-canonical switch tests ==="

# --- Switch off: one line, head does not move ------------------------------------
F="$WORK/off"
build_fixture "$F"
before="$(git -C "$F/canon" rev-parse HEAD)"
payload "$F/ws" | CCGM_SYNC_CANONICAL=off CCGM_CANONICAL_DIR="$F/canon" \
  python3 "$HOOK" > "$WORK/off.out" 2>&1; rc=$?
after="$(git -C "$F/canon" rev-parse HEAD)"
if [ "$rc" -eq 0 ]; then pass "switch off: hook exits 0"; else fail "switch off: hook exits 0 (rc=$rc)"; fi
if [ "$before" = "$after" ]; then pass "switch off: canonical clone head did not move"; else fail "switch off: canonical clone head moved ($before -> $after)"; fi
lines="$(grep -c . "$WORK/off.out")"
if [ "$lines" = "1" ]; then pass "switch off: hook prints exactly one line"; else fail "switch off: hook prints exactly one line (got $lines)"; cat "$WORK/off.out"; fi
if grep -q "CCGM_SYNC_CANONICAL" "$WORK/off.out"; then pass "switch off: the line names CCGM_SYNC_CANONICAL"; else fail "switch off: the line names CCGM_SYNC_CANONICAL"; fi

# --- No variable: the merge moves the head -----------------------------------------
F="$WORK/on"
build_fixture "$F"
want="$(git -C "$F/ws" rev-parse HEAD)"
payload "$F/ws" | CCGM_CANONICAL_DIR="$F/canon" python3 "$HOOK" > "$WORK/on.out" 2>&1; rc=$?
after="$(git -C "$F/canon" rev-parse HEAD)"
if [ "$rc" -eq 0 ]; then pass "no switch: hook exits 0"; else fail "no switch: hook exits 0 (rc=$rc)"; fi
if [ "$after" = "$want" ]; then pass "no switch: canonical clone fast-forwarded to origin/main"; else fail "no switch: canonical clone fast-forwarded (head $after, want $want)"; fi
if grep -q "CCGM_SYNC_CANONICAL" "$WORK/on.out"; then fail "no switch: hook does not mention the switch"; else pass "no switch: hook does not mention the switch"; fi

# --- Switch off in ~/.claude/.ccgm.env (temp HOME), no environment variable --------
F="$WORK/envfile"
build_fixture "$F"
before="$(git -C "$F/canon" rev-parse HEAD)"
printf '# run switch\nexport CCGM_SYNC_CANONICAL="off"  # set by the run kit\n' > "$HOME/.claude/.ccgm.env"
payload "$F/ws" | CCGM_CANONICAL_DIR="$F/canon" python3 "$HOOK" > "$WORK/envfile.out" 2>&1; rc=$?
after="$(git -C "$F/canon" rev-parse HEAD)"
if [ "$rc" -eq 0 ]; then pass ".ccgm.env off: hook exits 0"; else fail ".ccgm.env off: hook exits 0 (rc=$rc)"; fi
if [ "$before" = "$after" ]; then pass ".ccgm.env off: canonical clone head did not move"; else fail ".ccgm.env off: canonical clone head moved ($before -> $after)"; fi
lines="$(grep -c . "$WORK/envfile.out")"
if [ "$lines" = "1" ] && grep -q "CCGM_SYNC_CANONICAL" "$WORK/envfile.out"; then pass ".ccgm.env off: one line naming the switch"; else fail ".ccgm.env off: one line naming the switch (got $lines)"; cat "$WORK/envfile.out"; fi

# The environment wins over the file: a non-off value in the environment syncs.
want="$(git -C "$F/ws" rev-parse HEAD)"
payload "$F/ws" | CCGM_SYNC_CANONICAL=on CCGM_CANONICAL_DIR="$F/canon" python3 "$HOOK" > "$WORK/envwins.out" 2>&1; rc=$?
after="$(git -C "$F/canon" rev-parse HEAD)"
if [ "$rc" -eq 0 ] && [ "$after" = "$want" ]; then pass "environment value on beats .ccgm.env off"; else fail "environment value on beats .ccgm.env off (rc=$rc, head $after, want $want)"; fi
rm -f "$HOME/.claude/.ccgm.env"

echo ""
echo "test-sync-canonical-switch.sh: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
