#!/usr/bin/env python3
"""Lints for agent-facing text (issues #1148 and #1182).

Checks, each run on the real tree and proven by --self-test:
  template-vars   no __UPPER_CASE__ template variable in modules/*/rules/*.md
  links           relative Markdown links resolve; skill files stay inside
                  their own skill directory (issue #1148)
  embeds          @-embeds in skill files point at files of 150 lines or fewer
  rule-bans       rule files carry no CRITICAL: prefix, no all-caps slogan,
                  no announce-at-start line, no AI-attribution trailer
  byte-budget     always-loaded rule files stay within tests/rule-byte-budget.tsv

Standard library only. Exit 0 on pass, 1 on any failure.
"""
import re
import sys
import tempfile
from pathlib import Path

EMBED_MAX_LINES = 150
BUDGET_FILE = "tests/rule-byte-budget.tsv"

FENCE = re.compile(r"^\s*(```|~~~)")
CODE_SPAN = re.compile(r"`[^`\n]*`")
INLINE_LINK = re.compile(r"\[[^\]\n]*\]\(([^)\n]*)\)")
REF_DEF = re.compile(r"^\s{0,3}\[[^\]\n]+\]:\s*(\S+)")
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
PARENT_PATH = re.compile(r"(?<![\w./~-])((?:\.\./)+[\w.-]+(?:/[\w.-]+)*\.\w+)")
EMBED = re.compile(r"(?:^|[\s(])@([A-Za-z0-9_.~/-]+)")
SLOGAN = re.compile(r"\b[A-Z]{2,}(?: [A-Z]+){3,}\b")
ANNOUNCE = re.compile(r"announce at (?:the )?start", re.I)
TRAILER = re.compile(r"^\s*(?:Co-Authored-By:|(?:[^\w\s]\s*)?Generated with\b)", re.I)


def prose_lines(path):
    """Yield (lineno, line) outside fenced code blocks."""
    fenced = False
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if FENCE.match(line):
            fenced = not fenced
            continue
        if not fenced:
            yield n, line


def rel(root, path):
    return path.relative_to(root).as_posix()


def rule_files(root):
    return sorted((root / "modules").glob("*/rules/*.md"))


def skill_files(root):
    return sorted((root / "modules").glob("*/skills/**/*.md"))


def has_paths_frontmatter(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        return False
    for line in lines[1:]:
        if line.strip() == "---":
            return False
        if re.match(r"paths\s*:", line):
            return True
    return False


# --- checks: each returns a list of error strings -------------------------

def check_template_vars(root):
    errs = []
    for f in rule_files(root):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            m = re.search(r"__[A-Z][A-Z_]*__", line)
            if m:
                errs.append(f"{rel(root, f)}:{n}: template variable {m.group(0)} in a rule file")
    return errs


def link_targets(path):
    for n, line in prose_lines(path):
        line = CODE_SPAN.sub("", line)
        for m in INLINE_LINK.finditer(line):
            yield n, m.group(1)
        m = REF_DEF.match(line)
        if m:
            yield n, m.group(1)


def skill_dir(root, path):
    """modules/X/skills/NAME for a file under it, else None."""
    parts = path.relative_to(root).parts
    if len(parts) >= 5 and parts[0] == "modules" and parts[2] == "skills":
        return root / "/".join(parts[:4])
    return None


def check_links(root):
    errs = []
    files = (
        sorted((root / "modules").glob("*/README.md"))
        + sorted((root / "docs").glob("**/*.md"))
        + skill_files(root)
    )
    for f in files:
        sdir = skill_dir(root, f)
        for n, raw in link_targets(f):
            target = raw.strip()
            if target.startswith("<"):
                target = target[1:].split(">")[0]
            else:
                target = target.split()[0] if target else ""
            if not target or target.startswith("#") or target.startswith("//") or SCHEME.match(target):
                continue
            target = re.split(r"[#?]", target)[0]
            if not target:
                continue
            base = root if target.startswith("/") else f.parent
            dest = (base / target.lstrip("/")).resolve()
            where = f"{rel(root, f)}:{n}"
            if not dest.exists():
                errs.append(f"{where}: link target does not exist: {raw.strip()}")
            elif sdir is not None and not (dest == sdir.resolve() or sdir.resolve() in dest.parents):
                errs.append(f"{where}: skill file links outside its skill directory: {raw.strip()}")
    return errs


def check_skill_path_refs(root):
    """Backticked or plain `../x.ext` references in skill files; links are check_links' job."""
    errs = []
    for f in skill_files(root):
        for n, line in prose_lines(f):
            line = INLINE_LINK.sub("", line)
            for m in PARENT_PATH.finditer(line):
                errs.append(f"{rel(root, f)}:{n}: skill file refers to a file outside its skill directory: {m.group(1)}")
    return errs


def check_embeds(root):
    errs = []
    for f in skill_files(root):
        sdir = skill_dir(root, f)
        for n, line in prose_lines(f):
            line = CODE_SPAN.sub("", line)
            for m in EMBED.finditer(line):
                name = m.group(1).rstrip(".,;:")
                for base in (f.parent, sdir) if sdir else (f.parent,):
                    dest = base / name
                    if dest.is_file():
                        count = len(dest.read_text(encoding="utf-8", errors="replace").splitlines())
                        if count > EMBED_MAX_LINES:
                            errs.append(
                                f"{rel(root, f)}:{n}: @{name} embeds {count} lines (limit {EMBED_MAX_LINES}); "
                                "reference it in backticks instead"
                            )
                        break
    return errs


def check_rule_bans(root):
    errs = []
    for f in rule_files(root):
        key = rel(root, f)
        for n, line in prose_lines(f):
            text = CODE_SPAN.sub("", line)
            hits = []
            if re.match(r"\s*(?:[-*>]\s*)?(?:\*\*)?CRITICAL:", text):
                hits.append(("critical", "CRITICAL: prefix"))
            if SLOGAN.search(text):
                hits.append(("slogan", "all-caps slogan"))
            if ANNOUNCE.search(text):
                hits.append(("announce", "announce-at-start instruction"))
            if TRAILER.match(line):
                hits.append(("attribution", "AI-attribution trailer"))
            for _kind, label in hits:
                errs.append(f"{key}:{n}: {label} (see rule-authoring)")
    return errs


def load_budget(root):
    rows = {}
    path = root / BUDGET_FILE
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith("#"):
                name, size = line.split("\t")
                rows[name] = int(size)
    return rows


def check_byte_budget(root):
    errs = []
    budget = load_budget(root)
    seen = set()
    for f in rule_files(root):
        if has_paths_frontmatter(f):
            continue
        key = rel(root, f)
        seen.add(key)
        size = len(f.read_bytes())
        if key not in budget:
            errs.append(f"{key}: always-loaded rule has no budget row; add `{key}<TAB>{size}` to {BUDGET_FILE}")
        elif size > budget[key]:
            errs.append(
                f"{key}: {size} bytes exceeds budget {budget[key]}; every byte loads in every session. "
                f"Cut the file, or if the growth is deliberate, set its row in {BUDGET_FILE} to {size}"
            )
    for key in sorted(set(budget) - seen):
        errs.append(
            f"{key}: budget row names a file that is missing or no longer always-loaded; "
            f"delete the row from {BUDGET_FILE}"
        )
    return errs


# Rule texts that told an agent to do damage (Epic 4). Each row is
# (file, pattern, why). A row fails when the text returns, fences included.
HARMFUL_TEXT = [
    ("modules/git-workflow/rules/git-workflow.md", re.compile(r"reset --hard origin/"),
     "reset-before-rebase recipe orphans the unpushed commits of a feature branch"),
    ("modules/git-workflow/rules/git-workflow.md", re.compile(r"<type>/<short-desc>"),
     "branch name format conflicts with the {issue#}-{description} the hooks read"),
    ("modules/autonomy/rules/autonomy.md", re.compile(r"`pkill` or `killall` the old process"),
     "GUI relaunch belongs to the live-testing gate"),
    ("modules/autonomy/rules/autonomy.md", re.compile(r"Whatever the platform \(web, macOS, iOS"),
     "relaunch rows apply to headless servers and CLIs only"),
    ("modules/code-quality/rules/code-quality.md", re.compile(r"Do not run lint, type-check, tests, or build after every"),
     "contradicts running the targeted test while working"),
]


def check_harmful_text(root):
    errs = []
    for name, pattern, why in HARMFUL_TEXT:
        path = root / name
        if not path.exists():
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                errs.append(f"{name}:{n}: removed rule text is back ({why})")
    return errs


CHECKS = [
    ("template-vars", check_template_vars),
    ("links", check_links),
    ("skill-path-refs", check_skill_path_refs),
    ("embeds", check_embeds),
    ("rule-bans", check_rule_bans),
    ("byte-budget", check_byte_budget),
    ("harmful-text", check_harmful_text),
]


# --- self-test -------------------------------------------------------------

def write(root, name, text):
    p = root / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


RULE = "modules/m/rules/r.md"


def clean_tree(root):
    write(root, RULE, "# Rule\n\nPlain sentence about `CRITICAL: x`.\n")
    write(root, "modules/m/README.md", "[ok](rules/r.md) [web](https://x.io) [mail](mailto:a@b.c) [a](#top)\n")
    write(root, "docs/d.md", "[ok](../modules/m/README.md#top)\n```\n[fenced](nope.md)\n```\n")
    write(root, "modules/m/skills/s/SKILL.md", "[ref](references/a.md)\n@references/a.md\n")
    write(root, "modules/m/skills/s/references/a.md", "short\n")
    write(root, BUDGET_FILE, "%s\t%d\n" % (RULE, len((root / RULE).read_bytes())))


def self_test():
    failures = []

    def expect(label, check, mutate, needle):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            clean_tree(root)
            base = check(root)
            if base:
                failures.append(f"{label}: clean tree reported {base}")
                return
            mutate(root)
            got = check(root)
            if not any(needle in e for e in got):
                failures.append(f"{label}: planted violation not caught (got {got})")
            else:
                print(f"ok: {label} fires on a planted violation")

    expect("template-vars", check_template_vars,
           lambda r: write(r, RULE, "Use __PROJECT_NAME__ here.\n"), "template variable __PROJECT_NAME__")
    expect("links missing target", check_links,
           lambda r: write(r, "docs/d.md", "[x](gone.md)\n"), "does not exist")
    expect("links readme", check_links,
           lambda r: write(r, "modules/m/README.md", "[x](gone.md)\n"), "does not exist")
    expect("links ref-style", check_links,
           lambda r: write(r, "docs/d.md", "[x]: gone.md\n"), "does not exist")
    expect("links skill escape", check_links,
           lambda r: write(r, "modules/m/skills/s/SKILL.md", "[x](../../README.md)\n"), "outside its skill directory")
    expect("skill path ref backticked", check_skill_path_refs,
           lambda r: write(r, "modules/m/skills/s/SKILL.md", "See `../../rules/r.md` first.\n"), "outside its skill directory")
    expect("skill path ref plain", check_skill_path_refs,
           lambda r: write(r, "modules/m/skills/s/SKILL.md", "Read ../other/file.sh before running.\n"), "outside its skill directory")
    expect("embeds", check_embeds,
           lambda r: write(r, "modules/m/skills/s/references/a.md", "x\n" * 151), "embeds 151 lines")
    expect("rule-bans CRITICAL", check_rule_bans,
           lambda r: write(r, RULE, "CRITICAL: do it\n"), "CRITICAL: prefix")
    expect("rule-bans slogan", check_rule_bans,
           lambda r: write(r, RULE, "**Iron Law:** NO CODE WITHOUT A TEST FIRST.\n"), "all-caps slogan")
    expect("rule-bans announce", check_rule_bans,
           lambda r: write(r, RULE, "**Announce at start:** \"hi\"\n"), "announce-at-start")
    expect("rule-bans attribution", check_rule_bans,
           lambda r: write(r, RULE, "Co-Authored-By: Bot <b@x.io>\n"), "AI-attribution")
    expect("byte-budget over", check_byte_budget,
           lambda r: write(r, RULE, "# Rule\n" + "x" * 500 + "\n"), "exceeds budget")
    expect("byte-budget new file", check_byte_budget,
           lambda r: write(r, "modules/n/rules/new.md", "x\n"), "no budget row")
    expect("byte-budget missing file", check_byte_budget,
           lambda r: (r / RULE).unlink(), "missing or no longer always-loaded")

    expect("harmful-text reset recipe", check_harmful_text,
           lambda r: write(r, "modules/git-workflow/rules/git-workflow.md",
                           "```bash\ngit fetch origin\ngit reset --hard origin/main\n```\n"),
           "reset-before-rebase")
    expect("harmful-text branch format", check_harmful_text,
           lambda r: write(r, "modules/git-workflow/rules/git-workflow.md", "git checkout -b <type>/<short-desc> origin/main\n"),
           "branch name format")
    expect("harmful-text GUI relaunch", check_harmful_text,
           lambda r: write(r, "modules/autonomy/rules/autonomy.md",
                           "| Update a macOS app | Rebuild, `pkill` or `killall` the old process, relaunch |\n"),
           "live-testing gate")
    expect("harmful-text every platform", check_harmful_text,
           lambda r: write(r, "modules/autonomy/rules/autonomy.md", "Whatever the platform (web, macOS, iOS, daemon)\n"),
           "headless servers")
    expect("harmful-text build verification", check_harmful_text,
           lambda r: write(r, "modules/code-quality/rules/code-quality.md",
                           "Do not run lint, type-check, tests, or build after every code change.\n"),
           "targeted test")

    # A rule with paths: frontmatter is exempt from the budget.
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        clean_tree(root)
        write(root, "modules/n/rules/scoped.md", "---\npaths:\n  - \"**/x\"\n---\nbody\n")
        if check_byte_budget(root):
            failures.append("byte-budget: paths-scoped rule was counted")
        else:
            print("ok: byte-budget skips rules with paths: frontmatter")

    # Code spans and fences must not trigger the bans.
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        clean_tree(root)
        write(root, RULE, "Use `NEVER DO THIS EVER AGAIN` and\n```\nCRITICAL: x\n```\n")
        write(root, BUDGET_FILE, "%s\t%d\n" % (RULE, len((root / RULE).read_bytes())))
        got = check_rule_bans(root) + check_template_vars(root)
        if got:
            failures.append(f"false positive on code span/fence: {got}")
        else:
            print("ok: code spans and fences are not flagged")

    if failures:
        for f in failures:
            print("FAIL: " + f, file=sys.stderr)
        return 1
    print("self-test passed")
    return 0


def main(argv):
    if "--self-test" in argv:
        return self_test()
    root = Path(__file__).resolve().parent.parent
    total = 0
    for name, check in CHECKS:
        errs = check(root)
        total += len(errs)
        if errs:
            for e in errs:
                print(f"FAIL [{name}]: {e}", file=sys.stderr)
        else:
            print(f"ok: {name}")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
