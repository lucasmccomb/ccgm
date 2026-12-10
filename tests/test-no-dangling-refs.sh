#!/usr/bin/env bash
#
# test-no-dangling-refs.sh - module text may not name an installed path or a
# command that nothing installs. The grammar is in tests/lib/dangling_refs.py.
#
#   bash tests/test-no-dangling-refs.sh                 self-test, then the default scope
#   bash tests/test-no-dangling-refs.sh --modules a,b   check only those modules
#   bash tests/test-no-dangling-refs.sh --self-test     only the scratch-module cases
#
# The default scope is the modules Epic 5 (#1266) touched. The repo-wide run
# (no scope list) belongs to Epic 24, which replaces DEFAULT_SCOPE with all modules.

set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CHECK="$HERE/lib/dangling_refs.py"
DEFAULT_SCOPE="agent-manager,commands-preamble,commands-utility,onboarding,github-protocols,subagent-patterns,statusline"

self_test() {
  local tmp rc=0
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' RETURN
  mkdir -p "$tmp/modules/scratch/commands" "$tmp/modules/scratch/hooks"
  cat > "$tmp/modules/scratch/module.json" <<'J'
{"name":"scratch","files":{"commands/known.md":{"target":"commands/known.md","type":"command"},
 "hooks/h.py":{"target":"hooks/h.py","type":"hook"}}}
J
  printf -- '---\nname: known\n---\nbody\n' > "$tmp/modules/scratch/commands/known.md"
  : > "$tmp/modules/scratch/hooks/h.py"

  printf 'Run `/known` and see ~/.claude/hooks/h.py\n' > "$tmp/modules/scratch/README.md"
  if CCGM_DANGLING_ROOT="$tmp" python3 -I "$CHECK" >/dev/null; then
    echo "  PASS: clean scratch module exits 0"
  else echo "  FAIL: clean scratch module should exit 0"; rc=1; fi

  printf 'Run `/agents` to list them.\n' > "$tmp/modules/scratch/README.md"
  if CCGM_DANGLING_ROOT="$tmp" python3 -I "$CHECK" >/dev/null; then
    echo "  FAIL: a /agents reference should exit non-zero"; rc=1
  else echo "  PASS: a /agents reference exits non-zero"; fi

  # An uninstalled target must fail whatever its depth: a folder file, a
  # top-level file, or a file in a folder no module installs.
  local ref
  for ref in "hooks/gone.py" "statusline-command.sh" "github-repo-protocols.md" "preamble/preamble.md"; do
    printf 'See ~/.claude/%s\n' "$ref" > "$tmp/modules/scratch/README.md"
    if CCGM_DANGLING_ROOT="$tmp" python3 -I "$CHECK" >/dev/null; then
      echo "  FAIL: uninstalled path $ref should exit non-zero"; rc=1
    else echo "  PASS: uninstalled path $ref exits non-zero"; fi
  done

  # A top-level target that a module.json installs, and runtime state, pass.
  printf 'See ~/.claude/top.md and ~/.claude/projects/x/y.jsonl\n' > "$tmp/modules/scratch/README.md"
  python3 - "$tmp/modules/scratch/module.json" <<'P'
import json, sys
p = sys.argv[1]
d = json.load(open(p))
d["files"]["top.md"] = {"target": "top.md", "type": "doc"}
json.dump(d, open(p, "w"))
P
  : > "$tmp/modules/scratch/top.md"
  if CCGM_DANGLING_ROOT="$tmp" python3 -I "$CHECK" >/dev/null; then
    echo "  PASS: an installed top-level target and runtime state exit 0"
  else echo "  FAIL: an installed top-level target and runtime state should exit 0"; rc=1; fi
  return $rc
}

case "${1:-}" in
  --self-test) echo "=== dangling refs: self-test ==="; self_test; exit $? ;;
  --modules)
    [ -n "${2:-}" ] || { echo "usage: --modules a,b,c" >&2; exit 2; }
    python3 -I "$CHECK" --modules "$2"; exit $? ;;
  "")
    echo "=== dangling refs: self-test ==="
    self_test || exit 1
    echo "=== dangling refs: default scope ==="
    python3 -I "$CHECK" --modules "$DEFAULT_SCOPE"; exit $? ;;
  *) echo "usage: test-no-dangling-refs.sh [--self-test | --modules a,b,c]" >&2; exit 2 ;;
esac
