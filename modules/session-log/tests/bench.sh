#!/usr/bin/env bash
#
# bench.sh - ingest 1 GB of synthetic transcripts and require < 120 s.
#
#   bash modules/session-log/tests/bench.sh            1024 MB, limit 120 s
#   BENCH_MB=64 BENCH_LIMIT_S=10 bash .../bench.sh     smaller smoke run
#
# Not named test-*.sh on purpose: run-unit-tests.sh does not discover it, so CI
# skips the 1 GB run. Fixtures are generated into a temp dir and removed on
# exit. Uses temp HOME and CCGM_HOME; never touches the real session store.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="$HERE/../bin/ccgm-log"
MB="${BENCH_MB:-1024}"
LIMIT="${BENCH_LIMIT_S:-120}"

[ -x "$BIN" ] || { echo "FAIL: $BIN is missing or not executable" >&2; exit 1; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/sl-bench.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
export HOME="$TMP/home"
export CCGM_HOME="$TMP/ccgm"
mkdir -p "$HOME" "$CCGM_HOME"

python3 - "$HOME/.claude/projects" "$MB" <<'PY'
import json, os, random, sys
root, mb = sys.argv[1], int(sys.argv[2])
random.seed(7)
vocab = [f"w{i}" for i in range(5000)] + ["error", "build", "test", "commit", "file", "line"]
def text(n):
    return " ".join(random.choices(vocab, k=n))
target = mb * 1024 * 1024
per_file = 8 * 1024 * 1024
written, n = 0, 0
proj = os.path.join(root, "-Users-x-code-bench-app")
os.makedirs(proj)
while written < target:
    sid = f"bench-{n:05d}"
    size, i = 0, 0
    with open(os.path.join(proj, sid + ".jsonl"), "w") as fh:
        while size < per_file:
            kind = "user" if i % 2 == 0 else "assistant"
            content = text(900) if kind == "user" else [{"type": "text", "text": text(900)}]
            line = json.dumps({
                "type": kind, "uuid": f"{sid}-{i}", "sessionId": sid,
                "timestamp": f"2026-01-03T14:{(i // 60) % 60:02d}:{i % 60:02d}.000Z",
                "cwd": "/Users/x/code/bench-app", "gitBranch": "main", "version": "2.1.0",
                "message": {"role": kind, "content": content}}) + "\n"
            fh.write(line); size += len(line); i += 1
    written += size; n += 1
print(f"generated {written // (1024*1024)} MB in {n} files")
PY

START=$(python3 -c 'import time; print(time.monotonic())')
"$BIN" ingest
END=$(python3 -c 'import time; print(time.monotonic())')
ELAPSED=$(python3 -c "print(round($END - $START, 1))")
echo "ingest of ${MB} MB took ${ELAPSED}s (limit ${LIMIT}s)"
python3 -c "import sys; sys.exit(0 if $ELAPSED < $LIMIT else 1)" \
  || { echo "FAIL: over the ${LIMIT}s limit" >&2; exit 1; }
echo "PASS"
