#!/usr/bin/env bash
set -uo pipefail

# #1275: `update.sh --prune` retires modules that were removed from the repo.
# For each install mode (copy, link) a fake install is built from a scratch
# checkout holding module fx-gone. The module is then deleted from the checkout.
# Prune must remove the files the install wrote for it, its hook registration
# and its manifest entry, report it, and leave a file the user changed. The
# drift check (no --prune) must name the retired module.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PASS=0
FAIL=0
ok()   { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail() { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

command -v jq >/dev/null || { echo "ERROR: jq is required"; exit 1; }
# shellcheck source=lib/mini_root.sh
. "$REPO_ROOT/tests/lib/mini_root.sh"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ccgm-retire.XXXXXX")"
trap '[ -n "${KEEP:-}" ] || rm -rf "$WORK"' EXIT
export TMPDIR="$WORK"
case "$WORK" in /*) ;; *) echo "refusing: relative temp dir"; exit 1 ;; esac

export GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME="Fixture" GIT_AUTHOR_EMAIL="fixture@example.com"
export GIT_COMMITTER_NAME="Fixture" GIT_COMMITTER_EMAIL="fixture@example.com"
export SHELL=/bin/zsh
g() { git -c init.defaultBranch=main -c commit.gpgsign=false "$@"; }

mkdir -p "$WORK/stubbin"
printf '#!/bin/sh\nexit 0\n' > "$WORK/stubbin/brew"
chmod +x "$WORK/stubbin/brew"
export PATH="$WORK/stubbin:$PATH"

write_gone_module() {
  local m="$1/modules/fx-gone"
  mkdir -p "$m/hooks" "$m/rules" "$m/fxdir"
  printf 'inner\n' > "$m/fxdir/inner.md"
  printf '#!/usr/bin/env python3\nimport sys\nsys.exit(0)\n' > "$m/hooks/fx-g.py"
  printf '# Gone rule\n\nPoints at paths that no longer exist.\n' > "$m/rules/fx-gone.md"
  printf '# Gone notes\n\nShipped text.\n' > "$m/rules/fx-gone-notes.md"
  cat > "$m/module.json" <<'JSON'
{
  "name": "fx-gone",
  "displayName": "Fixture gone",
  "description": "Synthetic module that is later removed from the repo.",
  "category": "core",
  "scope": ["global"],
  "dependencies": [],
  "files": {
    "hooks/fx-g.py": {"target": "hooks/fx-g.py", "type": "hook", "template": false},
    "rules/fx-gone.md": {"target": "rules/fx-gone.md", "type": "rule", "template": false},
    "rules/fx-gone-notes.md": {"target": "rules/fx-gone-notes.md", "type": "rule", "template": false},
    "fxdir/inner.md": {"target": "fxdir/inner.md", "type": "rule", "template": false},
    "settings.partial.json": {"target": "settings.json", "type": "config", "merge": true, "template": false}
  },
  "tags": ["fixture"],
  "configPrompts": []
}
JSON
  cat > "$m/settings.partial.json" <<'JSON'
{"hooks": {"SessionStart": [{"matcher": "", "hooks": [{"type": "command", "command": "python3 $HOME/.claude/hooks/fx-g.py", "timeout": 5000}]}]}}
JSON
}

reg_count() { jq --arg h "$2" '[.hooks[]?[]?.hooks[]?.command | select(contains($h))] | length' "$1"; }

# write_extra_module <root>: fx-extra, a module outside the preset for --add.
write_extra_module() {
  local m="$1/modules/fx-extra"
  mkdir -p "$m/rules"
  printf '# extra\n' > "$m/rules/fx-extra.md"
  cat > "$m/module.json" <<'JSON'
{"name": "fx-extra", "displayName": "Fixture extra", "description": "Synthetic.", "category": "core",
 "scope": ["global"], "dependencies": [],
 "files": {"rules/fx-extra.md": {"target": "rules/fx-extra.md", "type": "rule", "template": false}},
 "tags": ["fixture"], "configPrompts": []}
JSON
}

# new_case <name> <copy|link>: sets ROOT, CL, M, D and HOME; installs fx-guard + fx-gone.
new_case() {
  local name="$1" mode="$2" flag=""
  [ "$mode" = link ] && flag="--link"
  D="$WORK/$name"; ROOT="$D/root"
  export HOME="$D/home"; CL="$HOME/.claude"; M="$CL/.ccgm-manifest.json"
  mkdir -p "$CL"
  mini_root_build "$REPO_ROOT" "$ROOT"
  write_gone_module "$ROOT"; write_extra_module "$ROOT"
  printf '["fx-guard", "fx-gone"]\n' > "$ROOT/presets/fixture.json"
  g init -q "$ROOT"; g -C "$ROOT" add -A >/dev/null; g -C "$ROOT" commit -q -m init
  g init -q --bare "$D/origin.git"
  g -C "$ROOT" remote add origin "$D/origin.git"
  g -C "$ROOT" push -q origin main
  mini_root_install "$ROOT" $flag >"$D/install.log" 2>&1 || { fail "$name: install"; tail -5 "$D/install.log"; }
}
# drop_gone: upstream deletes fx-gone.
drop_gone() {
  rm -rf "$ROOT/modules/fx-gone"
  printf '["fx-guard"]\n' > "$ROOT/presets/fixture.json"
  g -C "$ROOT" add -A >/dev/null; g -C "$ROOT" commit -q -m "drop fx-gone"
  g -C "$ROOT" push -q origin main
}
prune() { CCGM_NON_INTERACTIVE=1 bash "${1:-$ROOT}/update.sh" --prune </dev/null >"$D/prune.log" 2>&1; }
drift() { CCGM_NON_INTERACTIVE=1 bash "${1:-$ROOT}/update.sh" </dev/null >"$D/drift.log" 2>&1; }
gone() { ! { [ -e "$1" ] || [ -L "$1" ]; }; }
in_modules() { jq -e --arg m "$1" '.modules | index($m)' "$M" >/dev/null; }

run_mode() {
  local mode="$1"
  echo "=== $mode mode ==="
  new_case "main-$mode" "$mode"
  [ -e "$CL/rules/fx-gone.md" ] && ok "$mode: fx-gone installed" || fail "$mode: fx-gone installed"

  # The user's own change to one installed file.
  if [ "$mode" = link ]; then
    rm -f "$CL/rules/fx-gone-notes.md"
    printf 'my own notes\n' > "$CL/rules/fx-gone-notes.md"
  else
    printf '\nmy own addition\n' >> "$CL/rules/fx-gone-notes.md"
  fi
  cp "$CL/rules/fx-gone-notes.md" "$D/notes.snap"
  drop_gone

  drift
  grep -q "fx-gone" "$D/drift.log" && grep -qi "retired" "$D/drift.log" \
    && ok "$mode: drift check names the retired module" || fail "$mode: drift check names the retired module"
  grep -q "No drift detected" "$D/drift.log" \
    && fail "$mode: drift check must not say 'No drift detected'" || ok "$mode: drift check is not clean"

  grep -q "1 file(s) kept, remove by hand" "$D/drift.log" \
    && ok "$mode: drift before prune counts only files prune would keep" || fail "$mode: drift before prune says: $(grep -i retired "$D/drift.log" | sed 's/\x1b\[[0-9;]*m//g' | head -2 | tr '\n' ' ')"

  prune
  [ $? -eq 0 ] && ok "$mode: update.sh --prune exits 0" || { fail "$mode: update.sh --prune exits 0"; tail -8 "$D/prune.log"; }
  gone "$CL/rules/fx-gone.md" && ok "$mode: rules/fx-gone.md removed" || fail "$mode: rules/fx-gone.md remains"
  gone "$CL/hooks/fx-g.py" && ok "$mode: hooks/fx-g.py removed" || fail "$mode: hooks/fx-g.py remains"
  gone "$CL/fxdir" && ok "$mode: empty directory fxdir removed" || fail "$mode: fxdir remains"
  [ -d "$CL/rules" ] && ok "$mode: standard rules/ directory kept" || fail "$mode: rules/ removed"
  [ "$(jq -c '[.hooks[]?[]?.hooks[]?.command | select(contains("fx-g.py"))] | length' "$CL/settings.json")" = "0" ] \
    && ok "$mode: fx-gone hook registration removed" || fail "$mode: fx-gone hook registration remains"
  [ "$(jq -c '[.hooks[]?[]?.hooks[]?.command | select(contains("fx-a.py"))] | length' "$CL/settings.json")" = "1" ] \
    && ok "$mode: fx-guard registration kept" || fail "$mode: fx-guard registration lost"
  [ -e "$CL/hooks/fx-a.py" ] && ok "$mode: fx-guard hook file kept" || fail "$mode: fx-guard hook file lost"
  [ "$(jq '[.mergedFiles[]?.partial | select(. != null)] | length' "$M")" = "1" ] \
    && ok "$mode: fx-gone's merge record dropped" || fail "$mode: merge records: $(jq -c '.mergedFiles' "$M")"

  cmp -s "$D/notes.snap" "$CL/rules/fx-gone-notes.md" \
    && ok "$mode: user-modified file survives unchanged" || fail "$mode: user-modified file was removed or changed"
  grep -q "fx-gone-notes.md" "$D/prune.log" && grep -qi "modified" "$D/prune.log" \
    && ok "$mode: prune reports the kept file as modified" || fail "$mode: prune does not report the kept file"
  in_modules fx-gone && ok "$mode: module stays in manifest while a file is kept" || fail "$mode: module left manifest with a kept file"
  jq -e --arg f "$CL/rules/fx-gone-notes.md" '.files | index($f)' "$M" >/dev/null \
    && ok "$mode: manifest still lists the kept file" || fail "$mode: manifest dropped the kept file"
  in_modules fx-guard && ok "$mode: manifest keeps fx-guard" || fail "$mode: manifest keeps fx-guard"

  drift
  grep -q "1 file(s) kept, remove by hand" "$D/drift.log" \
    && ok "$mode: drift reports the kept file" || fail "$mode: drift does not report the kept file"
  prune
  cmp -s "$D/notes.snap" "$CL/rules/fx-gone-notes.md" \
    && ok "$mode: modified file intact after second prune" || fail "$mode: modified file changed by second prune"

  rm -f "$CL/rules/fx-gone-notes.md"
  prune
  in_modules fx-gone && fail "$mode: module remains after the user removed the kept file" || ok "$mode: module retires once the kept file is gone"
  drift
  grep -qi "retired" "$D/drift.log" \
    && fail "$mode: drift still reports retired modules" || ok "$mode: drift is clean of retired modules"
}

run_mode copy
run_mode link

echo "=== F1: a carried file edited by the user is not blessed by --add ==="
new_case f1 copy
last="$(jq -r '.files[-1]' "$M")"
printf '\nMY PRECIOUS EDIT\n' >> "$last"; cp "$last" "$D/last.snap"
CCGM_NON_INTERACTIVE=1 CCGM_USERNAME=testuser CCGM_CODE_DIR="$HOME/code" CCGM_TIMEZONE=UTC \
  bash "$ROOT/start.sh" --add fx-extra </dev/null >"$D/add.log" 2>&1
[ "$(jq -r --arg f "$last" '.fileHashes[$f] // "none"' "$M")" != "$(shasum -a 256 "$last" | awk '{print $1}')" ] \
  && ok "F1: last carried file keeps its original hash" || fail "F1: last carried file was re-hashed from the edited bytes"
drop_gone; prune
[ -e "$last" ] && cmp -s "$D/last.snap" "$last" && ok "F1: edited file survives retirement" || fail "F1: edited file was deleted"

echo "=== F2: legacy copy install (no fileHashes) ==="
new_case f2 copy
jq 'del(.fileHashes)' "$M" > "$M.t" && mv "$M.t" "$M"
printf '\nmine\n' >> "$CL/rules/fx-gone-notes.md"; cp "$CL/rules/fx-gone-notes.md" "$D/notes.snap"
# Upstream edits a rule after install, then deletes the module: the install holds an older version.
printf '# Gone rule v2\n' > "$ROOT/modules/fx-gone/rules/fx-gone.md"
g -C "$ROOT" commit -qam "edit rule"
drop_gone; prune
gone "$CL/rules/fx-gone.md" && ok "F2: unchanged copy (older history version) removed" || fail "F2: unchanged copy remains"
gone "$CL/hooks/fx-g.py" && ok "F2: unchanged hook copy removed" || fail "F2: unchanged hook copy remains"
cmp -s "$D/notes.snap" "$CL/rules/fx-gone-notes.md" && ok "F2: modified copy kept" || fail "F2: modified copy lost"
in_modules fx-gone && ok "F2: module stays while a file is kept" || fail "F2: module dropped with a kept file"
[ "$(jq '[.files[] | select(contains("fx-gone"))] | length' "$M")" = "1" ] \
  && ok "F2: manifest lists only the kept file" || fail "F2: manifest files: $(jq -c '.files' "$M")"
grep -q "Kept (modified): rules/fx-gone-notes.md" "$D/prune.log" && ! grep -q "user changed" "$D/prune.log" \
  && ok "F2: report names only the file that differs" || fail "F2: report wording"

echo "=== F3: another checkout must not retire ==="
new_case f3 link
ROOT2="$D/root2"; g clone -q "$D/origin.git" "$ROOT2"
rm -rf "$ROOT2/modules/fx-gone"; printf '["fx-guard"]\n' > "$ROOT2/presets/fixture.json"
g -C "$ROOT2" commit -qam "branch without fx-gone"
g -C "$ROOT2" remote set-url origin "$ROOT2"; g -C "$ROOT2" fetch -q origin
CCGM_NON_INTERACTIVE=1 bash "$ROOT2/update.sh" --prune </dev/null >"$D/prune.log" 2>&1
[ $? -eq 0 ] && ok "F3: prune from another checkout exits 0" || fail "F3: prune from another checkout exits 0"
in_modules fx-gone && ok "F3: manifest keeps fx-gone" || fail "F3: manifest lost fx-gone"
[ -L "$CL/hooks/fx-g.py" ] && ok "F3: links kept" || fail "F3: links removed"
[ "$(jq -c '[.hooks[]?[]?.hooks[]?.command | select(contains("fx-g.py"))] | length' "$CL/settings.json")" = "1" ] \
  && ok "F3: registration kept" || fail "F3: registration removed"
grep -qi "not retiring" "$D/prune.log" && ok "F3: prune says why it skipped" || fail "F3: no reason printed"

echo "=== F4: registrations ==="
new_case f4 copy
printf '# mine\n' >> "$CL/hooks/fx-g.py"
jq '.hooks.PostToolUse = [{"matcher":"Edit","hooks":[{"type":"command","command":"python3 $HOME/.claude/hooks/fx-g.py --mine"}]}]' "$CL/settings.json" > "$CL/s.t" && mv "$CL/s.t" "$CL/settings.json"
drop_gone; prune
[ -e "$CL/hooks/fx-g.py" ] && ok "F4: edited hook file kept" || fail "F4: edited hook file removed"
[ "$(jq '[.hooks.SessionStart[]?.hooks[]?.command | select(contains("fx-g.py"))] | length' "$CL/settings.json")" = "1" ] \
  && ok "F4: registration of the kept hook stays" || fail "F4: registration of the kept hook dropped"
[ "$(jq '[.hooks.PostToolUse[]?.hooks[]?.command | select(contains("--mine"))] | length' "$CL/settings.json")" = "1" ] \
  && ok "F4: the user's own registration stays" || fail "F4: the user's own registration dropped"
new_case f4b link
jq '.hooks.PostToolUse = [{"matcher":"Edit","hooks":[{"type":"command","command":"python3 $HOME/.claude/hooks/fx-g.py --mine"}]}]' "$CL/settings.json" > "$CL/s.t" && mv "$CL/s.t" "$CL/settings.json"
drop_gone; prune
[ "$(jq '[.hooks.PostToolUse[]?.hooks[]?.command | select(contains("--mine"))] | length' "$CL/settings.json")" = "1" ] \
  && ok "F4: the user's own registration stays when the hook is removed" || fail "F4: the user's own registration dropped with the hook"

echo "=== F5: scope ==="
new_case f5a copy
mini_root_write_module "$ROOT" a b
g -C "$ROOT" add -A >/dev/null; g -C "$ROOT" commit -q -m "fx-guard drops fx-c"
drop_gone; prune
[ -e "$CL/hooks/fx-c.py" ] && ok "F5: a surviving module's dropped file is left alone" || fail "F5: surviving module's dropped file was removed"
new_case f5b copy
jq '.modules -= ["fx-guard"]' "$M" > "$M.t" && mv "$M.t" "$M"
drop_gone; prune
grep -q "removed 4 file(s)" "$D/prune.log" \
  && ok "F5: a module the user removed from the manifest is not retired" || fail "F5: files of a hand-removed module were deleted: $(grep -i 'removed' "$D/prune.log" | head -2 | tr '\n' ' ')"
new_case f5c copy
printf '{ not json' > "$ROOT/modules/fx-guard/module.json"
drop_gone; prune
in_modules fx-gone && [ -e "$CL/rules/fx-gone.md" ] && ok "F5: unreadable surviving module aborts retirement" || fail "F5: retired despite an unreadable module"

echo "=== F6: fileHashes that is not an object ==="
new_case f6 copy
jq '.fileHashes = []' "$M" > "$M.t" && mv "$M.t" "$M"
drop_gone; prune
grep -q "Cannot index" "$D/prune.log" && fail "F6: jq errors in prune output" || ok "F6: no jq errors"
[ "$(grep -c "fileHashes" "$D/prune.log")" = "1" ] && ok "F6: one warning" || fail "F6: warnings: $(grep -c fileHashes "$D/prune.log")"
gone "$CL/rules/fx-gone.md" && ok "F6: files still retire through git history" || fail "F6: file remains"

echo "=== N2: manifest with no mergedFiles falls back to git history ==="
new_case n2 copy
jq 'del(.fileHashes) | del(.mergedFiles)' "$M" > "$M.t" && mv "$M.t" "$M"
drop_gone; prune
[ "$(jq '[.hooks[]?[]?.hooks[]?.command | select(contains("fx-g.py"))] | length' "$CL/settings.json")" = "0" ] \
  && ok "N2: fx-gone registration removed without a merge record" || fail "N2: registration of the deleted hook remains"
[ "$(jq '[.hooks[]?[]?.hooks[]?.command | select(contains("fx-a.py"))] | length' "$CL/settings.json")" = "1" ] \
  && ok "N2: fx-guard registration kept" || fail "N2: fx-guard registration lost"

echo "=== N1: un-merge keeps entries a surviving module still supplies ==="
new_case n1 copy
jq '.permissions.allow=["Bash(ls:*)","Bash(only-gone:*)"]' "$ROOT/modules/fx-gone/settings.partial.json" > "$D/t" && mv "$D/t" "$ROOT/modules/fx-gone/settings.partial.json"
jq '.permissions.allow=["Bash(ls:*)"]' "$ROOT/modules/fx-guard/settings.partial.json" > "$D/t" && mv "$D/t" "$ROOT/modules/fx-guard/settings.partial.json"
g -C "$ROOT" add -A >/dev/null; g -C "$ROOT" commit -q -m perms; g -C "$ROOT" push -q origin main
rm -rf "$CL"; mkdir -p "$CL"
mini_root_install "$ROOT" >"$D/re.log" 2>&1
drop_gone; prune
[ "$(jq -c '.permissions.allow' "$CL/settings.json")" = '["Bash(ls:*)"]' ] \
  && ok "N1: shared permission stays, retired-only permission goes" || fail "N1: allow is $(jq -c '.permissions.allow' "$CL/settings.json")"

echo "=== N4: a module git history cannot see is reported ==="
new_case n4 copy
drop_gone
SH="$D/shallow"; g clone -q --depth 1 "file://$D/origin.git" "$SH"
jq --arg r "$SH" '.ccgmRoot=$r' "$M" > "$M.t" && mv "$M.t" "$M"
prune "$SH"; drift "$SH"
grep -q "fx-gone not found in git history; nothing retired" "$D/prune.log" \
  && ok "N4: prune reports the module" || fail "N4: prune is silent about the unknown module"
grep -q "fx-gone not found in git history; nothing retired" "$D/drift.log" && ! grep -q "No drift detected" "$D/drift.log" \
  && ok "N4: drift reports it and is not clean" || fail "N4: drift says clean or is silent"

echo ""
echo "==================================="
echo "  Results: $PASS passed, $FAIL failed"
echo "==================================="
[ "$FAIL" -eq 0 ]
