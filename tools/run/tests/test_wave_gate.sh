#!/usr/bin/env bash
# Tests for tools/run/wave-gate.sh <N> (Epic 28, finding adrev-001).
#
# Contract these tests pin:
#   bash tools/run/wave-gate.sh <N>
#   - copies $HOME/.claude/settings.json to
#     ${CCGM_HOME:-$HOME/.claude}/run-backups/pre-wave-<N>/settings.json
#   - tags the canonical clone's current HEAD pre-wave-<N>
#     (clone: $CCGM_CANONICAL_DIR, default $HOME/code/ccgm)
#   - fast-forwards the clone to origin/main; a clone that cannot
#     fast-forward stops the gate with a non-zero exit before update.sh runs
#   - runs update.sh with its prune option, after the fast-forward
#   - runs ccgm-doctor check-resolvable, then checks, after update.sh; a
#     failing check-resolvable fails the gate and checks does not run
#
# update.sh and ccgm-doctor are stubs (on PATH, in the fixture clone and in
# $HOME/.claude/bin) that log each run to $STUB_LOG.
#
# Run: bash tools/run/tests/test_wave_gate.sh

set -u
# shellcheck source=fixture.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fixture.sh"
GATE="$FX_REPO_ROOT/tools/run/wave-gate.sh"

echo "=== wave-gate.sh tests ==="

if [ -f "$GATE" ]; then pass "tools/run/wave-gate.sh exists"; else fail "tools/run/wave-gate.sh exists"; fi

# --- Happy path ----------------------------------------------------------------
fx_setup
fx_canonical
fx_advance_origin
cp "$HOME/.claude/settings.json" "$FX/settings.orig"

bash "$GATE" 1 > "$FX/gate.out" 2>&1; rc=$?
if [ "$rc" -eq 0 ]; then pass "wave-gate.sh 1 exits 0"; else fail "wave-gate.sh 1 exits 0 (rc=$rc)"; tail -10 "$FX/gate.out"; fi

BACKUP="$HOME/.claude/run-backups/pre-wave-1/settings.json"
if [ -f "$BACKUP" ] && cmp -s "$BACKUP" "$FX/settings.orig"; then
  pass "settings backed up to run-backups/pre-wave-1/settings.json"
else
  fail "settings backed up to run-backups/pre-wave-1/settings.json"
fi

tag_sha="$(git -C "$CCGM_CANONICAL_DIR" rev-parse -q --verify 'refs/tags/pre-wave-1^{commit}' 2>/dev/null)"
if [ "$tag_sha" = "$OLD_HEAD" ]; then pass "tag pre-wave-1 points at the clone's old head"; else fail "tag pre-wave-1 points at the old head (got '${tag_sha}', want $OLD_HEAD)"; fi

head_now="$(git -C "$CCGM_CANONICAL_DIR" rev-parse HEAD)"
if [ "$head_now" = "$NEW_HEAD" ]; then pass "canonical clone fast-forwarded to origin/main"; else fail "canonical clone fast-forwarded to origin/main (head $head_now, want $NEW_HEAD)"; fi

update_line="$(grep -n '^update.sh ' "$STUB_LOG" | head -1)"
if [ -n "$update_line" ]; then pass "update.sh ran"; else fail "update.sh ran (stub log empty for update.sh)"; fi
if printf '%s' "$update_line" | grep -qi 'prune'; then pass "update.sh ran with prune"; else fail "update.sh ran with prune (line: ${update_line})"; fi
if printf '%s' "$update_line" | grep -q "head=$NEW_HEAD"; then pass "update.sh ran after the fast-forward"; else fail "update.sh ran after the fast-forward (line: ${update_line})"; fi

doctor_line="$(grep -n '^ccgm-doctor ' "$STUB_LOG" | head -1)"
if [ -n "$doctor_line" ]; then pass "ccgm-doctor ran"; else fail "ccgm-doctor ran"; fi
if grep -q '^ccgm-doctor args=check-resolvable ' "$STUB_LOG"; then pass "ccgm-doctor check-resolvable ran"; else fail "ccgm-doctor check-resolvable ran"; fi
u_n="${update_line%%:*}"; d_n="${doctor_line%%:*}"
if [ -n "$u_n" ] && [ -n "$d_n" ] && [ "$d_n" -gt "$u_n" ]; then pass "ccgm-doctor ran after update.sh"; else fail "ccgm-doctor ran after update.sh"; fi

if cmp -s "$HOME/.claude/settings.json" "$FX/settings.orig"; then pass "live settings left in place"; else fail "live settings left in place"; fi
rm -rf "$FX"; trap - EXIT

# --- A failing doctor fails the gate -------------------------------------------
fx_setup
fx_canonical
fx_advance_origin
STUB_RC_DOCTOR=1 bash "$GATE" 2 > "$FX/gate.out" 2>&1; rc=$?
if [ "$rc" -ne 0 ]; then pass "a failing ccgm-doctor makes wave-gate.sh exit non-zero"; else fail "a failing ccgm-doctor makes wave-gate.sh exit non-zero (rc=0)"; fi
if grep -q 'check-resolvable failed' "$FX/gate.out"; then pass "the failure names ccgm-doctor check-resolvable"; else fail "the failure names ccgm-doctor check-resolvable"; fi
if ! grep -q '^ccgm-doctor args=checks ' "$STUB_LOG"; then pass "ccgm-doctor checks did not run after check-resolvable failed"; else fail "ccgm-doctor checks did not run after check-resolvable failed"; fi
rm -rf "$FX"; trap - EXIT

# --- A failing update.sh fails the gate ----------------------------------------
fx_setup
fx_canonical
fx_advance_origin
STUB_RC_UPDATE=1 bash "$GATE" 3 > "$FX/gate.out" 2>&1; rc=$?
if [ "$rc" -ne 0 ]; then pass "a failing update.sh makes wave-gate.sh exit non-zero"; else fail "a failing update.sh makes wave-gate.sh exit non-zero (rc=0)"; fi
rm -rf "$FX"; trap - EXIT

# --- A clone that cannot fast-forward stops the gate ---------------------------
fx_setup
fx_canonical
fx_advance_origin
(
  cd "$CCGM_CANONICAL_DIR" || exit 1
  echo "local divergence" > local.txt
  fx_git add local.txt && fx_git commit -q -m "fixture: local commit"
)
diverged="$(git -C "$CCGM_CANONICAL_DIR" rev-parse HEAD)"
bash "$GATE" 4 > "$FX/gate.out" 2>&1; rc=$?
if [ "$rc" -ne 0 ]; then pass "a diverged clone makes wave-gate.sh exit non-zero"; else fail "a diverged clone makes wave-gate.sh exit non-zero (rc=0)"; fi
if ! grep -q '^update.sh ' "$STUB_LOG"; then pass "update.sh did not run on a diverged clone"; else fail "update.sh did not run on a diverged clone"; fi
if [ "$(git -C "$CCGM_CANONICAL_DIR" rev-parse HEAD)" = "$diverged" ]; then pass "a diverged clone's head is left alone"; else fail "a diverged clone's head is left alone"; fi

finish
