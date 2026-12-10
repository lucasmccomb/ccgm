#!/usr/bin/env bash
# End-to-end case E10: Upgrade (Epic 2, #1219).
#
# Installs the standard preset twice, each into its own temp home:
#   fresh    an empty home, plus the hand-added hook written afterwards
#   upgrade  a copy of tests/fixtures/legacy-install/home (six legacy hook
#            entries, one duplicate, one hand-added hook), installed over
# The two settings.json files must hold the same settings and the same hook
# registrations. Order of registrations is not compared.
#
# A fault script may leave $E2E_STATE/post-install.sh; this script sources it
# after the upgrade install, with HOME set to the upgrade home.
# Exit 0 pass, anything else fail.

set -u
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
STATE="${E2E_STATE:-$(mktemp -d "${TMPDIR:-/tmp}/ccgm-e2e-E10.XXXXXX")}"
FIXTURE="$REPO_ROOT/tests/fixtures/legacy-install/home"
command -v jq >/dev/null || { echo "E10: jq is required"; exit 1; }
[ -d "$FIXTURE/.claude" ] || { echo "E10: legacy fixture missing at $FIXTURE"; exit 1; }

use_home() {
  HOME="$STATE/$1/home"
  export HOME
  case "$HOME" in "$STATE"/*) ;; *) echo "E10: refusing: HOME outside E2E_STATE"; exit 1 ;; esac
  mkdir -p "$HOME/.claude"
}

install() {
  CCGM_NON_INTERACTIVE=1 CCGM_USERNAME=e2euser CCGM_CODE_DIR="$HOME/code" CCGM_TIMEZONE=UTC \
    bash "$REPO_ROOT/start.sh" --preset standard --scope global --link </dev/null >"$STATE/$1.install.log" 2>&1
}

# One line per registration: event, matcher, command, timeout. Sorted, with repeats kept.
registrations() {
  jq -r '.hooks // {} | to_entries[] | .key as $e | .value[] | (.matcher // "") as $m
         | .hooks[] | [$e, $m, (.command // (. | tojson)), ((.timeout // "") | tostring)] | join(" | ")' "$1" | sort
}

# The hand-added hook the fixture ships.
HAND='python3 $HOME/.claude/hooks/local-notify.py'

# --- fresh install plus the hand-added hook ---
use_home fresh
install fresh || { echo "E10: FAIL: fresh install failed (log: $STATE/fresh.install.log)"; exit 1; }
jq --arg c "$HAND" '.hooks.UserPromptSubmit = ((.hooks.UserPromptSubmit // []) + [{matcher: "", hooks: [{type: "command", command: $c, timeout: 5000}]}])' \
  "$HOME/.claude/settings.json" > "$HOME/.claude/settings.json.new" && mv "$HOME/.claude/settings.json.new" "$HOME/.claude/settings.json"
FRESH="$HOME/.claude/settings.json"

# --- install over the legacy fixture ---
use_home upgrade
cp -R "$FIXTURE/.claude/." "$HOME/.claude/"
while IFS= read -r f; do
  sed -e "s|__HOME__|$HOME|g" -e "s|__CCGM_ROOT__|$REPO_ROOT|g" "$f" > "$f.new" && mv "$f.new" "$f"
done < <(find "$HOME/.claude" -type f -name '*.json')
install upgrade || { echo "E10: FAIL: upgrade install failed (log: $STATE/upgrade.install.log)"; exit 1; }
[ -f "$STATE/post-install.sh" ] && . "$STATE/post-install.sh"
UPGRADE="$HOME/.claude/settings.json"

failures=0
bad() { echo "E10: FAIL: $*"; failures=$((failures + 1)); }

legacy_left="$(registrations "$UPGRADE" | grep -c 'fixture-' || true)"
[ "$legacy_left" -eq 0 ] || bad "$legacy_left legacy fixture registration(s) survive the upgrade"

kept="$(registrations "$UPGRADE" | grep -c 'local-notify.py' || true)"
[ "$kept" -eq 1 ] || bad "hand-added hook registered $kept time(s) after the upgrade, expected 1"

if ! diff <(registrations "$FRESH") <(registrations "$UPGRADE") >"$STATE/hooks.diff"; then
  bad "hook registrations differ from fresh install plus the hand-added hook (< fresh, > upgrade):"
  head -20 "$STATE/hooks.diff"
fi

# The fixture also carries one hand-added permission, which an upgrade must keep.
jq -e '.permissions.allow | index("Bash(git status)")' "$UPGRADE" >/dev/null \
  || bad "hand-added permission Bash(git status) is gone after the upgrade"

# Settings other than hooks: same after the temp home path and that one
# hand-added permission are set aside.
norm() {
  jq -S --arg home "$2" 'del(.hooks) | .permissions.allow -= ["Bash(git status)"]
                         | walk(if type == "string" then gsub($home; "__HOME__") else . end)' "$1"
}
if ! diff <(norm "$FRESH" "$STATE/fresh/home") <(norm "$UPGRADE" "$STATE/upgrade/home") >"$STATE/settings.diff"; then
  bad "non-hook settings differ from a fresh install:"
  head -20 "$STATE/settings.diff"
fi

[ "$failures" -eq 0 ] && { echo "E10: pass"; exit 0; }
exit 1
