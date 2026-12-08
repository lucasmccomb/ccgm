#!/usr/bin/env bash
# Test for tools/evals/held-rules.txt and tools/evals/check-held-rules.sh (Epic 29).
#
# Contract under test:
#   held-rules.txt          12 lines, one repo path per line, each an existing file.
#   check-held-rules.sh     [--root DIR] [--results FILE]
#     --root DIR            tree to check (default: the repo containing the script).
#                           The held list is read from DIR/tools/evals/held-rules.txt.
#     --results FILE        optional. JSON: a list of objects with "path" and "verdict",
#                           e.g. [{"path": "modules/x/rules/y.md", "verdict": "prune"}].
#                           A held path whose verdict is "prune" is released: it may be
#                           missing from the always-on set. With no --results argument
#                           no file is released.
#   A held path is always-on when the file exists at its path under modules/*/rules/
#   and has no "paths:" frontmatter. Otherwise the check exits non-zero and prints
#   the path.
# Scratch copies live in a temp dir; the real tree is never modified.

set -u
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
CHECK="$ROOT/tools/evals/check-held-rules.sh"
LIST="$ROOT/tools/evals/held-rules.txt"
FAILS=0
SCRATCH_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/held-rules.XXXXXX")"
trap 'rm -rf "$SCRATCH_ROOT"' EXIT

pass() { echo "PASS: $1"; }
fail() { echo "FAIL: $1"; FAILS=$((FAILS + 1)); }

# Copy only what the check reads.
make_scratch() {
  local d
  d="$(mktemp -d "$SCRATCH_ROOT/tree.XXXXXX")"
  mkdir -p "$d/tools/evals"
  cp -R "$ROOT/modules" "$d/modules"
  cp "$LIST" "$d/tools/evals/held-rules.txt" 2>/dev/null
  echo "$d"
}

# --- 1: list shape ---
if [ -f "$LIST" ] && [ "$(wc -l < "$LIST" | tr -d ' ')" = "12" ]; then
  missing=0
  while IFS= read -r p; do
    [ -f "$ROOT/$p" ] || { echo "  missing: $p"; missing=1; }
  done < "$LIST"
  if [ "$missing" = 0 ]; then pass "1 held-rules.txt has 12 lines, all existing files"
  else fail "1 held-rules.txt names a missing file"; fi
else
  fail "1 held-rules.txt missing or not exactly 12 lines"
fi

# --- 2: clean tree ---
if bash "$CHECK" >/dev/null 2>&1; then pass "2 check exits 0 on unmodified tree"
else fail "2 check exits non-zero on unmodified tree"; fi

# First held path, used as the victim in assertions 3 to 6.
VICTIM="$(head -n 1 "$LIST" 2>/dev/null)"
[ -n "$VICTIM" ] || VICTIM="modules/autonomy/rules/autonomy.md"
VMOD="${VICTIM%/rules/*}"

# --- 3: deleted file ---
S="$(make_scratch)"
rm -f "$S/$VICTIM"
out="$(bash "$CHECK" --root "$S" 2>&1)"; rc=$?
if [ "$rc" -ne 0 ] && [ "$rc" -lt 126 ] && printf '%s' "$out" | grep -qF "$VICTIM"; then
  pass "3 deleted held file: non-zero and names the file"
else fail "3 deleted held file (rc=$rc, named=$(printf '%s' "$out" | grep -cF "$VICTIM"))"; fi

# --- 4: moved to skills/ ---
S="$(make_scratch)"
mkdir -p "$S/$VMOD/skills"
mv "$S/$VICTIM" "$S/$VMOD/skills/"
bash "$CHECK" --root "$S" >/dev/null 2>&1; rc=$?
if [ "$rc" -ne 0 ] && [ "$rc" -lt 126 ]; then pass "4 held file moved to skills/: non-zero"
else fail "4 held file moved to skills/: exited 0"; fi

# --- 5: paths: frontmatter ---
S="$(make_scratch)"
{ printf -- '---\npaths:\n  - "**/*.ts"\n---\n'; cat "$S/$VICTIM"; } > "$S/$VICTIM.new"
mv "$S/$VICTIM.new" "$S/$VICTIM"
bash "$CHECK" --root "$S" >/dev/null 2>&1; rc=$?
if [ "$rc" -ne 0 ] && [ "$rc" -lt 126 ]; then pass "5 paths: frontmatter on held file: non-zero"
else fail "5 paths: frontmatter on held file: exited 0"; fi

# --- 6: prune verdict releases the file ---
S="$(make_scratch)"
rm -f "$S/$VICTIM"
printf '[{"path": "%s", "verdict": "prune"}]\n' "$VICTIM" > "$S/results.json"
bash "$CHECK" --root "$S" --results "$S/results.json" >/dev/null 2>&1; rc=$?
if [ "$rc" -eq 0 ]; then pass "6 prune verdict releases deleted held file: exit 0"
else fail "6 prune verdict did not release the file (rc=$rc)"; fi

if [ "$FAILS" -ne 0 ]; then echo "$FAILS assertion(s) failed"; exit 1; fi
echo "all assertions passed"
