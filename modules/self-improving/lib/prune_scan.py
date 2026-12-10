"""Deterministic scanners behind `ccgm-prune-scan` (#1229).

Each scanner reads evidence and returns {"notes": [...], "candidates": [...]}.
A candidate is {"kind", "where", "evidence", "action"}. Nothing here edits a
file: the output is a proposal, and removals land by PR in the target repo.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path

CHECKLIST_PATH = ".claude/reliability-checklist.md"
BUDGET_FILE = "tests/rule-byte-budget.tsv"
NEAR_DUP = 0.8  # word-set Jaccard at or above this counts as a near duplicate
MIN_SENTENCE_WORDS = 7  # shorter sentences repeat by chance
CITE_OVERLAP = 0.6  # share of a REVIEW.md line's content words a finding must reuse

KIND_ORDER = [
    ("never-fired", "Checklist items that never fired"),
    ("never-failed", "Checklist items whose check never failed"),
    ("review-duplicate", "REVIEW.md duplicate lines"),
    ("review-uncited", "REVIEW.md lines no finding cited"),
    ("rule-duplicate", "Near-duplicate sentences across rule files"),
    ("rule-over-budget", "Rule files over their byte budget"),
    ("slow-test", "Slowest tests"),
    ("stale-skip", "Skipped or xfail tests older than the limit"),
]


def _git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotepath=off", *args],
        capture_output=True, text=True, errors="replace",
    )


def _result(notes=None, candidates=None):
    return {"notes": notes or [], "candidates": candidates or []}


def _words(text):
    return re.sub(r"[^a-z0-9 ]+", " ", text.lower()).split()


# ---------------------------------------------------------------- duplicates


def cluster_duplicates(units, threshold=NEAR_DUP, cross_file=False):
    """Group units (where, text) whose word sets match or nearly match.

    Returns a list of clusters, each a list of (where, text). With cross_file,
    a cluster needs units from two or more files (the part of `where` before
    the last colon).
    """
    items = []
    for where, text in units:
        toks = frozenset(_words(text))
        if toks:
            items.append((where, text, toks))
    items.sort(key=lambda it: len(it[2]))
    parent = list(range(len(items)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, (_, _, a) in enumerate(items):
        for j in range(i + 1, len(items)):
            b = items[j][2]
            if len(a) < threshold * len(b):
                break  # sorted by size: every later b is larger still
            if len(a & b) / len(a | b) >= threshold:
                parent[find(j)] = find(i)
    groups = {}
    for i, (where, text, _) in enumerate(items):
        groups.setdefault(find(i), []).append((where, text))
    out = []
    for members in groups.values():
        if len(members) < 2:
            continue
        if cross_file and len({w.rsplit(":", 1)[0] for w, _ in members}) < 2:
            continue
        out.append(sorted(members))
    return sorted(out)


def _dup_candidate(kind, members, action):
    where = "; ".join(w for w, _ in members)
    return {
        "kind": kind,
        "where": where,
        "evidence": f"{len(members)} copies: \"{members[0][1][:140]}\"",
        "action": action,
    }


# ------------------------------------------------------------------ markdown


def _paragraph_units(text, first_line_only=False):
    """Yield (line_number, paragraph) for prose, skipping fences, headings, tables."""
    in_fence = False
    buf, start = [], 0
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if line.startswith("```"):
            in_fence = not in_fence
            line = ""
        if in_fence or line.startswith("#") or line.startswith("|"):
            line = ""
        item = re.match(r"^(?:[-*+]|\d+[.)])\s+(.*)$", line)
        if item:
            if buf:
                yield start, " ".join(buf)
            buf, start = [], 0
            line = item.group(1)
        if not line:
            if buf:
                yield start, " ".join(buf)
            buf, start = [], 0
            continue
        if not buf:
            start = n
        buf.append(line)
    if buf:
        yield start, " ".join(buf)


def _clean(text):
    return re.sub(r"[`*_]", "", text)


def _sentences(text):
    for line, para in _paragraph_units(text):
        for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"'(])", _clean(para)):
            if len(_words(s)) >= MIN_SENTENCE_WORDS:
                yield line, s


# ----------------------------------------------------------------- checklist


def parse_checklist(text):
    return [
        {"id": m.group(1), "title": m.group(2).strip()}
        for m in re.finditer(r"^##\s+([A-Za-z][\w-]*):\s*(.+)$", text, re.M)
    ]


def _run_verdicts(context_dir):
    """Return (runs, fails): item id -> set of run ids, from ce-review artifacts."""
    runs, fails = {}, {}
    ctx = Path(context_dir)
    for f in sorted(ctx.glob("reviewers/*/reliability-checklist.json")):
        try:
            rows = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for row in rows if isinstance(rows, list) else []:
            iid = row.get("id")
            if not iid:
                continue
            runs.setdefault(iid, set()).add(f.parent.name)
            if row.get("verdict") == "fail":
                fails.setdefault(iid, set()).add(f.parent.name)
    for run_id, finding in _envelope_findings(ctx):
        if finding.get("category") != "reliability-checklist":
            continue
        blob = f"{finding.get('title', '')} {finding.get('detail', '')}"
        for iid in set(re.findall(r"\b[A-Za-z][\w-]*-\d+\b", blob)):
            fails.setdefault(iid, set()).add(run_id)
    return runs, fails


def _envelopes(context_dir):
    for f in sorted(Path(context_dir).glob("*.json")):
        try:
            env = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(env, dict):
            yield env.get("run_id") or f.stem, env


def _envelope_findings(context_dir):
    for run_id, env in _envelopes(context_dir):
        for finding in list(env.get("findings") or []) + list(env.get("adversarial") or []):
            if isinstance(finding, dict):
                yield run_id, finding


def find_matcher(explicit=None):
    from shutil import which

    if explicit:
        return explicit if Path(explicit).exists() else None
    found = which("ccgm-reliability-match")
    if found:
        return found
    home = Path.home() / ".claude" / "bin" / "ccgm-reliability-match"
    return str(home) if home.exists() else None


def scan_checklist(repo, base_ref, n_prs, min_exposure, min_runs, matcher, context_dir):
    repo = Path(repo)
    path = repo / CHECKLIST_PATH
    if not path.exists():
        return _result([f"checklist: no {CHECKLIST_PATH}; skipped"])
    items = parse_checklist(path.read_text(encoding="utf-8"))
    notes, cands = [], []
    fired = {i["id"]: 0 for i in items}
    exposure = {i["id"]: 0 for i in items}
    scanned = 0
    if not matcher:
        notes.append("checklist: ccgm-reliability-match not installed; fire counts skipped")
    else:
        log = _git(repo, "log", "--first-parent", f"-{n_prs}", "--format=%H", base_ref)
        if log.returncode != 0:
            notes.append(f"checklist: cannot read history of {base_ref}; fire counts skipped")
        for sha in log.stdout.split() if log.returncode == 0 else []:
            base_text = _git(repo, "show", f"{sha}^:{CHECKLIST_PATH}")
            if base_text.returncode != 0:
                continue  # no parent, or no checklist yet at that commit
            run = subprocess.run([matcher, f"{sha}^", sha], capture_output=True, text=True, cwd=repo)
            try:
                matched = {m["id"] for m in json.loads(run.stdout).get("matched", [])}
            except (ValueError, AttributeError, KeyError):
                notes.append(f"checklist: matcher failed on {sha[:8]}; PR skipped")
                continue
            scanned += 1
            for it in parse_checklist(base_text.stdout):
                if it["id"] in exposure:
                    exposure[it["id"]] += 1
                    fired[it["id"]] += it["id"] in matched
        notes.append(f"checklist: matcher ran on {scanned} merged PRs (last {n_prs} first-parent commits of {base_ref})")
    runs, fails = _run_verdicts(context_dir) if Path(context_dir).is_dir() else ({}, {})
    if not runs:
        notes.append(f"checklist: no verdict files in {context_dir}/reviewers; never-failed check skipped")
    for it in items:
        iid, reasons = it["id"], []
        if scanned and exposure[iid] >= min_exposure and fired[iid] == 0:
            cands.append({
                "kind": "never-fired", "where": f"{CHECKLIST_PATH} {iid}: {it['title']}",
                "evidence": f"fired 0 of {exposure[iid]} merged PRs that carried the item",
                "action": "delete, or fix the trigger if the code it guards still changes",
            })
        r, f = len(runs.get(iid, ())), len(fails.get(iid, ()))
        if r >= min_runs and f == 0:
            cands.append({
                "kind": "never-failed", "where": f"{CHECKLIST_PATH} {iid}: {it['title']}",
                "evidence": f"check ran in {r} reviews, failed 0 times",
                "action": "delete, or merge into a broader item",
            })
    return _result(notes, cands)


# ----------------------------------------------------------------- REVIEW.md


def scan_review_md(repo, context_dir):
    path = Path(repo) / "REVIEW.md"
    if not path.exists():
        return _result(["review: no REVIEW.md; skipped"])
    text = path.read_text(encoding="utf-8")
    lines = [(f"REVIEW.md:{n}", _clean(p)) for n, p in _paragraph_units(text) if len(_words(p)) >= 4]
    notes, cands = [], []
    for members in cluster_duplicates(lines):
        cands.append(_dup_candidate("review-duplicate", members, "merge into one line"))
    findings = [f for _, f in _envelope_findings(context_dir)] if Path(context_dir).is_dir() else []
    envs = sum(1 for _ in _envelopes(context_dir)) if Path(context_dir).is_dir() else 0
    if not envs:
        notes.append(f"review: no ce-review envelopes in {context_dir}; citation check skipped, duplicates only")
        return _result(notes, cands)
    blobs = [set(_content_words(" ".join(str(f.get(k, "")) for k in ("title", "detail", "fix", "category")))) for f in findings]
    for where, line in lines:
        words = set(_content_words(line))
        if len(words) < 3:
            continue
        if not any(len(words & b) / len(words) >= CITE_OVERLAP for b in blobs):
            cands.append({
                "kind": "review-uncited", "where": where,
                "evidence": f"no finding in {envs} envelopes reuses {int(CITE_OVERLAP * 100)}% of its content words: \"{line[:120]}\"",
                "action": "delete, or keep if it guards a rare failure",
            })
    return _result(notes, cands)


def _content_words(text):
    return [w for w in _words(text) if len(w) >= 4]


# --------------------------------------------------------------- rule files


def _read_budget(path):
    rows = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#") and "\t" in line:
            name, size = line.split("\t")[:2]
            rows[name] = int(size)
    return rows


def rule_files(repo):
    repo = Path(repo)
    files = sorted(repo.glob("modules/*/rules/*.md"))
    if files:
        return files, "CCGM repo"
    home = Path.home() / ".claude" / "rules"
    if (repo / "rules").is_dir() and any((repo / "rules").glob("*.md")):
        return sorted((repo / "rules").glob("*.md")), "rules/"
    return sorted(home.glob("*.md")) if home.is_dir() else [], "~/.claude/rules"


def scan_rules(repo):
    repo = Path(repo)
    files, label = rule_files(repo)
    if not files:
        return _result(["rules: no rule files found; skipped"])
    notes, cands, units = [f"rules: scanned {len(files)} files ({label})"], [], []
    for f in files:
        key = str(f.relative_to(repo)) if f.is_relative_to(repo) else str(f)
        units += [(f"{key}:{line}", s) for line, s in _sentences(f.read_text(encoding="utf-8"))]
    for members in cluster_duplicates(units, cross_file=True):
        cands.append(_dup_candidate("rule-duplicate", members, "merge into one rule file and point the others at it"))
    budget_path = repo / BUDGET_FILE
    if budget_path.exists():
        budget = _read_budget(budget_path)
        for f in files:
            key = str(f.relative_to(repo)) if f.is_relative_to(repo) else str(f)
            size = len(f.read_bytes())
            if key in budget and size > budget[key]:
                cands.append({
                    "kind": "rule-over-budget", "where": key,
                    "evidence": f"{size} bytes against a row of {budget[key]} in {BUDGET_FILE}",
                    "action": "cut the file back to its row",
                })
    else:
        notes.append(f"rules: no {BUDGET_FILE}; budget check skipped")
    return _result(notes, cands)


# --------------------------------------------------------------------- tests


def parse_junit(path):
    """Return {test id: seconds} from a JUnit XML file."""
    out = {}
    for case in ET.parse(path).getroot().iter("testcase"):
        if case.find("skipped") is not None:
            continue
        tid = f"{case.get('classname', '')}::{case.get('name', '')}".strip(":")
        out[tid] = out.get(tid, 0.0) + float(case.get("time") or 0)
    return out


def parse_durations(path):
    """Return {test id: seconds} from `pytest --durations` text, phases summed."""
    out = {}
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^\s*([\d.]+)s\s+(?:setup|call|teardown)\s+(\S.*?)\s*$", line)
        if m:
            out[m.group(2)] = out.get(m.group(2), 0.0) + float(m.group(1))
    return out


def scan_slow(timings, top):
    total = sum(timings.values())
    cands = []
    for tid, secs in sorted(timings.items(), key=lambda kv: -kv[1])[:top]:
        cands.append({
            "kind": "slow-test", "where": tid,
            "evidence": f"{secs:.2f}s ({secs / total * 100:.0f}% of {total:.1f}s across {len(timings)} timed tests)" if total else f"{secs:.2f}s",
            "action": "speed up (stub slow I/O, share setup), or delete if another test covers it",
        })
    return cands


SKIP_MARKER = re.compile(
    r"^\s*(?:@pytest\.mark\.(?:skip|xfail)\b|@unittest\.(?:skip\b|expectedFailure\b)"
    r"|@(?:Ignore|Disabled)\b|(?:xit|xtest|xdescribe)\(|(?:it|test|describe)\.(?:skip|fixme|todo)\()"
)
TEST_FILE = re.compile(r"(?:^|/)(?:tests?|__tests__)/|(?:^|/)test_[^/]*$|_test\.\w+$|\.(?:test|spec)\.\w+$")
TEST_EXT = {".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".kt"}


def scan_skips(repo, stale_days, now=None):
    repo, now = Path(repo), now or time.time()
    ls = _git(repo, "ls-files")
    if ls.returncode != 0:
        return _result(["tests: not a git repo; skip-marker age check skipped"])
    cands = []
    for rel in ls.stdout.splitlines():
        parts = rel.split("/")
        if (Path(rel).suffix not in TEST_EXT or not TEST_FILE.search(rel)
                or "fixtures" in parts or "node_modules" in parts):
            continue
        try:
            lines = (repo / rel).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for n, line in enumerate(lines, 1):
            if not SKIP_MARKER.match(line):
                continue
            blame = _git(repo, "blame", "--porcelain", "-L", f"{n},{n}", "--", rel)
            m = re.search(r"^author-time (\d+)$", blame.stdout, re.M)
            if not m:
                continue
            age = (now - int(m.group(1))) / 86400
            if age > stale_days:
                cands.append({
                    "kind": "stale-skip", "where": f"{rel}:{n}",
                    "evidence": f"`{line.strip()[:80]}` unchanged for {int(age)} days (limit {stale_days})",
                    "action": "fix and re-enable, or delete the test",
                })
    return _result([], cands)


# -------------------------------------------------------------------- render


def render_markdown(results):
    notes = [n for r in results for n in r["notes"]]
    cands = [c for r in results for c in r["candidates"]]
    out = ["# Prune proposal", "",
           "Nothing was changed. Each candidate needs a decision; land accepted removals by PR in the target repo.", ""]
    if notes:
        out += ["## Scan notes", ""] + [f"- {n}" for n in notes] + [""]
    for kind, title in KIND_ORDER:
        group = [c for c in cands if c["kind"] == kind]
        if not group:
            continue
        out += [f"## {title} ({len(group)})", ""]
        out += [f"- {c['where']} - {c['evidence']} - suggested: {c['action']}" for c in group] + [""]
    if not cands:
        out += ["No candidates found.", ""]
    return "\n".join(out)
