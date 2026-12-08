#!/usr/bin/env bash
set -uo pipefail

# Epic 27 (#1200): test discovery. Plants one test of each naming style
# (test-*.sh, test_*.sh, pytest test_*.py) in each discovered root of a temp
# copy of the repo and asserts run-all.sh runs and lists every one. Planted
# files never land in the real tree.

# A run-all.sh that does not yet honor --list runs every test, this one
# included. The guard stops that recursion.
if [ -n "${CCGM_DISCOVERY_NESTED:-}" ]; then
  echo "  SKIP: nested run"
  exit 0
fi
export CCGM_DISCOVERY_NESTED=1

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PASS=0
FAIL=0
ok()   { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail() { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ccgm-discovery.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
# Python's user site follows HOME. Capture it before the swap so a user-site
# pytest stays importable in the nested runs.
USER_SITE="$(python3 -m site --user-site 2>/dev/null || true)"
if [ -d "$USER_SITE" ]; then export PYTHONPATH="$USER_SITE${PYTHONPATH:+:$PYTHONPATH}"; fi
export HOME="$WORK/home"
mkdir -p "$HOME"
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1

# Copy the tree, then drop the existing tests so a run covers only planted ones.
make_copy() { # dest
  mkdir -p "$1"
  tar -C "$REPO_ROOT" --exclude=.git --exclude=node_modules -cf - . | tar -C "$1" -xf -
  rm -rf "$1"/modules/*/tests "$1"/modules/commands-extra/skills/audit/tests \
    "$1"/tests/text-ablation/tests
  rm -f "$1"/tests/test-*.sh "$1"/tests/*.py
}

plant_sh() { # file id
  mkdir -p "$(dirname "$1")"
  printf '#!/usr/bin/env bash\necho "%s" >> "$CCGM_PLANT_LOG"\nexit 0\n' "$2" > "$1"
}
plant_py() { # file id
  mkdir -p "$(dirname "$1")"
  printf 'import os\n\n\ndef test_planted():\n    with open(os.environ["CCGM_PLANT_LOG"], "a") as f:\n        f.write("%s\\n")\n' "$2" > "$1"
}

echo "=== test discovery ==="

# --- Planted tests in each root -------------------------------------------
C="$WORK/copy"
make_copy "$C"
export CCGM_PLANT_LOG="$WORK/plant.log"
: > "$CCGM_PLANT_LOG"

PLANTS="
modules/zzplant/tests/test-hyphen.sh|mod-hyphen
modules/zzplant/tests/test_under.sh|mod-under
modules/zzplant/tests/test_py.py|mod-py
tools/zzplant/tests/test-hyphen.sh|tools-hyphen
tools/zzplant/tests/test_under.sh|tools-under
tools/zzplant/tests/test_py.py|tools-py
lib/zzplant/tests/test-hyphen.sh|lib-hyphen
lib/zzplant/tests/test_under.sh|lib-under
lib/zzplant/tests/test_py.py|lib-py
tests/test-zzplant.sh|top-sh
tests/test_zzplant.py|top-py
"
while IFS='|' read -r rel id; do
  [ -z "$rel" ] && continue
  case "$rel" in *.py) plant_py "$C/$rel" "$id" ;; *) plant_sh "$C/$rel" "$id" ;; esac
done <<EOT
$PLANTS
EOT

LIST="$(cd "$C" && bash tests/run-all.sh --list 2>&1)"
LIST_RC=$?
[ "$LIST_RC" -eq 0 ] && ok "run-all.sh --list exits 0" || fail "run-all.sh --list exits 0 (got $LIST_RC)"
[ ! -s "$CCGM_PLANT_LOG" ] && ok "--list runs nothing" || fail "--list ran a test"

(cd "$C" && bash tests/run-all.sh >"$WORK/run.out" 2>&1)

while IFS='|' read -r rel id; do
  [ -z "$rel" ] && continue
  if printf '%s\n' "$LIST" | grep -qF "$rel"; then ok "--list names $rel"; else fail "--list names $rel"; fi
  if grep -qx "$id" "$CCGM_PLANT_LOG"; then ok "run-all.sh ran $rel"; else fail "run-all.sh ran $rel"; fi
done <<EOT
$PLANTS
EOT

# --- pytest hidden: run-unit-tests.sh must fail, not skip ------------------
BLOCK="$WORK/block"
mkdir -p "$BLOCK"
printf 'raise ImportError("pytest hidden by test")\n' > "$BLOCK/pytest.py"
SHIM="$WORK/shim"
mkdir -p "$SHIM"
REAL_PY="$(command -v python3)"
printf '#!/bin/sh\nPYTHONPATH="%s${PYTHONPATH:+:$PYTHONPATH}" exec "%s" "$@"\n' "$BLOCK" "$REAL_PY" > "$SHIM/python3"
chmod +x "$SHIM/python3"
# Drop PATH entries that hold a pytest binary and nothing else we need.
NEWPATH="$SHIM"
OLDIFS="$IFS"; IFS=:
for d in $PATH; do
  if [ -x "$d/pytest" ] && [ ! -x "$d/bash" ] && [ ! -x "$d/find" ] && [ ! -x "$d/git" ]; then continue; fi
  NEWPATH="$NEWPATH:$d"
done
IFS="$OLDIFS"
(cd "$C" && PATH="$NEWPATH" bash tests/run-unit-tests.sh >"$WORK/nopytest.out" 2>&1)
RC=$?
[ "$RC" -ne 0 ] && ok "run-unit-tests.sh exits non-zero without pytest" || fail "run-unit-tests.sh exits non-zero without pytest (got 0)"

# --- planted failing test fails run-all.sh ---------------------------------
F="$WORK/copyfail"
make_copy "$F"
mkdir -p "$F/tools/x/tests"
printf '#!/usr/bin/env bash\necho planted failure\nexit 1\n' > "$F/tools/x/tests/test_x.sh"
(cd "$F" && bash tests/run-all.sh >"$WORK/fail.out" 2>&1)
RC=$?
[ "$RC" -ne 0 ] && ok "failing tools/x/tests/test_x.sh makes run-all.sh exit non-zero" || fail "failing planted test left run-all.sh at exit 0"

# --- the real tree's tests are listed --------------------------------------
REAL_LIST="$(cd "$REPO_ROOT" && bash tests/run-all.sh --list 2>&1)"
for rel in tests/test-agent-text.py tests/test-gen-docs.sh tests/test-cli-flags-documented.sh \
  tests/text-ablation/tests/test_ablate.py tests/text-ablation/tests/test_experiment.py; do
  if printf '%s\n' "$REAL_LIST" | grep -qF "$rel"; then ok "--list names $rel"; else fail "--list names $rel"; fi
done

echo ""
echo "Passed: $PASS  Failed: $FAIL"
[ "$FAIL" -eq 0 ]
