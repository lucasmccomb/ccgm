#!/usr/bin/env bash
#
# run-unit-tests.sh - discover and run every test in the CCGM repo.
#
# A test is a file named test-*.sh, test_*.sh, test-*.py or test_*.py that sits
# in a tests/ folder under modules/, tools/, lib/ or tests/ (any depth).
# Folders named fixtures and node_modules are skipped.
#
#   *.sh        run with bash
#   test-*.py   run with python3 (the file carries its own runner)
#   test_*.py   run with pytest, one pytest call per folder
#
# Exits 1 when any test fails, or when test_*.py files exist and pytest is not
# importable (a missing pytest must never read as a pass).
#
#   bash tests/run-unit-tests.sh          run everything
#   bash tests/run-unit-tests.sh --list   print each test path, run nothing

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT" || exit 1

# Python's user site follows HOME, and some tests swap HOME. Pin the user site
# for the pytest calls below. It is not exported to the rest: a PYTHONPATH in
# the environment makes the advisor-mode guard tests deny their fixtures.
USER_SITE="$(python3 -m site --user-site 2>/dev/null || true)"
PYPATH="${PYTHONPATH:-}"
if [ -d "$USER_SITE" ]; then PYPATH="$USER_SITE${PYTHONPATH:+:$PYTHONPATH}"; fi

discover() {
  local roots="" r
  for r in modules tools lib tests; do
    [ -d "$r" ] && roots="$roots $r"
  done
  # shellcheck disable=SC2086
  find $roots \( -name node_modules -o -name fixtures \) -prune -o -type f \
    \( -name 'test-*.sh' -o -name 'test_*.sh' -o -name 'test-*.py' -o -name 'test_*.py' \) -print |
    grep -E '(^|/)tests/' |
    # test-orrery.sh re-runs the orrery unit and e2e files that discovery finds
    # on its own. ORRERY_STRICT=1 in the CI job env keeps the strict mode.
    grep -v '^modules/orrery/tests/test-orrery\.sh$' | LC_ALL=C sort
}

case "${1:-}" in
  "") ;;
  --list) discover; exit 0 ;;
  *) echo "usage: run-unit-tests.sh [--list]" >&2; exit 2 ;;
esac

LOG="$(mktemp "${TMPDIR:-/tmp}/ccgm-unit.XXXXXX")"
trap 'rm -f "$LOG"' EXIT
PASS=0
FAIL=0
FAILED=()

# run_unit <label> <command...>: run, keep output only when it fails.
run_unit() {
  local label="$1"
  shift
  if "$@" >"$LOG" 2>&1; then
    PASS=$((PASS + 1))
    echo "  PASS: $label"
  else
    FAIL=$((FAIL + 1))
    FAILED+=("$label")
    echo "  FAIL: $label"
    sed 's/^/    | /' "$LOG"
  fi
}

FILES=()
while IFS= read -r f; do FILES+=("$f"); done < <(discover)

echo "=== CCGM tests (${#FILES[@]} files) ==="

# pytest files, grouped by folder so same-named files in two folders never clash.
PYDIRS=()
for f in "${FILES[@]}"; do
  case "$f" in
    */test_*.py) d="$(dirname "$f")"
      case " ${PYDIRS[*]-} " in *" $d "*) ;; *) PYDIRS+=("$d") ;; esac ;;
  esac
done

if [ "${#PYDIRS[@]}" -gt 0 ] && ! env PYTHONPATH="$PYPATH" python3 -c "import pytest" 2>/dev/null; then
  FAIL=$((FAIL + 1))
  FAILED+=("pytest missing")
  echo "  FAIL: ${#PYDIRS[@]} folders hold test_*.py files but pytest is not importable."
  echo "        Install it with: python3 -m pip install pytest"
elif [ "${#PYDIRS[@]}" -gt 0 ]; then
  for d in "${PYDIRS[@]}"; do
    pyfiles=()
    for f in "${FILES[@]}"; do
      [ "$(dirname "$f")" = "$d" ] && case "$f" in */test_*.py) pyfiles+=("$f") ;; esac
    done
    run_unit "pytest $d" env PYTHONPATH="$PYPATH" python3 -m pytest "${pyfiles[@]}" -q --no-header
  done
fi

for f in "${FILES[@]}"; do
  case "$f" in
    *.sh) run_unit "$f" bash "$f" ;;
    */test-*.py) run_unit "$f" python3 "$f" ;;
  esac
done

echo ""
echo "=== Unit summary: $PASS passed, $FAIL failed ==="
if [ "$FAIL" -gt 0 ]; then
  for t in "${FAILED[@]}"; do echo "  - $t"; done
  exit 1
fi
exit 0
