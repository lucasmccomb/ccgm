#!/usr/bin/env python3
"""Generate the catalog docs from module manifests, frontmatter, and presets.

README.md, docs/modules.md, docs/commands.md, docs/presets.md and
docs/hooks.md hold marked blocks:

    <!-- ccgm:generated <name> -->
    ...generated text...
    <!-- /ccgm:generated <name> -->

A block may also sit inside a line (a count in a sentence). Default mode
rewrites every block from the sources: modules/*/module.json, the frontmatter
of command, skill and agent files, presets/*.json and
docs/preset-descriptions.json. One whole file is generated too: the capability
map skill at modules/capability-router/skills/capability-map/SKILL.md, from
docs/capability-clusters.json plus command and skill frontmatter (skipped when
that file is absent). --check changes nothing and exits 1, naming each stale
file, when any block or generated file differs. Output is sorted and holds no
timestamps or absolute paths.

Exit codes: 0 clean (or rewritten), 1 drift found by --check, 2 usage or
marker error (unknown block, or a file missing a required block).
"""

import argparse
import json
import re
import sys
from pathlib import Path

BLOCK = re.compile(
    r"<!-- ccgm:generated ([A-Za-z0-9_-]+) -->(.*?)<!-- /ccgm:generated \1 -->",
    re.DOTALL,
)

# Blocks each target file must hold. A deleted block would otherwise go unnoticed.
REQUIRED = {
    "README.md": ["module-count", "command-count", "hook-count", "readme-presets", "readme-catalog"],
    "docs/modules.md": ["module-count", "category-count", "modules-catalog"],
    "docs/commands.md": ["command-count", "commands-catalog"],
    "docs/presets.md": ["presets-catalog"],
    "docs/hooks.md": ["hooks-table"],
}

CLUSTERS_FILE = "docs/capability-clusters.json"
CAPABILITY_MAP = "modules/capability-router/skills/capability-map/SKILL.md"
# The map's own description. command_items uses it while the file is missing.
MAP_DESCRIPTION = "Decision map for overlapping CCGM commands and skills, grouped by research, review, planning, debugging and knowledge."

# Blocks that sit inside a line and carry no surrounding newlines.
INLINE = {"module-count", "command-count", "hook-count", "category-count"}

# Not derivable from a manifest: one sentence of purpose per category.
CATEGORY_ORDER = ["core", "commands", "workflow", "patterns", "tech-specific"]
CATEGORY_BLURBS = {
    "core": "These modules form the foundation. The **standard** preset includes all of them.",
    "commands": "Slash commands that extend Claude Code with new capabilities.",
    "workflow": "Development workflow patterns and coordination systems.",
    "patterns": "Reusable development patterns and methodologies.",
    "tech-specific": "Guides for specific technologies and platforms.",
}

SUMMARY_MAX = 200


class GenError(Exception):
    pass


# --- parsing ---------------------------------------------------------------


def frontmatter_description(text: str):
    """Return the `description` value from leading --- frontmatter, or None."""
    lines = text.split("\n")
    if not lines or lines[0] != "---":
        return None
    try:
        end = lines.index("---", 1)
    except ValueError:
        return None
    fm = lines[1:end]
    for i, line in enumerate(fm):
        if not line.startswith("description:"):
            continue
        value = line[len("description:"):].strip()
        cont = []
        for nxt in fm[i + 1:]:
            if nxt.strip() == "" or nxt[0] in " \t":
                cont.append(nxt.strip())
            else:
                break
        if value[:1] in ">|":
            parts = cont
        else:
            if value[:1] in "\"'" and value[-1:] == value[:1] and len(value) > 1:
                value = value[1:-1]
            parts = [value] + cont
        return " ".join(p for p in parts if p)
    return None


def heading_summary(text: str):
    """Fallback for files without frontmatter: the title after `# /name - `."""
    for line in text.split("\n"):
        if line.startswith("# "):
            title = line[2:]
            return title.split(" - ", 1)[1] if " - " in title else None
    return None


def summarize(text: str) -> str:
    """First sentence of text, one line, capped at SUMMARY_MAX characters."""
    text = " ".join(text.split())
    if not text:
        return "-"
    m = re.match(r"(.+?[.!?])(?:\s+[A-Z/`*(\[]|$)", text)
    if m:
        text = m.group(1)
    if len(text) > SUMMARY_MAX:
        text = text[: SUMMARY_MAX - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return text


def cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


# --- sources ---------------------------------------------------------------


def load_modules(root: Path) -> dict:
    mods = {}
    for path in sorted((root / "modules").glob("*/module.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        data["_dir"] = path.parent.name
        mods[data["name"]] = data
    return mods


def file_type_paths(mod: dict, kind: str) -> list:
    return sorted(p for p, m in mod["files"].items() if isinstance(m, dict) and m.get("type") == kind)


def command_items(root: Path, mod: dict) -> list:
    """Sorted (name, description) for each command and skill the module ships."""
    items = []
    for rel in file_type_paths(mod, "command"):
        if not rel.endswith(".md"):
            continue
        items.append((Path(rel).stem, rel))
    for rel in file_type_paths(mod, "skill"):
        parts = Path(rel).parts
        if len(parts) == 3 and parts[0] == "skills" and parts[2] == "SKILL.md":
            items.append((parts[1], rel))
    out = []
    for name, rel in sorted(set(items)):
        path = root / "modules" / mod["_dir"] / rel
        if not path.is_file() and path.relative_to(root).as_posix() == CAPABILITY_MAP:
            # A generated file the run is about to write.
            out.append((name, summarize(MAP_DESCRIPTION)))
            continue
        text = path.read_text(encoding="utf-8")
        desc = frontmatter_description(text) or heading_summary(text) or ""
        out.append((name, summarize(desc)))
    return out


def counts(mod: dict) -> dict:
    skills = [p for p in file_type_paths(mod, "skill") if p.endswith("/SKILL.md")]
    return {
        "rules": len(file_type_paths(mod, "rule")),
        "commands": len(file_type_paths(mod, "command")),
        "skills": len(skills),
        "agents": len(file_type_paths(mod, "agent")),
        "hooks": len(file_type_paths(mod, "hook")),
    }


def load_presets(root: Path):
    """Return [(name, description, [modules])] ordered by size, then name."""
    descs_path = root / "docs" / "preset-descriptions.json"
    descs = json.loads(descs_path.read_text(encoding="utf-8")) if descs_path.is_file() else {}
    presets = []
    for path in sorted((root / "presets").glob("*.json")):
        members = json.loads(path.read_text(encoding="utf-8"))
        presets.append((path.stem, descs.get(path.stem, "-"), members))
    presets.sort(key=lambda p: (len(p[2]), p[0]))
    return presets


def categories(mods: dict) -> list:
    present = {m["category"] for m in mods.values()}
    return [c for c in CATEGORY_ORDER if c in present] + sorted(present - set(CATEGORY_ORDER))


def status_of(mod: dict) -> str:
    return mod.get("status", "stable")


# --- block renderers -------------------------------------------------------


def render_modules_catalog(root: Path, mods: dict) -> str:
    out = []
    for cat in categories(mods):
        out.append(f"## Category: {cat}")
        out.append("")
        if cat in CATEGORY_BLURBS:
            out.append(CATEGORY_BLURBS[cat])
            out.append("")
        out.append("| Module | Status | Description | Dependencies | Rules | Commands | Skills | Agents | Hooks |")
        out.append("|--------|--------|-------------|--------------|-------|----------|--------|--------|-------|")
        for name in sorted(n for n, m in mods.items() if m["category"] == cat):
            m = mods[name]
            c = counts(m)
            deps = ", ".join(m.get("dependencies", [])) or "-"
            out.append(
                f"| [{name}](../modules/{m['_dir']}/README.md) | {status_of(m)} | {cell(summarize(m['description']))} | "
                f"{deps} | {c['rules']} | {c['commands']} | {c['skills']} | {c['agents']} | {c['hooks']} |"
            )
        out.append("")
    return "\n".join(out).rstrip("\n")


def render_commands_catalog(root: Path, mods: dict) -> str:
    out = []
    for name in sorted(mods):
        items = command_items(root, mods[name])
        if not items:
            continue
        out.append(f"### {name}")
        out.append("")
        out.append("| Name | Description |")
        out.append("|------|-------------|")
        for item, desc in items:
            out.append(f"| `/{item}` | {cell(desc)} |")
        out.append("")
    return "\n".join(out).rstrip("\n")


def render_presets_catalog(root: Path, mods: dict) -> str:
    out = []
    for name, desc, members in load_presets(root):
        out.append(f"### {name}")
        out.append("")
        out.append(f"**Best for**: {desc}")
        out.append("")
        out.append(f"**Modules ({len(members)})**: " + ", ".join(f"`{m}`" for m in sorted(members)))
        out.append("")
    return "\n".join(out).rstrip("\n")


def render_readme_presets(root: Path, mods: dict) -> str:
    out = ["| Preset | Modules | Best For |", "|--------|---------|----------|"]
    for name, desc, members in load_presets(root):
        out.append(f"| **{name}** | {len(members)} modules | {cell(desc)} |")
    return "\n".join(out)


def render_readme_catalog(root: Path, mods: dict) -> str:
    out = [
        "| Module | Category | Commands | Description | Dependencies |",
        "|--------|----------|----------|-------------|--------------|",
    ]
    for name in sorted(mods, key=str.lower):
        m = mods[name]
        flag = "" if status_of(m) == "stable" else f" [{status_of(m).upper()}]"
        cmds = ", ".join(f"`/{n}`" for n, _ in command_items(root, m)) or "-"
        deps = ", ".join(m.get("dependencies", [])) or "-"
        out.append(f"| **{name}**{flag} | {m['category']} | {cmds} | {cell(summarize(m['description']))} | {deps} |")
    return "\n".join(out)


HOOK_PATH = re.compile(r"\.claude/hooks/([\w.-]+)")


def hook_events(root: Path, mod: dict) -> dict:
    """Map hook file name to the set of events the module's settings partial registers it on."""
    events = {}
    for rel, meta in mod["files"].items():
        if not isinstance(meta, dict) or meta.get("target") != "settings.json":
            continue
        data = json.loads((root / "modules" / mod["_dir"] / rel).read_text(encoding="utf-8"))
        for event, entries in data.get("hooks", {}).items():
            for entry in entries:
                for hook in entry.get("hooks", []):
                    for name in HOOK_PATH.findall(hook.get("command", "")):
                        events.setdefault(name, set()).add(event)
    return events


def render_hooks_table(root: Path, mods: dict) -> str:
    rows = []
    for name, mod in mods.items():
        registered = hook_events(root, mod)
        for rel in file_type_paths(mod, "hook"):
            hook = Path(mod["files"][rel].get("target", rel)).name
            fires = ", ".join(sorted(registered.get(hook, ()))) or "-"
            rows.append((hook, name, fires))
    out = ["| Hook | Module | Fires on |", "|------|--------|----------|"]
    for hook, name, fires in sorted(rows):
        out.append(f"| `{hook}` | {name} | {fires} |")
    return "\n".join(out)


def render_capability_map(root: Path, mods: dict) -> str:
    clusters = json.loads((root / CLUSTERS_FILE).read_text(encoding="utf-8"))["clusters"]
    known = {}
    for mname in sorted(mods):
        for item, desc in command_items(root, mods[mname]):
            known.setdefault(item, (desc, mname))
    out = [
        "---",
        "name: capability-map",
        f"description: {MAP_DESCRIPTION}",
        "---",
        "<!-- Generated by lib/gen-docs.py from docs/capability-clusters.json and command and skill frontmatter. Do not edit. -->",
        "",
        "# Capability Map",
        "",
        "CCGM ships overlapping capabilities. Pick the row that fits. Some rows may not be installed in this setup; skip any command or skill that is missing.",
        "",
    ]
    for cl in clusters:
        out += [f"## {cl['name']}", "", "| Use | When | Module |", "|-----|------|--------|"]
        for item in cl["items"]:
            if item not in known:
                raise GenError(f"{CLUSTERS_FILE}: cluster '{cl['name']}' names '{item}', which no module ships")
            desc, mname = known[item]
            out.append(f"| `/{item}` | {cell(desc)} | {mname} |")
        for extra in cl.get("extras", []):
            out.append(f"| {cell(extra['use'])} | {cell(extra['when'])} | - |")
        if cl.get("decision"):
            out += ["", f"Decision: {cl['decision']}"]
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


def generated_files(root: Path, mods: dict) -> dict:
    """Whole-file outputs: {repo-relative path: text}."""
    if not (root / CLUSTERS_FILE).is_file():
        return {}
    return {CAPABILITY_MAP: render_capability_map(root, mods)}


def command_names(root: Path, mods: dict) -> set:
    return {n for m in mods.values() for n, _ in command_items(root, m)}


def build_blocks(root: Path) -> dict:
    mods = load_modules(root)
    bare = {
        "module-count": str(len(mods)),
        "category-count": str(len(categories(mods))),
        "command-count": str(len(command_names(root, mods))),
        "hook-count": str(sum(counts(m)["hooks"] for m in mods.values())),
    }
    full = {
        "modules-catalog": render_modules_catalog,
        "commands-catalog": render_commands_catalog,
        "presets-catalog": render_presets_catalog,
        "readme-presets": render_readme_presets,
        "readme-catalog": render_readme_catalog,
        "hooks-table": render_hooks_table,
    }
    blocks = dict(bare)
    for name, fn in full.items():
        blocks[name] = "\n" + fn(root, mods) + "\n"
    return blocks


# --- file rewriting --------------------------------------------------------


def rewrite(text: str, blocks: dict, label: str):
    """Return (new_text, stale_block_names). Raises GenError."""
    seen = set()
    stale = []

    def sub(m):
        name = m.group(1)
        if name not in blocks:
            raise GenError(f"{label}: unknown generated block '{name}'")
        seen.add(name)
        if m.group(2) != blocks[name]:
            stale.append(name)
        return f"<!-- ccgm:generated {name} -->{blocks[name]}<!-- /ccgm:generated {name} -->"

    new = BLOCK.sub(sub, text)
    missing = [n for n in REQUIRED[label] if n not in seen]
    if missing:
        raise GenError(f"{label}: missing generated block(s): {', '.join(missing)}")
    return new, stale


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="change nothing; exit 1 on drift")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent), help="repo root")
    args = ap.parse_args()
    root = Path(args.root)

    try:
        blocks = build_blocks(root)
        whole = generated_files(root, load_modules(root))
        drifted = []
        writes = {}
        for label in REQUIRED:
            path = root / label
            text = path.read_text(encoding="utf-8")
            new, stale = rewrite(text, blocks, label)
            if stale:
                drifted.append((label, stale))
                writes[path] = new
        for label, text in whole.items():
            path = root / label
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                drifted.append((label, ["whole file"]))
                writes[path] = text
    except (GenError, OSError, KeyError, ValueError) as err:
        print(f"gen-docs: {err}", file=sys.stderr)
        return 2

    if args.check:
        for label, stale in drifted:
            print(f"gen-docs: {label} is stale (blocks: {', '.join(stale)}); run python3 lib/gen-docs.py", file=sys.stderr)
        return 1 if drifted else 0

    for path, new in writes.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new, encoding="utf-8")
        print(f"gen-docs: wrote {path.relative_to(root)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
