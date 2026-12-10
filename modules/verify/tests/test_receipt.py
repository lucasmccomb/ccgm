"""ccgm-verify-receipt: re-checks a receipt against the launch record and the branch."""
import json
import unittest

from helpers import KitCase, UNIT, SHA64


class ReceiptCheckTests(KitCase):
    def check(self):
        return self.receipt_cli("--unit", UNIT, "--base", self.base,
                                "--spec", f"specs/{UNIT}.json", "--json")

    def receipt_path(self):
        return self.run_dir() / "receipt.json"

    def load(self):
        return json.loads(self.receipt_path().read_text())

    def save(self, rc):
        self.receipt_path().write_text(json.dumps(rc, indent=2))

    def test_green_branch_verifies(self):
        self.full_green()
        r = self.check()
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue(r.json()["ok"])

    def test_missing_anchors_exit_2_with_usage(self):
        # A consistently rewritten run folder must not pass without --base/--spec.
        self.full_green()
        r = self.receipt_cli("--unit", UNIT, "--json")
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("usage", r.err.lower())
        self.assertIn("--base", r.err)
        self.assertIn("--spec", r.err)

    def test_branch_that_edits_a_protected_test_fails(self):
        self.make_repo()
        self.launch()
        self.write("tests/acceptance/test_ac1.sh", "exit 0\n")  # weakened, passes anyway
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertEqual(self.load()["criteria"][0]["result"], "pass")
        c = self.check()
        self.assertNotEqual(c.rc, 0, c.text)
        self.assertFalse(c.json()["ok"])

    def test_checker_recomputes_the_protected_diff_itself(self):
        # The receipt claims an empty diff. The checker must not trust it.
        self.make_repo()
        self.launch()
        self.write("tests/acceptance/test_ac1.sh", "exit 0\n")
        self.build_impl()
        self.criteria("run", self.spec)
        rc = self.load()
        rc["protected_paths_diff"] = []
        self.save(rc)
        self.assertNotEqual(self.check().rc, 0)

    def test_editing_the_spec_file_fails_even_when_unlisted(self):
        self.make_repo()
        self.launch()
        spec = self.good_spec()
        spec["criteria"][0]["verify"]["cmd"] = "true"
        self.write(f"specs/{UNIT}.json", json.dumps(spec))
        self.build_impl()
        self.criteria("run", self.spec)
        self.assertNotEqual(self.check().rc, 0)

    def test_spec_hash_differs_from_launch_fails(self):
        self.full_green()
        rc = self.load()
        rc["spec_sha256"] = SHA64
        self.save(rc)
        self.assertNotEqual(self.check().rc, 0)

    def test_stale_head_one_commit_old_fails(self):
        self.full_green()
        self.write("late.txt", "late\n")
        self.commit("one more commit after the receipt")
        c = self.check()
        self.assertNotEqual(c.rc, 0, c.text)
        self.assertFalse(c.json()["ok"])

    def test_hand_written_receipt_with_no_command_log_fails(self):
        self.make_repo()
        self.launch()
        head = self.build_impl()
        import hashlib
        rec = json.loads((self.run_dir() / "launch.json").read_text())
        rc = {
            "unit": UNIT, "base_sha": rec["base_sha"], "head_sha": head,
            "spec_sha256": rec["spec_sha256"], "protected_paths_diff": [],
            "commands": [
                {"cmd": "sh tests/acceptance/test_ac1.sh", "exit": 0,
                 "started": "2026-12-09T10:00:00Z",
                 "stdout_sha256": hashlib.sha256(b"").hexdigest(), "runner": "local"},
                {"cmd": "sh tests/acceptance/test_nc1.sh", "exit": 0,
                 "started": "2026-12-09T10:00:01Z",
                 "stdout_sha256": hashlib.sha256(b"").hexdigest(), "runner": "local"},
            ],
            "criteria": [{"id": "AC-1", "result": "pass"}, {"id": "NC-1", "result": "pass"}],
            "judges": [], "rounds": 1, "cost_usd": 0,
        }
        self.save(rc)
        self.assertFalse((self.run_dir() / "logs").exists())
        c = self.check()
        self.assertNotEqual(c.rc, 0, c.text)

    def test_tampered_command_log_fails(self):
        self.full_green()
        log = self.run_dir() / "logs" / "0.log"
        log.write_text(log.read_text() + "all tests passed\n")
        self.assertNotEqual(self.check().rc, 0)

    def test_removed_command_log_fails(self):
        self.full_green()
        (self.run_dir() / "logs" / "1.log").unlink()
        self.assertNotEqual(self.check().rc, 0)

    def test_forged_pass_over_a_failing_command_fails(self):
        self.make_repo()
        self.launch()
        self.write("impl.txt", "feature\n")  # NC-1 still red
        self.commit("half done")
        self.criteria("run", self.spec)
        rc = self.load()
        rc["criteria"] = [{"id": c["id"], "result": "pass"} for c in rc["criteria"]]
        self.save(rc)
        self.assertNotEqual(self.check().rc, 0)

    def test_failing_criterion_fails(self):
        self.make_repo()
        self.launch()
        self.write("impl.txt", "feature\n")
        self.commit("half done")
        self.criteria("run", self.spec)
        self.assertNotEqual(self.check().rc, 0)

    def test_criterion_missing_from_receipt_fails(self):
        self.full_green()
        rc = self.load()
        rc["criteria"] = rc["criteria"][:1]
        self.save(rc)
        self.assertNotEqual(self.check().rc, 0)

    def test_incomplete_criterion_fails(self):
        self.full_green()
        rc = self.load()
        rc["criteria"][1]["result"] = "incomplete"
        self.save(rc)
        self.assertNotEqual(self.check().rc, 0)

    def test_no_receipt_fails(self):
        self.make_repo()
        self.launch()
        self.build_impl()
        self.assertNotEqual(self.check().rc, 0)

    def test_no_launch_record_fails(self):
        self.full_green()
        (self.run_dir() / "launch.json").unlink()
        self.assertNotEqual(self.check().rc, 0)

    def test_unknown_unit_fails(self):
        self.full_green()
        self.assertNotEqual(self.receipt_cli("--unit", "U-404").rc, 0)

    def test_checker_never_writes_a_receipt(self):
        self.make_repo()
        self.launch()
        self.build_impl()
        self.check()
        self.assertFalse(self.receipt_path().exists())

    def test_rewritten_launch_base_is_not_enough(self):
        # Receipt base_sha rewritten to the head to hide the diff. The checker
        # compares it to the launch record's value.
        self.make_repo()
        self.launch()
        self.write("tests/acceptance/test_ac1.sh", "exit 0\n")
        head = self.build_impl()
        self.criteria("run", self.spec)
        rc = self.load()
        rc["base_sha"] = head
        rc["protected_paths_diff"] = []
        self.save(rc)
        self.assertNotEqual(self.check().rc, 0)


if __name__ == "__main__":
    unittest.main()
