#!/usr/bin/env bash
set -euo pipefail

# Runs the agent-text lints: the detector self-test, then the real tree.
# Pass --self-test to run only the self-test.

HERE="$(cd "$(dirname "$0")" && pwd)"

python3 "$HERE/test-agent-text.py" --self-test
if [ "${1:-}" != "--self-test" ]; then
  python3 "$HERE/test-agent-text.py"
fi
