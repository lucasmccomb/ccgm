#!/usr/bin/env bash
# Tests for the end-to-end suite frame, tests/e2e/run.sh (Epic 28, plan section 8.3).
#
# The frame contract these tests pin:
#   bash tests/e2e/run.sh --fast|--full|--prove
#     Exactly one mode. No mode or an unknown flag exits non-zero.
#   E2E_CASES_DIR  overrides the case folder (default tests/e2e/cases).
#   E2E_OWNERS     overrides the owner map  (default tests/e2e/owners.json).
#   A case is a sub-folder <id>/ holding run.sh, fault.sh and README.md.
#     A folder missing one of them, a folder with no owners entry, and an
#     owners entry with no folder each make the run exit non-zero and name it.
#   owners.json: {"merged_epics": [N...], "deferred_epics": [N...],
#                 "cases": {"<id>": {"epic": N, "mode": "fast"|"full",
#                                    "deferred": "<decision id>" (optional)}}}
#   The frame exports E2E_STATE (a fresh empty dir per case per run) to the
#     case scripts.
#   run.sh exit codes: 0 pass, 77 not-built, anything else fail.
#   --fast runs the "fast" cases; --full runs every case.
#   A not-built case reports not-built. It fails the run only once its owner
#     epic is in merged_epics.
#   A case whose epic is in deferred_epics, or that carries a "deferred" key,
#     reports deferred and never fails the run.
#   --prove skips full-mode cases (they need a live runner). For the rest it
#     runs fault.sh, then run.sh with the same E2E_STATE. A case whose
#     run.sh still exits 0 reports not-proved, and the run exits non-zero
#     naming it. A case that then fails reports proved.
#   Each case gets one output line naming its id and status word:
#     pass, fail, not-built, deferred, skipped, proved, not-proved.
#
# Run: bash tests/test-e2e-frame.sh

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
FRAME="$REPO_ROOT/tests/e2e/run.sh"
REAL_CASES="$REPO_ROOT/tests/e2e/cases"
REAL_OWNERS="$REPO_ROOT/tests/e2e/owners.json"
LEGACY="$REPO_ROOT/tests/fixtures/legacy-install"

PASS=0
FAIL=0
pass() { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail() { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ccgm-e2e-frame.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
export HOME="$WORK/home"
mkdir -p "$HOME"

# line_has <output-file> <case-id> <word>: some line names the case id and the word.
line_has() {
  grep -E "(^|[^A-Za-z0-9])$2([^A-Za-z0-9]|$)" "$1" | grep -qE "(^|[^a-z-])$3([^a-z-]|$)"
}

# mkcase <cases-dir> <id> <run.sh body> <fault.sh body>
mkcase() {
  mkdir -p "$1/$2"
  printf '#!/bin/sh\n%s\n' "$3" > "$1/$2/run.sh"
  printf '#!/bin/sh\n%s\n' "$4" > "$1/$2/fault.sh"
  printf '# Case %s\n\nFixture case for tests/test-e2e-frame.sh.\n' "$2" > "$1/$2/README.md"
  chmod +x "$1/$2/run.sh" "$1/$2/fault.sh"
}

STUB_RUN='echo "not-built"; exit 77'
STUB_FAULT='echo "not-built"; exit 77'
PASS_RUN='[ -f "$E2E_STATE/fault" ] && exit 1; exit 0'
GOOD_FAULT='touch "$E2E_STATE/fault"'
BAD_FAULT='touch "$E2E_STATE/ignored"'

# run_frame <world> <out-file> <args...>: runs the frame on a fixture world.
run_frame() {
  local world="$1" out="$2"
  shift 2
  E2E_CASES_DIR="$world/cases" E2E_OWNERS="$world/owners.json" \
    bash "$FRAME" "$@" > "$out" 2>&1
}

echo "=== E2E frame tests ==="

# --- 0. The frame exists ------------------------------------------------------
if [ -f "$FRAME" ]; then
  pass "tests/e2e/run.sh exists"
else
  fail "tests/e2e/run.sh exists (missing: $FRAME)"
fi

# --- 1. Real case folders and owners.json match plan section 8.3 -------------
echo "--- real case folders and owners.json ---"
EXPECTED="E1:9 E2:10 E3:21 E4:17 E5:12 E6:11 E7:19 E8:8 E9:2 E10:2 E11:16 L1:26 L2:26 L3:26 L4:34 L5:26 L6:26"
EXPECTED_DEFERRED="E3 L2 L3 L4 L6"
if python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$REAL_OWNERS" 2>/dev/null; then
  pass "owners.json is valid JSON"
else
  fail "owners.json is valid JSON"
fi
for pair in $EXPECTED; do
  id="${pair%%:*}"; epic="${pair#*:}"
  missing=""
  for f in run.sh fault.sh README.md; do
    [ -f "$REAL_CASES/$id/$f" ] || missing="$missing $f"
  done
  if [ -z "$missing" ]; then pass "case $id has run.sh, fault.sh, README.md"; else fail "case $id missing:$missing"; fi
  got="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["cases"][sys.argv[2]]["epic"])' "$REAL_OWNERS" "$id" 2>/dev/null)"
  if [ "$got" = "$epic" ]; then pass "owners.json maps $id to Epic $epic"; else fail "owners.json maps $id to Epic $epic (got '${got}')"; fi
  for f in run.sh fault.sh; do
    if [ -f "$REAL_CASES/$id/$f" ] && ! bash -n "$REAL_CASES/$id/$f" 2>/dev/null; then fail "case $id/$f parses with bash -n"; fi
  done
  # Static stub consistency only: a filled case may be slow or spend money
  # (L cases), so this test never executes a real case.
  if [ -f "$REAL_CASES/$id/run.sh" ] && grep -q "not-built" "$REAL_CASES/$id/run.sh"; then
    if grep -qE '^[[:space:]]*exit 77' "$REAL_CASES/$id/run.sh"; then pass "case $id stub reports not-built with exit 77"; else fail "case $id prints not-built without exit 77"; fi
  fi
done
n_real=$(find "$REAL_CASES" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | wc -l | tr -d ' ')
if [ "$n_real" = "17" ]; then pass "17 case folders (E1-E11, L1-L6)"; else fail "17 case folders expected, found $n_real"; fi
for id in $EXPECTED_DEFERRED; do
  is_def="$(python3 - "$REAL_OWNERS" "$id" <<'PY' 2>/dev/null
import json, sys
o = json.load(open(sys.argv[1])); c = o["cases"][sys.argv[2]]
print("yes" if c.get("deferred") or c["epic"] in o.get("deferred_epics", []) else "no")
PY
)"
  if [ "$is_def" = "yes" ]; then pass "case $id resolves to deferred (D15)"; else fail "case $id resolves to deferred (D15)"; fi
done
dep="$(python3 -c 'import json,sys; print(sorted(json.load(open(sys.argv[1])).get("deferred_epics",[])))' "$REAL_OWNERS" 2>/dev/null)"
if [ "$dep" = "[15, 18, 21, 32, 33, 34]" ]; then pass "deferred_epics lists 15, 18, 21, 32-34"; else fail "deferred_epics lists 15, 18, 21, 32-34 (got '$dep')"; fi

# --- 2. Legacy-install fixture shape -------------------------------------------
echo "--- legacy-install fixture ---"
if python3 - "$LEGACY" <<'PY'
import json, os, sys
root = sys.argv[1]
claude = os.path.join(root, "home", ".claude")
s = json.load(open(os.path.join(claude, "settings.json")))
cmds = [h["command"] for groups in s["hooks"].values() for g in groups for h in g["hooks"]]
side_dir = os.path.join(claude, ".ccgm-merged")
sidecars = [f for f in os.listdir(side_dir) if f.endswith(".json")]
owned = set()
for f in sidecars:
    p = json.load(open(os.path.join(side_dir, f)))
    for groups in p.get("hooks", {}).values():
        for g in groups:
            for h in g["hooks"]:
                owned.add(h["command"])
legacy = [c for c in cmds if c in owned]
hand = [c for c in cmds if c not in owned]
dups = len(legacy) - len(set(legacy))
man = json.load(open(os.path.join(claude, ".ccgm-manifest.json")))
errs = []
if len(set(legacy)) != 6: errs.append("distinct legacy hook entries %d != 6" % len(set(legacy)))
if dups != 1: errs.append("duplicate registrations %d != 1" % dups)
if len(hand) != 1: errs.append("hand-added hooks %d != 1" % len(hand))
if not sidecars: errs.append("no sidecar merge files")
if any("sha256" in json.dumps(e) for e in man.get("files", [])) or "hashes" in man or "fileHashes" in man:
    errs.append("manifest carries hashes")
for m in man.get("mergedFiles", []):
    if not os.path.basename(m["partial"]) in sidecars: errs.append("mergedFiles names a missing sidecar")
for c in cmds:
    rel = c.split("$HOME/", 1)[-1].split()[0]
    if not os.path.isfile(os.path.join(root, "home", rel)): errs.append("hook file missing for: " + c)
if errs: print("\n".join(errs))
sys.exit(1 if errs else 0)
PY
then
  pass "legacy fixture: six legacy hooks, one duplicate, one hand-added, sidecars, no hash manifest"
else
  fail "legacy fixture shape (see lines above)"
fi

# --- 3. Frame behaviour on fixture worlds --------------------------------------
echo "--- frame behaviour ---"

# 3a. A stub whose owner has not merged: --fast passes and reports not-built.
W="$WORK/w-stub"; mkdir -p "$W/cases"
mkcase "$W/cases" S1 "$STUB_RUN" "$STUB_FAULT"
echo '{"merged_epics": [], "deferred_epics": [], "cases": {"S1": {"epic": 40, "mode": "fast"}}}' > "$W/owners.json"
run_frame "$W" "$WORK/o1" --fast; rc=$?
if [ "$rc" -eq 0 ]; then pass "--fast exits 0 on a not-built case whose owner has not merged"; else fail "--fast exits 0 on an unmerged stub (rc=$rc)"; tail -5 "$WORK/o1"; fi
if line_has "$WORK/o1" S1 not-built; then pass "stub S1 reports not-built"; else fail "stub S1 reports not-built"; fi

# 3b. The same stub once its owner has merged: --fast fails and names it.
echo '{"merged_epics": [40], "deferred_epics": [], "cases": {"S1": {"epic": 40, "mode": "fast"}}}' > "$W/owners.json"
run_frame "$W" "$WORK/o2" --fast; rc=$?
if [ "$rc" -ne 0 ]; then pass "--fast fails on a not-built case whose owner merged"; else fail "--fast fails on a not-built case whose owner merged (rc=0)"; fi
if line_has "$WORK/o2" S1 not-built; then pass "merged stub S1 named as not-built"; else fail "merged stub S1 named as not-built"; fi

# 3c. Deferred owner epic, and a case-level deferred key with a merged owner.
W="$WORK/w-def"; mkdir -p "$W/cases"
mkcase "$W/cases" D1 "$STUB_RUN" "$STUB_FAULT"
mkcase "$W/cases" D2 "$STUB_RUN" "$STUB_FAULT"
cat > "$W/owners.json" <<'JSON'
{"merged_epics": [41], "deferred_epics": [42],
 "cases": {"D1": {"epic": 42, "mode": "fast"},
           "D2": {"epic": 41, "mode": "fast", "deferred": "D15"}}}
JSON
run_frame "$W" "$WORK/o3" --fast; rc=$?
if [ "$rc" -eq 0 ]; then pass "--fast exits 0 when the only cases are deferred"; else fail "--fast exits 0 when the only cases are deferred (rc=$rc)"; tail -5 "$WORK/o3"; fi
if line_has "$WORK/o3" D1 deferred; then pass "case D1 (owner epic deferred) reports deferred"; else fail "case D1 (owner epic deferred) reports deferred"; fi
if line_has "$WORK/o3" D2 deferred; then pass "case D2 (case-level deferred key) reports deferred"; else fail "case D2 (case-level deferred key) reports deferred"; fi
run_frame "$W" "$WORK/o3p" --prove; rc=$?
if [ "$rc" -eq 0 ]; then pass "--prove exits 0 when the only cases are deferred"; else fail "--prove exits 0 when the only cases are deferred (rc=$rc)"; fi

# 3d. Built cases: pass and fail.
W="$WORK/w-built"; mkdir -p "$W/cases"
mkcase "$W/cases" P1 "$PASS_RUN" "$GOOD_FAULT"
echo '{"merged_epics": [43], "deferred_epics": [], "cases": {"P1": {"epic": 43, "mode": "fast"}}}' > "$W/owners.json"
run_frame "$W" "$WORK/o4" --fast; rc=$?
if [ "$rc" -eq 0 ] && line_has "$WORK/o4" P1 pass; then pass "a passing case reports pass and --fast exits 0"; else fail "a passing case reports pass and --fast exits 0 (rc=$rc)"; tail -5 "$WORK/o4"; fi
mkcase "$W/cases" X1 'echo "boom"; exit 1' "$GOOD_FAULT"
echo '{"merged_epics": [43], "deferred_epics": [], "cases": {"P1": {"epic": 43, "mode": "fast"}, "X1": {"epic": 43, "mode": "fast"}}}' > "$W/owners.json"
run_frame "$W" "$WORK/o5" --fast; rc=$?
if [ "$rc" -ne 0 ] && line_has "$WORK/o5" X1 fail; then pass "a failing case reports fail and --fast exits non-zero"; else fail "a failing case reports fail and --fast exits non-zero (rc=$rc)"; fi

# 3e. Mode selection: --fast skips a full case, --full runs it.
W="$WORK/w-mode"; mkdir -p "$W/cases"
MARK="$WORK/full-case-ran"
mkcase "$W/cases" F1 "touch '$MARK'; exit 0" "$GOOD_FAULT"
mkcase "$W/cases" P2 "$PASS_RUN" "$GOOD_FAULT"
echo '{"merged_epics": [44], "deferred_epics": [], "cases": {"F1": {"epic": 44, "mode": "full"}, "P2": {"epic": 44, "mode": "fast"}}}' > "$W/owners.json"
run_frame "$W" "$WORK/o6" --fast; rc=$?
if [ "$rc" -eq 0 ] && [ ! -e "$MARK" ]; then pass "--fast does not run a full-mode case"; else fail "--fast does not run a full-mode case (rc=$rc, ran=$([ -e "$MARK" ] && echo yes || echo no))"; fi
run_frame "$W" "$WORK/o7" --full; rc=$?
if [ "$rc" -eq 0 ] && [ -e "$MARK" ] && line_has "$WORK/o7" P2 pass; then pass "--full runs full-mode and fast-mode cases"; else fail "--full runs full-mode and fast-mode cases (rc=$rc)"; fi

# 3f. --prove: a fault that fails its case is proved; one that does not is named.
W="$WORK/w-prove"; mkdir -p "$W/cases"
mkcase "$W/cases" G1 "$PASS_RUN" "$GOOD_FAULT"
echo '{"merged_epics": [45], "deferred_epics": [], "cases": {"G1": {"epic": 45, "mode": "fast"}}}' > "$W/owners.json"
run_frame "$W" "$WORK/o8" --prove; rc=$?
if [ "$rc" -eq 0 ] && line_has "$WORK/o8" G1 proved; then pass "--prove exits 0 and reports G1 proved when its fault fails it"; else fail "--prove reports G1 proved (rc=$rc)"; tail -5 "$WORK/o8"; fi
run_frame "$W" "$WORK/o9" --fast; rc=$?
if [ "$rc" -eq 0 ]; then pass "--fast after --prove starts from a fresh E2E_STATE"; else fail "--fast after --prove starts from a fresh E2E_STATE (rc=$rc)"; fi
mkcase "$W/cases" G2 "$PASS_RUN" "$BAD_FAULT"
echo '{"merged_epics": [45], "deferred_epics": [], "cases": {"G1": {"epic": 45, "mode": "fast"}, "G2": {"epic": 45, "mode": "fast"}}}' > "$W/owners.json"
run_frame "$W" "$WORK/o10" --prove; rc=$?
if [ "$rc" -ne 0 ]; then pass "--prove exits non-zero when a fault does not fail its case"; else fail "--prove exits non-zero when a fault does not fail its case (rc=0)"; fi
if line_has "$WORK/o10" G2 not-proved; then pass "--prove names G2 as not-proved"; else fail "--prove names G2 as not-proved"; fi
if line_has "$WORK/o10" G1 not-proved; then fail "--prove wrongly names G1 as not-proved"; else pass "--prove does not blame G1"; fi

# 3f2. --prove skips a full-mode case: its fault.sh and run.sh never run.
W="$WORK/w-prove-full"; mkdir -p "$W/cases"
MARKF="$WORK/prove-full-ran"
mkcase "$W/cases" V1 "touch '$MARKF'; exit 0" "touch '$MARKF'; exit 0"
mkcase "$W/cases" V2 "$PASS_RUN" "$GOOD_FAULT"
echo '{"merged_epics": [48], "deferred_epics": [], "cases": {"V1": {"epic": 48, "mode": "full"}, "V2": {"epic": 48, "mode": "fast"}}}' > "$W/owners.json"
run_frame "$W" "$WORK/o8b" --prove; rc=$?
if [ "$rc" -eq 0 ] && [ ! -e "$MARKF" ] && line_has "$WORK/o8b" V1 skipped; then pass "--prove skips a full-mode case and reports it skipped"; else fail "--prove skips a full-mode case (rc=$rc, ran=$([ -e "$MARKF" ] && echo yes || echo no))"; cat "$WORK/o8b"; fi
if line_has "$WORK/o8b" V2 proved; then pass "--prove still proves fast cases beside a skipped full case"; else fail "--prove still proves fast cases"; fi

# 3g. Malformed worlds are named.
W="$WORK/w-bad"; mkdir -p "$W/cases"
mkcase "$W/cases" B1 "$PASS_RUN" "$GOOD_FAULT"
rm -f "$W/cases/B1/fault.sh"
echo '{"merged_epics": [], "deferred_epics": [], "cases": {"B1": {"epic": 46, "mode": "fast"}}}' > "$W/owners.json"
run_frame "$W" "$WORK/o11" --fast; rc=$?
if [ "$rc" -ne 0 ] && grep -q "B1" "$WORK/o11"; then pass "a case missing fault.sh fails the run and is named"; else fail "a case missing fault.sh fails the run and is named (rc=$rc)"; fi
W="$WORK/w-orphan"; mkdir -p "$W/cases"
mkcase "$W/cases" O1 "$PASS_RUN" "$GOOD_FAULT"
echo '{"merged_epics": [], "deferred_epics": [], "cases": {}}' > "$W/owners.json"
run_frame "$W" "$WORK/o12" --fast; rc=$?
if [ "$rc" -ne 0 ] && grep -q "O1" "$WORK/o12"; then pass "a case folder with no owners entry fails the run and is named"; else fail "a case folder with no owners entry fails the run and is named (rc=$rc)"; fi
W="$WORK/w-ghost"; mkdir -p "$W/cases"
echo '{"merged_epics": [], "deferred_epics": [], "cases": {"Q1": {"epic": 47, "mode": "fast"}}}' > "$W/owners.json"
run_frame "$W" "$WORK/o13" --fast; rc=$?
if [ "$rc" -ne 0 ] && grep -q "Q1" "$WORK/o13"; then pass "an owners entry with no case folder fails the run and is named"; else fail "an owners entry with no case folder fails the run and is named (rc=$rc)"; fi

# 3h. Usage errors.
W="$WORK/w-stub"
run_frame "$W" "$WORK/o14"; rc=$?
if [ "$rc" -ne 0 ]; then pass "no mode flag exits non-zero"; else fail "no mode flag exits non-zero"; fi
run_frame "$W" "$WORK/o15" --bogus; rc=$?
if [ "$rc" -ne 0 ]; then pass "an unknown flag exits non-zero"; else fail "an unknown flag exits non-zero"; fi

echo ""
echo "test-e2e-frame.sh: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
