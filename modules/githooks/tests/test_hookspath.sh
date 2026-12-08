#!/usr/bin/env bash
set -uo pipefail

# ccgm-githooks and core.hooksPath: a global value is refused (the folder is
# shared by every repo); husky --write inserts its line before a top-level
# exit and refuses an indented exit. Temp HOME and fixture configs only.

MOD_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BIN="$MOD_ROOT/bin/ccgm-githooks"
PASS=0; FAIL=0
ok()   { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail() { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ccgm-hookspath.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
export HOME="$WORK/home"
mkdir -p "$HOME"
export GIT_CONFIG_GLOBAL="$WORK/global.gitconfig" GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.invalid GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.invalid
: > "$GIT_CONFIG_GLOBAL"

new_repo() {
  git init -q -b trunk "$WORK/$1"
  echo seed > "$WORK/$1/seed.txt"
  git -C "$WORK/$1" add seed.txt
  git -C "$WORK/$1" commit -q -m seed
}

echo "=== githooks hooksPath handling ==="

# --- global core.hooksPath is refused, with and without --write ---
SHARED="$WORK/shared-hooks"
mkdir -p "$SHARED"
printf '#!/bin/sh\necho shared\n' > "$SHARED/pre-push"
chmod +x "$SHARED/pre-push"
git config --file "$GIT_CONFIG_GLOBAL" core.hooksPath "$SHARED"
new_repo g
BEFORE="$(cksum < "$SHARED/pre-push")"
for flag in "" "--write"; do
  (cd "$WORK/g" && "$BIN" install $flag >"$WORK/g.out" 2>&1)
  RC=$?
  [ "$RC" -ne 0 ] && ok "global hooksPath: install $flag refuses (exit $RC)" || fail "global hooksPath: install $flag refuses"
  grep -qi global "$WORK/g.out" && ok "global hooksPath: message names the scope ($flag)" || fail "global hooksPath: message names the scope ($flag)"
done
[ "$BEFORE" = "$(cksum < "$SHARED/pre-push")" ] && ok "global hooksPath: shared hook file unchanged" || fail "global hooksPath: shared hook file unchanged"
[ ! -e "$WORK/g/.git/hooks/pre-push" ] && ok "global hooksPath: repo hooks untouched" || fail "global hooksPath: repo hooks untouched"
: > "$GIT_CONFIG_GLOBAL"

# --- husky --write: line goes before a top-level exit ---
husky_repo() { # name, hook-file content (printf format)
  new_repo "$1"
  mkdir -p "$WORK/$1/.husky/_"
  printf "$2" > "$WORK/$1/.husky/pre-push"
  git -C "$WORK/$1" config core.hooksPath .husky/_
}

husky_repo e '#!/usr/bin/env sh\necho before\nexit 0'
(cd "$WORK/e" && "$BIN" install --write >/dev/null 2>&1)
RC=$?
F="$WORK/e/.husky/pre-push"
[ "$RC" -eq 0 ] && ok "husky: --write exits 0 with a trailing exit" || fail "husky: --write exits 0 with a trailing exit (got $RC)"
LN_ADD="$(grep -n 'ccgm-githooks' "$F" | head -1 | cut -d: -f1)"
LN_EXIT="$(grep -n '^exit' "$F" | head -1 | cut -d: -f1)"
[ -n "$LN_ADD" ] && [ -n "$LN_EXIT" ] && [ "$LN_ADD" -lt "$LN_EXIT" ] && ok "husky: dispatcher line sits before exit" || fail "husky: dispatcher line sits before exit ($LN_ADD vs $LN_EXIT)"
[ "$(grep -c '^echo before$' "$F")" = 1 ] && [ "$(grep -c '^exit 0$' "$F")" = 1 ] && ok "husky: original lines intact" || fail "husky: original lines intact"

husky_repo n '#!/usr/bin/env sh\necho before'
(cd "$WORK/n" && "$BIN" install --write >/dev/null 2>&1)
[ "$(grep -c '^echo before$' "$WORK/n/.husky/pre-push")" = 1 ] && grep -q '^\[ ! -x' "$WORK/n/.husky/pre-push" && ok "husky: no trailing newline, line starts on its own line" || fail "husky: no trailing newline, line starts on its own line"

# --- indented exit: unknown shape, refuse and change nothing ---
husky_repo i '#!/usr/bin/env sh\nif [ -n "$X" ]; then\n  exit 0\nfi\n'
BEFORE="$(cksum < "$WORK/i/.husky/pre-push")"
(cd "$WORK/i" && "$BIN" install --write >/dev/null 2>&1)
RC=$?
[ "$RC" -ne 0 ] && ok "husky: indented exit is refused" || fail "husky: indented exit is refused"
[ "$BEFORE" = "$(cksum < "$WORK/i/.husky/pre-push")" ] && ok "husky: refused file unchanged" || fail "husky: refused file unchanged"

echo ""
echo "Passed: $PASS  Failed: $FAIL"
[ "$FAIL" -eq 0 ]
