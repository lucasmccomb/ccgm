#!/usr/bin/env bash
set -uo pipefail

# Required frontmatter (issue #1267): every command and skill has a non-empty
# `description`, and every skill's `name` equals its folder name. Claude Code
# lists commands and skills by description, and the generated catalogs and the
# capability map read it, so a missing line leaves a blank entry.
#
# Scope: the command and skill files each module.json declares. Run with
# --root <dir> to check another tree (the self-test does).

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ROOT="$REPO_ROOT"
if [ "${1:-}" = "--root" ]; then ROOT="$2"; fi

python3 - "$ROOT" <<'PYEOF'
import json
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])
errors = []
checked = 0


def frontmatter(text):
    m = re.match(r"^---[ \t]*\n(.*?)\n---[ \t]*(\n|$)", text, re.S)
    return m.group(1).split("\n") if m else None


def field(fm, key):
    """Return the field's text, or None when the key is absent."""
    for i, line in enumerate(fm):
        if line.startswith(key + ":"):
            value = line[len(key) + 1:].strip()
            if value[:1] in ">|":
                value = ""
            parts = [value]
            for nxt in fm[i + 1:]:
                if nxt.strip() == "" or nxt[0] in " \t":
                    parts.append(nxt.strip())
                else:
                    break
            text = " ".join(p for p in parts if p)
            return text.strip("\"'")
    return None


for mpath in sorted((root / "modules").glob("*/module.json")):
    mod = json.loads(mpath.read_text(encoding="utf-8"))
    for rel, meta in sorted(mod.get("files", {}).items()):
        if not isinstance(meta, dict):
            continue
        kind = meta.get("type")
        parts = Path(rel).parts
        is_cmd = kind == "command" and rel.endswith(".md")
        is_skill = kind == "skill" and len(parts) == 3 and parts[0] == "skills" and parts[2] == "SKILL.md"
        if not (is_cmd or is_skill):
            continue
        label = f"modules/{mpath.parent.name}/{rel}"
        checked += 1
        fm = frontmatter((mpath.parent / rel).read_text(encoding="utf-8"))
        if fm is None:
            errors.append(f"{label}: no frontmatter")
            continue
        if not field(fm, "description"):
            errors.append(f"{label}: missing description")
        if is_skill and field(fm, "name") != parts[1]:
            errors.append(f"{label}: name is {field(fm, 'name')!r}, folder is {parts[1]!r}")

for e in errors:
    print(f"FAIL: {e}")
print(f"test-frontmatter-required: {checked} files checked, {len(errors)} problems")
sys.exit(1 if errors else 0)
PYEOF
