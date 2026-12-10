#!/usr/bin/env python3
"""Dangling-reference check for module text. Python 3 stdlib only.

Two kinds of reference are checked, and nothing else:

1. Installed path. Any written path `~/.claude/<path>` (or `$HOME/.claude/...`)
   must equal a `target` that some module.json installs (top-level files
   included), or be a folder prefix of one, or start with a RUNTIME entry: state
   that modules write while they run and never install.
2. Command name. A backticked `/name` or `/name args` (name = lowercase letters,
   digits, hyphens) must match a command or skill name (or a Claude Code built-in in BUILTINS): the `name:` in
   frontmatter of a module's commands/*.md or skills/*/SKILL.md, or the file stem.

References are read from the text files under the scanned modules. Targets and
names come from every module. `--modules a,b` limits the scanned modules.
"""
import json
import os
import re
import sys

# CCGM_DANGLING_ROOT lets the self-test point the check at a scratch tree.
ROOT = os.environ.get("CCGM_DANGLING_ROOT") or os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
# Claude Code built-ins. A module may name these; they are not module commands.
BUILTINS = {"autocompact", "clear", "compact", "config", "context", "cost", "effort", "help", "init", "memory", "model", "permissions", "resume", "rewind", "status"}
# Paths under ~/.claude that modules create at run time. Add an entry only for
# state a module writes; a path a module installs comes from its module.json.
RUNTIME = (
    ".ccgm.env", ".ccgm-manifest.json", "autoheal", "dreaming", "projects",
    "cross-agent-review", "learnings", "logs", "advisor-mode", "freeze-dir.txt",
    "handoffs", "persist", "checkpoints", "git-flow-direct-to-main-repos.json",
    "git-flow-protected-branches.json", "sessions", "ideation", "rule-loading",
    "retro-context.md", "mcp.json", "local", "etp-receipts",
)
TEXT_EXT = {".md", ".json", ".sh", ".py", ".txt", ".yaml", ".yml", ".mjs", ".toml"}

PATH_RE = re.compile(r"(?:~|\$HOME|\$\{HOME\})/\.claude/([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_./-]*)?)")
CMD_RE = re.compile(r"`/([a-z][a-z0-9-]*)(?:[ `])")


def module_dirs():
    base = os.path.join(ROOT, "modules")
    return sorted(d for d in os.listdir(base) if os.path.isfile(os.path.join(base, d, "module.json")))


def frontmatter_name(path):
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().split("\n")
    except OSError:
        return None
    if not lines or lines[0].strip() != "---":
        return None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        m = re.match(r"name:\s*['\"]?([^'\"\s]+)", line)
        if m:
            return m.group(1)
    return None


def collect():
    targets, names = set(), set()
    for mod in module_dirs():
        with open(os.path.join(ROOT, "modules", mod, "module.json"), encoding="utf-8") as f:
            data = json.load(f)
        for src, entry in data.get("files", {}).items():
            tgt = entry.get("target", src)
            targets.add(tgt)
            if entry.get("type") in ("command", "skill"):
                stem = os.path.basename(tgt)
                if stem == "SKILL.md":
                    stem = os.path.basename(os.path.dirname(tgt))
                names.add(os.path.splitext(stem)[0])
                fm = frontmatter_name(os.path.join(ROOT, "modules", mod, src))
                if fm:
                    names.add(fm)
    return targets, names


def path_ok(ref, targets):
    ref = ref.rstrip(".,)")  # sentence punctuation after a path
    if ref.split("/")[0] in RUNTIME:
        return True
    if os.path.basename(ref).split(".")[0] == "foo":  # placeholder in prose
        return True
    if ref in targets:
        return True
    prefix = ref if ref.endswith("/") else ref + "/"
    if any(t.startswith(prefix) for t in targets):
        return True
    return False


def scan(mods, targets, names):
    problems = []
    for mod in mods:
        mroot = os.path.join(ROOT, "modules", mod)
        for dp, dn, fn in os.walk(mroot):
            dn[:] = [d for d in dn if d not in ("node_modules", "fixtures", "tests", "src")]
            for name in fn:
                if os.path.splitext(name)[1] not in TEXT_EXT:
                    continue
                p = os.path.join(dp, name)
                try:
                    text = open(p, encoding="utf-8").read()
                except (OSError, UnicodeDecodeError):
                    continue
                rel = os.path.relpath(p, ROOT)
                for i, line in enumerate(text.split("\n"), 1):
                    for m in PATH_RE.finditer(line):
                        ref = m.group(1)
                        if "*" in ref or "<" in ref or "{" in ref:
                            continue
                        if not path_ok(ref, targets):
                            problems.append("%s:%d: installed path ~/.claude/%s is not installed by any module.json" % (rel, i, ref))
                    for m in CMD_RE.finditer(line):
                        if m.group(1) not in names and m.group(1) not in BUILTINS:
                            problems.append("%s:%d: command /%s matches no command or skill name" % (rel, i, m.group(1)))
    return problems


def main(argv):
    mods = module_dirs()
    if argv[:1] == ["--modules"]:
        if len(argv) < 2:
            print("usage: --modules a,b,c", file=sys.stderr)
            return 2
        wanted = [m for m in argv[1].split(",") if m]
        missing = [m for m in wanted if m not in mods]
        # A module that no longer exists has nothing to scan; list it as skipped.
        for m in missing:
            print("skip: modules/%s does not exist" % m)
        mods = [m for m in wanted if m in mods]
    elif argv:
        print("usage: test-no-dangling-refs.sh [--modules a,b,c]", file=sys.stderr)
        return 2
    targets, names = collect()
    problems = scan(mods, targets, names)
    for p in problems:
        print("DANGLING: " + p)
    print("%d module(s) scanned, %d dangling reference(s)" % (len(mods), len(problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
