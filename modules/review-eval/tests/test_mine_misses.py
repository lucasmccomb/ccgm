"""mine-misses: collectors, thresholds and proposal rendering. No network: gh and the model commands are faked."""
import contextlib
import io
import json
import re
import shlex
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import cli, load_cli

M = load_cli()


def comment(pr, login, body="needs a guard", utype="User", created="2026-02-03T10:00:00Z", reply=None, path="a.py",
            assoc="MEMBER"):
    return {"user": {"login": login, "type": utype}, "body": body, "created_at": created, "path": path,
            "pull_request_url": f"https://api.github.com/repos/o/r/pulls/{pr}", "html_url": f"u/{pr}",
            "author_association": assoc, "in_reply_to_id": reply}


class FakeGh:
    def __init__(self, pages):
        self.pages, self.calls = list(pages), []

    def __call__(self, *args):
        self.calls.append(args)
        return self.pages.pop(0)


class CommentFetchTests(unittest.TestCase):
    def setUp(self):
        self._orig = M.gh_json

    def tearDown(self):
        M.gh_json = self._orig

    def fetch(self, pages, since="2026-01-01", until=None, include_outside=False):
        return self.fetch_counted(pages, since, until, include_outside)[0]

    def fetch_counted(self, pages, since="2026-01-01", until=None, include_outside=False):
        M.gh_json = FakeGh(pages)
        return M.fetch_review_comments("o/r", since, until, include_outside)

    def test_outside_comments_are_dropped_by_default_and_counted(self):
        rows = [comment(1, "owner", assoc="OWNER"), comment(1, "m", assoc="MEMBER"),
                comment(1, "c", assoc="COLLABORATOR"), comment(2, "x", assoc="NONE"),
                comment(2, "y", assoc="CONTRIBUTOR"), comment(2, "z", assoc="FIRST_TIME_CONTRIBUTOR")]
        out, dropped = self.fetch_counted([rows])
        self.assertEqual([c["author"] for c in out], ["owner", "m", "c"])
        self.assertEqual(dropped, 3)

    def test_a_missing_association_is_treated_as_outside(self):
        row = comment(1, "x")
        del row["author_association"]
        out, dropped = self.fetch_counted([[row]])
        self.assertEqual((out, dropped), ([], 1))

    def test_the_opt_in_flag_keeps_outside_comments(self):
        rows = [comment(1, "m", assoc="MEMBER"), comment(2, "x", assoc="NONE")]
        out, dropped = self.fetch_counted([rows], include_outside=True)
        self.assertEqual([(c["author"], c["association"]) for c in out], [("m", "MEMBER"), ("x", "NONE")])
        self.assertEqual(dropped, 0)

    def test_bot_and_empty_outside_comments_are_not_counted_as_dropped_outsiders(self):
        out, dropped = self.fetch_counted([[comment(1, "ci[bot]", assoc="NONE"), comment(1, "x", body="", assoc="NONE")]])
        self.assertEqual((out, dropped), ([], 0))

    def test_bots_are_dropped_by_type_and_by_login_suffix(self):
        out = self.fetch([[comment(1, "alice"), comment(1, "ci", utype="Bot"), comment(2, "x[bot]")]])
        self.assertEqual([c["author"] for c in out], ["alice"])

    def test_empty_bodies_are_dropped(self):
        self.assertEqual(self.fetch([[comment(1, "alice", body="  ")]]), [])

    def test_pr_number_is_read_from_the_url_and_replies_are_flagged(self):
        out = self.fetch([[comment(42, "alice", reply=7)]])
        self.assertEqual((out[0]["pr"], out[0]["reply"], out[0]["path"]), (42, True, "a.py"))

    def test_window_filters_on_creation_date(self):
        rows = [comment(1, "a", created="2025-12-31T23:00:00Z"), comment(2, "a", created="2026-02-01T00:00:00Z"),
                comment(3, "a", created="2026-03-02T00:00:00Z")]
        out = self.fetch([rows], since="2026-01-01", until="2026-03-01")
        self.assertEqual([c["pr"] for c in out], [2])

    def test_pagination_stops_on_a_short_page(self):
        full = [comment(i, "a") for i in range(M.COMMENT_PAGE)]
        out = self.fetch([full, [comment(500, "a")]])
        self.assertEqual(len(out), M.COMMENT_PAGE + 1)
        self.assertIn("page=2", M.gh_json.calls[1][1])

    def test_page_limit_is_an_error(self):
        full = [comment(1, "a")] * M.COMMENT_PAGE
        with self.assertRaises(M.EvalError):
            self.fetch([full] * (M.COMMENT_PAGE_LIMIT + 1))


class CollectTests(unittest.TestCase):
    def test_candidates_combine_outcomes_and_comment_counts(self):
        o = {"reverted_prs": [{"number": 7, "title": "t", "reverts": ["r"]}],
             "rejected_prs": [{"number": 9, "title": "n", "author": "d", "closed_by": "m"}]}
        comments = [{"pr": 7, "author": "a"}, {"pr": 7, "author": "b"}, {"pr": 3, "author": "a"}]
        c = M.build_candidates("o/r", "2026-01-01", None, o, comments, 4, False)
        self.assertEqual((c["outside_comments_dropped"], c["include_outside_comments"]), (4, False))
        self.assertEqual(c["incident_prs"], [7, 9])
        self.assertEqual(c["commented_prs"], {"3": 1, "7": 2})
        self.assertEqual(c["known_prs"], [3, 7, 9])


class CollectCommandTests(unittest.TestCase):
    def setUp(self):
        self._orig = (M.fetch_merged, M.fetch_closed_unmerged, M.git_commits_since, M.fetch_review_comments)
        self.addCleanup(lambda: (setattr(M, "fetch_merged", self._orig[0]),
                                 setattr(M, "fetch_closed_unmerged", self._orig[1]),
                                 setattr(M, "git_commits_since", self._orig[2]),
                                 setattr(M, "fetch_review_comments", self._orig[3])))
        M.fetch_merged = lambda *a: []
        M.fetch_closed_unmerged = lambda *a: []
        M.git_commits_since = lambda *a: []
        self.seen = []

        def fetch(slug, since, until, include_outside=False):
            self.seen.append(include_outside)
            return [{"pr": 2, "author": "m"}], 0 if include_outside else 3
        M.fetch_review_comments = fetch

    def collect(self, *extra):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = M.main(["collect", "--repo", "o/r", "--since", "2026-01-01", "--git", d.name, "--work", d.name,
                           *extra])
        return code, json.loads((Path(d.name) / "candidates.json").read_text()), out.getvalue()

    def test_default_trusts_maintainers_only_and_reports_the_drop(self):
        code, cand, out = self.collect()
        self.assertEqual((code, self.seen), (0, [False]))
        self.assertEqual((cand["outside_comments_dropped"], cand["include_outside_comments"]), (3, False))
        self.assertIn("3 outside comment(s) dropped", out)

    def test_flag_passes_through_and_is_recorded(self):
        _, cand, _ = self.collect("--include-outside-comments")
        self.assertEqual(self.seen, [True])
        self.assertTrue(cand["include_outside_comments"])


def pat(id_="p1", prs=(10, 11), target="checklist", **kw):
    p = {"id": id_, "title": "Guard missing", "target": target, "prs": list(prs),
         "trigger": {"paths": ["src/**"], "added": [r"retry\("]}, "check": "Is the retry bounded? yes or no."}
    if target == "review-md":
        p = {"id": id_, "title": "t", "target": target, "prs": list(prs), "review_line": "Check retries are bounded."}
    p.update(kw)
    return p


class SupportTests(unittest.TestCase):
    def test_two_distinct_prs_pass(self):
        kept, dropped = M.support_gate([pat(prs=(10, 11))])
        self.assertEqual((len(kept), dropped), (1, []))

    def test_one_pr_cited_twice_is_one_pr(self):
        kept, dropped = M.support_gate([pat(prs=(10, 10))])
        self.assertEqual(kept, [])
        self.assertIn("1 PR", dropped[0]["reason"])

    def test_prs_outside_the_candidate_set_do_not_count(self):
        kept, dropped = M.support_gate([pat(prs=(10, 99))], known={10, 11})
        self.assertEqual(kept, [])
        self.assertIn("99", dropped[0]["reason"])

    def test_incident_prs_are_the_cited_prs_that_were_reverted_or_rejected(self):
        kept, _ = M.support_gate([pat(prs=(10, 11))], known={10, 11}, incident={11})
        self.assertEqual(kept[0]["incident_prs"], [11])

    def test_checklist_trigger_needs_a_pattern(self):
        p = pat()
        p["trigger"] = {"note": "prose only"}
        self.assertIn("trigger", M.support_gate([p])[1][0]["reason"])

    def test_bad_regex_and_backticks_are_rejected(self):
        for bad in ("(unclosed", "a`b"):
            p = pat()
            p["trigger"] = {"added": [bad]}
            kept, dropped = M.support_gate([p])
            self.assertEqual(kept, [], bad)
            self.assertTrue(dropped, bad)

    def test_title_check_and_note_reject_backticks_and_line_breaks(self):
        bad_values = ["a`b", "a\nb", "a\rb", "a\u2028b", "a\x85b", "a\x0bb", "a\x1cb"]
        for field in ("title", "check", "note"):
            for bad in bad_values:
                p = pat()
                if field == "note":
                    p["trigger"] = {**p["trigger"], "note": bad}
                else:
                    p[field] = bad
                kept, dropped = M.support_gate([p])
                self.assertEqual(kept, [], (field, bad))
                self.assertIn(field, dropped[0]["reason"], (field, bad))
                self.assertIn("one line", dropped[0]["reason"], (field, bad))

    def test_review_line_and_trigger_entries_use_the_same_line_rule(self):
        self.assertEqual(M.support_gate([pat(target="review-md", review_line="a\u2028b")])[0], [])
        for key in ("paths", "added", "removed"):
            p = pat()
            p["trigger"] = {key: ["ok", "a\u2029b"]}
            self.assertEqual(M.support_gate([p])[0], [], key)

    def test_a_title_for_a_review_md_rule_is_checked_too(self):
        self.assertEqual(M.support_gate([pat(target="review-md", title="a`b")])[0], [])

    def test_checklist_needs_a_check(self):
        self.assertEqual(M.support_gate([pat(check="")])[0], [])

    def test_review_md_needs_a_single_line(self):
        self.assertEqual(len(M.support_gate([pat(target="review-md")])[0]), 1)
        self.assertEqual(M.support_gate([pat(target="review-md", review_line="a\nb")])[0], [])
        self.assertEqual(M.support_gate([pat(target="review-md", review_line="")])[0], [])

    def test_duplicate_ids_and_bad_target_are_rejected(self):
        kept, dropped = M.support_gate([pat("a"), pat("a")])
        self.assertEqual((len(kept), len(dropped)), (1, 1))
        self.assertEqual(M.support_gate([pat(target="wiki")])[0], [])


class DisproveTallyTests(unittest.TestCase):
    def v(self, *flags):
        return [{"disproved": f} if isinstance(f, bool) else {"disproved": None} for f in flags]

    def test_zero_or_one_disproof_keeps_the_pattern(self):
        self.assertTrue(M.tally_disprove(self.v(False, False, False))[0])
        self.assertTrue(M.tally_disprove(self.v(True, False, False))[0])

    def test_two_or_three_disproofs_drop_it(self):
        self.assertFalse(M.tally_disprove(self.v(True, True, False))[0])
        self.assertFalse(M.tally_disprove(self.v(True, True, True))[0])

    def test_an_unparseable_run_cannot_confirm_the_pattern(self):
        keep, reason = M.tally_disprove(self.v(False, False, None))
        self.assertFalse(keep)
        self.assertIn("unusable", reason)

    def test_fewer_than_three_runs_cannot_confirm_it(self):
        self.assertFalse(M.tally_disprove(self.v(False, False))[0])

    def test_parse_takes_the_last_json_object_with_a_boolean(self):
        text = 'thinking {"x": 1}\n{"disproved": true, "reason": "PR 5 touches src and is clean"}'
        self.assertEqual(M.parse_disprove(text)["disproved"], True)
        self.assertIsNone(M.parse_disprove("no verdict")["disproved"])
        self.assertIsNone(M.parse_disprove('{"disproved": "yes"}')["disproved"])


FAKE_DISPROVER = """import os, sys
counter, disprove_first = sys.argv[1], int(sys.argv[2])
prompt = sys.stdin.read()
assert '"id": "p1"' in prompt, prompt
open(counter + ".prompt", "w").write(prompt)
n = int(open(counter).read() or 0) if os.path.exists(counter) else 0
open(counter, 'w').write(str(n + 1))
print('{"disproved": %s, "reason": "run %d"}' % ('true' if n < disprove_first else 'false', n))
"""


def diff_for(path, marker="x = 1"):
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n+{marker}\n"


class EvidenceHelperTests(unittest.TestCase):
    def test_glob_star_stays_in_a_directory_and_double_star_spans(self):
        self.assertTrue(M.glob_match("src/**", "src/a/b.py"))
        self.assertTrue(M.glob_match("src/**", "src/a.py"))
        self.assertTrue(M.glob_match("**/*.py", "a.py"))
        self.assertTrue(M.glob_match("**/*.py", "x/y/a.py"))
        self.assertTrue(M.glob_match("src/*.py", "src/a.py"))
        self.assertFalse(M.glob_match("src/*.py", "src/a/b.py"))
        self.assertFalse(M.glob_match("src/**", "docs/a.py"))
        self.assertTrue(M.glob_match("a?.py", "ab.py"))

    def test_diff_files_reads_the_b_side_of_each_header(self):
        d = diff_for("src/a.py") + diff_for("docs/x.md")
        self.assertEqual(M.diff_files(d), ["src/a.py", "docs/x.md"])

    def test_cap_leaves_short_diffs_alone_and_marks_truncation(self):
        self.assertEqual(M.cap_diff("short", 100), "short")
        out = M.cap_diff("a" * 500, 100)
        self.assertTrue(out.startswith("a" * 100))
        self.assertIn("truncated at 100 of 500 bytes", out)
        self.assertNotIn("a" * 101, out)

    def test_cap_counts_bytes_not_characters(self):
        out = M.cap_diff("é" * 100, 51)  # 2 bytes each; cut mid-character is dropped
        self.assertTrue(out.startswith("é" * 25))
        self.assertNotIn("é" * 26, out)
        self.assertIn("of 200 bytes", out)


class DisproveCommandTests(unittest.TestCase):
    """In-process runs: gh is mocked, the disprover is a fake command that saves its prompt."""

    def setUp(self):
        self._orig = (M.fetch_merged, M.gh_text)
        self.addCleanup(lambda: (setattr(M, "fetch_merged", self._orig[0]), setattr(M, "gh_text", self._orig[1])))
        self.diffs = {1: diff_for("src/client.py", "CITED_ONE"), 2: diff_for("src/upload.py", "CITED_TWO"),
                      3: diff_for("src/util.py", "CLEAN_THREE"), 4: diff_for("docs/x.md", "CLEAN_DOCS")}
        self.merged = [{"number": n, "title": f"pr {n}", "author": "d", "merged_at": f"2026-10-{n:02d}",
                        "sha": "s"} for n in self.diffs]
        self.fetched = []
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.w = Path(d.name)
        (self.w / "candidates.json").write_text(json.dumps({
            "repo": "o/r", "since": "2026-10-01", "until": None, "known_prs": [1, 2], "incident_prs": [1]}))
        (self.w / "fake.py").write_text(FAKE_DISPROVER)
        self.set_patterns([pat("p1", (1, 2))])

    def set_patterns(self, patterns):
        (self.w / "supported.json").write_text(json.dumps({"patterns": patterns}))

    def mock_gh(self):
        def gh_text(*args):
            self.assertEqual(args[:2], ("pr", "diff"))
            n = int(args[2])
            self.fetched.append(n)
            if n not in self.diffs:
                raise M.EvalError(f"no diff for {n}")
            return self.diffs[n]
        M.fetch_merged = lambda slug, since, until: self.merged
        M.gh_text = gh_text

    def run_cmd(self, disprove_first=0):
        self.mock_gh()
        cmd = f"{sys.executable} {self.w / 'fake.py'} {self.w / 'count'} {disprove_first}"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = M.main(["disprove", "--work", str(self.w), "--cmd", cmd, "--repo-path", str(self.w)])
        return code, out.getvalue()

    def prompt(self):
        return (self.w / "count.prompt").read_text()

    def survivors(self):
        return json.loads((self.w / "survivors.json").read_text())["patterns"]

    def test_one_of_three_disproving_still_survives(self):
        code, _ = self.run_cmd(1)
        self.assertEqual(code, 0)
        self.assertEqual([x["id"] for x in self.survivors()], ["p1"])
        self.assertEqual(len(json.loads((self.w / "disprove.json").read_text())["p1"]), 3)
        self.assertEqual((self.w / "count").read_text(), "3")

    def test_two_of_three_disproving_drops_it(self):
        _, out = self.run_cmd(2)
        self.assertEqual(self.survivors(), [])
        self.assertIn("p1", out)

    def test_rerun_resumes_without_new_model_calls(self):
        self.run_cmd(0)
        self.run_cmd(0)
        self.assertEqual((self.w / "count").read_text(), "3")

    def test_prompt_embeds_the_cited_pr_diffs(self):
        self.run_cmd()
        p = self.prompt()
        self.assertRegex(p, r'<diff-[0-9a-f]{16} pr="1" role="cited">')
        self.assertIn("CITED_ONE", p)
        self.assertRegex(p, r'<diff-[0-9a-f]{16} pr="2" role="cited">')
        self.assertIn("CITED_TWO", p)

    def test_prompt_embeds_clean_prs_that_touch_the_pattern_paths_only(self):
        self.run_cmd()
        p = self.prompt()
        self.assertRegex(p, r'<diff-[0-9a-f]{16} pr="3" role="sample">')
        self.assertIn("CLEAN_THREE", p)
        self.assertNotIn("CLEAN_DOCS", p)  # docs/x.md is outside src/**

    def test_cited_and_commented_prs_never_enter_the_sample(self):
        self.run_cmd()
        self.assertNotIn('role="sample">\n' + self.diffs[1], self.prompt())
        self.assertEqual(self.prompt().count(' pr="1" role='), 1)

    def test_each_diff_is_cut_at_the_byte_cap_with_a_note(self):
        self.diffs[1] = diff_for("src/client.py", "HEAD_MARK") + "z" * (M.DIFF_CAP_BYTES + 5000) + "TAIL_MARK"
        self.run_cmd()
        p = self.prompt()
        self.assertIn("HEAD_MARK", p)
        self.assertNotIn("TAIL_MARK", p)
        self.assertIn(f"truncated at {M.DIFF_CAP_BYTES} of", p)

    def test_the_sample_holds_at_most_ten_prs(self):
        for n in range(10, 30):
            self.diffs[n] = diff_for(f"src/f{n}.py", f"CLEAN_{n}")
            self.merged.append({"number": n, "title": "t", "author": "d", "merged_at": f"2026-11-{n:02d}",
                                "sha": "s"})
        self.run_cmd()
        self.assertEqual(self.prompt().count('role="sample"'), M.POOL_MAX)

    def test_sample_prefers_recent_prs(self):
        for n in range(10, 30):
            self.diffs[n] = diff_for(f"src/f{n}.py", f"CLEAN_{n}")
            self.merged.append({"number": n, "title": "t", "author": "d", "merged_at": f"2026-11-{n:02d}",
                                "sha": "s"})
        self.run_cmd()
        self.assertIn("CLEAN_29", self.prompt())
        self.assertNotIn("CLEAN_10", self.prompt())

    def test_diff_fetches_are_bounded(self):
        for n in range(10, 100):
            self.diffs[n] = diff_for(f"docs/f{n}.md")  # never matches src/**
            self.merged.append({"number": n, "title": "t", "author": "d", "merged_at": f"2026-11-{n % 28 + 1:02d}",
                                "sha": "s"})
        self.run_cmd()
        self.assertLessEqual(len([n for n in self.fetched if n not in (1, 2)]), M.POOL_FETCH_LIMIT)

    def test_an_empty_sample_is_stated_and_the_run_still_happens(self):
        del self.diffs[3], self.diffs[4]
        self.merged = [m for m in self.merged if m["number"] in (1, 2)]
        code, _ = self.run_cmd()
        self.assertEqual(code, 0)
        self.assertIn("No clean merged PR in the window touches these paths", self.prompt())

    def test_a_pattern_without_paths_samples_any_clean_pr(self):
        self.set_patterns([pat("p1", (1, 2), trigger={"added": ["retry"]})])
        self.run_cmd()
        self.assertIn("CLEAN_DOCS", self.prompt())

    def test_an_unreadable_cited_diff_stops_before_any_model_call(self):
        del self.diffs[2]
        code, _ = self.run_cmd()
        self.assertEqual(code, 2)
        self.assertFalse((self.w / "count").exists())

    def test_the_default_command_gives_the_disprover_no_tools(self):
        argv = shlex.split(M.DEFAULT_DISPROVER)
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertNotIn("--allowedTools", argv)
        self.assertNotIn("Bash", M.DEFAULT_DISPROVER)

    def test_the_prompt_reference_says_the_evidence_is_inline(self):
        text = M.DISPROVE_PROMPT.read_text()
        for token in ("{{PATTERN}}", "{{CITED}}", "{{SAMPLE}}"):
            self.assertIn(token, text)


def build_runs(root, run_found, lines, failed=()):
    """An eval set with bug examples pr-<n>, and three runs. run_found: {run_id: {example ids found}}."""
    ev = Path(root)
    ids = sorted(lines)
    (ev / "evalset.json").write_text(json.dumps({"examples": [
        {"id": i, "kind": "bug", "split": "tune", "lines_changed": lines[i]} for i in ids]}))
    (ev / "answers.json").write_text(json.dumps({i: {"key": "k", "files": ["a.py"]} for i in ids}))
    for run, found in run_found.items():
        rd = ev / "runs" / run
        judg = {}
        for i in ids:
            (rd / i).mkdir(parents=True)
            st = "failed" if (run, i) in failed else "ok"
            meta = {"id": i, "kind": "bug", "split": "tune", "elapsed_s": 1, "cost_usd": None,
                    "stages": {"raw": {"status": "unavailable"}, "verified": {"status": "unavailable"},
                               "final": {"status": st}}}
            (rd / i / "meta.json").write_text(json.dumps(meta))
            f = {"file": "a.py", "line": 1, "severity": "P1", "confidence": 1, "title": f"t-{i}", "detail": "",
                 "reviewer": "r"}
            (rd / i / "stage-final.json").write_text(json.dumps([f]))
            judg[f"{i}/{M.fhash(M.norm_finding(f))}"] = {"verdict": "match" if i in found else "no_match",
                                                         "reason": ""}
        (rd / "judgments.json").write_text(json.dumps(judg))
    return [ev / "runs" / r for r in run_found]


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def tally(self, run_found, lines, **kw):
        runs = build_runs(self.tmp.name, run_found, lines, **kw)
        return {r["id"]: r for r in M.replay_tally(runs, "final", M.SMALL_DIFF_LINES, M.MIN_FOUND)}

    def test_two_of_three_is_detectable(self):
        out = self.tally({"a": {"pr-1"}, "b": {"pr-1"}, "c": set()}, {"pr-1": 50})
        self.assertEqual((out["pr-1"]["found"], out["pr-1"]["status"]), (2, "detectable"))

    def test_one_of_three_on_a_small_diff_is_a_gap(self):
        out = self.tally({"a": {"pr-1"}, "b": set(), "c": set()}, {"pr-1": 50})
        self.assertEqual((out["pr-1"]["found"], out["pr-1"]["status"]), (1, "gap"))

    def test_a_miss_on_a_large_diff_is_not_a_gap(self):
        out = self.tally({"a": set(), "b": set(), "c": set()}, {"pr-1": 200, "pr-2": 199})
        self.assertEqual((out["pr-1"]["status"], out["pr-2"]["status"]), ("missed_large", "gap"))

    def test_a_failed_run_counts_as_not_found(self):
        out = self.tally({"a": {"pr-1"}, "b": {"pr-1"}, "c": set()}, {"pr-1": 50}, failed={("b", "pr-1")})
        self.assertEqual(out["pr-1"]["found"], 1)

    def test_pr_number_comes_from_the_example_id(self):
        out = self.tally({"a": set(), "b": set(), "c": set()}, {"pr-12": 5, "other": 5})
        self.assertEqual((out["pr-12"]["pr"], out["other"]["pr"]), (12, None))

    def test_unjudged_findings_stop_the_tally(self):
        runs = build_runs(self.tmp.name, {"a": set(), "b": set(), "c": set()}, {"pr-1": 5})
        (runs[0] / "judgments.json").write_text("{}")
        with self.assertRaises(M.EvalError) as cm:
            M.replay_tally(runs, "final", 200, 2)
        self.assertEqual(cm.exception.code, 1)

    def test_it_takes_exactly_three_runs(self):
        runs = build_runs(self.tmp.name, {"a": set(), "b": set()}, {"pr-1": 5})
        with self.assertRaises(M.EvalError):
            M.replay_tally(runs, "final", 200, 2)

    def test_an_unavailable_stage_is_an_error(self):
        runs = build_runs(self.tmp.name, {"a": set(), "b": set(), "c": set()}, {"pr-1": 5})
        with self.assertRaises(M.EvalError):
            M.replay_tally(runs, "raw", 200, 2)


class ProposeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.w = Path(self.tmp.name)

    def propose(self, patterns, replay=None):
        (self.w / "survivors.json").write_text(json.dumps({"patterns": patterns}))
        if replay is not None:
            (self.w / "replay.json").write_text(json.dumps({"examples": replay}))
        return M.propose(self.w)

    def row(self, pr, status):
        return {"id": f"pr-{pr}", "pr": pr, "status": status, "found": 0, "lines_changed": 10}

    def test_a_small_diff_miss_becomes_a_checklist_proposal(self):
        p = pat(incident_prs=[11])
        res = self.propose([p], [self.row(11, "gap")])
        self.assertEqual([x["id"] for x in res["proposed"]], ["p1"])
        text = (self.w / "proposals" / "p1.md").read_text()
        self.assertIn("## RC-NEW: Guard missing", text)
        self.assertIn("- **Trigger:**\n  - paths: `src/**`\n  - added: `retry\\(`", text)
        self.assertIn("- **Check:** Is the retry bounded? yes or no.", text)
        self.assertIn("- **Incidents:** #10, #11", text)
        self.assertIn(".claude/reliability-checklist.md", text)
        self.assertIn("never commit to the default branch", text)

    def test_a_detectable_incident_means_the_reviewer_already_covers_it(self):
        res = self.propose([pat(incident_prs=[11])], [self.row(11, "detectable")])
        self.assertEqual(res["proposed"], [])
        self.assertIn("detectable", res["dropped"][0]["reason"])

    def test_a_large_diff_miss_alone_is_not_a_rule(self):
        res = self.propose([pat(incident_prs=[11])], [self.row(11, "missed_large")])
        self.assertEqual(res["proposed"], [])

    def test_one_gap_among_several_incidents_is_enough(self):
        p = pat(incident_prs=[10, 11])
        res = self.propose([p], [self.row(10, "detectable"), self.row(11, "gap")])
        self.assertEqual(len(res["proposed"]), 1)

    def test_an_incident_pr_never_replayed_is_an_error(self):
        with self.assertRaises(M.EvalError):
            self.propose([pat(incident_prs=[11])], [self.row(10, "gap")])

    def test_a_pattern_with_no_incident_pr_skips_replay(self):
        res = self.propose([pat(incident_prs=[])])
        self.assertEqual(len(res["proposed"]), 1)
        self.assertIn("no incident", (self.w / "proposals" / "p1.md").read_text())

    def test_review_md_proposal_is_one_bullet(self):
        res = self.propose([pat(target="review-md", incident_prs=[])])
        text = (self.w / "proposals" / "p1.md").read_text()
        self.assertIn("```\n- Check retries are bounded.\n```", text)
        self.assertIn("REVIEW.md", text)
        self.assertEqual(res["proposed"][0]["target"], "review-md")


RC_MATCH = "modules/reliability-checklist/bin/ccgm-reliability-match"
RC_MATCH_REF = "origin/1216-reliability-checklist"


def real_1298_parser():
    """Load parse_checklist from the reliability-checklist module in this tree. Before #1298 merges the file is
    absent, so fall back to its branch ref. Returns None when neither exists (the mirror parser still runs)."""
    import importlib.machinery
    import importlib.util
    import subprocess
    here = Path(__file__).resolve().parent
    tree_file = here.parents[1] / "reliability-checklist" / "bin" / "ccgm-reliability-match"
    if tree_file.is_file():
        path = str(tree_file)
    else:
        src = subprocess.run(["git", "-C", str(here), "show", f"{RC_MATCH_REF}:{RC_MATCH}"],
                             capture_output=True, text=True)
        if src.returncode != 0:
            return None
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
            f.write(src.stdout)
        path = f.name
    loader = importlib.machinery.SourceFileLoader("rc_match", path)
    spec = importlib.util.spec_from_loader("rc_match", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod.parse_checklist


TRICKY = [
    {"title": "Retry: no cap (see #12)", "check": "Is there a cap? **Name it**: yes or no.",
     "trigger": {"paths": ["src/**", "lib/*.py", "a, b/**"], "added": ["while True|retry\\(", "x, y"],
                 "removed": ["  leading space"], "note": "fires on loops: new or moved"}},
    {"title": "Plain", "check": "Check it.", "trigger": {"added": ["foo"]}},
    {"title": "  padded title  ", "check": "  padded check  ", "trigger": {"paths": ["*.md"], "note": " padded note "}},
]


class ProposalRoundTripTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.w = Path(self.tmp.name)

    def expected(self, p):
        t = p["trigger"]
        return {"title": p["title"].strip(), "paths": t.get("paths", []), "added": t.get("added", []),
                "removed": t.get("removed", []), "note": t.get("note", "").strip(), "check": p["check"].strip(),
                "incidents": ", ".join(f"#{n}" for n in p["prs"])}

    def test_every_emitted_item_parses_into_the_same_fields(self):
        patterns = [pat(f"p{i}", (10, 11), **{k: v for k, v in c.items()}) for i, c in enumerate(TRICKY)]
        for p in patterns:
            p["incident_prs"] = []
        (self.w / "survivors.json").write_text(json.dumps({"patterns": patterns}))
        res = M.propose(self.w)
        self.assertEqual(len(res["proposed"]), len(TRICKY))
        real = real_1298_parser()
        for p in patterns:
            text = (self.w / "proposals" / f"{p['id']}.md").read_text()
            item = re.search(r"```\n(## RC-NEW.*?)\n```", text, re.S).group(1)
            for name, parse in (("mirror", M.parse_checklist_item), ("1298", real)):
                if parse is None:
                    continue
                got = parse(item)
                got = got[0] if isinstance(got, list) else got
                for k, v in self.expected(p).items():
                    self.assertEqual(got[k], v, (name, p["id"], k))
                self.assertEqual(got["id"], "RC-NEW")
                self.assertNotIn("error", got, name)

    def test_propose_rejects_a_hand_edited_survivor_with_a_bad_field(self):
        p = pat(incident_prs=[], title="two\nlines")
        (self.w / "survivors.json").write_text(json.dumps({"patterns": [p]}))
        with self.assertRaises(M.EvalError) as cm:
            M.propose(self.w)
        self.assertIn("title", str(cm.exception))
        self.assertFalse((self.w / "proposals" / "p1.md").exists())

    def test_a_render_that_does_not_round_trip_is_an_error(self):
        p = pat(incident_prs=[])
        (self.w / "survivors.json").write_text(json.dumps({"patterns": [p]}))
        orig = M.parse_checklist_item
        self.addCleanup(lambda: setattr(M, "parse_checklist_item", orig))
        M.parse_checklist_item = lambda text: {**orig(text), "check": "tampered"}
        with self.assertRaises(M.EvalError) as cm:
            M.propose(self.w)
        self.assertIn("round trip", str(cm.exception))


class CliWiringTests(unittest.TestCase):
    def test_help_lists_the_mine_misses_commands(self):
        out = cli("--help").stdout
        for c in ("collect", "support", "disprove", "replay", "propose"):
            self.assertIn(c, out)

    def test_support_writes_supported_json_and_reports_drops(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            (w / "candidates.json").write_text(json.dumps({"known_prs": [10, 11, 12], "incident_prs": [11]}))
            (w / "patterns.json").write_text(json.dumps({"patterns": [pat("good", (10, 11)), pat("thin", (12,))]}))
            p = cli("support", "--work", w)
            self.assertEqual(p.returncode, 0, p.stderr)
            sup = json.loads((w / "supported.json").read_text())
            self.assertEqual([x["id"] for x in sup["patterns"]], ["good"])
            self.assertEqual(sup["patterns"][0]["incident_prs"], [11])
            self.assertIn("thin", p.stdout)

    def test_missing_inputs_are_usage_errors(self):
        with tempfile.TemporaryDirectory() as d:
            for sub in ("support", "disprove", "propose"):
                self.assertEqual(cli(sub, "--work", d).returncode, 2, sub)


if __name__ == "__main__":
    unittest.main()
