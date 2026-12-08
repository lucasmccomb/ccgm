#!/usr/bin/env bash
#
# run-all.sh - the one command that runs every CCGM test. CI calls it, and the
# githooks pre-push drop-in calls it.
#
#   bash tests/run-all.sh          run everything
#   bash tests/run-all.sh --list   print each test and check, run nothing
#
# Tests come from run-unit-tests.sh, which finds them by path (a new test file
# needs no edit here). The CHECKS below are commands that are not test files:
# generated-file drift checks and the detector self-tests the plain test
# scripts do not run. Exits 1 when anything fails.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT" || exit 1

CHECKS=(
  "python3 lib/gen-docs.py --check"
  "python3 lib/compose-sections.py --check"
  "python3 modules/plugin-marketplace/lib/gen_marketplace.py --check"
  "python3 modules/plugin-marketplace/lib/validate_marketplace.py"
  "bash tests/test-cross-module-invocations.sh --self-test"
  "bash tests/test-doc-counts.sh --self-test"
  "bash tests/test-no-personal-data.sh --self-test"
)

case "${1:-}" in
  "") ;;
  --list)
    bash "$SCRIPT_DIR/run-unit-tests.sh" --list
    for c in "${CHECKS[@]}"; do echo "check: $c"; done
    exit 0 ;;
  *) echo "usage: run-all.sh [--list]" >&2; exit 2 ;;
esac

PASS=0
FAIL=0
FAILED=()

echo "=== Running run-unit-tests.sh ==="
if bash "$SCRIPT_DIR/run-unit-tests.sh"; then
  PASS=$((PASS + 1))
else
  FAIL=$((FAIL + 1))
  FAILED+=("run-unit-tests.sh")
fi

for c in "${CHECKS[@]}"; do
  echo ""
  echo "=== Running $c ==="
  if bash -c "$c"; then
    PASS=$((PASS + 1))
  else
    FAIL=$((FAIL + 1))
    FAILED+=("$c")
  fi
done

echo ""
echo "=== Test Summary ==="
echo "Passed: $PASS"
echo "Failed: $FAIL"
if [ "$FAIL" -gt 0 ]; then
  echo "Failed:"
  for t in "${FAILED[@]}"; do echo "  - $t"; done
  exit 1
fi
echo "All tests passed!"
