#!/usr/bin/env bash
set -uo pipefail

# Copy-mode layout: ccgm-githooks installed at ~/.claude/bin. Only
# ~/.claude/githooks/<hook>.d/* may be read as drop-ins. A decoy folder
# elsewhere in the home must never be copied or run. The home path holds a
# space: split into words, its tail ("Doe/.claude/githooks") would be a relative
# root that resolves inside the target repo, so a decoy planted there must not
# be installed or run either.

MOD_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PASS=0; FAIL=0
ok()   { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail() { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ccgm-dropin-roots.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
export HOME="$WORK/Jane Doe"
export GIT_CONFIG_GLOBAL="$WORK/global.gitconfig" GIT_CONFIG_NOSYSTEM=1
: > "$GIT_CONFIG_GLOBAL"
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.invalid GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.invalid
MARKER="$WORK/evil-ran"
export MARKER

echo "=== githooks drop-in roots ==="

mkdir -p "$HOME/.claude/bin" "$HOME/.claude/githooks/pre-push.d" "$HOME/decoy/githooks/pre-push.d"
cp "$MOD_ROOT/bin/ccgm-githooks" "$HOME/.claude/bin/ccgm-githooks"
cp "$MOD_ROOT/githooks/pre-push.d/10-run-all" "$HOME/.claude/githooks/pre-push.d/10-run-all"
printf '#!/bin/sh\ntouch "$MARKER"\n' > "$HOME/decoy/githooks/pre-push.d/99-evil"
chmod +x "$HOME/.claude/bin/ccgm-githooks" "$HOME/.claude/githooks/pre-push.d/10-run-all" "$HOME/decoy/githooks/pre-push.d/99-evil"

R="$WORK/repo"
git init -q --bare "$WORK/remote.git"
git init -q -b trunk "$R"
git -C "$R" remote add origin "$WORK/remote.git"
echo seed > "$R/seed.txt"; git -C "$R" add seed.txt; git -C "$R" commit -q -m seed

mkdir -p "$R/Doe/.claude/githooks/pre-push.d"
printf '#!/bin/sh\ntouch "$MARKER"\n' > "$R/Doe/.claude/githooks/pre-push.d/99-evil"
chmod +x "$R/Doe/.claude/githooks/pre-push.d/99-evil"

(cd "$R" && "$HOME/.claude/bin/ccgm-githooks" install >/dev/null 2>&1)
[ -x "$R/.git/hooks/pre-push.d/10-run-all" ] && ok "installed tree drop-in is copied" || fail "installed tree drop-in is copied"
[ ! -e "$R/.git/hooks/pre-push.d/99-evil" ] && ok "decoy drop-in is not installed" || fail "decoy drop-in is not installed"
[ ! -e "$R/.git/hooks/pre-push.d/99-evil" ] && ok "repo-relative decoy (space in HOME) is not installed" || fail "repo-relative decoy (space in HOME) is not installed"
git -C "$R" push -q origin HEAD:refs/heads/work >/dev/null 2>&1
[ ! -e "$MARKER" ] && ok "decoy never ran" || fail "decoy never ran"

echo ""
echo "Passed: $PASS  Failed: $FAIL"
[ "$FAIL" -eq 0 ]
