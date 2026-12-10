#!/usr/bin/env bash
set -uo pipefail

# Preset resolution (issue #1267): a preset must be able to run what it ships.
# For each preset, the installed set is its modules plus their transitive
# dependencies (what start.sh installs). Every command, skill, agent and
# script that an installed file names must belong to a module in that set.
# A reference to a module outside the set is a gap.
#
# What counts as a reference, in the declared files of an installed module:
#   - a slash command or skill name in prose: `/name` or `/name args`
#   - an agent: `subagent_type: name` or `agents/name.md`
#   - a script: `.claude/{lib,bin,hooks,scripts}/<file>`
# Only names that some module ships are checked, so `/tmp` and `/etc` pass.
#
# Known gaps live in tests/preset-resolution-allowlist.txt, one
# "<preset> <consumer-module> <missing-module>" per line. An entry that is
# no longer a gap fails the test, so fixing a gap forces its line out.
#
# The script also proves it can fail: it drops `research` from a scratch copy
# of the cloud-agent preset and expects a gap.
#
#   bash tests/test-preset-resolution.sh [--root DIR] [--presets DIR] [--allowlist FILE]

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ROOT="$REPO_ROOT"
ALLOW=""
PRESETS=""
while [ $# -gt 0 ]; do
  case "$1" in
    --root) ROOT="$2"; shift 2 ;;
    --allowlist) ALLOW="$2"; shift 2 ;;
    --presets) PRESETS="$2"; shift 2 ;;
    *) echo "usage: test-preset-resolution.sh [--root DIR] [--presets DIR] [--allowlist FILE]" >&2; exit 2 ;;
  esac
done
[ -n "$PRESETS" ] || PRESETS="$ROOT/presets"
[ -n "$ALLOW" ] || ALLOW="$ROOT/tests/preset-resolution-allowlist.txt"

command -v python3 >/dev/null 2>&1 || { echo "FAIL: python3 is required" >&2; exit 1; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ccgm-preset-res.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

cat >"$WORK/resolve.py" <<'PYEOF'
"""Print one line per gap: preset<TAB>consumer<TAB>missing<TAB>example."""
import json
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])
presets_dir = Path(sys.argv[2])

mods = {}
for p in sorted((root / "modules").glob("*/module.json")):
    d = json.loads(p.read_text(encoding="utf-8"))
    d["_dir"] = p.parent.name
    mods[d["name"]] = d

owners = {}


def add(kind, name, mod):
    owners.setdefault((kind, name), set()).add(mod)


for name, m in mods.items():
    for rel, meta in m["files"].items():
        if not isinstance(meta, dict):
            continue
        kind = meta.get("type")
        target = meta.get("target", rel)
        parts = Path(rel).parts
        if kind == "command" and rel.endswith(".md"):
            add("cmd", Path(rel).stem, name)
        if kind == "skill" and len(parts) == 3 and parts[2] == "SKILL.md":
            add("cmd", parts[1], name)
        if kind == "agent":
            add("agent", Path(rel).stem, name)
        if target.split("/")[0] in ("lib", "bin", "hooks", "scripts"):
            add("file", target, name)

CMD = re.compile(r"(?<![\w/.~$-])/([a-z][a-z0-9-]*)(?![\w/.-])")
FILE = re.compile(r"\.claude/((?:lib|bin|hooks|scripts)/[\w./-]*[\w])")
AGENT = re.compile(r"subagent_type[\"']?\s*[:=]\s*[\"']?([a-z][a-z0-9-]*)|agents/([a-z][a-z0-9-]*)\.md")

refs = {}  # consumer -> {owner tuple -> {(name, file)}}
for name, m in mods.items():
    for rel, meta in m["files"].items():
        f = root / "modules" / m["_dir"] / rel
        if not f.is_file():
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        found = {("file", x) for x in FILE.findall(text)}
        found |= {("agent", a or b) for a, b in AGENT.findall(text)}
        if f.suffix == ".md":
            found |= {("cmd", c) for c in CMD.findall(text)}
        for kind, ref in found:
            own = owners.get((kind, ref))
            if own and name not in own:
                refs.setdefault(name, {}).setdefault(tuple(sorted(own)), set()).add((ref, rel))


def installed(members):
    out, stack = set(), list(members)
    while stack:
        x = stack.pop()
        if x in out or x not in mods:
            continue
        out.add(x)
        stack += mods[x].get("dependencies", [])
    return out


for pf in sorted(presets_dir.glob("*.json")):
    inst = installed(json.loads(pf.read_text(encoding="utf-8")))
    for consumer in sorted(inst):
        for own, examples in sorted(refs.get(consumer, {}).items()):
            if set(own) & inst:
                continue
            ref, rel = sorted(examples)[0]
            print(f"{pf.stem}\t{consumer}\t{'|'.join(own)}\t{ref} in {rel}")
PYEOF

FAILED=0

# 1. Real presets against the allowlist.
python3 "$WORK/resolve.py" "$ROOT" "$PRESETS" >"$WORK/gaps.tsv" || { echo "FAIL: resolver crashed"; exit 1; }
cut -f1-3 "$WORK/gaps.tsv" | tr '\t' ' ' | LC_ALL=C sort -u >"$WORK/gaps.keys"
{ grep -v '^[[:space:]]*\(#\|$\)' "$ALLOW" 2>/dev/null || true; } | sed 's/[[:space:]]*#.*$//' | tr -s ' ' | LC_ALL=C sort -u >"$WORK/allowed.keys"

NEW="$(LC_ALL=C comm -23 "$WORK/gaps.keys" "$WORK/allowed.keys")"
STALE="$(LC_ALL=C comm -13 "$WORK/gaps.keys" "$WORK/allowed.keys")"

if [ -n "$NEW" ]; then
  FAILED=1
  echo "FAIL: preset gaps not in the allowlist (preset consumer missing):"
  while IFS= read -r k; do
    [ -n "$k" ] || continue
    echo "  $k   ($(grep -F "$(echo "$k" | tr ' ' '\t')" "$WORK/gaps.tsv" | head -1 | cut -f4))"
  done <<<"$NEW"
fi
if [ -n "$STALE" ]; then
  FAILED=1
  echo "FAIL: allowlist entries that are no longer gaps (delete them):"
  echo "$STALE" | sed 's/^/  /'
fi
echo "preset gaps: $(wc -l <"$WORK/gaps.keys" | tr -d ' ') found, $(wc -l <"$WORK/allowed.keys" | tr -d ' ') allowlisted"

# 2. Must fail: a scratch cloud-agent preset without `research` has a gap.
mkdir -p "$WORK/scratch"
python3 - "$ROOT/presets/cloud-agent.json" "$WORK/scratch/cloud-agent.json" <<'PYEOF'
import json, sys
members = json.load(open(sys.argv[1]))
assert "xplan" in members and "research" in members, "cloud-agent must ship xplan and research"
json.dump([m for m in members if m != "research"], open(sys.argv[2], "w"))
PYEOF
python3 "$WORK/resolve.py" "$ROOT" "$WORK/scratch" >"$WORK/scratch.tsv"
if grep -q "	research	\|	research|" "$WORK/scratch.tsv" || cut -f3 "$WORK/scratch.tsv" | grep -qx research; then
  echo "PASS: dropping research from a scratch cloud-agent preset is caught"
else
  FAILED=1
  echo "FAIL: dropping research from a scratch cloud-agent preset was not caught"
fi

if [ "$FAILED" -eq 0 ]; then echo "test-preset-resolution: ok"; fi
exit "$FAILED"
