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
trap 'rm -rf "$WORK"' EXIT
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
  mkdir -p "$m/hooks" "$m/rules"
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

run_mode() {
  local mode="$1" flag="" ROOT="$WORK/$1/root"
  [ "$mode" = link ] && flag="--link"
  export HOME="$WORK/$mode/home"
  mkdir -p "$HOME/.claude"
  local CL="$HOME/.claude"
  echo "=== $mode mode ==="

  mini_root_build "$REPO_ROOT" "$ROOT"
  write_gone_module "$ROOT"
  printf '["fx-guard", "fx-gone"]\n' > "$ROOT/presets/fixture.json"
  g init -q "$ROOT"; g -C "$ROOT" add -A >/dev/null; g -C "$ROOT" commit -q -m init
  g init -q --bare "$WORK/$mode/origin.git"
  g -C "$ROOT" remote add origin "$WORK/$mode/origin.git"
  g -C "$ROOT" push -q origin main

  mini_root_install "$ROOT" $flag >"$WORK/$mode/install.log" 2>&1 \
    && ok "$mode: install exits 0" || { fail "$mode: install exits 0"; tail -5 "$WORK/$mode/install.log"; }
  [ -e "$CL/rules/fx-gone.md" ] && ok "$mode: fx-gone installed" || fail "$mode: fx-gone installed"

  # The user's own change to one installed file.
  if [ "$mode" = link ]; then
    rm -f "$CL/rules/fx-gone-notes.md"
    printf 'my own notes\n' > "$CL/rules/fx-gone-notes.md"
  else
    printf '\nmy own addition\n' >> "$CL/rules/fx-gone-notes.md"
  fi
  cp "$CL/rules/fx-gone-notes.md" "$WORK/$mode/notes.snap"

  # Upstream deletes the module.
  rm -rf "$ROOT/modules/fx-gone"
  printf '["fx-guard"]\n' > "$ROOT/presets/fixture.json"
  g -C "$ROOT" add -A >/dev/null; g -C "$ROOT" commit -q -m "drop fx-gone"
  g -C "$ROOT" push -q origin main

  CCGM_NON_INTERACTIVE=1 bash "$ROOT/update.sh" </dev/null >"$WORK/$mode/drift.log" 2>&1
  grep -q "fx-gone" "$WORK/$mode/drift.log" && grep -qi "retired" "$WORK/$mode/drift.log" \
    && ok "$mode: drift check names the retired module" || fail "$mode: drift check names the retired module"
  grep -q "No drift detected" "$WORK/$mode/drift.log" \
    && fail "$mode: drift check must not say 'No drift detected'" || ok "$mode: drift check is not clean"

  CCGM_NON_INTERACTIVE=1 bash "$ROOT/update.sh" --prune </dev/null >"$WORK/$mode/prune.log" 2>&1
  [ $? -eq 0 ] && ok "$mode: update.sh --prune exits 0" || { fail "$mode: update.sh --prune exits 0"; tail -8 "$WORK/$mode/prune.log"; }

  jq -e '.modules | index("fx-gone")' "$CL/.ccgm-manifest.json" >/dev/null \
    && fail "$mode: manifest still lists fx-gone" || ok "$mode: manifest drops fx-gone"
  jq -e '.modules | index("fx-guard")' "$CL/.ccgm-manifest.json" >/dev/null \
    && ok "$mode: manifest keeps fx-guard" || fail "$mode: manifest keeps fx-guard"
  { [ -e "$CL/rules/fx-gone.md" ] || [ -L "$CL/rules/fx-gone.md" ]; } \
    && fail "$mode: rules/fx-gone.md remains" || ok "$mode: rules/fx-gone.md removed"
  { [ -e "$CL/hooks/fx-g.py" ] || [ -L "$CL/hooks/fx-g.py" ]; } \
    && fail "$mode: hooks/fx-g.py remains" || ok "$mode: hooks/fx-g.py removed"
  [ "$(reg_count "$CL/settings.json" fx-g.py)" = "0" ] \
    && ok "$mode: fx-gone hook registration removed" || fail "$mode: fx-gone hook registration remains"
  [ "$(reg_count "$CL/settings.json" fx-a.py)" = "1" ] \
    && ok "$mode: fx-guard registration kept" || fail "$mode: fx-guard registration lost"
  [ -e "$CL/hooks/fx-a.py" ] && ok "$mode: fx-guard hook file kept" || fail "$mode: fx-guard hook file lost"

  cmp -s "$WORK/$mode/notes.snap" "$CL/rules/fx-gone-notes.md" \
    && ok "$mode: user-modified file survives unchanged" || fail "$mode: user-modified file was removed or changed"
  grep -q "fx-gone-notes.md" "$WORK/$mode/prune.log" \
    && ok "$mode: prune reports the kept file" || fail "$mode: prune does not report the kept file"
  grep -q "fx-gone" "$WORK/$mode/prune.log" \
    && ok "$mode: prune reports the retired module" || fail "$mode: prune does not report the retired module"
  jq -e --arg f "$CL/rules/fx-gone-notes.md" '.files | index($f)' "$CL/.ccgm-manifest.json" >/dev/null \
    && fail "$mode: manifest still owns the kept file" || ok "$mode: manifest releases the kept file"

  CCGM_NON_INTERACTIVE=1 bash "$ROOT/update.sh" </dev/null >"$WORK/$mode/drift2.log" 2>&1
  grep -qi "retired" "$WORK/$mode/drift2.log" \
    && fail "$mode: drift still reports retired modules after prune" || ok "$mode: drift clean of retired modules after prune"

  CCGM_NON_INTERACTIVE=1 bash "$ROOT/update.sh" --prune </dev/null >"$WORK/$mode/prune2.log" 2>&1
  [ $? -eq 0 ] && ok "$mode: second prune exits 0" || fail "$mode: second prune exits 0"
  cmp -s "$WORK/$mode/notes.snap" "$CL/rules/fx-gone-notes.md" \
    && ok "$mode: modified file still intact after second prune" || fail "$mode: modified file changed by second prune"
}

run_mode copy
run_mode link

echo ""
echo "==================================="
echo "  Results: $PASS passed, $FAIL failed"
echo "==================================="
[ "$FAIL" -eq 0 ]
