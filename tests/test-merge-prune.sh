#!/usr/bin/env bash
set -uo pipefail

# Epic 2 (#1219): the installer removes hook registrations CCGM owns and no
# installed module declares, keeps every hook CCGM did not write, and
# collapses duplicate registrations.
#
# Ownership rule under test: a hook command is CCGM's when its script sits
# under ~/.claude/hooks and resolves, or once resolved, into the CCGM clone.
# Everything else is foreign and is never removed.
#
# Contract: re-running the installer (start.sh --preset <p> --scope global)
# over an existing install is the update step. Every case runs in a temp HOME
# against a tiny CCGM checkout built by tests/lib/mini_root.sh.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PASS=0
FAIL=0
ok()   { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail() { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

command -v jq >/dev/null || { echo "ERROR: jq is required"; exit 1; }
# shellcheck source=lib/mini_root.sh
. "$REPO_ROOT/tests/lib/mini_root.sh"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ccgm-merge-prune.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
export TMPDIR="$WORK"

# Every case swaps HOME for a directory under $WORK. Refuse to run otherwise.
new_home() {
  HOME="$WORK/$1/home"
  export HOME
  mkdir -p "$HOME/.claude"
  case "$HOME" in "$WORK"/*) ;; *) echo "refusing: HOME outside the temp dir"; exit 1 ;; esac
}

# cmd_count <substring>: how many registered hook commands contain it.
cmd_count() {
  jq --arg s "$1" '[.hooks[]?[]?.hooks[]?.command | select(contains($s))] | length' "$HOME/.claude/settings.json"
}

# add_hook <event> <matcher> <command>: append a hand-written registration.
add_hook() {
  local f="$HOME/.claude/settings.json"
  jq --arg e "$1" --arg m "$2" --arg c "$3" \
    '.hooks[$e] = ((.hooks[$e] // []) + [{matcher: $m, hooks: [{type: "command", command: $c, timeout: 5000}]}])' \
    "$f" > "$f.new" && mv "$f.new" "$f"
}

check_mode() {
  local mode="$1" flag="$2" case_dir="prune-$1"
  echo "--- Prune on update ($mode mode) ---"
  new_home "$case_dir"
  local root="$WORK/$case_dir/root"
  mini_root_build "$REPO_ROOT" "$root"
  mini_root_install "$root" $flag >"$WORK/$case_dir/install1.log" 2>&1 \
    && ok "$mode: first install exits 0" || fail "$mode: first install exits 0"

  # Hand-added hooks: three shapes of "not CCGM's".
  mkdir -p "$WORK/$case_dir/elsewhere"
  printf '#!/usr/bin/env python3\n' > "$HOME/.claude/hooks/mine-notify.py"
  printf '#!/usr/bin/env python3\n' > "$WORK/$case_dir/elsewhere/ext.py"
  ln -s "$WORK/$case_dir/elsewhere/ext.py" "$HOME/.claude/hooks/ext-link.py"
  add_hook UserPromptSubmit "" 'python3 $HOME/.claude/hooks/mine-notify.py'
  add_hook Stop "" '/usr/local/bin/other-tool --flag'
  add_hook PreToolUse Bash 'python3 $HOME/.claude/hooks/ext-link.py'

  # Duplicates: same spelling in another group, and the bare spelling the
  # audit found in a live install (python3 prefix dropped).
  add_hook PreToolUse Bash 'python3 $HOME/.claude/hooks/fx-a.py'
  add_hook PreToolUse Bash '$HOME/.claude/hooks/fx-a.py'

  # The module stops shipping fx-b upstream.
  mini_root_write_module "$root" a c
  mini_root_install "$root" $flag >"$WORK/$case_dir/install2.log" 2>&1 \
    && ok "$mode: update exits 0" || fail "$mode: update exits 0"

  local n
  n="$(cmd_count fx-b.py)"
  [ "$n" = "0" ] && ok "$mode: registration for the removed hook is gone" \
    || fail "$mode: registration for the removed hook is gone ($n left)"
  n="$(cmd_count fx-a.py)"
  [ "$n" = "1" ] && ok "$mode: duplicate registrations of fx-a collapse to one" \
    || fail "$mode: duplicate registrations of fx-a collapse to one (found $n)"
  n="$(cmd_count fx-c.py)"
  [ "$n" = "1" ] && ok "$mode: the hook still shipped keeps exactly one registration" \
    || fail "$mode: the hook still shipped keeps exactly one registration (found $n)"
  for foreign in mine-notify.py other-tool ext-link.py; do
    n="$(cmd_count "$foreign")"
    [ "$n" = "1" ] && ok "$mode: foreign hook $foreign remains" \
      || fail "$mode: foreign hook $foreign remains (found $n)"
  done

  # A second update changes nothing.
  cp "$HOME/.claude/settings.json" "$WORK/$case_dir/after-update.json"
  mini_root_install "$root" $flag >"$WORK/$case_dir/install3.log" 2>&1
  cmp -s "$WORK/$case_dir/after-update.json" "$HOME/.claude/settings.json" \
    && ok "$mode: a second update leaves settings.json unchanged" \
    || fail "$mode: a second update leaves settings.json unchanged"
}

check_mode link --link
check_mode copy ""

# cmd_exact <command>: how many registrations hold exactly this command.
cmd_exact() {
  jq --arg s "$1" '[.hooks[]?[]?.hooks[]?.command | select(. == $s)] | length' "$HOME/.claude/settings.json"
}

# expect_exact <label> <command> <count>
expect_exact() {
  local n
  n="$(cmd_exact "$2")"
  [ "$n" = "$3" ] && ok "$1" || fail "$1 (found $n of: $2, expected $3)"
}

echo "--- Foreign hooks are never pruned ---"
new_home foreign
root="$WORK/foreign/root"
mini_root_build "$REPO_ROOT" "$root"
mini_root_install "$root" --link >"$WORK/foreign/install1.log" 2>&1
H='$HOME/.claude/hooks'
printf '#!/bin/sh\n' > "$HOME/.claude/hooks/my hook.py"
printf '#!/bin/sh\n' > "$HOME/.claude/hooks/my other.py"
printf '#!/bin/sh\n' > "$HOME/.claude/hooks/notify.sh"
# Two scripts whose names hold a space and share the prefix "my ".
add_hook Stop "" "sh \"$H/my hook.py\""
add_hook Stop "" "sh \"$H/my other.py\""
# One script, two argument lists: two registrations.
add_hook Stop "" "$H/notify.sh success"
add_hook Stop "" "$H/notify.sh failure"
# A project-level hooks directory is not the install directory.
add_hook Stop "" 'python3 $CLAUDE_PROJECT_DIR/.claude/hooks/fx-c.py'
# CCGM's script under a matcher CCGM never wrote.
add_hook PreToolUse Edit 'python3 $HOME/.claude/hooks/fx-a.py'
# The one real duplicate: the same script with and without the interpreter.
add_hook PreToolUse Bash '$HOME/.claude/hooks/fx-c.py'

mini_root_write_module "$root" a b c
mini_root_install "$root" --link >"$WORK/foreign/install2.log" 2>&1 \
  && ok "foreign: update exits 0" || fail "foreign: update exits 0"

expect_exact "foreign: 'my hook.py' survives" "sh \"$H/my hook.py\"" 1
expect_exact "foreign: 'my other.py' survives" "sh \"$H/my other.py\"" 1
expect_exact "foreign: notify.sh success survives" "$H/notify.sh success" 1
expect_exact "foreign: notify.sh failure survives" "$H/notify.sh failure" 1
expect_exact "foreign: \$CLAUDE_PROJECT_DIR hook survives" 'python3 $CLAUDE_PROJECT_DIR/.claude/hooks/fx-c.py' 1
n="$(jq '[.hooks.PreToolUse[]? | select(.matcher == "Edit") | .hooks[]?.command | select(contains("fx-a.py"))] | length' "$HOME/.claude/settings.json")"
[ "$n" = "1" ] && ok "foreign: CCGM script under the Edit matcher survives" \
  || fail "foreign: CCGM script under the Edit matcher survives (found $n)"
n="$(jq '[.hooks.PreToolUse[]? | select(.matcher == "Bash") | .hooks[]?.command | select(test("fx-c\\.py$"))] | length' "$HOME/.claude/settings.json")"
[ "$n" = "1" ] && ok "foreign: interpreter-prefix spellings of fx-c collapse to one" \
  || fail "foreign: interpreter-prefix spellings of fx-c collapse to one (found $n)"
n="$(jq '[.hooks.PreToolUse[]? | select(.matcher == "Bash") | .hooks[]?.command | select(. == "python3 $HOME/.claude/hooks/fx-a.py")] | length' "$HOME/.claude/settings.json")"
[ "$n" = "1" ] && ok "foreign: the module's own fx-a Bash registration stays" \
  || fail "foreign: the module's own fx-a Bash registration stays (found $n under Bash, expected 1)"

echo "--- Changed hook arguments replace the old command ---"
new_home args
root="$WORK/args/root"
mini_root_build "$REPO_ROOT" "$root"
mini_root_install "$root" --link >"$WORK/args/install1.log" 2>&1
sed -i.bak 's|fx-a.py"|fx-a.py --strict"|' "$root/modules/fx-guard/settings.partial.json" && rm -f "$root/modules/fx-guard/settings.partial.json.bak"
mini_root_install "$root" --link >"$WORK/args/install2.log" 2>&1 \
  && ok "args: update exits 0" || fail "args: update exits 0"
expect_exact "args: the new command is registered" 'python3 $HOME/.claude/hooks/fx-a.py --strict' 1
expect_exact "args: the old command is gone" 'python3 $HOME/.claude/hooks/fx-a.py' 0
n="$(cmd_count fx-a.py)"
[ "$n" = "1" ] && ok "args: fx-a has exactly one registration" || fail "args: fx-a has exactly one registration (found $n)"

echo "--- Prune on the legacy install fixture ---"
FIX="$REPO_ROOT/tests/fixtures/legacy-install/home"
if [ ! -d "$FIX/.claude" ]; then
  fail "legacy fixture present at tests/fixtures/legacy-install/home"
else
  new_home legacy
  root="$WORK/legacy/root"
  mini_root_build "$REPO_ROOT" "$root"
  cp -R "$FIX/.claude/." "$HOME/.claude/"
  # Replace the fixture placeholders with the temp home and the mini checkout.
  while IFS= read -r f; do
    sed -e "s|__HOME__|$HOME|g" -e "s|__CCGM_ROOT__|$root|g" "$f" > "$f.new" && mv "$f.new" "$f"
  done < <(find "$HOME/.claude" -type f \( -name '*.json' \))

  for legacy in fixture-alpha fixture-beta fixture-gamma fixture-delta fixture-epsilon fixture-zeta; do
    [ "$(cmd_count "$legacy.py")" -ge 1 ] || fail "fixture sanity: $legacy registered before the update"
  done
  [ "$(cmd_count fixture-alpha.py)" = "2" ] && ok "fixture sanity: fixture-alpha registered twice" \
    || fail "fixture sanity: fixture-alpha registered twice"

  mini_root_install "$root" --link >"$WORK/legacy/install.log" 2>&1 \
    && ok "legacy: update exits 0" || fail "legacy: update exits 0"

  for legacy in fixture-alpha fixture-beta fixture-gamma fixture-delta fixture-epsilon fixture-zeta; do
    n="$(cmd_count "$legacy.py")"
    [ "$n" = "0" ] && ok "legacy: $legacy registration is gone" \
      || fail "legacy: $legacy registration is gone ($n left)"
  done
  n="$(cmd_count local-notify.py)"
  [ "$n" = "1" ] && ok "legacy: hand-added local-notify hook remains" \
    || fail "legacy: hand-added local-notify hook remains (found $n)"
  jq -e '.permissions.allow | index("Bash(git status)")' "$HOME/.claude/settings.json" >/dev/null \
    && ok "legacy: hand-added permission entry remains" \
    || fail "legacy: hand-added permission entry remains"
  for h in fx-a fx-b fx-c; do
    n="$(cmd_count "$h.py")"
    [ "$n" = "1" ] && ok "legacy: shipped hook $h registered once" \
      || fail "legacy: shipped hook $h registered once (found $n)"
  done
fi

echo ""
echo "==================================="
echo "  Results: $PASS passed, $FAIL failed"
echo "==================================="
[ "$FAIL" -eq 0 ]
