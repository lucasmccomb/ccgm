#!/usr/bin/env bash
set -uo pipefail

# #1247: `update.sh --prune` syncs the install with the checkout before it
# prunes. tools/run/wave-gate.sh fast-forwards the checkout, then runs
# `update.sh --prune` on the up-to-date path, so a hook or file a module adds
# upstream must reach the live install there: the file is linked or copied and
# its registration is merged into settings.json. A module the manifest does
# not list stays uninstalled. Runs in link mode and in copy mode, in a temp HOME.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PASS=0
FAIL=0
ok()   { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail() { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

command -v jq >/dev/null || { echo "ERROR: jq is required"; exit 1; }
# shellcheck source=lib/mini_root.sh
. "$REPO_ROOT/tests/lib/mini_root.sh"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ccgm-update-sync.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
export TMPDIR="$WORK"
export GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME="Fixture" GIT_AUTHOR_EMAIL="fixture@example.com"
export GIT_COMMITTER_NAME="Fixture" GIT_COMMITTER_EMAIL="fixture@example.com"
export SHELL=/bin/zsh
g() { git -c init.defaultBranch=main -c commit.gpgsign=false "$@"; }

mkdir -p "$WORK/stubbin"
printf '#!/bin/sh\nexit 0\n' > "$WORK/stubbin/brew"
chmod +x "$WORK/stubbin/brew"
export PATH="$WORK/stubbin:$PATH"

# count_reg <settings.json> <script name>: registrations of a hook script.
count_reg() { jq --arg h "$2" '[.hooks[]?[]?.hooks[]?.command | select(contains($h))] | length' "$1"; }

run_mode() {
  local mode="$1" linkflag="$2" dir="$WORK/$1"
  echo "--- $mode mode ---"
  export HOME="$dir/home"
  mkdir -p "$HOME/.claude"
  case "$HOME" in "$WORK"/*) ;; *) echo "refusing: HOME outside the temp dir"; exit 1 ;; esac
  local ROOT="$dir/root" CL="$HOME/.claude"
  mini_root_build "$REPO_ROOT" "$ROOT"
  g init -q "$ROOT"
  g -C "$ROOT" add -A >/dev/null
  g -C "$ROOT" commit -q -m "fixture: initial"
  g init -q --bare "$dir/origin.git"
  g -C "$ROOT" remote add origin "$dir/origin.git"
  g -C "$ROOT" push -q origin main

  # shellcheck disable=SC2086
  mini_root_install "$ROOT" $linkflag >"$dir/install.log" 2>&1 \
    && ok "$mode: install exits 0" || { fail "$mode: install exits 0"; tail -8 "$dir/install.log"; }

  # Upstream: fx-guard gains hook fx-new.py and its registration; fx-other is a
  # new module the manifest does not list.
  local m="$ROOT/modules/fx-guard"
  printf '#!/usr/bin/env python3\nimport sys\nsys.exit(0)\n' > "$m/hooks/fx-new.py"
  jq '.files["hooks/fx-new.py"] = {"target": "hooks/fx-new.py", "type": "hook", "template": false}' "$m/module.json" > "$m/module.json.new" && mv "$m/module.json.new" "$m/module.json"
  jq '.hooks.SessionEnd = [{"matcher": "", "hooks": [{"type": "command", "command": "python3 $HOME/.claude/hooks/fx-new.py", "timeout": 5000}]}]' "$m/settings.partial.json" > "$m/settings.partial.json.new" && mv "$m/settings.partial.json.new" "$m/settings.partial.json"
  # Upstream also ships two files a user already has under the same names (an
  # identical copy and a symlink to a file outside CCGM), and a template file.
  printf 'SAME\n' > "$m/hooks/fx-ident.py"
  printf 'SAME\n' > "$m/hooks/fx-sym.py"
  mkdir -p "$m/rules"
  printf 'home __HOME__ user __USERNAME__\n' > "$m/rules/fx-tmpl.md"
  jq '.files["hooks/fx-ident.py"] = {"target": "hooks/fx-ident.py", "type": "hook", "template": false}
      | .files["hooks/fx-sym.py"] = {"target": "hooks/fx-sym.py", "type": "hook", "template": false}
      | .files["rules/fx-tmpl.md"] = {"target": "rules/fx-tmpl.md", "type": "rule", "template": true}' "$m/module.json" > "$m/module.json.new" && mv "$m/module.json.new" "$m/module.json"
  mkdir -p "$ROOT/modules/fx-other/hooks"
  printf '#!/usr/bin/env python3\nimport sys\nsys.exit(0)\n' > "$ROOT/modules/fx-other/hooks/fx-o.py"
  cat > "$ROOT/modules/fx-other/module.json" <<'JSON'
{
  "name": "fx-other",
  "displayName": "Fixture other",
  "description": "Synthetic module the install does not list.",
  "category": "core",
  "scope": ["global"],
  "dependencies": [],
  "files": {
    "hooks/fx-o.py": {"target": "hooks/fx-o.py", "type": "hook", "template": false},
    "settings.partial.json": {"target": "settings.json", "type": "config", "merge": true, "template": false}
  },
  "tags": ["fixture"],
  "configPrompts": []
}
JSON
  printf '{"hooks": {"Stop": [{"matcher": "", "hooks": [{"type": "command", "command": "python3 $HOME/.claude/hooks/fx-o.py", "timeout": 5000}]}]}}\n' > "$ROOT/modules/fx-other/settings.partial.json"
  g -C "$ROOT" add -A >/dev/null
  g -C "$ROOT" commit -q -m "fixture: add fx-new and fx-other"
  g -C "$ROOT" push -q origin main

  # A foreign hook the sync must leave alone.
  jq '.hooks.Stop = [{"matcher": "", "hooks": [{"type": "command", "command": "/usr/local/bin/foreign-stop"}]}]' "$CL/settings.json" > "$CL/settings.json.new" && mv "$CL/settings.json.new" "$CL/settings.json"

  mkdir -p "$dir/userstuff" "$CL/hooks"
  printf 'SAME\n' > "$dir/userstuff/mine.py"
  printf 'SAME\n' > "$CL/hooks/fx-ident.py"
  ln -s "$dir/userstuff/mine.py" "$CL/hooks/fx-sym.py"
  jq '.hooks.Notification = [{"matcher": "", "hooks": [
        {"type": "command", "command": "python3 $HOME/.claude/hooks/fx-ident.py"},
        {"type": "command", "command": "python3 $HOME/.claude/hooks/fx-sym.py"}]}]
      | {zzz: 1, defaultMode: "plan"} + .' "$CL/settings.json" > "$CL/settings.json.new" && mv "$CL/settings.json.new" "$CL/settings.json"

  CCGM_NON_INTERACTIVE=1 bash "$ROOT/update.sh" --prune </dev/null >"$dir/prune.log" 2>&1
  [ $? -eq 0 ] && ok "$mode: update.sh --prune exits 0" || { fail "$mode: update.sh --prune exits 0"; tail -8 "$dir/prune.log"; }

  if [ -f "$CL/hooks/fx-new.py" ]; then
    ok "$mode: the new hook file is installed"
  else
    fail "$mode: the new hook file is missing"
  fi
  if [ "$mode" = link ]; then
    [ "$(cd -P "$(dirname "$(readlink "$CL/hooks/fx-new.py")")" && pwd -P)" = "$(cd -P "$ROOT/modules/fx-guard/hooks" && pwd -P)" ] \
      && ok "link: the new hook is a symlink into the checkout" || fail "link: the new hook is not a symlink into the checkout"
  else
    { [ -f "$CL/hooks/fx-new.py" ] && [ ! -L "$CL/hooks/fx-new.py" ] && cmp -s "$CL/hooks/fx-new.py" "$ROOT/modules/fx-guard/hooks/fx-new.py"; } \
      && ok "copy: the new hook is a regular file with the module's content" || fail "copy: the new hook is not a copy of the module file"
  fi

  local n
  n="$(count_reg "$CL/settings.json" fx-new.py)"
  [ "$n" = "1" ] && ok "$mode: the new registration is added once" || fail "$mode: fx-new.py registration count is $n, expected 1"
  jq -e '.hooks.SessionEnd' "$CL/settings.json" >/dev/null \
    && ok "$mode: the registration sits under its declared event" || fail "$mode: SessionEnd is missing"
  for h in fx-a.py fx-b.py fx-c.py; do
    n="$(count_reg "$CL/settings.json" "$h")"
    [ "$n" = "1" ] && ok "$mode: $h keeps one registration" || fail "$mode: $h registration count is $n, expected 1"
  done
  jq -e '.hooks.Stop[0].hooks[0].command == "/usr/local/bin/foreign-stop"' "$CL/settings.json" >/dev/null \
    && ok "$mode: the foreign hook survives" || fail "$mode: the foreign hook is gone"

  { [ ! -e "$CL/hooks/fx-o.py" ] && [ ! -L "$CL/hooks/fx-o.py" ]; } \
    && ok "$mode: a module outside the manifest is not installed" || fail "$mode: fx-o.py was installed"
  [ "$(count_reg "$CL/settings.json" fx-o.py)" = "0" ] \
    && ok "$mode: a module outside the manifest is not registered" || fail "$mode: fx-o.py was registered"
  jq -e '.modules | index("fx-other") | not' "$CL/.ccgm-manifest.json" >/dev/null \
    && ok "$mode: the manifest does not gain fx-other" || fail "$mode: the manifest lists fx-other"
  jq -e --arg f "$CL/hooks/fx-new.py" '.files | index($f) != null' "$CL/.ccgm-manifest.json" >/dev/null \
    && ok "$mode: the manifest records the new file" || fail "$mode: the manifest lacks the new file"

  # Files the user already had are not CCGM's: never claimed, never pruned.
  for h in fx-ident.py fx-sym.py; do
    jq -e --arg f "$CL/hooks/$h" '.files | index($f) | not' "$CL/.ccgm-manifest.json" >/dev/null \
      && ok "$mode: the manifest does not claim the user's $h" || fail "$mode: the manifest claims the user's $h"
  done
  n="$(count_reg "$CL/settings.json" fx-sym.py)"
  [ "$n" = "1" ] && ok "$mode: the registration of the user's symlink survives" || fail "$mode: fx-sym.py registration count is $n, expected 1"
  if [ "$mode" = copy ]; then
    n="$(count_reg "$CL/settings.json" fx-ident.py)"
    [ "$n" = "1" ] && ok "copy: the registration of the user's identical copy survives" || fail "copy: fx-ident.py registration count is $n, expected 1"
  fi
  [ "$(readlink "$CL/hooks/fx-sym.py")" = "$dir/userstuff/mine.py" ] \
    && ok "$mode: the user's symlink still points at their file" || fail "$mode: the user's symlink was replaced"

  # The template file is installed with its placeholders filled in.
  if [ -f "$CL/rules/fx-tmpl.md" ] && ! grep -q '__[A-Z_]*__' "$CL/rules/fx-tmpl.md" \
     && grep -q "home $HOME " "$CL/rules/fx-tmpl.md"; then
    ok "$mode: the template file is expanded"
  else
    fail "$mode: the template file is missing or has raw placeholders: $(cat "$CL/rules/fx-tmpl.md" 2>/dev/null)"
  fi

  # settings.json keeps its key order and top-level keys it does not own.
  [ "$(jq -r 'keys_unsorted | .[0]' "$CL/settings.json")" = "zzz" ] \
    && ok "$mode: settings.json keeps its key order" || fail "$mode: settings.json key order changed"
  [ "$(jq -r '.defaultMode' "$CL/settings.json")" = "plan" ] \
    && ok "$mode: a top-level key CCGM does not own is kept" || fail "$mode: top-level defaultMode was dropped"

  # A second run with nothing new writes nothing: same bytes, same mtime.
  # One warm-up run first: in link mode the drift check replaces the user's
  # identical copy with a link on run one (existing behavior), and run two
  # prunes that registration. Run three has nothing left to change.
  CCGM_NON_INTERACTIVE=1 bash "$ROOT/update.sh" --prune </dev/null >"$dir/prune-warm.log" 2>&1
  mtime() { stat -f %m "$1" 2>/dev/null || stat -c %Y "$1"; }
  cp "$CL/settings.json" "$dir/settings.after-first"
  local m1 m2
  m1="$(mtime "$CL/settings.json")"
  sleep 1.1
  CCGM_NON_INTERACTIVE=1 bash "$ROOT/update.sh" --prune </dev/null >"$dir/prune2.log" 2>&1
  m2="$(mtime "$CL/settings.json")"
  cmp -s "$dir/settings.after-first" "$CL/settings.json" \
    && ok "$mode: a second run leaves settings.json bytes unchanged" || fail "$mode: a second run changed settings.json"
  [ "$m1" = "$m2" ] && ok "$mode: a second run leaves the mtime unchanged" || fail "$mode: a second run rewrote settings.json"

  # A corrupt settings.json fails loudly, naming the file.
  printf '{"hooks": \n' > "$CL/settings.json"
  CCGM_NON_INTERACTIVE=1 bash "$ROOT/update.sh" --prune </dev/null >"$dir/prune3.log" 2>&1
  rc=$?
  [ "$rc" -ne 0 ] && ok "$mode: a corrupt settings.json exits non-zero" || fail "$mode: a corrupt settings.json exits 0"
  grep -q "settings.json.*parse" "$dir/prune3.log" \
    && ok "$mode: the error names settings.json and the parse failure" || fail "$mode: no settings.json parse error in the output: $(tail -3 "$dir/prune3.log")"

  # Uninstall removes what the install wrote and leaves the user's files.
  printf '{}\n' > "$CL/settings.json"
  CCGM_NON_INTERACTIVE=1 bash "$REPO_ROOT/uninstall.sh" </dev/null >"$dir/uninstall.log" 2>&1
  { [ -e "$CL/hooks/fx-ident.py" ] || [ -L "$CL/hooks/fx-ident.py" ]; } && { [ -L "$CL/hooks/fx-sym.py" ] && [ -f "$dir/userstuff/mine.py" ]; } \
    && ok "$mode: uninstall leaves the user's files" || fail "$mode: uninstall removed a user file: $(tail -3 "$dir/uninstall.log")"
  [ ! -e "$CL/hooks/fx-new.py" ] && [ ! -L "$CL/hooks/fx-new.py" ] \
    && ok "$mode: uninstall removes the synced hook" || fail "$mode: uninstall left fx-new.py"
}

run_mode link --link
run_mode copy ""

echo ""
echo "==================================="
echo "  Results: $PASS passed, $FAIL failed"
echo "==================================="
[ "$FAIL" -eq 0 ]
