#!/usr/bin/env bash
# Tests for tools/run/make-run-kit.sh (Epic 28).
#
# Contract these tests pin:
#   bash tools/run/make-run-kit.sh
#   - reads the canonical clone ($CCGM_CANONICAL_DIR, default $HOME/code/ccgm),
#     because that is what the live install runs
#   - writes ${CCGM_HOME:-$HOME/.claude}/run-kit/ holding:
#       commands/etp.md, commands/xplan-resume.md  (copies of
#         modules/xplan/commands/*.md in the clone)
#       bin/<tool>        every ccgm-* and xplan-* tool those two files name,
#                         executable
#       agents/<name>.md  implementer, spec-compliance-reviewer and
#                         code-quality-reviewer, plus any other agent template
#                         the two files name
#       manifest.sha256   one "<sha256>  <relative path>" line per kit file
#
# A tool name is a ccgm-* or xplan-* word inside a code span or fenced block,
# not preceded by "/" unless that "/" is part of ".../bin/". An agent name is
# a backticked word equal to the name of an agent template in the clone's
# modules/*/agents/.
#
# Modes:
#   bash tools/run/tests/test_run_kit.sh            build a kit in a temp home
#                                                   and check it, then prove the
#                                                   check fails on a kit with one
#                                                   tool removed
#   bash tools/run/tests/test_run_kit.sh --kit DIR  check an existing kit only;
#                                                   exits non-zero naming each
#                                                   missing tool or agent
#
# Run: bash tools/run/tests/test_run_kit.sh

set -u
# shellcheck source=fixture.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fixture.sh"
MAKE_KIT="$FX_REPO_ROOT/tools/run/make-run-kit.sh"

# check_kit <kit-dir> [<agent-templates-root>]: prints PASS/FAIL lines; exit 1 on any FAIL.
check_kit() {
  python3 - "$1" "${2:-}" <<'PY'
import hashlib, os, re, sys
kit, modules_root = sys.argv[1], sys.argv[2]
fails = 0
def ok(msg): print("  PASS: " + msg)
def bad(msg):
    global fails
    fails += 1
    print("  FAIL: " + msg)

TOOL = re.compile(r'(?:^|[\s"\'(=]|bin/)((?:ccgm|xplan)-[a-z0-9][a-z0-9-]*[a-z0-9])')
def code_parts(text):
    fenced = re.findall(r'```.*?```', text, re.S)
    rest = re.sub(r'```.*?```', '', text, flags=re.S)
    return fenced + re.findall(r'`([^`\n]+)`', rest), re.findall(r'`([^`\n]+)`', rest)

known_agents = set()
if modules_root and os.path.isdir(modules_root):
    for dirpath, _, files in os.walk(modules_root):
        if os.sep + "agents" in dirpath:
            known_agents |= {f[:-3] for f in files if f.endswith(".md")}
REQUIRED_AGENTS = {"implementer", "spec-compliance-reviewer", "code-quality-reviewer"}

tools, agents = set(), set(REQUIRED_AGENTS)
for cmd in ("etp", "xplan-resume"):
    p = os.path.join(kit, "commands", cmd + ".md")
    if not os.path.isfile(p):
        bad("kit holds commands/%s.md" % cmd)
        continue
    ok("kit holds commands/%s.md" % cmd)
    parts, spans = code_parts(open(p).read())
    for part in parts:
        for line in part.splitlines():
            tools |= set(TOOL.findall(line))
    agents |= {s.strip() for s in spans if s.strip() in known_agents}

if not tools:
    bad("found at least one ccgm-*/xplan-* tool name in the kit's command files")
for t in sorted(tools):
    p = os.path.join(kit, "bin", t)
    if os.path.isfile(p) and os.access(p, os.X_OK):
        ok("tool %s resolves to bin/%s" % (t, t))
    else:
        bad("tool %s named in the kit's command text has no executable bin/%s in the kit" % (t, t))
for a in sorted(agents):
    if os.path.isfile(os.path.join(kit, "agents", a + ".md")):
        ok("agent %s resolves to agents/%s.md" % (a, a))
    else:
        bad("agent %s has no agents/%s.md in the kit" % (a, a))

man = os.path.join(kit, "manifest.sha256")
if not os.path.isfile(man):
    bad("kit holds manifest.sha256")
else:
    listed = {}
    for line in open(man):
        line = line.rstrip("\n")
        if not line.strip():
            continue
        m = re.match(r'^([0-9a-f]{64}) [ *](.+)$', line)
        if not m:
            bad("manifest line is '<sha256>  <path>': %r" % line)
            continue
        listed[m.group(2)] = m.group(1)
    actual = set()
    for dirpath, _, files in os.walk(kit):
        for f in files:
            rel = os.path.relpath(os.path.join(dirpath, f), kit)
            if rel != "manifest.sha256":
                actual.add(rel)
    for rel in sorted(actual):
        if rel not in listed:
            bad("manifest lists %s" % rel)
            continue
        h = hashlib.sha256(open(os.path.join(kit, rel), "rb").read()).hexdigest()
        if h != listed[rel]:
            bad("manifest hash matches %s" % rel)
    for rel in sorted(set(listed) - actual):
        bad("manifest names %s, which is not in the kit" % rel)
    if actual and actual <= set(listed):
        ok("manifest lists every kit file with a matching hash")
sys.exit(1 if fails else 0)
PY
}

if [ "${1:-}" = "--kit" ]; then
  [ -n "${2:-}" ] || { echo "usage: $0 --kit DIR"; exit 2; }
  echo "=== run kit check: $2 ==="
  check_kit "$2" "$FX_REPO_ROOT/modules"
  exit $?
fi

echo "=== make-run-kit.sh tests ==="
if [ -f "$MAKE_KIT" ]; then pass "tools/run/make-run-kit.sh exists"; else fail "tools/run/make-run-kit.sh exists"; fi

fx_setup
# The fixture canonical clone carries a copy of this checkout's modules/, with a
# marker line in etp.md so the test can tell the clone's copy from any other.
fx_canonical "cp -R '$FX_REPO_ROOT/modules' modules && rm -rf modules/*/tests && printf '\\n<!-- fixture canonical copy -->\\n' >> modules/xplan/commands/etp.md"
export CCGM_HOME="$FX/ccgm-home"
KIT="$CCGM_HOME/run-kit"

bash "$MAKE_KIT" > "$FX/kit.out" 2>&1; rc=$?
if [ "$rc" -eq 0 ]; then pass "make-run-kit.sh exits 0"; else fail "make-run-kit.sh exits 0 (rc=$rc)"; tail -10 "$FX/kit.out"; fi
if [ -d "$KIT" ]; then pass "kit written to \$CCGM_HOME/run-kit"; else fail "kit written to \$CCGM_HOME/run-kit"; fi

for cmd in etp xplan-resume; do
  if cmp -s "$KIT/commands/$cmd.md" "$CCGM_CANONICAL_DIR/modules/xplan/commands/$cmd.md"; then
    pass "commands/$cmd.md is the canonical clone's copy"
  else
    fail "commands/$cmd.md is the canonical clone's copy"
  fi
done

if check_kit "$KIT" "$CCGM_CANONICAL_DIR/modules"; then
  pass "every tool and agent named in the kit's /etp and /xplan-resume text resolves in the kit"
else
  fail "every tool and agent named in the kit's /etp and /xplan-resume text resolves in the kit"
fi

# --- Must fail: a kit with one tool removed -------------------------------------
if [ -d "$KIT/bin" ]; then
  removed="$(ls "$KIT/bin" | grep -E '^(ccgm|xplan)-' | head -1)"
  BROKEN="$FX/broken-kit"
  cp -R "$KIT" "$BROKEN"
  if [ -n "$removed" ]; then
    rm -f "$BROKEN/bin/$removed"
    check_kit "$BROKEN" "$CCGM_CANONICAL_DIR/modules" > "$FX/broken.out" 2>&1; rc=$?
    if [ "$rc" -ne 0 ] && grep -q "FAIL: tool $removed " "$FX/broken.out"; then
      pass "the check fails and names $removed when it is removed from a built kit"
    else
      fail "the check fails and names $removed when it is removed from a built kit (rc=$rc)"
    fi
  else
    fail "the built kit holds at least one ccgm-*/xplan-* tool to remove"
  fi
else
  fail "the built kit has a bin/ folder"
fi

finish
