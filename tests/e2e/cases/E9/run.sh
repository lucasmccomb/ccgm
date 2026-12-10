#!/usr/bin/env bash
# End-to-end case E9: Doctor (Epic 2, #1219).
#
# For each preset: install it into a temp home, then run ccgm-doctor on the
# result. Every preset must come out clean on check-resolvable and on the
# settings_drift check, and a preset that ships ccgm-doctor must install the
# settings_drift check file next to the CLI.
#
# A fault script may leave $E2E_STATE/post-install.sh; this script sources it
# after each install, with HOME set to that preset's temp home.
# Exit 0 pass, anything else fail.

set -u
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
STATE="${E2E_STATE:-$(mktemp -d "${TMPDIR:-/tmp}/ccgm-e2e-E9.XXXXXX")}"
command -v jq >/dev/null || { echo "E9: jq is required"; exit 1; }

failures=0
note() { echo "E9: $*"; }
bad()  { echo "E9: FAIL: $*"; failures=$((failures + 1)); }

for preset_file in "$REPO_ROOT"/presets/*.json; do
  preset="$(basename "$preset_file" .json)"
  HOME="$STATE/$preset/home"
  export HOME
  case "$HOME" in "$STATE"/*) ;; *) echo "E9: refusing: HOME outside E2E_STATE"; exit 1 ;; esac
  mkdir -p "$HOME/.claude"

  if ! CCGM_NON_INTERACTIVE=1 CCGM_USERNAME=e2euser CCGM_CODE_DIR="$HOME/code" CCGM_TIMEZONE=UTC \
      bash "$REPO_ROOT/start.sh" --preset "$preset" --scope global --link </dev/null >"$STATE/$preset.install.log" 2>&1; then
    bad "$preset: installer failed (log: $STATE/$preset.install.log)"
    continue
  fi
  [ -f "$STATE/post-install.sh" ] && . "$STATE/post-install.sh"

  doctor="$HOME/.claude/bin/ccgm-doctor"
  if [ -x "$doctor" ]; then
    # The preset ships the doctor module: its check files must ship too.
    [ -f "$HOME/.claude/checks/settings_drift.py" ] || bad "$preset: ccgm-doctor installed without checks/settings_drift.py"
  else
    doctor="$REPO_ROOT/modules/ccgm-doctor/bin/ccgm-doctor"
  fi

  python3 "$doctor" check-resolvable --claude-dir "$HOME/.claude" >"$STATE/$preset.resolvable.log" 2>&1 \
    || bad "$preset: check-resolvable reports issues ($(tail -3 "$STATE/$preset.resolvable.log" | tr '\n' ' '))"

  python3 "$doctor" checks --check settings_drift --claude-dir "$HOME/.claude" >"$STATE/$preset.drift.log" 2>&1
  rc=$?
  [ "$rc" -eq 0 ] || bad "$preset: settings_drift exit $rc ($(head -6 "$STATE/$preset.drift.log" | tr '\n' ' '))"

  note "$preset: checked"
done

[ "$failures" -eq 0 ] && { note "pass"; exit 0; }
note "$failures failure(s)"
exit 1
