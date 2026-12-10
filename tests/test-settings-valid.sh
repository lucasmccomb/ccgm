#!/usr/bin/env bash
set -uo pipefail

# Epic 2 (#1219, #1195, #1163): the settings.json an install writes is valid
# for Claude Code.
#
#   - permissions.defaultMode is one of the six documented values
#   - the installer prompt offers only documented values
#   - ~/.claude/bin reaches PATH through the settings env block
#   - no deny entry names a command that does not exist (Bash(DROP:*))
#
# #1199 already normalizes defaultMode and picks bypassPermissions as the
# install default, so this test pins the six-value set and never the default.
# Every install runs in a temp HOME.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PASS=0
FAIL=0
ok()   { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail() { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

command -v jq >/dev/null || { echo "ERROR: jq is required"; exit 1; }

VALID_MODES="default acceptEdits plan auto dontAsk bypassPermissions"
is_valid_mode() { local m; for m in $VALID_MODES; do [ "$1" = "$m" ] && return 0; done; return 1; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ccgm-settings-valid.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
export TMPDIR="$WORK"

# A checkout holding only the installer and the real settings module.
ROOT="$WORK/root"
mkdir -p "$ROOT/presets" "$ROOT/modules"
cp "$REPO_ROOT/start.sh" "$REPO_ROOT/update.sh" "$ROOT/"
cp -R "$REPO_ROOT/lib" "$ROOT/lib"
cp -R "$REPO_ROOT/modules/settings" "$ROOT/modules/settings"
printf '["settings"]\n' > "$ROOT/presets/fixture.json"

# install_into <name> [VAR=value ...]: fresh temp HOME, run the installer.
install_into() {
  local name="$1"; shift
  HOME="$WORK/$name/home"
  export HOME
  mkdir -p "$HOME/.claude"
  case "$HOME" in "$WORK"/*) ;; *) echo "refusing: HOME outside the temp dir"; exit 1 ;; esac
  rerun "$@"
}

rerun() {
  env CCGM_NON_INTERACTIVE=1 CCGM_USERNAME=testuser CCGM_CODE_DIR="$HOME/code" CCGM_TIMEZONE=UTC "$@" \
    bash "$ROOT/start.sh" --preset fixture --scope global </dev/null >"$WORK/install.log" 2>&1
}

S() { echo "$HOME/.claude/settings.json"; }

check_mode_valid() {
  local label="$1" mode
  mode="$(jq -r '.permissions.defaultMode // empty' "$(S)")"
  if is_valid_mode "$mode"; then ok "$label: permissions.defaultMode '$mode' is documented"
  else fail "$label: permissions.defaultMode '$mode' is not one of: $VALID_MODES"; fi
  if jq -e 'has("defaultMode") | not' "$(S)" >/dev/null; then ok "$label: no top-level defaultMode"
  else fail "$label: settings.json has a top-level defaultMode"; fi
  local env_mode
  env_mode="$(sed -n 's/^CCGM_DEFAULT_MODE=//p' "$HOME/.claude/.ccgm.env")"
  if is_valid_mode "$env_mode"; then ok "$label: .ccgm.env CCGM_DEFAULT_MODE '$env_mode' is documented"
  else fail "$label: .ccgm.env CCGM_DEFAULT_MODE '$env_mode' is not documented"; fi
}

echo "--- defaultMode in the written settings ---"
install_into default
check_mode_valid "default install"

install_into legacy-env CCGM_DEFAULT_MODE=ask
check_mode_valid "CCGM_DEFAULT_MODE=ask"

install_into bogus-env CCGM_DEFAULT_MODE=yolo
check_mode_valid "CCGM_DEFAULT_MODE=yolo"

# An install from before #1195 holds "ask"; the next update rewrites it.
install_into upgrade
jq '.permissions.defaultMode = "ask"' "$(S)" > "$(S).new" && mv "$(S).new" "$(S)"
sed -i.bak 's/^CCGM_DEFAULT_MODE=.*/CCGM_DEFAULT_MODE=ask/' "$HOME/.claude/.ccgm.env" && rm -f "$HOME/.claude/.ccgm.env.bak"
rerun
check_mode_valid "update over an existing 'ask'"

echo "--- every shipped partial and base file ---"
bad=0
while IFS= read -r f; do
  m="$(jq -r '.permissions.defaultMode // empty' "$f")"
  [ -z "$m" ] && continue
  case "$m" in __DEFAULT_MODE__) continue ;; esac
  is_valid_mode "$m" || { fail "$f: defaultMode '$m' is not documented"; bad=1; }
done < <(find "$REPO_ROOT/modules" -name 'settings*.json' -not -path '*/node_modules/*' -not -path '*/tests/*')
[ "$bad" -eq 0 ] && ok "no shipped settings file sets an undocumented defaultMode"

echo "--- installer prompt offers documented values only ---"
# Any prompt that sets the mode offers documented values. The #1199 prompt is
# a yes/no question, so yes and no pass too; "ask" never does.
opts="$(jq -r '[.configPrompts[]? | .options[]?] | .[]' "$REPO_ROOT/modules/settings/module.json")"
bad=0
for o in $opts; do
  case "$o" in yes|no) continue ;; esac
  is_valid_mode "$o" || { fail "settings module prompt offers '$o'"; bad=1; }
done
[ "$bad" -eq 0 ] && ok "settings module prompt options are yes/no or documented modes"
if jq -e '[.. | strings] | any(. == "ask")' "$REPO_ROOT/modules/settings/module.json" >/dev/null; then
  fail "settings module.json still lists the option 'ask'"
else
  ok "settings module.json lists no 'ask' option"
fi
if grep -nE 'ui_choose[^|]*"ask"' "$REPO_ROOT/start.sh" >/dev/null; then
  fail "start.sh offers 'ask' in a ui_choose prompt"
else
  ok "start.sh offers no 'ask' prompt option"
fi

echo "--- ~/.claude/bin reaches PATH through the env block ---"
install_into path
path_value="$(jq -r '.env.PATH // empty' "$(S)")"
if [ -z "$path_value" ]; then
  fail "settings.json has no env.PATH, so bare ccgm-* tool calls fail (#1163)"
else
  if printf '%s' "$path_value" | tr ':' '\n' | grep -qx "$HOME/.claude/bin"; then
    ok "env.PATH lists \$HOME/.claude/bin"
  else
    fail "env.PATH does not list $HOME/.claude/bin (value: $path_value)"
  fi
  # Claude Code does not expand $PATH inside env values, so the system
  # directories must be spelled out. A PATH of only .claude/bin would hide git.
  if printf '%s' "$path_value" | tr ':' '\n' | grep -qx '/usr/bin'; then
    ok "env.PATH keeps /usr/bin"
  else
    fail "env.PATH drops /usr/bin (value: $path_value)"
  fi
  if printf '%s' "$path_value" | grep -q '__HOME__\|\$HOME\|\$PATH'; then
    fail "env.PATH holds an unexpanded variable (value: $path_value)"
  else
    ok "env.PATH holds no unexpanded variable"
  fi
fi

echo "--- deny entries name real commands ---"
# A Bash deny rule matches a command word. DROP, TRUNCATE and DELETE FROM are
# SQL keywords, never the first word of a shell command, so those rules match
# nothing. A real command word is lowercase or a path.
dead="$(jq -r '.permissions.deny[]? | select(startswith("Bash(")) | sub("^Bash\\("; "") | split(" ")[0] | split(":")[0] | split(")")[0] | select(test("^[A-Z]+$"))' "$(S)" | sort -u | tr '\n' ' ')"
if [ -z "$dead" ]; then ok "no deny entry starts with an all-caps word"
else fail "deny entries that match no real command: $dead"; fi
dead_base="$(jq -r '.permissions.deny[]? | select(startswith("Bash(")) | sub("^Bash\\("; "") | split(" ")[0] | split(":")[0] | split(")")[0] | select(test("^[A-Z]+$"))' "$REPO_ROOT/modules/settings/settings.base.json" | sort -u | tr '\n' ' ')"
if [ -z "$dead_base" ]; then ok "settings.base.json deny list has no all-caps command word"
else fail "settings.base.json deny entries that match no real command: $dead_base"; fi

echo ""
echo "==================================="
echo "  Results: $PASS passed, $FAIL failed"
echo "==================================="
[ "$FAIL" -eq 0 ]
