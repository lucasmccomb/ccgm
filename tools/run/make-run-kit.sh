#!/usr/bin/env bash
# make-run-kit.sh: freeze the orchestration files a run depends on.
#
# A run merges changes to /etp, its tools and its agent templates while the
# same /etp drives the run. The kit is a copy taken before the first merge
# reaches the live install, so the run can finish on the version it started
# with. Read from the canonical clone (CCGM_CANONICAL_DIR, default
# $HOME/code/ccgm), because that is what the live install runs.
#
# Writes ${CCGM_HOME:-$HOME/.claude}/run-kit/, replacing any earlier kit:
#   commands/etp.md, commands/xplan-resume.md   from modules/xplan/commands/
#   bin/<tool>        each ccgm-* or xplan-* tool those files name in code,
#                     copied from modules/*/bin/
#   agents/<name>.md  implementer, spec-compliance-reviewer,
#                     code-quality-reviewer, and any other agent template the
#                     files name in backticks, from modules/*/agents/
#   manifest.sha256   "<sha256>  <relative path>" for every other kit file
#
# Exits non-zero, naming it, when a named tool or agent has no source file.

set -u

CLONE="${CCGM_CANONICAL_DIR:-$HOME/code/ccgm}"
KIT="${CCGM_HOME:-$HOME/.claude}/run-kit"

[ -d "$CLONE/modules" ] || { echo "make-run-kit: no modules/ in $CLONE" >&2; exit 1; }

python3 - "$CLONE" "$KIT" <<'PY'
import hashlib, os, re, shutil, sys

clone, kit = sys.argv[1], sys.argv[2]
modules = os.path.join(clone, "modules")
COMMANDS = ("etp", "xplan-resume")
REQUIRED_AGENTS = {"implementer", "spec-compliance-reviewer", "code-quality-reviewer"}
# A tool name is a ccgm-*/xplan-* word in a code span or fenced block, not
# after "/" unless the "/" ends ".../bin/" (so /xplan-resume is not a tool).
TOOL = re.compile(r'(?:^|[\s"\'(=]|bin/)((?:ccgm|xplan)-[a-z0-9][a-z0-9-]*[a-z0-9])')


def find_sources(kind, suffix=""):
    """Map name -> first source path under modules/*/<kind>/, sorted by module."""
    found = {}
    for mod in sorted(os.listdir(modules)):
        root = os.path.join(modules, mod, kind)
        for dirpath, dirs, files in os.walk(root):
            dirs.sort()
            for f in sorted(files):
                if f.endswith(suffix):
                    found.setdefault(f[: len(f) - len(suffix)] if suffix else f, os.path.join(dirpath, f))
    return found


tool_src = find_sources("bin")
agent_src = find_sources("agents", ".md")

tools, agents, missing = set(), set(REQUIRED_AGENTS), []
texts = {}
for cmd in COMMANDS:
    path = os.path.join(modules, "xplan", "commands", cmd + ".md")
    if not os.path.isfile(path):
        missing.append("command file " + path)
        continue
    texts[cmd] = path
    text = open(path).read()
    fenced = re.findall(r"```.*?```", text, re.S)
    spans = re.findall(r"`([^`\n]+)`", re.sub(r"```.*?```", "", text, flags=re.S))
    for part in fenced + spans:
        for line in part.splitlines():
            tools |= set(TOOL.findall(line))
    agents |= {s.strip() for s in spans if s.strip() in agent_src}

missing += ["tool " + t for t in sorted(tools) if t not in tool_src]
missing += ["agent " + a for a in sorted(agents) if a not in agent_src]
if missing:
    for m in missing:
        sys.stderr.write("make-run-kit: no source for %s\n" % m)
    sys.exit(1)

tmp = kit + ".tmp"
shutil.rmtree(tmp, ignore_errors=True)
for sub in ("commands", "bin", "agents"):
    os.makedirs(os.path.join(tmp, sub))
for cmd, path in texts.items():
    shutil.copy2(path, os.path.join(tmp, "commands", cmd + ".md"))
for t in sorted(tools):
    dst = os.path.join(tmp, "bin", t)
    shutil.copy2(tool_src[t], dst)
    os.chmod(dst, os.stat(dst).st_mode | 0o755)
for a in sorted(agents):
    shutil.copy2(agent_src[a], os.path.join(tmp, "agents", a + ".md"))

lines = []
for dirpath, _, files in os.walk(tmp):
    for f in files:
        full = os.path.join(dirpath, f)
        rel = os.path.relpath(full, tmp)
        lines.append("%s  %s" % (hashlib.sha256(open(full, "rb").read()).hexdigest(), rel))
with open(os.path.join(tmp, "manifest.sha256"), "w") as fh:
    fh.write("\n".join(sorted(lines, key=lambda l: l[66:])) + "\n")

shutil.rmtree(kit, ignore_errors=True)
os.rename(tmp, kit)
print("make-run-kit: wrote %s (%d tools, %d agents) from %s"
      % (kit, len(tools), len(agents), clone))
print("make-run-kit: tools: " + (", ".join(sorted(tools)) or "none"))
print("make-run-kit: agents: " + ", ".join(sorted(agents)))
PY
