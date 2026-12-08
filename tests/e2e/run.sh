#!/usr/bin/env bash
# End-to-end suite frame (plan section 8.3).
#
# Usage: bash tests/e2e/run.sh --fast|--full|--prove
#   --fast   runs the cases whose owners.json mode is "fast" (no model calls)
#   --full   runs every case, live-model cases included
#   --prove  for every fast case (full-mode live cases are skipped), runs fault.sh and then run.sh with the same
#            E2E_STATE; the case must fail
#
# A case is a folder <id>/ under the cases folder holding run.sh, fault.sh and
# README.md. owners.json maps each case to the epic that builds it. A case
# script exits 0 on pass, 77 while not built, anything else on failure.
#
# Overrides: E2E_CASES_DIR (default tests/e2e/cases), E2E_OWNERS (default
# tests/e2e/owners.json).
#
# Output: one line per case, "<id>: <status>", with status one of pass, fail,
# not-built, deferred, skipped, proved, not-proved. Exit 0 when no case failed, 1 when
# one did, 2 on a usage or structure error.

set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CASES="${E2E_CASES_DIR:-$HERE/cases}"
OWNERS="${E2E_OWNERS:-$HERE/owners.json}"

usage() {
  echo "usage: bash tests/e2e/run.sh --fast|--full|--prove" >&2
  exit 2
}

mode=""
for arg in "$@"; do
  case "$arg" in
    --fast|--full|--prove)
      [ -z "$mode" ] || usage
      mode="${arg#--}"
      ;;
    *) usage ;;
  esac
done
[ -n "$mode" ] || usage

# Validate the case folders against owners.json and print one plan line per
# case: "<id> <mode> <merged 0|1> <deferred 0|1>". Structure errors go to
# stderr, each naming the case, and exit 2.
plan="$(python3 - "$CASES" "$OWNERS" <<'PY'
import json, os, sys
cases_dir, owners_path = sys.argv[1], sys.argv[2]
errors = []
try:
    owners = json.load(open(owners_path))
    cases = owners["cases"]
    merged = set(owners.get("merged_epics", []))
    deferred_epics = set(owners.get("deferred_epics", []))
except (OSError, ValueError, KeyError, TypeError) as e:
    sys.stderr.write("ERROR: cannot read owners file %s: %s\n" % (owners_path, e))
    sys.exit(2)
folders = sorted(d for d in os.listdir(cases_dir)
                 if os.path.isdir(os.path.join(cases_dir, d))) if os.path.isdir(cases_dir) else []
if not os.path.isdir(cases_dir):
    errors.append("cases folder %s does not exist" % cases_dir)
for d in folders:
    missing = [f for f in ("run.sh", "fault.sh", "README.md")
               if not os.path.isfile(os.path.join(cases_dir, d, f))]
    if missing:
        errors.append("case %s: missing %s" % (d, ", ".join(missing)))
    if d not in cases:
        errors.append("case %s: folder has no entry in %s" % (d, owners_path))
for cid in sorted(cases):
    c = cases[cid]
    if cid not in folders:
        errors.append("case %s: owners entry has no folder in %s" % (cid, cases_dir))
    if not isinstance(c, dict) or not isinstance(c.get("epic"), int) or c.get("mode") not in ("fast", "full"):
        errors.append("case %s: owners entry needs an integer epic and a mode of fast or full" % cid)
if errors:
    for e in errors:
        sys.stderr.write("ERROR: " + e + "\n")
    sys.exit(2)
for cid in folders:
    c = cases[cid]
    deferred = bool(c.get("deferred")) or c["epic"] in deferred_epics
    print("%s %s %d %d" % (cid, c["mode"], c["epic"] in merged, deferred))
PY
)" || exit 2

failed=""
count=0

# report <id> <status> [detail]: print the case line; record a failure.
report() {
  echo "$1: $2${3:+ ($3)}"
  case "$2" in
    fail|not-proved) failed="$failed $1" ;;
  esac
}

while read -r id case_mode merged deferred; do
  [ -n "$id" ] || continue
  if [ "$mode" = "fast" ] && [ "$case_mode" != "fast" ]; then
    continue
  fi
  count=$((count + 1))
  if [ "$deferred" = "1" ]; then
    report "$id" deferred
    continue
  fi
  if [ "$mode" = "prove" ] && [ "$case_mode" = "full" ]; then
    # Full cases need a live runner; --prove never starts one.
    report "$id" skipped "full-mode case needs a live runner"
    continue
  fi

  dir="$CASES/$id"
  E2E_STATE="$(mktemp -d "${TMPDIR:-/tmp}/ccgm-e2e-$id.XXXXXX")"
  export E2E_STATE
  log="$E2E_STATE.log"

  if [ "$mode" = "prove" ]; then
    "$dir/fault.sh" < /dev/null > "$log" 2>&1; rc=$?
    if [ "$rc" -ne 0 ] && [ "$rc" -ne 77 ]; then
      status=fail; detail="fault.sh exited $rc"
    else
      "$dir/run.sh" < /dev/null >> "$log" 2>&1; rc=$?
      case "$rc" in
        0) status=not-proved; detail="run.sh passed with the fault applied" ;;
        77) status=not-built; detail="" ;;
        *) status=proved; detail="" ;;
      esac
    fi
  else
    "$dir/run.sh" < /dev/null > "$log" 2>&1; rc=$?
    case "$rc" in
      0) status=pass; detail="" ;;
      77) status=not-built; detail="" ;;
      *) status=fail; detail="exit $rc" ;;
    esac
  fi

  if [ "$status" = "not-built" ] && [ "$merged" = "1" ]; then
    report "$id" not-built "owner epic has merged"
    failed="$failed $id"
  else
    report "$id" "$status" "$detail"
  fi
  if [ "$status" = "fail" ] || [ "$status" = "not-proved" ]; then
    sed 's/^/    /' "$log" | tail -20
  fi
  rm -rf "$E2E_STATE" "$log"
done <<EOF
$plan
EOF

if [ -n "$failed" ]; then
  echo "e2e --$mode: $count case(s), failed:$failed"
  exit 1
fi
echo "e2e --$mode: $count case(s), none failed"
exit 0
