#!/usr/bin/env bash
# Tests for tools/run/recover.sh <N> (Epic 28, finding adrev-001, plan section 9.3).
#
# Contract these tests pin:
#   sh tools/run/recover.sh <N>
#   - copies ${CCGM_HOME:-$HOME/.claude}/run-backups/pre-wave-<N>/settings.json
#     back to $HOME/.claude/settings.json
#   - resets the canonical clone ($CCGM_CANONICAL_DIR, default
#     $HOME/code/ccgm) to the tag pre-wave-<N>
#   - plain POSIX sh: runs with PATH=/bin:/usr/bin and nothing else in the
#     environment but HOME and CCGM_CANONICAL_DIR; imports no CCGM code
#   - a missing backup or tag, or a missing <N>, exits non-zero and leaves
#     settings untouched
#
# The backup and tag are made by hand here, so this test does not depend on
# wave-gate.sh.
#
# Run: bash tools/run/tests/test_recover.sh

set -u
# shellcheck source=fixture.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fixture.sh"
RECOVER="$FX_REPO_ROOT/tools/run/recover.sh"

echo "=== recover.sh tests ==="

if [ -f "$RECOVER" ]; then pass "tools/run/recover.sh exists"; else fail "tools/run/recover.sh exists"; fi

# --- Static: POSIX sh, no CCGM import -------------------------------------------
if [ -f "$RECOVER" ]; then
  if head -1 "$RECOVER" | grep -qE '^#! ?/bin/sh([[:space:]]|$)'; then pass "shebang is #!/bin/sh"; else fail "shebang is #!/bin/sh (got: $(head -1 "$RECOVER"))"; fi
  if sh -n "$RECOVER" 2>/dev/null; then pass "parses with sh -n"; else fail "parses with sh -n"; fi
  if grep -vE '^[[:space:]]*#' "$RECOVER" | grep -qE '(^|[;&|[:space:]])(source|\.)[[:space:]]|python|node |lib/|modules/|\.ccgm\.env'; then
    fail "imports no CCGM code (found source, python, lib/, modules/ or .ccgm.env)"
  else
    pass "imports no CCGM code"
  fi
fi

# --- Restore with a bare PATH ---------------------------------------------------
fx_setup
fx_canonical
mkdir -p "$HOME/.claude/run-backups/pre-wave-1"
cp "$HOME/.claude/settings.json" "$HOME/.claude/run-backups/pre-wave-1/settings.json"
git -C "$CCGM_CANONICAL_DIR" tag pre-wave-1
fx_advance_origin
git -C "$CCGM_CANONICAL_DIR" pull -q --ff-only origin main
if [ "$(git -C "$CCGM_CANONICAL_DIR" rev-parse HEAD)" = "$NEW_HEAD" ]; then pass "fixture: clone moved past pre-wave-1"; else fail "fixture: clone moved past pre-wave-1"; fi

printf '{ "hooks": { broken json\n' > "$HOME/.claude/settings.json"
if python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$HOME/.claude/settings.json" 2>/dev/null; then
  fail "fixture: settings are broken"
else
  pass "fixture: settings are broken"
fi

env -i HOME="$HOME" PATH=/bin:/usr/bin CCGM_CANONICAL_DIR="$CCGM_CANONICAL_DIR" \
  sh "$RECOVER" 1 > "$FX/recover.out" 2>&1; rc=$?
if [ "$rc" -eq 0 ]; then pass "recover.sh 1 exits 0 with PATH=/bin:/usr/bin"; else fail "recover.sh 1 exits 0 with PATH=/bin:/usr/bin (rc=$rc)"; tail -10 "$FX/recover.out"; fi
if cmp -s "$HOME/.claude/settings.json" "$HOME/.claude/run-backups/pre-wave-1/settings.json"; then pass "settings restored from the pre-wave-1 backup"; else fail "settings restored from the pre-wave-1 backup"; fi
head_now="$(git -C "$CCGM_CANONICAL_DIR" rev-parse HEAD)"
if [ "$head_now" = "$OLD_HEAD" ]; then pass "canonical clone reset to pre-wave-1"; else fail "canonical clone reset to pre-wave-1 (head $head_now, want $OLD_HEAD)"; fi
if [ -z "$(git -C "$CCGM_CANONICAL_DIR" status --porcelain)" ]; then pass "canonical clone working tree is clean"; else fail "canonical clone working tree is clean"; fi

# --- Missing backup or argument -------------------------------------------------
printf '{"fixture": "current settings"}\n' > "$HOME/.claude/settings.json"
cp "$HOME/.claude/settings.json" "$FX/settings.current"
head_before="$(git -C "$CCGM_CANONICAL_DIR" rev-parse HEAD)"
env -i HOME="$HOME" PATH=/bin:/usr/bin CCGM_CANONICAL_DIR="$CCGM_CANONICAL_DIR" \
  sh "$RECOVER" 9 > "$FX/recover9.out" 2>&1; rc=$?
if [ "$rc" -ne 0 ]; then pass "recover.sh 9 with no backup exits non-zero"; else fail "recover.sh 9 with no backup exits non-zero (rc=0)"; fi
if cmp -s "$HOME/.claude/settings.json" "$FX/settings.current"; then pass "settings untouched when the backup is missing"; else fail "settings untouched when the backup is missing"; fi
if [ "$(git -C "$CCGM_CANONICAL_DIR" rev-parse HEAD)" = "$head_before" ]; then pass "clone untouched when the backup is missing"; else fail "clone untouched when the backup is missing"; fi

env -i HOME="$HOME" PATH=/bin:/usr/bin CCGM_CANONICAL_DIR="$CCGM_CANONICAL_DIR" \
  sh "$RECOVER" > "$FX/recover-noarg.out" 2>&1; rc=$?
if [ "$rc" -ne 0 ]; then pass "recover.sh with no wave number exits non-zero"; else fail "recover.sh with no wave number exits non-zero (rc=0)"; fi

finish
