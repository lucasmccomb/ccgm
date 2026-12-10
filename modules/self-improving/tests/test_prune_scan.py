#!/usr/bin/env python3
"""Tests for the deterministic scanners behind ccgm-prune-scan (#1229)."""

import json
import os
import stat
import subprocess
import sys
import textwrap
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "lib"))
import prune_scan as ps  # noqa: E402

BIN = HERE.parent / "bin" / "ccgm-prune-scan"
FIXTURE = HERE / "fixtures" / "prune-scan" / "skips.py.txt"
OLD = "2020-01-01T00:00:00"

CHECKLIST = textwrap.dedent("""\
    # Checklist

    ## RC-001: Hot path

    - **Trigger:**
      - paths: `hot.txt`
    - **Check:** run it
    - **Incidents:** #1

    ## RC-002: Cold path

    - **Trigger:**
      - paths: `cold.txt`
    - **Check:** run it
    - **Incidents:** #2
""")

FAKE_MATCHER = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, subprocess, sys
    base, head = sys.argv[1], sys.argv[2]
    names = subprocess.run(["git", "diff", "--name-only", base + "..." + head],
                           capture_output=True, text=True).stdout.split()
    print(json.dumps({"matched": [{"id": "RC-001"}] if "hot.txt" in names else []}))
""")


def git(repo, *args, date=None):
    env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
    if date:
        env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   check=True, capture_output=True, env=env)


def commit(repo, files, msg="c", date=None):
    for name, text in files.items():
        p = repo / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-m", msg, date=date)


def new_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    return repo


# ------------------------------------------------------------------ duplicates


def test_parse_checklist_reads_ids_and_titles():
    assert ps.parse_checklist(CHECKLIST) == [
        {"id": "RC-001", "title": "Hot path"},
        {"id": "RC-002", "title": "Cold path"},
    ]


def test_cluster_finds_exact_and_near_duplicates_not_unrelated():
    units = [
        ("a.md:1", "Never commit secrets to the repository under any circumstances."),
        ("b.md:4", "Never commit secrets to the repository under any circumstance."),
        ("c.md:9", "Run the linter before every push to the remote."),
    ]
    clusters = ps.cluster_duplicates(units)
    assert [[w for w, _ in c] for c in clusters] == [["a.md:1", "b.md:4"]]


def test_cluster_cross_file_ignores_same_file_pairs():
    units = [
        ("a.md:1", "Never commit secrets to the repository under any circumstances."),
        ("a.md:5", "Never commit secrets to the repository under any circumstances."),
    ]
    assert ps.cluster_duplicates(units, cross_file=True) == []
    assert len(ps.cluster_duplicates(units)) == 1


# ------------------------------------------------------------------- REVIEW.md


REVIEW = textwrap.dedent("""\
    # Review focus

    - Flag any migration that drops a column without a backfill plan.
    - Flag any migration that drops a column without a backfill plan.
    - Check that retry loops cap their attempts and add jitter.
""")


def test_review_duplicates_without_envelopes_skips_citation_check(tmp_path):
    (tmp_path / "REVIEW.md").write_text(REVIEW)
    res = ps.scan_review_md(tmp_path, tmp_path / ".context" / "ce-review")
    kinds = [c["kind"] for c in res["candidates"]]
    assert kinds == ["review-duplicate"]
    assert any("citation check skipped" in n for n in res["notes"])


def test_review_uncited_lines_flagged_when_envelopes_exist(tmp_path):
    (tmp_path / "REVIEW.md").write_text(REVIEW)
    ctx = tmp_path / ".context" / "ce-review"
    ctx.mkdir(parents=True)
    env = {"run_id": "r1", "findings": [{
        "title": "Migration drops a column without a backfill plan",
        "detail": "The migration drops a column; flag it, no backfill plan exists.",
    }]}
    (ctx / "r1.json").write_text(json.dumps(env))
    res = ps.scan_review_md(tmp_path, ctx)
    uncited = [c for c in res["candidates"] if c["kind"] == "review-uncited"]
    assert [c["where"] for c in uncited] == ["REVIEW.md:5"]  # only the retry line


# ------------------------------------------------------------------ rule files


def test_rules_flag_cross_file_duplicates_and_over_budget(tmp_path):
    sentence = "Every rule loads into every session so each sentence is paid for on every request."
    (tmp_path / "modules/a/rules").mkdir(parents=True)
    (tmp_path / "modules/b/rules").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    a = f"# A\n\n{sentence} Other text that is unique to file a and long enough to count.\n"
    (tmp_path / "modules/a/rules/a.md").write_text(a)
    (tmp_path / "modules/b/rules/b.md").write_text(f"# B\n\n{sentence}\n")
    (tmp_path / "tests/rule-byte-budget.tsv").write_text(
        "# budget\nmodules/a/rules/a.md\t10\nmodules/b/rules/b.md\t9999\n")
    res = ps.scan_rules(tmp_path)
    by_kind = {}
    for c in res["candidates"]:
        by_kind.setdefault(c["kind"], []).append(c)
    assert len(by_kind["rule-duplicate"]) == 1
    assert "modules/a/rules/a.md:3" in by_kind["rule-duplicate"][0]["where"]
    assert "modules/b/rules/b.md:3" in by_kind["rule-duplicate"][0]["where"]
    assert [c["where"] for c in by_kind["rule-over-budget"]] == ["modules/a/rules/a.md"]


def test_rules_ignore_code_fences_and_tables(tmp_path):
    (tmp_path / "modules/a/rules").mkdir(parents=True)
    (tmp_path / "modules/b/rules").mkdir(parents=True)
    body = "```\nrun the exact same long command line here twice over again\n```\n| a long table row repeated across two separate rule files | x |\n"
    (tmp_path / "modules/a/rules/a.md").write_text(body)
    (tmp_path / "modules/b/rules/b.md").write_text(body)
    assert ps.scan_rules(tmp_path)["candidates"] == []


# ----------------------------------------------------------------------- tests


JUNIT = """<testsuites><testsuite>
<testcase classname="t.a" name="test_fast" time="0.01"/>
<testcase classname="t.a" name="test_slow" time="9.5"/>
<testcase classname="t.b" name="test_mid" time="2.0"/>
<testcase classname="t.b" name="test_skipped" time="50"><skipped/></testcase>
</testsuite></testsuites>"""

DURATIONS = """=== slowest durations ===
3.00s call     tests/test_x.py::test_a
1.00s setup    tests/test_x.py::test_a
0.50s call     tests/test_x.py::test_b
"""


def test_parse_junit_sums_and_drops_skipped(tmp_path):
    f = tmp_path / "j.xml"
    f.write_text(JUNIT)
    t = ps.parse_junit(f)
    assert t["t.a::test_slow"] == 9.5 and "t.b::test_skipped" not in t


def test_parse_durations_sums_phases(tmp_path):
    f = tmp_path / "d.txt"
    f.write_text(DURATIONS)
    assert ps.parse_durations(f) == {"tests/test_x.py::test_a": 4.0, "tests/test_x.py::test_b": 0.5}


def test_scan_slow_orders_and_caps():
    c = ps.scan_slow({"a": 1.0, "b": 9.0, "c": 5.0}, 2)
    assert [x["where"] for x in c] == ["b", "c"]
    assert "60%" in c[0]["evidence"]


def test_stale_skips_flag_old_markers_only(tmp_path):
    repo = new_repo(tmp_path)
    commit(repo, {"tests/test_old.py": FIXTURE.read_text()}, date=OLD)
    commit(repo, {"tests/test_new.py": "import pytest\n\n\n@pytest.mark.skip\ndef test_new():\n    pass\n"})
    res = ps.scan_skips(repo, 30)
    assert sorted(c["where"] for c in res["candidates"]) == ["tests/test_old.py:4", "tests/test_old.py:9"]


def test_skip_scan_ignores_fixture_dirs(tmp_path):
    repo = new_repo(tmp_path)
    commit(repo, {"tests/fixtures/test_old.py": FIXTURE.read_text()}, date=OLD)
    assert ps.scan_skips(repo, 30)["candidates"] == []


# ------------------------------------------------------------------- checklist


def checklist_repo(tmp_path):
    repo = new_repo(tmp_path)
    commit(repo, {".claude/reliability-checklist.md": CHECKLIST, "seed.txt": "0"})
    commit(repo, {"hot.txt": "1"})
    commit(repo, {"other.txt": "1"})
    commit(repo, {"other.txt": "2"})
    matcher = tmp_path / "fake-match"
    matcher.write_text(FAKE_MATCHER)
    matcher.chmod(matcher.stat().st_mode | stat.S_IXUSR)
    return repo, str(matcher)


def write_verdicts(ctx, rows_by_run):
    for run, rows in rows_by_run.items():
        d = ctx / "reviewers" / run
        d.mkdir(parents=True)
        (d / "reliability-checklist.json").write_text(json.dumps(rows))


def test_checklist_never_fired_uses_matcher_over_merged_prs(tmp_path):
    repo, matcher = checklist_repo(tmp_path)
    res = ps.scan_checklist(repo, "main", 10, 3, 3, matcher, tmp_path / "none")
    fired = [c for c in res["candidates"] if c["kind"] == "never-fired"]
    assert len(fired) == 1 and "RC-002" in fired[0]["where"]
    assert "fired 0 of 3" in fired[0]["evidence"]
    assert any("no verdict files" in n for n in res["notes"])


def test_checklist_min_exposure_protects_new_items(tmp_path):
    repo, matcher = checklist_repo(tmp_path)
    res = ps.scan_checklist(repo, "main", 10, 4, 3, matcher, tmp_path / "none")
    assert [c for c in res["candidates"] if c["kind"] == "never-fired"] == []


def test_checklist_never_failed_from_verdict_files(tmp_path):
    repo, matcher = checklist_repo(tmp_path)
    ctx = tmp_path / "ctx"

    def ok(i):
        return {"id": i, "verdict": "pass", "evidence": "e"}

    write_verdicts(ctx, {
        "r1": [ok("RC-001"), ok("RC-002")],
        "r2": [{"id": "RC-001", "verdict": "fail", "evidence": "e"}, ok("RC-002")],
        "r3": [ok("RC-001"), ok("RC-002")],
    })
    res = ps.scan_checklist(repo, "main", 10, 3, 3, matcher, ctx)
    never_failed = [c for c in res["candidates"] if c["kind"] == "never-failed"]
    assert len(never_failed) == 1 and "RC-002" in never_failed[0]["where"]
    assert "ran in 3 reviews, failed 0 times" in never_failed[0]["evidence"]


def test_checklist_envelope_finding_counts_as_failure(tmp_path):
    repo, matcher = checklist_repo(tmp_path)
    ctx = tmp_path / "ctx"
    write_verdicts(ctx, {r: [{"id": "RC-002", "verdict": "pass", "evidence": "e"}] for r in ("r1", "r2", "r3")})
    (ctx / "r1.json").write_text(json.dumps({"run_id": "r1", "findings": [
        {"category": "reliability-checklist", "title": "RC-002 failed", "detail": "x"}]}))
    res = ps.scan_checklist(repo, "main", 10, 3, 3, matcher, ctx)
    assert [c for c in res["candidates"] if c["kind"] == "never-failed"] == []


def test_checklist_without_matcher_notes_and_skips_fire_counts(tmp_path):
    repo, _ = checklist_repo(tmp_path)
    res = ps.scan_checklist(repo, "main", 10, 3, 3, None, tmp_path / "none")
    assert res["candidates"] == []
    assert any("not installed" in n for n in res["notes"])


# ------------------------------------------------------------------------- CLI


def snapshot(root):
    return {str(p): p.read_bytes() for p in sorted(Path(root).rglob("*")) if p.is_file() and ".git" not in p.parts}


def test_cli_prints_grouped_proposal_and_edits_nothing(tmp_path):
    (tmp_path / "REVIEW.md").write_text(REVIEW)
    before = snapshot(tmp_path)
    out = subprocess.run([sys.executable, str(BIN), "--repo", str(tmp_path), "--scope", "review"],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert "## REVIEW.md duplicate lines (1)" in out.stdout
    assert "suggested: merge into one line" in out.stdout
    assert snapshot(tmp_path) == before


def test_cli_json_and_bad_scope(tmp_path):
    ok = subprocess.run([sys.executable, str(BIN), "--repo", str(tmp_path), "--scope", "review", "--format", "json"],
                        capture_output=True, text=True)
    assert json.loads(ok.stdout)[0]["notes"]
    bad = subprocess.run([sys.executable, str(BIN), "--scope", "bogus"], capture_output=True, text=True)
    assert bad.returncode == 2
