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
# $HOME/.claude/bin) that log each run to $STUB_LOG. The prune section at the
# end is the exception: its clone holds the real installer (tests/lib/mini_root.sh)
# so the gate's `update.sh --prune` step runs for real. Pinned there (Epic 2,
# #1219): a hook file deleted upstream leaves no registration after the gate,
# and a hand-added hook stays.
#
# Run: bash tools/run/tests/test_wave_gate.sh

set -u
# shellcheck source=fixture.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fixture.sh"
# shellcheck source=../../../tests/lib/mini_root.sh
. "$FX_REPO_ROOT/tests/lib/mini_root.sh"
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

# --- A hook deleted upstream leaves no registration (Epic 2) ---------------------
# The clone is a real checkout of the fixture module, installed in link mode.
# Origin then drops fx-b: the script file and its registration leave the module.
fx_setup
fx_canonical 'mini_root_build "$FX_REPO_ROOT" "$FX/seed"'
mini_root_install "$CCGM_CANONICAL_DIR" --link > "$FX/install.out" 2>&1; rc=$?
if [ "$rc" -eq 0 ]; then pass "prune: fixture module installed in the temp home"; else fail "prune: fixture module installed in the temp home (rc=$rc)"; tail -10 "$FX/install.out"; fi
n_before="$(jq '[.hooks[]?[]?.hooks[]?.command | select(contains("fx-b.py"))] | length' "$HOME/.claude/settings.json")"
if [ "$n_before" = "1" ]; then pass "prune: fx-b is registered before the gate"; else fail "prune: fx-b is registered before the gate (found $n_before)"; fi
jq '.hooks.UserPromptSubmit = [{matcher: "", hooks: [{type: "command", command: "python3 $HOME/.claude/hooks/mine-notify.py", timeout: 5000}]}]' \
  "$HOME/.claude/settings.json" > "$FX/settings.seeded" && mv "$FX/settings.seeded" "$HOME/.claude/settings.json"
(
  cd "$FX/seed" || exit 1
  mini_root_write_module "$FX/seed" a c
  fx_git add -A >/dev/null
  fx_git commit -q -m "fixture: drop fx-b"
  fx_git push -q origin main
) || fail "prune: push the upstream deletion"
git -C "$CCGM_CANONICAL_DIR" fetch -q origin main

bash "$GATE" 5 > "$FX/gate.out" 2>&1; rc=$?
if [ "$rc" -eq 0 ]; then pass "prune: wave-gate.sh 5 exits 0"; else fail "prune: wave-gate.sh 5 exits 0 (rc=$rc)"; tail -15 "$FX/gate.out"; fi
if [ ! -e "$CCGM_CANONICAL_DIR/modules/fx-guard/hooks/fx-b.py" ]; then pass "prune: the hook file is gone from the clone"; else fail "prune: the hook file is gone from the clone"; fi
n_after="$(jq '[.hooks[]?[]?.hooks[]?.command | select(contains("fx-b.py"))] | length' "$HOME/.claude/settings.json")"
if [ "$n_after" = "0" ]; then pass "prune: no registration for the deleted hook after the gate"; else fail "prune: no registration for the deleted hook after the gate (found $n_after)"; fi
for h in fx-a.py fx-c.py mine-notify.py; do
  n="$(jq --arg h "$h" '[.hooks[]?[]?.hooks[]?.command | select(contains($h))] | length' "$HOME/.claude/settings.json")"
  if [ "$n" = "1" ]; then pass "prune: $h keeps one registration"; else fail "prune: $h keeps one registration (found $n)"; fi
done
rm -rf "$FX"; trap - EXIT

finish
