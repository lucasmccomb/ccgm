"""Runner, adapter, judge-parsing and scorer-math tests. The scorer tests build run dirs by hand."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import bug, cli, load_cli, toy_history, write_keys

M = load_cli()


def finding(file, title, line=1, severity="P1", detail="d"):
    return {"file": file, "line": line, "severity": severity, "confidence": 0.9, "title": title,
            "detail": detail, "reviewer": "r"}


class FakeRun:
    """A hand-built evalset + run dir: no git, no reviewer. Stage files and metas are written directly."""

    def __init__(self, root):
        self.ev = Path(root)
        self.run = self.ev / "runs" / "r1"
        self.run.mkdir(parents=True)
        self.examples, self.answers = [], {}

    def add(self, id_, kind, split="tune", key="the bug", files=("a.py",), stages=None, elapsed=10.0, cost=1.0):
        self.examples.append({"id": id_, "kind": kind, "split": split})
        if kind == "bug":
            self.answers[id_] = {"key": key, "files": list(files)}
        d = self.run / id_
        d.mkdir()
        meta = {"id": id_, "kind": kind, "split": split, "elapsed_s": elapsed, "cost_usd": cost, "stages": {}}
        for s in M.STAGES:
            spec = (stages or {}).get(s, "unavailable")
            if isinstance(spec, list):
                meta["stages"][s] = {"status": "ok", "count": len(spec)}
                (d / f"stage-{s}.json").write_text(json.dumps(spec))
            else:
                meta["stages"][s] = {"status": spec}
        (d / "meta.json").write_text(json.dumps(meta))

    def finish(self):
        (self.ev / "evalset.json").write_text(json.dumps({"examples": self.examples}))
        (self.ev / "answers.json").write_text(json.dumps(self.answers))
        return self.run

    def score(self, judgments, **kw):
        run = self.finish()
        return M.score_run(run, json.loads((self.ev / "evalset.json").read_text()), self.answers, judgments, **kw)


def verdict(file_finding, ex_id, v="match"):
    return {f"{ex_id}/{M.fhash(file_finding)}": {"verdict": v, "reason": ""}}


class ScorerMathTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fr = FakeRun(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_recall_counts_only_judged_matches_in_a_key_file(self):
        hit = finding("a.py", "real bug")
        wrong = finding("a.py", "style nit")
        other_file = finding("z.py", "real bug elsewhere")
        self.fr.add("b1", "bug", stages={"raw": [hit, wrong], "final": [hit]})
        self.fr.add("b2", "bug", stages={"raw": [wrong, other_file], "final": []})
        self.fr.add("b3", "bug", stages={"raw": [other_file], "final": [other_file]})
        j = {**verdict(hit, "b1"), **verdict(wrong, "b1", "no_match"), **verdict(wrong, "b2", "no_match")}
        r = self.fr.score(j)
        # z.py is not a key file, so it is never a candidate and needs no judgment
        self.assertEqual((r["stages"]["raw"]["hits"], r["stages"]["raw"]["bug_examples"]), (1, 3))
        self.assertEqual(r["stages"]["raw"]["recall"], round(1 / 3, 4))
        self.assertEqual(r["stages"]["final"]["recall"], round(1 / 3, 4))
        self.assertEqual(r["stages"]["raw"]["missed"], ["b2", "b3"])

    def test_file_overlap_alone_is_not_a_match(self):
        f = finding("a.py", "same file, wrong bug")
        self.fr.add("b1", "bug", stages={"final": [f]})
        r = self.fr.score(verdict(f, "b1", "no_match"))
        self.assertEqual(r["stages"]["final"]["recall"], 0.0)

    def test_stage_not_exposed_is_n_a_not_zero(self):
        f = finding("a.py", "bug")
        self.fr.add("b1", "bug", stages={"raw": [f], "final": [f]})  # verified is "unavailable"
        r = self.fr.score(verdict(f, "b1"))
        v = r["stages"]["verified"]
        self.assertIsNone(v["recall"])
        self.assertEqual((v["bug_examples"], v["unavailable_bug_examples"]), (0, 1))
        self.assertIn("n/a", M.render_md(r))

    def test_failed_run_counts_as_a_miss_in_recall(self):
        f = finding("a.py", "bug")
        self.fr.add("b1", "bug", stages={"final": [f]})
        self.fr.add("b2", "bug", stages={"final": "failed"})
        r = self.fr.score(verdict(f, "b1"))
        self.assertEqual((r["stages"]["final"]["hits"], r["stages"]["final"]["bug_examples"]), (1, 2))
        self.assertEqual(r["stages"]["final"]["failed_bug_examples"], ["b2"])

    def test_control_false_positive_rate_and_mean_findings(self):
        self.fr.add("c1", "control", stages={"final": [finding("x.py", "n1"), finding("x.py", "n2")]})
        self.fr.add("c2", "control", stages={"final": []})
        self.fr.add("c3", "control", stages={"final": [finding("y.py", "n3")]})
        self.fr.add("c4", "control", stages={"final": "failed"})
        s = self.fr.score({})["stages"]["final"]
        self.assertEqual((s["controls_flagged"], s["control_examples"]), (2, 3))
        self.assertEqual(s["control_false_positive_rate"], round(2 / 3, 4))
        self.assertEqual(s["mean_findings_per_control"], 1.0)
        self.assertEqual(s["failed_controls"], ["c4"])

    def test_min_severity_filters_controls_and_candidates(self):
        self.fr.add("c1", "control", stages={"final": [finding("x.py", "nit", severity="P3")]})
        self.assertEqual(self.fr.score({}, min_sev="P2")["stages"]["final"]["control_false_positive_rate"], 0.0)

    def test_unjudged_candidates_are_reported_not_ignored(self):
        f = finding("a.py", "bug")
        self.fr.add("b1", "bug", stages={"final": [f]})
        r = self.fr.score({})
        self.assertEqual(r["unjudged"], [f"b1/{M.fhash(f)}"])

    def test_judge_error_counts_as_unjudged(self):
        f = finding("a.py", "bug")
        self.fr.add("b1", "bug", stages={"final": [f]})
        self.assertEqual(len(self.fr.score(verdict(f, "b1", "error"))["unjudged"]), 1)

    def test_split_filter_and_cost_means(self):
        self.fr.add("t1", "bug", split="tune", elapsed=10, cost=1.0)
        self.fr.add("t2", "bug", split="test", elapsed=30, cost=3.0)
        self.fr.add("c1", "control", split="test", elapsed=20, cost=None)
        r = self.fr.score({}, split="test")
        self.assertEqual(r["cost"]["bug"]["examples"], 1)
        self.assertEqual(r["cost"]["bug"]["mean_cost_usd"], 3.0)
        self.assertEqual(r["cost"]["control"]["total_elapsed_s"], 20)
        self.assertIsNone(r["cost"]["control"]["total_cost_usd"])

    def test_score_cli_exits_1_when_candidates_are_unjudged(self):
        f = finding("a.py", "bug")
        self.fr.add("b1", "bug", stages={"final": [f]})
        run = self.fr.finish()
        p = cli("score", "--run", run)
        self.assertEqual(p.returncode, 1)
        self.assertIn("judge", p.stderr)

    def test_score_cli_writes_json_and_markdown(self):
        f = finding("a.py", "bug")
        self.fr.add("b1", "bug", stages={"raw": [f], "final": [f]})
        self.fr.add("c1", "control", stages={"raw": [f], "final": []})
        run = self.fr.finish()
        (run / "judgments.json").write_text(json.dumps(verdict(f, "b1")))
        p = cli("score", "--run", run)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads((run / "score.json").read_text())["stages"]["raw"]["recall"], 1.0)
        self.assertIn("| raw | 100% | 1/1 |", (run / "score.md").read_text())
        self.assertIn("| final | 100% | 1/1 |", p.stdout)


class JudgeParseTests(unittest.TestCase):
    def test_parses_last_verdict_object_in_noisy_output(self):
        out = 'thinking {"x": 1}\n{"verdict": "match", "reason": "same defect"}\n'
        self.assertEqual(M.parse_verdict(out)["verdict"], "match")

    def test_garbage_is_an_error_not_a_match(self):
        self.assertEqual(M.parse_verdict("match!")["verdict"], "error")
        self.assertEqual(M.parse_verdict('{"verdict": "maybe"}')["verdict"], "error")

    def test_paths_overlap_by_suffix(self):
        self.assertTrue(M.paths_overlap("/abs/repo/src/a.py", ["src/a.py"]))
        self.assertTrue(M.paths_overlap("./src/a.py", ["src/a.py"]))
        self.assertFalse(M.paths_overlap("src/ba.py", ["a.py"]))
        self.assertFalse(M.paths_overlap("", ["a.py"]))


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.wt = Path(self.tmp.name) / "wt"
        (self.wt / ".context" / "ce-review" / "reviewers" / "run1").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, obj):
        p = self.wt / ".context" / "ce-review" / rel
        p.write_text(json.dumps(obj))

    def test_ce_review_maps_raw_and_final_and_reports_verified_unavailable(self):
        self.put("reviewers/run1/correctness-reviewer.json", [finding("a.py", "r1"), finding("a.py", "r2")])
        self.put("reviewers/run1/adversarial-reviewer.json", [finding("b.py", "r3")])
        self.put("2026-run.json", {"findings": [finding("a.py", "r1")], "adversarial": [finding("b.py", "r3")]})
        res = M.adapter_ce_review(self.wt, self.tmp.name)
        self.assertEqual(len(res["raw"][1]), 3)
        self.assertEqual([f["title"] for f in res["final"][1]], ["r1", "r3"])
        self.assertEqual(res["verified"][0], "unavailable")
        self.assertIn("verified", res["verified"][1])

    def test_ce_review_maps_verified_when_the_envelope_marks_findings(self):
        v = dict(finding("a.py", "ok"), verified=True)
        nv = dict(finding("a.py", "dropped"), verified=False)
        self.put("2026-run.json", {"findings": [v, nv], "adversarial": []})
        res = M.adapter_ce_review(self.wt, self.tmp.name)
        self.assertEqual([f["title"] for f in res["verified"][1]], ["ok"])
        self.assertEqual(len(res["final"][1]), 2)

    def test_ce_review_with_no_artifacts_is_all_unavailable(self):
        res = M.adapter_ce_review(self.wt, self.tmp.name)
        self.assertEqual({v[0] for v in res.values()}, {"unavailable"})

    def test_files_adapter_reads_any_subset(self):
        out = Path(self.tmp.name) / "out"
        out.mkdir()
        (out / "final.json").write_text(json.dumps({"findings": [finding("a.py", "t")]}))
        res = M.adapter_files(self.wt, out)
        self.assertEqual((res["raw"][0], res["verified"][0], res["final"][0]), ("unavailable", "unavailable", "ok"))


STUB_REVIEWER = """
import json, pathlib, sys
wt = pathlib.Path(sys.argv[1]); mode = sys.argv[2]
if mode == "boom":
    sys.exit(3)
d = wt / ".context" / "ce-review"
(d / "reviewers" / "r").mkdir(parents=True)
fs = [{"file": "a.py", "line": 2, "severity": "P1", "confidence": 0.9, "title": "x - 1 is wrong", "detail": "d"}]
(d / "reviewers" / "r" / "correctness.json").write_text(json.dumps(fs))
(d / "env.json").write_text(json.dumps({"findings": fs, "adversarial": []}))
print(json.dumps({"total_cost_usd": 0.25, "duration_ms": 1200}))
"""

STUB_JUDGE = """
import sys
sys.stdin.read()
print('{"verdict": "match", "reason": "stub"}')
"""


class PipelineTests(unittest.TestCase):
    """build -> run (stub reviewer) -> judge (stub judge) -> score, all through the CLI."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.repo, self.sha = toy_history(root / "repo")
        self.stub = root / "stub.py"
        self.stub.write_text(STUB_REVIEWER)
        self.judge = root / "judge.py"
        self.judge.write_text(STUB_JUDGE)
        self.keys, self.out = root / "keys.json", root / "eval"
        write_keys(self.keys, self.repo.path, [
            bug("a", buggy=self.sha["bug_a"]),
            {"id": "ctl", "kind": "control", "split": "tune", "commit": self.sha["clean_small"]}])
        self.assertEqual(cli("build", "--keys", self.keys, "--out", self.out, "--isolate").returncode, 0)

    def tearDown(self):
        self.tmp.cleanup()

    def reviewer(self, mode):
        return f"{sys.executable} {self.stub} {{worktree}} {mode}"

    def test_full_pipeline(self):
        p = cli("run", "--evalset", self.out, "--run-id", "r1", "--reviewer", self.reviewer("ok"))
        self.assertEqual(p.returncode, 0, p.stderr)
        run = self.out / "runs" / "r1"
        meta = json.loads((run / "a" / "meta.json").read_text())
        self.assertEqual(meta["cost_usd"], 0.25)
        self.assertEqual(meta["stages"]["raw"]["status"], "ok")
        self.assertEqual(meta["stages"]["verified"]["status"], "unavailable")
        j = cli("judge", "--run", run, "--judge-cmd", f"{sys.executable} {self.judge}")
        self.assertEqual(j.returncode, 0, j.stderr)
        # the control has no key, so only the bug example's finding is judged
        self.assertEqual(len(json.loads((run / "judgments.json").read_text())), 1)
        s = cli("score", "--run", run)
        self.assertEqual(s.returncode, 0, s.stderr)
        score = json.loads((run / "score.json").read_text())
        self.assertEqual(score["stages"]["final"]["recall"], 1.0)
        self.assertEqual(score["stages"]["final"]["control_false_positive_rate"], 1.0)
        self.assertIsNone(score["stages"]["verified"]["recall"])

    def test_nonzero_reviewer_exit_marks_stages_failed(self):
        cli("run", "--evalset", self.out, "--run-id", "r2", "--reviewer", self.reviewer("boom"), "--only", "a")
        meta = json.loads((self.out / "runs" / "r2" / "a" / "meta.json").read_text())
        self.assertEqual(meta["exit"], 3)
        self.assertEqual({s["status"] for s in meta["stages"].values()}, {"failed"})

    def test_timeout_marks_failed(self):
        slow = f"{sys.executable} -c 'import time; time.sleep(30)'"
        cli("run", "--evalset", self.out, "--run-id", "r3", "--reviewer", slow, "--only", "a", "--timeout", "1")
        meta = json.loads((self.out / "runs" / "r3" / "a" / "meta.json").read_text())
        self.assertTrue(meta["timed_out"])
        self.assertEqual(meta["stages"]["final"]["status"], "failed")

    def test_reviewer_subprocess_env_carries_the_git_safety_vars(self):
        dump = f"{sys.executable} -c 'import json,os,sys; json.dump(dict(os.environ), open(sys.argv[1] + \"/env.json\", \"w\"))' {{out}}"
        cli("run", "--evalset", self.out, "--run-id", "renv", "--reviewer", dump, "--only", "a")
        env = json.loads((self.out / "runs" / "renv" / "a" / "env.json").read_text())
        self.assertEqual((env["GIT_CONFIG_NOSYSTEM"], env["GIT_CONFIG_GLOBAL"], env["GIT_PAGER"]),
                         ("1", "/dev/null", "cat"))

    def test_run_id_cannot_be_reused(self):
        args = ("run", "--evalset", self.out, "--run-id", "r4", "--reviewer", self.reviewer("ok"), "--only", "a")
        self.assertEqual(cli(*args).returncode, 0)
        self.assertEqual(cli(*args).returncode, 2)

    def test_split_filter_runs_only_that_split(self):
        cli("run", "--evalset", self.out, "--run-id", "r5", "--reviewer", self.reviewer("ok"), "--split", "test")
        self.assertEqual(cli("run", "--evalset", self.out, "--run-id", "r5b", "--reviewer", "true",
                             "--split", "test").returncode, 2)  # no test examples in this set

    def test_judge_resumes_and_skips_done_items(self):
        cli("run", "--evalset", self.out, "--run-id", "r6", "--reviewer", self.reviewer("ok"))
        run = self.out / "runs" / "r6"
        cli("judge", "--run", run, "--judge-cmd", f"{sys.executable} {self.judge}")
        # a judge that always fails must not be called again for finished items
        again = cli("judge", "--run", run, "--judge-cmd", "false")
        self.assertIn("0 judged now", again.stdout)


if __name__ == "__main__":
    unittest.main()
