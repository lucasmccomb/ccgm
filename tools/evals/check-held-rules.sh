#!/usr/bin/env bash
# Check that every rule in tools/evals/held-rules.txt is still always-on:
# the file exists under modules/*/rules/ and has no "paths:" frontmatter.
# A held path with a "prune" verdict in the --results JSON is released.
#
# Usage: check-held-rules.sh [--root DIR] [--results FILE]
# Exit: 0 all held rules are always-on, 1 a held rule failed (named on stdout),
#       2 usage error or unreadable list or results file.

set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
RESULTS=""

while [ $# -gt 0 ]; do
  case "$1" in
    --root) [ $# -ge 2 ] || { echo "usage: $0 [--root DIR] [--results FILE]" >&2; exit 2; }
            ROOT="$2"; shift 2 ;;
    --results) [ $# -ge 2 ] || { echo "usage: $0 [--root DIR] [--results FILE]" >&2; exit 2; }
               RESULTS="$2"; shift 2 ;;
    *) echo "usage: $0 [--root DIR] [--results FILE]" >&2; exit 2 ;;
  esac
done

LIST="$ROOT/tools/evals/held-rules.txt"
[ -r "$LIST" ] || { echo "cannot read $LIST" >&2; exit 2; }

PRUNED=""
if [ -n "$RESULTS" ]; then
  [ -r "$RESULTS" ] || { echo "cannot read $RESULTS" >&2; exit 2; }
  PRUNED="$(python3 -c '
import json, sys
for r in json.load(open(sys.argv[1])):
    if r.get("verdict") == "prune":
        print(r["path"])
' "$RESULTS")" || { echo "cannot parse $RESULTS" >&2; exit 2; }
fi

# True when the file opens with a --- block that has a paths: key.
has_paths_frontmatter() {
  awk 'NR == 1 { if ($0 !~ /^---[ \t]*$/) exit 1; next }
       /^---[ \t]*$/ { exit 1 }
       /^paths[ \t]*:/ { found = 1; exit 0 }
       END { exit !found }' "$1"
}

status=0
while IFS= read -r path; do
  [ -n "$path" ] || continue
  if printf '%s\n' "$PRUNED" | grep -qxF "$path"; then continue; fi
  case "$path" in
    modules/*/rules/*.md) ;;
    *) echo "$path (not under modules/*/rules/)"; status=1; continue ;;
  esac
  if [ ! -f "$ROOT/$path" ]; then
    echo "$path (missing)"; status=1
  elif has_paths_frontmatter "$ROOT/$path"; then
    echo "$path (has paths: frontmatter)"; status=1
  fi
done < "$LIST"
exit $status
