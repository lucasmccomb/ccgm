#!/usr/bin/env bash
# Headless end-to-end test for the app-improve module (issue #1236, plan
# sections 8 and 9).
#
# Each fixture under tests/fixtures/app-improve/ is copied into a temp git
# repo whose origin is a github.com URL that `insteadOf` sends to a local bare
# repo. `app-improve init` runs from this repo's module path. The real daemon
# (`app-improve serve`) runs with a fake `claude` that applies a fixed text
# edit and a recording `gh`. State and config dirs are temp dirs.
#
#   1. init on both fixtures succeeds and a second run changes nothing
#   2. intake rejection matrix over plain HTTP; the queue stays empty
#   3. vite-app, land dev-tree: the widget (headless Chromium) submits a
#      request; the status sequence, the HMR text change without a reload,
#      the gh issue then draft PR calls, and Undo restoring the text
#   4. npm-workspaces, land pr-review: a branch and a draft PR, dev tree unchanged
#   5. `vite build` output of both fixtures has no widget or plugin code
#
# Sandbox: macOS runs setup and checks under sandbox-exec. Linux uses bwrap
# when it works; otherwise it falls back to the test-only no-sandbox escape
# and says so, unless APP_IMPROVE_E2E_REQUIRE_SANDBOX=1 makes that a failure.
#
# Missing node, npm or the Playwright toolchain: skip, or fail when
# CCGM_E2E_REQUIRED=1 (set in CI).

set -euo pipefail

E2E_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$E2E_DIR/../.." && pwd)"
MODULE="$REPO_ROOT/modules/app-improve"
CLI="$MODULE/bin/app-improve"
FIXTURES="$REPO_ROOT/tests/fixtures/app-improve"
LIKEC4="$REPO_ROOT/modules/orrery/skills/orrery/scripts/likec4.sh"
HELPER="$E2E_DIR/app_improve_e2e.py"
REQUIRED="${CCGM_E2E_REQUIRED:-0}"

OLD_TEXT="Hello from the fixture"
NEW_TEXT="Hello from app-improve"
REQUEST_TEXT="Change the greeting"

absent() {
  if [ "$REQUIRED" = "1" ]; then
    echo "FAIL: $1 (CCGM_E2E_REQUIRED=1 treats this as a failure)" >&2
    exit 1
  fi
  echo "skip: $1 - app-improve E2E not run (set CCGM_E2E_REQUIRED=1 to fail instead)"
  exit 0
}

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

pass() {
  echo "  ok: $*"
}

# --- prerequisites -----------------------------------------------------------

command -v node >/dev/null 2>&1 || absent "node not found"
command -v npm >/dev/null 2>&1 || absent "npm not found"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || absent "python3 3.10 or later not found"
[ -f "$LIKEC4" ] || absent "orrery toolchain script not found at $LIKEC4"
if ! TOOLCHAIN_DIR="$(bash "$LIKEC4" --print-toolchain-dir 2>/dev/null)" || [ -z "$TOOLCHAIN_DIR" ] \
  || [ ! -d "$TOOLCHAIN_DIR/node_modules/playwright" ]; then
  absent "orrery playwright toolchain is not installed"
fi
probe=0
NODE_PATH="$TOOLCHAIN_DIR/node_modules" node -e '
const fs = require("fs");
process.exit(fs.existsSync(require("playwright").chromium.executablePath()) ? 0 : 3);
' || probe=$?
[ "$probe" = "0" ] || absent "playwright chromium is not installed (bash $LIKEC4 playwright install chromium)"

case "$(uname -s)" in
  Darwin) SANDBOX="sandbox-exec" ;;
  Linux)
    if command -v bwrap >/dev/null 2>&1 \
      && bwrap --ro-bind / / --dev /dev --proc /proc --unshare-pid --unshare-net --unshare-ipc --new-session \
        true >/dev/null 2>&1; then
      SANDBOX="bwrap"
    elif [ "${APP_IMPROVE_E2E_REQUIRE_SANDBOX:-0}" = "1" ]; then
      fail "bwrap is missing or cannot create namespaces, and APP_IMPROVE_E2E_REQUIRE_SANDBOX=1"
    else
      SANDBOX="none (APP_IMPROVE_TEST_NO_SANDBOX: bwrap is missing or cannot create namespaces)"
      export APP_IMPROVE_TESTING=1 APP_IMPROVE_TEST_NO_SANDBOX=1
    fi
    ;;
  *) absent "unsupported OS $(uname -s)" ;;
esac
echo "app-improve E2E: sandbox for setup and checks: $SANDBOX"

# --- temp world ----------------------------------------------------------------

# Short path under /tmp: unix socket paths are capped at 104 bytes on macOS.
WORK="$(mktemp -d /tmp/aie2e.XXXXXX)"
WORK="$(cd "$WORK" && pwd -P)"
PIDS=()

cleanup() {
  local status=$?
  local pid
  for pid in "${PIDS[@]+"${PIDS[@]}"}"; do
    kill "$pid" 2>/dev/null || true
  done
  for pid in "${PIDS[@]+"${PIDS[@]}"}"; do
    wait "$pid" 2>/dev/null || true
  done
  if [ "$status" -ne 0 ] && [ -f "$WORK/daemon.log" ]; then
    echo "--- daemon output ---" >&2
    tail -n 40 "$WORK/daemon.log" >&2 || true
    tail -n 40 "$WORK/s/daemon.log" >&2 || true
  fi
  rm -rf "$WORK"
  exit "$status"
}
trap cleanup EXIT

export APP_IMPROVE_STATE_DIR="$WORK/s"
export APP_IMPROVE_CONFIG_DIR="$WORK/c"
export GIT_CONFIG_NOSYSTEM=1
export GIT_CONFIG_GLOBAL="$WORK/gitconfig"
unset GIT_CONFIG_COUNT GIT_CONFIG_KEY_0 GIT_CONFIG_VALUE_0 GIT_DIR GIT_WORK_TREE
git config --file "$GIT_CONFIG_GLOBAL" user.name "E2E Test"
git config --file "$GIT_CONFIG_GLOBAL" user.email "e2e@example.com"
git config --file "$GIT_CONFIG_GLOBAL" commit.gpgsign false
git config --file "$GIT_CONFIG_GLOBAL" init.defaultBranch main

BIN="$WORK/bin"
mkdir -p "$BIN"
PY="$(command -v python3)"

# Fake claude: replaces behavior.json's "old" with "new" in its "file" under
# the job worktree, then reports success in stream-json.
cat >"$BIN/claude" <<EOF
#!$PY
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
beh = json.load(open(os.path.join(here, "behavior.json")))
with open(os.path.join(here, "claude-calls.jsonl"), "a") as fh:
    fh.write(json.dumps({"cwd": os.getcwd()}) + "\n")
path = beh["file"]
text = open(path).read()
open(path, "w").write(text.replace(beh["old"], beh["new"]))
print(json.dumps({"type": "system", "subtype": "init"}), flush=True)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "total_cost_usd": 0.01, "result": "ok", "permission_denials": []}), flush=True)
EOF

# Recording gh: logs argv and cwd; prints issue and PR URLs for the repo
# named by the checkout folder.
cat >"$BIN/gh" <<EOF
#!$PY
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
if "-" in sys.argv:
    sys.stdin.read()
with open(os.path.join(here, "gh-calls.jsonl"), "a") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd()}) + "\n")
repo = "https://github.com/example-owner/" + os.path.basename(os.getcwd())
if sys.argv[1:3] == ["issue", "create"]:
    print(repo + "/issues/7")
elif sys.argv[1:3] == ["pr", "create"]:
    print(repo + "/pull/8")
EOF
chmod +x "$BIN/claude" "$BIN/gh"
export APP_IMPROVE_CLAUDE_BIN="$BIN/claude"
export APP_IMPROVE_GH_BIN="$BIN/gh"

set_behavior() { # file old new
  python3 -c 'import json, sys; json.dump({"file": sys.argv[2], "old": sys.argv[3], "new": sys.argv[4]}, open(sys.argv[1], "w"))' \
    "$BIN/behavior.json" "$1" "$2" "$3"
}

free_port() {
  python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()'
}

# make_repo NAME: copy the fixture into $WORK/NAME, commit it on main and push
# to a bare repo behind a github.com origin URL.
make_repo() {
  local name="$1" repo="$WORK/$1" remote="$WORK/$1-remote.git" url
  url="https://github.com/example-owner/$name.git"
  cp -R "$FIXTURES/$name" "$repo"
  rm -rf "$repo/node_modules" "$repo/dist" "$repo"/apps/*/node_modules "$repo"/apps/*/dist
  git -C "$repo" init -q -b main
  git -C "$repo" add -A
  git -C "$repo" commit -q -m "fixture"
  git init -q --bare "$remote"
  git -C "$repo" remote add origin "$url"
  git -C "$repo" config "url.$remote.insteadOf" "$url"
  git -C "$repo" push -q origin main
}

# init_twice NAME: init succeeds, then a second run reports no changes and
# leaves the tree as it was.
init_twice() {
  local repo="$WORK/$1" out before after
  out="$(python3 "$CLI" init --path "$repo")" || fail "init on $1: $out"
  echo "$out" | grep -q "done: write .app-improve.json" || fail "init on $1 wrote no config: $out"
  echo "$out" | grep -q "add appImprove() as the first Vite plugin" || fail "init on $1 did not edit the Vite config: $out"
  before="$(git -C "$repo" status --porcelain)"
  out="$(python3 "$CLI" init --path "$repo")" || fail "second init on $1: $out"
  echo "$out" | grep -q "already initialized" || fail "second init on $1 was not a no-op: $out"
  after="$(git -C "$repo" status --porcelain)"
  [ "$before" = "$after" ] || fail "second init on $1 changed the tree"
  pass "init on $1 succeeds and is idempotent"
}

commit_all() { # repo message
  git -C "$1" add -A
  git -C "$1" commit -q -m "$2"
  git -C "$1" push -q origin main
}

start_vite() { # app_dir port vite_bin
  (cd "$1" && exec "$3" --port "$2" --strictPort --host 127.0.0.1 >"$WORK/vite-$2.log" 2>&1) &
  PIDS+=("$!")
  python3 "$HELPER" wait-page "$2" >/dev/null || { tail -n 30 "$WORK/vite-$2.log" >&2; fail "vite on port $2 did not start"; }
}

job_count() {
  python3 "$CLI" status --limit 1000 | grep -cE '^[0-9a-f]{32} ' || true
}

# --- 1. fixtures and init -------------------------------------------------------

echo "== init"
make_repo vite-app
make_repo npm-workspaces
init_twice vite-app
init_twice npm-workspaces

# enable-dev-tree needs a passing doctor (a real login); the test commits the config itself.
python3 - "$WORK/vite-app/.app-improve.json" <<'EOF'
import json, sys
cfg = json.load(open(sys.argv[1]))
assert cfg["land"] == "pr-review" and cfg["worktreeSetup"] == [["npm", "ci"]], cfg
cfg["land"] = "dev-tree"
json.dump(cfg, open(sys.argv[1], "w"), indent=2)
EOF
commit_all "$WORK/vite-app" "add app-improve (dev-tree)"
commit_all "$WORK/npm-workspaces" "add app-improve"
grep -q '"apps/web"' "$WORK/npm-workspaces/.app-improve.json" || fail "workspace init did not pick apps/web"

echo "== npm ci in the dev checkouts"
(cd "$WORK/vite-app" && npm ci --no-audit --no-fund --loglevel=error) >/dev/null
(cd "$WORK/npm-workspaces" && npm ci --no-audit --no-fund --loglevel=error) >/dev/null
pass "dependencies installed"

# --- daemon and dev server ------------------------------------------------------

echo "== daemon"
python3 "$CLI" serve >"$WORK/daemon.log" 2>&1 &
PIDS+=("$!")
python3 "$HELPER" wait-health "$APP_IMPROVE_STATE_DIR/daemon.sock" >/dev/null || fail "daemon did not start"
pass "daemon answers /health"

VITE_PORT="$(free_port)"
start_vite "$WORK/vite-app" "$VITE_PORT" "$WORK/vite-app/node_modules/.bin/vite"
pass "vite dev server injects the widget (port $VITE_PORT)"

# --- 2. intake rejection matrix -------------------------------------------------

echo "== intake rejection matrix"
python3 "$HELPER" matrix "$VITE_PORT"
[ "$(job_count)" = "0" ] || fail "the queue is not empty after the rejection matrix: $(python3 "$CLI" status)"
pass "queue is empty after the matrix"

# --- 3. dev-tree flow through the widget -----------------------------------------

echo "== dev-tree flow (headless Chromium)"
set_behavior "src/message.js" "$OLD_TEXT" "$NEW_TEXT"
base_sha="$(git -C "$WORK/vite-app" rev-parse HEAD)"
result="$(NODE_PATH="$TOOLCHAIN_DIR/node_modules" node "$E2E_DIR/app_improve_e2e.mjs" \
  "http://127.0.0.1:$VITE_PORT/" "$OLD_TEXT" "$NEW_TEXT" "$REQUEST_TEXT")" \
  || fail "browser flow failed (job: $(python3 "$CLI" status --app vite-app))"
echo "  browser: $result"
pass "status sequence queued, setup, running, checking, landing, landed"
pass "page text changed through HMR without a reload, and Undo restored it"

calls="$(python3 "$HELPER" gh-calls "$BIN/gh-calls.jsonl" "$WORK/vite-app" | tr '\n' ',')"
[ "$calls" = "issue create,pr create --draft,pr close," ] || fail "vite-app gh calls: $calls"
pass "gh calls in order: issue create, draft PR create, then PR close on undo"

landed_count="$(git -C "$WORK/vite-app" rev-list --count "$base_sha..HEAD")"
[ "$landed_count" = "2" ] || fail "vite-app should hold the land and its revert, has $landed_count commits"
grep -q "$OLD_TEXT" "$WORK/vite-app/src/message.js" || fail "vite-app message.js was not restored"
[ -z "$(git -C "$WORK/vite-app" status --porcelain)" ] || fail "vite-app dev tree is dirty after undo"
pass "dev checkout has the land and the revert, and is clean"

# --- 4. pr-review flow on the workspace app ---------------------------------------

echo "== pr-review flow (npm workspaces)"
WS="$WORK/npm-workspaces"
WS_PORT="$(free_port)"
start_vite "$WS/apps/web" "$WS_PORT" "$WS/node_modules/.bin/vite"
set_behavior "apps/web/src/message.js" "$OLD_TEXT" "$NEW_TEXT"
ws_head="$(git -C "$WS" rev-parse HEAD)"
job_id="$(python3 "$HELPER" submit "$WS_PORT" "$REQUEST_TEXT")"
job="$(python3 "$HELPER" wait-job "$WS_PORT" "$job_id")"
python3 - "$job" <<'EOF' || fail "pr-review job: $job"
import json, sys
job = json.loads(sys.argv[1])
assert job["state"] == "landed", job
assert job["landMode"] == "pr-review", job
assert job["prUrl"] == "https://github.com/example-owner/npm-workspaces/pull/8", job
assert job["issueUrl"] == "https://github.com/example-owner/npm-workspaces/issues/7", job
EOF
branch="$(python3 -c 'import json, sys; print(json.loads(sys.argv[1])["branch"])' "$job")"
pass "job landed as pr-review"

git -C "$WORK/npm-workspaces-remote.git" rev-parse -q --verify "refs/heads/$branch" >/dev/null \
  || fail "branch $branch was not pushed"
git -C "$WORK/npm-workspaces-remote.git" show "$branch:apps/web/src/message.js" | grep -q "$NEW_TEXT" \
  || fail "pushed branch $branch lacks the change"
pass "branch $branch pushed with the change"

[ "$(git -C "$WS" rev-parse HEAD)" = "$ws_head" ] || fail "pr-review moved the dev checkout HEAD"
grep -q "$OLD_TEXT" "$WS/apps/web/src/message.js" || fail "pr-review changed the dev tree"
[ -z "$(git -C "$WS" status --porcelain)" ] || fail "pr-review left the dev tree dirty"
pass "dev tree unchanged"

calls="$(python3 "$HELPER" gh-calls "$BIN/gh-calls.jsonl" "$WS" | tr '\n' ',')"
[ "$calls" = "issue create,pr create --draft," ] || fail "npm-workspaces gh calls: $calls"
pass "gh calls in order: issue create, draft PR create"

# --- 5. production builds ---------------------------------------------------------

echo "== production builds (daemon still running)"
for app in "$WORK/vite-app" "$WS/apps/web"; do
  vite_bin="$WORK/vite-app/node_modules/.bin/vite"
  [ "$app" = "$WS/apps/web" ] && vite_bin="$WS/node_modules/.bin/vite"
  (cd "$app" && "$vite_bin" build --logLevel error) >/dev/null || fail "vite build failed in $app"
  [ -f "$app/dist/index.html" ] || fail "vite build wrote no dist/index.html in $app"
  if grep -rl -e "app-improve" -e "__app-improve" "$app/dist"; then
    fail "production build in $app contains app-improve code"
  fi
  pass "build of ${app#"$WORK"/} has no widget or plugin code"
done

echo "test-app-improve-e2e.sh: PASS (sandbox: $SANDBOX)"
