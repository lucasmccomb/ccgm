#!/usr/bin/env bash
# Runs the app-improve widget and Vite plugin tests with `node --test`.
set -u

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$REPO_ROOT" || exit 1

if ! command -v node >/dev/null 2>&1; then
  echo "SKIP: node not found; the app-improve widget tests need Node 20 or later"
  exit 0
fi

# Node 20 and 22 do not take a directory, so pass the files.
node --test modules/app-improve/widget/*.test.mjs
