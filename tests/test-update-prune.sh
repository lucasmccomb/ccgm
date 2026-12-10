#!/usr/bin/env bash
set -uo pipefail

# Epic 2 (#1219), review of PR #1239: `update.sh --prune` prunes. It does not
# re-run the installer. tools/run/wave-gate.sh runs it at every wave gate, so a
# re-run that resets recorded answers, rewrites hand-edited files, drops
# modules added with --add, or widens the permission mode does damage at each
# gate.
#
# Setup, in a temp HOME against a temp git checkout: install the fixture
# preset (fx-guard, identity, remote-server, settings) in link mode, add one module
# outside the preset with --add, then move the install to non-default state.
# Then upstream drops one fx-guard hook, and update.sh --prune runs on the
# up-to-date path (local head equals origin/main).

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PASS=0
FAIL=0
ok()   { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail() { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

command -v jq >/dev/null || { echo "ERROR: jq is required"; exit 1; }
# shellcheck source=lib/mini_root.sh
. "$REPO_ROOT/tests/lib/mini_root.sh"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ccgm-update-prune.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
export TMPDIR="$WORK"
export HOME="$WORK/home"
mkdir -p "$HOME/.claude"
case "$HOME" in "$WORK"/*) ;; *) echo "refusing: HOME outside the temp dir"; exit 1 ;; esac

export GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME="Fixture" GIT_AUTHOR_EMAIL="fixture@example.com"
export GIT_COMMITTER_NAME="Fixture" GIT_COMMITTER_EMAIL="fixture@example.com"
export SHELL=/bin/zsh
g() { git -c init.defaultBranch=main -c commit.gpgsign=false "$@"; }

# brew stub: logs every call. A prune that reaches the installer's optional
# tool step would call it.
mkdir -p "$WORK/stubbin"
printf '#!/bin/sh\necho "brew $*" >> "%s/brew.log"\nexit 0\n' "$WORK" > "$WORK/stubbin/brew"
chmod +x "$WORK/stubbin/brew"
export PATH="$WORK/stubbin:$PATH"

# --- the checkout ---
ROOT="$WORK/root"
mini_root_build "$REPO_ROOT" "$ROOT"
cp -R "$REPO_ROOT/modules/identity" "$REPO_ROOT/modules/remote-server" "$REPO_ROOT/modules/settings" "$ROOT/modules/"
printf '["fx-guard", "identity", "remote-server", "settings"]\n' > "$ROOT/presets/fixture.json"
# fx-extra: a module the preset does not list, installed with --add.
mkdir -p "$ROOT/modules/fx-extra/hooks"
printf '#!/usr/bin/env python3\nimport sys\nsys.exit(0)\n' > "$ROOT/modules/fx-extra/hooks/fx-x.py"
cat > "$ROOT/modules/fx-extra/module.json" <<'JSON'
{
  "name": "fx-extra",
  "displayName": "Fixture extra",
  "description": "Synthetic module installed with --add.",
  "category": "core",
  "scope": ["global"],
  "dependencies": [],
  "files": {
    "hooks/fx-x.py": {"target": "hooks/fx-x.py", "type": "hook", "template": false},
    "settings.partial.json": {"target": "settings.json", "type": "config", "merge": true, "template": false}
  },
  "tags": ["fixture"],
  "configPrompts": []
}
JSON
cat > "$ROOT/modules/fx-extra/settings.partial.json" <<'JSON'
{"hooks": {"SessionStart": [{"matcher": "", "hooks": [{"type": "command", "command": "python3 $HOME/.claude/hooks/fx-x.py", "timeout": 5000}]}]}}
JSON
g init -q "$ROOT"
g -C "$ROOT" add -A >/dev/null
g -C "$ROOT" commit -q -m "fixture: initial"
g init -q --bare "$WORK/origin.git"
g -C "$ROOT" remote add origin "$WORK/origin.git"
g -C "$ROOT" push -q origin main

# --- install, then move to non-default state ---
ENVV=(CCGM_NON_INTERACTIVE=1 CCGM_USERNAME=testuser CCGM_CODE_DIR="$HOME/code" CCGM_TIMEZONE=UTC)
env "${ENVV[@]}" bash "$ROOT/start.sh" --preset fixture --scope global --link </dev/null >"$WORK/install.log" 2>&1 \
  && ok "install: fixture preset exits 0" || fail "install: fixture preset exits 0"
env "${ENVV[@]}" bash "$ROOT/start.sh" --link --add fx-extra </dev/null >"$WORK/add.log" 2>&1 \
  && ok "install: --add fx-extra exits 0" || fail "install: --add fx-extra exits 0"
jq -e '.modules | index("fx-extra")' "$HOME/.claude/.ccgm-manifest.json" >/dev/null \
  && ok "install: manifest lists fx-extra" || fail "install: manifest lists fx-extra"

CL="$HOME/.claude"
{
  echo "CCGM_SYNC_CANONICAL=off"
  echo "CCGM_MODULE_remote-server____REMOTE_HOST__=host.example.test"
  echo "CCGM_MODULE_remote-server____REMOTE_USER__=remoteuser"
  echo "CCGM_MODULE_remote-server____REMOTE_ALIAS__=my-remote"
  echo "CCGM_MODULE_identity__personalizeIdentity=yes"
} >> "$CL/.ccgm.env"
sed -i.bak 's/^CCGM_DEFAULT_MODE=.*/CCGM_DEFAULT_MODE=auto/' "$CL/.ccgm.env" && rm -f "$CL/.ccgm.env.bak"
jq '.permissions.defaultMode = "auto"' "$CL/settings.json" > "$CL/settings.json.new" && mv "$CL/settings.json.new" "$CL/settings.json"
printf '# Human Context\n\nHand-edited facts the installer must never overwrite.\n' > "$CL/rules/human-context.md"
printf '# Soul\n\nHand-edited soul text.\n' > "$CL/rules/soul.md"
# Remove the shell aliases so a re-run of the installer would add them back.
grep -v 'alias ccgms\?=' "$HOME/.zshrc" > "$HOME/.zshrc.new" 2>/dev/null; mv "$HOME/.zshrc.new" "$HOME/.zshrc"
for f in .ccgm.env rules/human-context.md rules/soul.md; do cp "$CL/$f" "$WORK/snap-$(basename "$f")"; done
cp "$HOME/.zshrc" "$WORK/snap-zshrc"
: > "$WORK/brew.log"

# --- upstream drops fx-b; the checkout and origin agree ---
mini_root_write_module "$ROOT" a c
g -C "$ROOT" add -A >/dev/null
g -C "$ROOT" commit -q -m "fixture: drop fx-b"
g -C "$ROOT" push -q origin main

echo "--- update.sh --prune, up to date ---"
CCGM_NON_INTERACTIVE=1 bash "$ROOT/update.sh" --prune </dev/null >"$WORK/prune.log" 2>&1
[ $? -eq 0 ] && ok "update.sh --prune exits 0" || { fail "update.sh --prune exits 0"; tail -8 "$WORK/prune.log"; }

cmp -s "$WORK/snap-.ccgm.env" "$CL/.ccgm.env" \
  && ok ".ccgm.env is byte-identical" || fail ".ccgm.env changed: $(diff "$WORK/snap-.ccgm.env" "$CL/.ccgm.env" | head -6 | tr '\n' ' ')"
cmp -s "$WORK/snap-human-context.md" "$CL/rules/human-context.md" \
  && ok "hand-edited human-context.md is unchanged" || fail "hand-edited human-context.md was overwritten"
cmp -s "$WORK/snap-soul.md" "$CL/rules/soul.md" \
  && ok "hand-edited soul.md is unchanged" || fail "hand-edited soul.md was overwritten"

jq -e '.modules | index("fx-extra")' "$CL/.ccgm-manifest.json" >/dev/null \
  && ok "manifest still lists the --add module" || fail "manifest lost the --add module"
[ -L "$CL/hooks/fx-x.py" ] && ok "the --add module's hook file remains" || fail "the --add module's hook file is gone"
n="$(jq '[.hooks[]?[]?.hooks[]?.command | select(contains("fx-x.py"))] | length' "$CL/settings.json")"
[ "$n" = "1" ] && ok "the --add module's registration remains" || fail "the --add module's registration count is $n, expected 1"

mode="$(jq -r '.permissions.defaultMode' "$CL/settings.json")"
[ "$mode" = "auto" ] && ok "permissions.defaultMode stays auto" || fail "permissions.defaultMode is '$mode', expected auto"

[ ! -s "$WORK/brew.log" ] && ok "no brew call" || fail "brew was called: $(head -2 "$WORK/brew.log" | tr '\n' ' ')"
cmp -s "$WORK/snap-zshrc" "$HOME/.zshrc" && ok "no alias step: rc file unchanged" || fail "rc file changed (alias step ran)"

n="$(jq '[.hooks[]?[]?.hooks[]?.command | select(contains("fx-b.py"))] | length' "$CL/settings.json")"
[ "$n" = "0" ] && ok "stale registration for the dropped hook is pruned" || fail "stale registration for the dropped hook remains ($n)"
for h in fx-a.py fx-c.py; do
  n="$(jq --arg h "$h" '[.hooks[]?[]?.hooks[]?.command | select(contains($h))] | length' "$CL/settings.json")"
  [ "$n" = "1" ] && ok "$h keeps one registration" || fail "$h registration count is $n, expected 1"
done

echo ""
echo "==================================="
echo "  Results: $PASS passed, $FAIL failed"
echo "==================================="
[ "$FAIL" -eq 0 ]
