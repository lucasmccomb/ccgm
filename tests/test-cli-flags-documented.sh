#!/usr/bin/env bash
# Every long option start.sh accepts must appear in (a) the --help text and
# (b) the user docs (README.md or docs/*.md), on a line that shows start.sh
# with the option. The option list comes from the case arms in start.sh's
# argument parser; there is no hand-kept list.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
START="$REPO_ROOT/start.sh"

# Case arms look like `--link)`, `--help|-h)`, `--x) shift ;;`, `--x) # note`,
# `--x=*)` or `"--x")`, on one line or several. Keep the long names.
arm="^[[:space:]]+[\"']?--[A-Za-z][A-Za-z0-9=*?\"'|-]*\)"
options=$(grep -E "$arm" "$START" \
  | sed -e 's/^[[:space:]]*//' -e 's/).*$//' \
  | tr '|' '\n' | tr -d "\"'" | sed -e 's/=.*$//' | grep -E '^--' | sort -u)

if [ -z "$options" ]; then
  echo "FAIL: found no long options in the start.sh argument parser."
  echo "  Fix: update the extraction in tests/test-cli-flags-documented.sh to match the parser."
  exit 1
fi

help_text=$(bash "$START" --help)
failures=0

for opt in $options; do
  # The option must stand alone: --add must not match --add-module.
  needle="(^|[^a-z0-9-])${opt}([^a-z0-9-]|\$)"

  if printf '%s\n' "$help_text" | grep -qE -- "$needle"; then
    echo "ok: $opt is in the --help text"
  else
    echo "FAIL: start.sh accepts $opt but the --help text does not mention it."
    echo "  Fix: add a line for $opt to the Options list in the --help branch of start.sh."
    failures=$((failures + 1))
  fi

  if grep -hE -- "start\.sh[^|]*[[:space:]]${opt}([^a-z0-9-]|\$)" "$REPO_ROOT/README.md" "$REPO_ROOT"/docs/*.md >/dev/null 2>&1; then
    echo "ok: $opt is in the user docs"
  else
    echo "FAIL: start.sh accepts $opt but README.md and docs/*.md do not document it."
    echo "  Fix: add a line showing './start.sh ... $opt' with a short description to README.md ('Other install options') or docs/getting-started.md."
    failures=$((failures + 1))
  fi
done

if [ "$failures" -gt 0 ]; then
  echo "test-cli-flags-documented.sh: $failures missing mention(s)"
  exit 1
fi
echo "test-cli-flags-documented.sh: all options documented"
