#!/usr/bin/env bash
set -uo pipefail

# Epic 27 (#1200): ccgm-githooks install. Plain and husky fixture repos, each
# with a local bare remote. Nothing here touches the real HOME or any global
# git config.

MOD_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BIN="$MOD_ROOT/bin/ccgm-githooks"
PASS=0
FAIL=0
ok()   { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail() { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ccgm-githooks.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
export HOME="$WORK/home"
mkdir -p "$HOME"
export GIT_CONFIG_GLOBAL="$WORK/global.gitconfig"
export GIT_CONFIG_NOSYSTEM=1
: > "$GIT_CONFIG_GLOBAL"
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.invalid
export GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.invalid
export HOOK_LOG="$WORK/hook.log"

# The fixture pushes to a branch named "work" on a local bare remote.
BR=work

# new_repo <name>: repo <WORK>/<name> with one commit and bare remote <name>.git
new_repo() {
  local r="$WORK/$1"
  git init -q --bare "$WORK/$1.git"
  git init -q -b trunk "$r"
  git -C "$r" remote add origin "$WORK/$1.git"
  echo seed > "$r/seed.txt"
  git -C "$r" add seed.txt
  git -C "$r" commit -q -m seed
}

dropin() { # repo hook name exit-code
  local d="$1/.git/hooks/$2.d"
  mkdir -p "$d"
  printf '#!/bin/sh\necho "%s" >> "$HOOK_LOG"\nexit %s\n' "$3" "$4" > "$d/$3"
  chmod +x "$d/$3"
}

push() { git -C "$1" push -q origin "HEAD:refs/heads/$BR" >/dev/null 2>&1; }
remote_has_branch() { git --git-dir="$WORK/$1.git" rev-parse -q --verify "refs/heads/$BR" >/dev/null 2>&1; }

echo "=== githooks dispatcher ==="

[ -x "$BIN" ] && ok "modules/githooks/bin/ccgm-githooks is executable" || fail "modules/githooks/bin/ccgm-githooks is executable"
[ -f "$MOD_ROOT/githooks/pre-push.d/10-run-all" ] && ok "shipped drop-in pre-push.d/10-run-all exists" || fail "shipped drop-in pre-push.d/10-run-all exists"

# ---------------------------------------------------------------- plain repo
new_repo plain
P="$WORK/plain"
(cd "$P" && "$BIN" install >"$WORK/plain.out" 2>&1)
RC=$?
[ "$RC" -eq 0 ] && ok "plain: install exits 0" || fail "plain: install exits 0 (got $RC)"

for h in pre-commit commit-msg pre-push; do
  [ -x "$P/.git/hooks/$h" ] && ok "plain: .git/hooks/$h written and executable" || fail "plain: .git/hooks/$h written and executable"
done

[ -z "$(git -C "$P" config --local --get core.hooksPath)" ] && ok "plain: no local core.hooksPath" || fail "plain: no local core.hooksPath"
[ -z "$(git config --file "$GIT_CONFIG_GLOBAL" --get core.hooksPath)" ] && ok "plain: no global core.hooksPath" || fail "plain: no global core.hooksPath"

# Name order, regardless of creation order.
: > "$HOOK_LOG"
dropin "$P" pre-commit 30-c 0
dropin "$P" pre-commit 10-a 0
dropin "$P" pre-commit 20-b 0
echo one >> "$P/seed.txt"
git -C "$P" add seed.txt
git -C "$P" commit -q -m one >/dev/null 2>&1
RC=$?
[ "$RC" -eq 0 ] && ok "plain: commit passes with passing drop-ins" || fail "plain: commit passes with passing drop-ins (got $RC)"
[ "$(tr '\n' ' ' < "$HOOK_LOG")" = "10-a 20-b 30-c " ] && ok "plain: pre-commit drop-ins run in name order" || fail "plain: pre-commit drop-ins run in name order (got: $(tr '\n' ' ' < "$HOOK_LOG"))"

# Stop at first failure.
: > "$HOOK_LOG"
dropin "$P" pre-commit 20-b 1
echo two >> "$P/seed.txt"
git -C "$P" add seed.txt
git -C "$P" commit -q -m two >/dev/null 2>&1
RC=$?
[ "$RC" -ne 0 ] && ok "plain: failing pre-commit drop-in blocks the commit" || fail "plain: failing pre-commit drop-in blocks the commit"
[ "$(tr '\n' ' ' < "$HOOK_LOG")" = "10-a 20-b " ] && ok "plain: dispatcher stops at the first failure" || fail "plain: dispatcher stops at the first failure (got: $(tr '\n' ' ' < "$HOOK_LOG"))"
rm -rf "$P/.git/hooks/pre-commit.d"
git -C "$P" commit -q -m two >/dev/null 2>&1

# commit-msg receives the message file.
: > "$HOOK_LOG"
mkdir -p "$P/.git/hooks/commit-msg.d"
printf '#!/bin/sh\n[ -f "$1" ] && echo msg-file-ok >> "$HOOK_LOG"\nexit 0\n' > "$P/.git/hooks/commit-msg.d/10-arg"
chmod +x "$P/.git/hooks/commit-msg.d/10-arg"
echo three >> "$P/seed.txt"
git -C "$P" add seed.txt
git -C "$P" commit -q -m three >/dev/null 2>&1
grep -qx msg-file-ok "$HOOK_LOG" && ok "plain: commit-msg drop-in receives the message file" || fail "plain: commit-msg drop-in receives the message file"
rm -rf "$P/.git/hooks/commit-msg.d"

# A failing pre-push drop-in blocks the push.
: > "$HOOK_LOG"
dropin "$P" pre-push 50-fail 1
push "$P"
RC=$?
[ "$RC" -ne 0 ] && ok "plain: failing pre-push drop-in blocks git push" || fail "plain: failing pre-push drop-in blocks git push"
remote_has_branch plain && fail "plain: blocked push left the remote untouched" || ok "plain: blocked push left the remote untouched"
rm -f "$P/.git/hooks/pre-push.d/50-fail"
push "$P"
RC=$?
[ "$RC" -eq 0 ] && remote_has_branch plain && ok "plain: push succeeds once the failing drop-in is gone" || fail "plain: push succeeds once the failing drop-in is gone"

# 10-run-all is inactive without tests/run-all.sh.
echo four >> "$P/seed.txt"
git -C "$P" commit -q -am four >/dev/null 2>&1
push "$P"
RC=$?
[ "$RC" -eq 0 ] && ok "plain: no tests/run-all.sh -> 10-run-all does not block push" || fail "plain: no tests/run-all.sh -> 10-run-all does not block push"

# 10-run-all is active with tests/run-all.sh.
new_repo gated
G="$WORK/gated"
mkdir -p "$G/tests/e2e"
printf '#!/bin/sh\necho run-all >> "$HOOK_LOG"\nexit "${RUN_ALL_EXIT:-0}"\n' > "$G/tests/run-all.sh"
printf '#!/bin/sh\necho "e2e $*" >> "$HOOK_LOG"\nexit 0\n' > "$G/tests/e2e/run.sh"
git -C "$G" add tests
git -C "$G" commit -q -m tests
(cd "$G" && "$BIN" install >/dev/null 2>&1)

: > "$HOOK_LOG"
RUN_ALL_EXIT=1 push "$G"
RC=$?
[ "$RC" -ne 0 ] && ok "gated: failing tests/run-all.sh blocks push" || fail "gated: failing tests/run-all.sh blocks push"
remote_has_branch gated && fail "gated: blocked push left the remote untouched" || ok "gated: blocked push left the remote untouched"
grep -q '^e2e' "$HOOK_LOG" && fail "gated: e2e not run after run-all fails" || ok "gated: e2e not run after run-all fails"

: > "$HOOK_LOG"
RUN_ALL_EXIT=0 push "$G"
RC=$?
[ "$RC" -eq 0 ] && ok "gated: passing tests/run-all.sh lets push through" || fail "gated: passing tests/run-all.sh lets push through"
[ "$(tr '\n' '|' < "$HOOK_LOG")" = "run-all|e2e --fast|" ] && ok "gated: runs run-all.sh then tests/e2e/run.sh --fast" || fail "gated: runs run-all.sh then e2e --fast (got: $(tr '\n' '|' < "$HOOK_LOG"))"

# ---------------------------------------------------------------- husky repo
new_repo husky
H="$WORK/husky"
mkdir -p "$H/.husky/_"
printf '#!/usr/bin/env sh\n. "$(dirname "$0")/h.sh"\n' > "$H/.husky/_/pre-push"
printf '#!/usr/bin/env sh\nexit 0\n' > "$H/.husky/pre-push"
chmod +x "$H/.husky/_/pre-push" "$H/.husky/pre-push"
git -C "$H" config core.hooksPath .husky/_
git -C "$H" add .husky
git -C "$H" commit -q -m husky

snap() { (cd "$H" && { find .git/hooks .husky -type f | sort | xargs cksum; cksum < .git/config; }) 2>&1; }
BEFORE="$(snap)"
(cd "$H" && "$BIN" install >"$WORK/husky.out" 2>&1)
RC=$?
AFTER="$(snap)"
[ "$RC" -eq 0 ] && ok "husky: install without --write exits 0" || fail "husky: install without --write exits 0 (got $RC)"
[ "$BEFORE" = "$AFTER" ] && ok "husky: install without --write changes nothing" || fail "husky: install without --write changes nothing"
[ -s "$WORK/husky.out" ] && grep -q '\.d' "$WORK/husky.out" && ok "husky: prints the line to add" || fail "husky: prints the line to add"
[ "$(git -C "$H" config --local --get core.hooksPath)" = ".husky/_" ] && ok "husky: local core.hooksPath untouched" || fail "husky: local core.hooksPath untouched"

(cd "$H" && "$BIN" install --write >"$WORK/husky-w.out" 2>&1)
RC=$?
AFTER_W="$(snap)"
[ "$RC" -eq 0 ] && ok "husky: install --write exits 0" || fail "husky: install --write exits 0 (got $RC)"
[ "$AFTER" != "$AFTER_W" ] && ok "husky: install --write changes the repo" || fail "husky: install --write changes the repo"
[ "$(git -C "$H" config --local --get core.hooksPath)" = ".husky/_" ] && ok "husky: --write keeps core.hooksPath" || fail "husky: --write keeps core.hooksPath"
[ -z "$(git config --file "$GIT_CONFIG_GLOBAL" --get core.hooksPath)" ] && ok "husky: no global core.hooksPath" || fail "husky: no global core.hooksPath"

echo ""
echo "Passed: $PASS  Failed: $FAIL"
[ "$FAIL" -eq 0 ]
