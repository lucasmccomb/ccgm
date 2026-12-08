# Shared fixture helpers for tools/run/tests/test_*.sh. Source it; do not run it.
#
# Builds, under one temp dir:
#   $FX/home                 a temp HOME with .claude/settings.json
#   $FX/origin/ccgm.git      a local bare "origin"
#   $FX/seed                 a working clone used to push new commits to origin
#   $FX/home/code/ccgm       the fixture canonical clone (CCGM_CANONICAL_DIR)
#   $FX/stubbin              stubs for update.sh and ccgm-doctor, first on PATH
#   $FX/stub.log             one line per stub run: "<name> args=<args> head=<sha>"
#
# Nothing here writes outside $FX. Git identity comes from env vars, never
# from global config, and HOME points into $FX before any git command runs.

FX_REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"

PASS=0
FAIL=0
pass() { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail() { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }
finish() {
  echo ""
  echo "$(basename "$0"): $PASS passed, $FAIL failed"
  [ "$FAIL" -eq 0 ]
}

fx_git() { git -c init.defaultBranch=main -c commit.gpgsign=false -c tag.gpgsign=false "$@"; }

# fx_setup: create the temp tree and export HOME, CCGM_CANONICAL_DIR, PATH, STUB_LOG.
fx_setup() {
  FX="$(mktemp -d "${TMPDIR:-/tmp}/ccgm-run-tools.XXXXXX")"
  trap 'rm -rf "$FX"' EXIT
  export HOME="$FX/home"
  export GIT_CONFIG_NOSYSTEM=1
  export GIT_AUTHOR_NAME="Fixture Author" GIT_AUTHOR_EMAIL="fixture@example.com"
  export GIT_COMMITTER_NAME="Fixture Author" GIT_COMMITTER_EMAIL="fixture@example.com"
  unset CCGM_HOME CCGM_SYNC_CANONICAL
  mkdir -p "$HOME/.claude" "$HOME/code" "$FX/origin" "$FX/stubbin"
  export CCGM_CANONICAL_DIR="$HOME/code/ccgm"
  export STUB_LOG="$FX/stub.log"
  : > "$STUB_LOG"
  printf '{\n  "hooks": {},\n  "fixture": "original settings"\n}\n' > "$HOME/.claude/settings.json"
  fx_write_stubs
  export PATH="$FX/stubbin:$PATH"
}

# The stubs log their name, arguments and the canonical clone's head at run time.
fx_stub_body() {
  cat <<'EOF'
#!/bin/sh
head=$(git -C "$CCGM_CANONICAL_DIR" rev-parse HEAD 2>/dev/null)
echo "STUBNAME args=$* head=$head" >> "$STUB_LOG"
exit "${STUB_RC_STUBNAME:-0}"
EOF
}

fx_write_stubs() {
  fx_stub_body | sed -e 's/STUB_RC_STUBNAME/STUB_RC_UPDATE/' -e 's/STUBNAME/update.sh/' > "$FX/stubbin/update.sh"
  fx_stub_body | sed -e 's/STUB_RC_STUBNAME/STUB_RC_DOCTOR/' -e 's/STUBNAME/ccgm-doctor/' > "$FX/stubbin/ccgm-doctor"
  chmod +x "$FX/stubbin/update.sh" "$FX/stubbin/ccgm-doctor"
  mkdir -p "$HOME/.claude/bin"
  cp "$FX/stubbin/ccgm-doctor" "$HOME/.claude/bin/ccgm-doctor"
}

# fx_canonical [populate-cmd]: bare origin, seed clone, canonical clone.
# populate-cmd, when given, runs in the seed dir before the first commit.
# Sets OLD_HEAD to the canonical clone's head.
fx_canonical() {
  fx_git init -q --bare "$FX/origin/ccgm.git"
  fx_git init -q "$FX/seed"
  (
    cd "$FX/seed" || exit 1
    cp "$FX/stubbin/update.sh" update.sh
    echo "fixture canonical clone" > README.md
    if [ -n "${1:-}" ]; then eval "$1"; fi
    fx_git add -A >/dev/null
    fx_git commit -q -m "fixture: initial"
    fx_git remote add origin "$FX/origin/ccgm.git"
    fx_git push -q origin main
  ) || return 1
  fx_git clone -q "$FX/origin/ccgm.git" "$CCGM_CANONICAL_DIR"
  OLD_HEAD="$(git -C "$CCGM_CANONICAL_DIR" rev-parse HEAD)"
}

# fx_advance_origin: push one new commit to origin. Sets NEW_HEAD.
fx_advance_origin() {
  (
    cd "$FX/seed" || exit 1
    echo "change $(date +%s) $$" >> README.md
    fx_git commit -q -am "fixture: advance"
    fx_git push -q origin main
  ) || return 1
  NEW_HEAD="$(git -C "$FX/seed" rev-parse HEAD)"
}
