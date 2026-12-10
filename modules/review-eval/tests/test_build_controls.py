"""Builder and control-set tests on a small git history."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import bug, cli, load_cli, toy_history, write_keys

M = load_cli()


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo, self.sha = toy_history(self.root / "repo")
        self.keys = self.root / "keys.json"
        self.out = self.root / "eval"

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, examples, *extra):
        write_keys(self.keys, self.repo.path, examples)
        return cli("build", "--keys", self.keys, "--out", self.out, *extra)

    def manifest(self):
        return json.loads((self.out / "evalset.json").read_text())

    def test_no_isolate_materializes_worktree_at_buggy_commit_with_diff(self):
        p = self.build([bug("a", buggy=self.sha["bug_a"])], "--no-isolate")
        self.assertEqual(p.returncode, 0, p.stderr)
        ex = self.manifest()["examples"][0]
        self.assertEqual(ex["head"], self.sha["bug_a"])
        self.assertEqual(ex["base"], self.sha["init"])
        wt = Path(ex["worktree"])
        self.assertEqual(subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True,
                                        text=True).stdout.strip(), self.sha["bug_a"])
        self.assertIn("x - 1", Path(ex["diff"]).read_text())

    def test_answer_key_is_not_in_manifest_or_worktree(self):
        self.build([bug("a", buggy=self.sha["bug_a"], key="SECRETKEY sentence.")])
        self.assertNotIn("SECRETKEY", (self.out / "evalset.json").read_text())
        self.assertIn("SECRETKEY", (self.out / "answers.json").read_text())
        wt = Path(self.manifest()["examples"][0]["worktree"])
        for f in wt.rglob("*"):
            if f.is_file() and ".git" not in f.parts:
                self.assertNotIn("SECRETKEY", f.read_text())

    def test_revert_commit_resolves_to_the_reverted_commit(self):
        self.build([bug("b", revert=self.sha["revert_b"], files=["b.py"])])
        self.assertEqual(self.manifest()["examples"][0]["head"], self.sha["bug_b"])

    def test_fix_commit_blames_the_commit_that_wrote_the_removed_lines(self):
        self.build([bug("a", fix=self.sha["fix_a"])])
        ex = self.manifest()["examples"][0]
        self.assertEqual(ex["head"], self.sha["bug_a"])
        self.assertEqual(ex["provenance"]["via"], "fix")

    def test_unapproved_key_is_refused(self):
        p = self.build([bug("a", buggy=self.sha["bug_a"], approved=False)])
        self.assertEqual(p.returncode, 2)
        self.assertIn("approved", p.stderr)

    def test_key_file_absent_from_diff_is_refused(self):
        p = self.build([bug("a", buggy=self.sha["bug_a"], files=["zzz.py"])])
        self.assertEqual(p.returncode, 2)
        self.assertIn("key files", p.stderr)

    def test_multi_sentence_key_with_newline_is_refused(self):
        p = self.build([bug("a", buggy=self.sha["bug_a"], key="one.\ntwo.")])
        self.assertEqual(p.returncode, 2)

    def test_missing_split_is_refused(self):
        e = bug("a", buggy=self.sha["bug_a"])
        del e["split"]
        self.assertEqual(self.build([e]).returncode, 2)

    def test_same_commit_twice_is_refused(self):
        p = self.build([bug("a", buggy=self.sha["bug_a"]), bug("a2", buggy=self.sha["bug_a"])])
        self.assertEqual(p.returncode, 2)
        self.assertIn("same commit", p.stderr)

    def test_no_isolate_shares_the_source_history(self):
        self.build([bug("a", buggy=self.sha["bug_a"])], "--no-isolate")
        ex = self.manifest()["examples"][0]
        self.assertEqual(ex["mode"], "worktree")
        log = subprocess.run(["git", "-C", ex["worktree"], "log", "--all", "--format=%H"], capture_output=True,
                             text=True).stdout.split()
        self.assertIn(self.sha["fix_a"], log)

    def test_isolation_is_the_default_and_hides_later_history_and_repo_config(self):
        p = self.build([bug("a", buggy=self.sha["bug_a"])])
        self.assertEqual(p.returncode, 0, p.stderr)
        ex = self.manifest()["examples"][0]
        log = subprocess.run(["git", "-C", ex["worktree"], "log", "--all", "--format=%s"], capture_output=True,
                             text=True).stdout.split()
        self.assertEqual(sorted(log), ["base", "change"])
        self.assertEqual((ex["review_base"], ex["review_head"]), ("main", "change"))
        self.assertEqual(ex["mode"], "isolated")
        cfg = (Path(ex["worktree"]) / ".git" / "config").read_text()
        self.assertNotIn(str(self.repo.path), cfg)
        self.assertNotIn("hooksPath", cfg)  # the fixture repo sets core.hooksPath; it must not carry over
        self.assertIn("x - 1", (Path(ex["worktree"]) / "a.py").read_text())

    def test_test_split_is_frozen_once_written(self):
        t = bug("t", split="test", buggy=self.sha["bug_a"])
        self.assertEqual(self.build([t]).returncode, 0)
        t2 = dict(t, key="A different sentence.")
        p = self.build([t2])
        self.assertEqual(p.returncode, 1)
        self.assertIn("frozen", p.stderr)
        # dropping the test example also changes the split
        self.assertEqual(self.build([bug("x", buggy=self.sha["bug_b"], files=["b.py"])]).returncode, 1)

    def test_tune_split_may_change_after_test_is_frozen(self):
        t = bug("t", split="test", buggy=self.sha["bug_a"])
        self.assertEqual(self.build([t]).returncode, 0)
        lock = self.manifest()["test_lock"]
        p = self.build([t, bug("u", split="tune", buggy=self.sha["bug_b"], files=["b.py"])])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.manifest()["test_lock"], lock)


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo, self.sha = toy_history(self.root / "repo")
        self.keys = self.root / "keys.json"

    def tearDown(self):
        self.tmp.cleanup()

    def controls(self, examples, *extra):
        write_keys(self.keys, self.repo.path, examples)
        p = cli("controls", "--keys", self.keys, "--ref", "main", "--write", "--window-days", "30", *extra)
        return p, json.loads(self.keys.read_text())["examples"]

    def ctl_commits(self, examples):
        return {e["id"]: e["commit"] for e in examples if e["kind"] == "control"}

    def test_picks_the_size_matched_clean_commit(self):
        # bug_a diff is 2 lines; clean_small is 2 lines; clean_big (9 lines) has a later fix touching d.py
        p, ex = self.controls([bug("a", buggy=self.sha["bug_a"])])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.ctl_commits(ex), {"ctl-a": self.sha["clean_small"]})

    def test_control_inherits_split_and_records_match(self):
        _, ex = self.controls([bug("a", split="test", buggy=self.sha["bug_a"])])
        c = next(e for e in ex if e["kind"] == "control")
        self.assertEqual((c["split"], c["matches"]), ("test", "a"))

    def test_never_picks_fix_revert_or_bug_commits_or_commits_with_a_later_fix(self):
        _, ex = self.controls([bug("a", buggy=self.sha["bug_a"]),
                               bug("b", buggy=self.sha["bug_b"], files=["b.py"])])
        picked = set(self.ctl_commits(ex).values())
        banned = {self.sha[k] for k in ("bug_a", "bug_b", "fix_a", "revert_b", "clean_big", "later_fix_d", "init")}
        self.assertFalse(picked & banned, picked & banned)

    def test_commit_whose_window_is_not_observed_is_excluded(self):
        # the history spans about 200 days, so a 400 day window leaves no fully observed candidate
        write_keys(self.keys, self.repo.path, [bug("a", buggy=self.sha["bug_a"])])
        p = cli("controls", "--keys", self.keys, "--ref", "main", "--write", "--window-days", "400")
        self.assertEqual(p.returncode, 2)
        self.assertIn("no clean candidate", p.stderr)

    def test_is_clean_rejects_a_later_revert_naming_the_commit(self):
        cand = {"sha": "a" * 40, "ct": 100, "subject": "x"}
        later = {"sha": "b" * 40, "ct": 200, "msg": "Revert x\n\nThis reverts commit " + "a" * 40 + "."}
        self.assertFalse(M.is_clean(cand, [later], 1000, lambda s: [], 5000))

    def test_is_clean_rejects_a_later_fix_that_names_the_pr(self):
        cand = {"sha": "a" * 40, "ct": 100, "subject": "add thing (#42)"}
        later = {"sha": "b" * 40, "ct": 200, "msg": "fix crash from #42"}
        self.assertFalse(M.is_clean(cand, [later], 1000, lambda s: [], 5000))

    def test_is_clean_ignores_a_fix_outside_the_window_or_on_other_files(self):
        cand = {"sha": "a" * 40, "ct": 100, "subject": "add thing"}
        outside = {"sha": "b" * 40, "ct": 5000, "msg": "fix everything"}
        other = {"sha": "c" * 40, "ct": 200, "msg": "fix unrelated"}
        files = {"a" * 40: ["x.py"], "c" * 40: ["y.py"]}
        self.assertTrue(M.is_clean(cand, [outside, other], 1000, lambda s: files[s], 9000))

    def test_rerun_is_idempotent(self):
        _, ex = self.controls([bug("a", buggy=self.sha["bug_a"])])
        p = cli("controls", "--keys", self.keys, "--ref", "main", "--write")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(len(json.loads(self.keys.read_text())["examples"]), len(ex))


if __name__ == "__main__":
    unittest.main()
