"""ccgm-verify-criteria run: the only receipt writer."""
import json
import unittest

from helpers import KitCase, UNIT, sha256_file, schema_accepts, load_schema, validate


class RunTests(KitCase):
    def receipt_of(self):
        return json.loads((self.run_dir() / "receipt.json").read_text())

    def test_green_run_writes_a_passing_receipt(self):
        rc = self.full_green()
        self.assertEqual([c["result"] for c in rc["criteria"]], ["pass", "pass"])
        self.assertEqual([c["id"] for c in rc["criteria"]], ["AC-1", "NC-1"])
        self.assertEqual(rc["unit"], UNIT)
        self.assertEqual(rc["base_sha"], self.base)
        self.assertEqual(rc["head_sha"], self.head)
        self.assertEqual(rc["spec_sha256"], sha256_file(self.spec))
        self.assertEqual(rc["protected_paths_diff"], [])

    def test_receipt_matches_the_schema(self):
        rc = self.full_green()
        validate(rc, load_schema("receipt.schema.json"))

    def test_records_exit_start_time_and_output_hash(self):
        rc = self.full_green()
        self.assertEqual(len(rc["commands"]), 2)
        for i, cmd in enumerate(rc["commands"]):
            self.assertIn("tests/acceptance/", cmd["cmd"])
            self.assertEqual(cmd["exit"], 0)
            self.assertRegex(cmd["started"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
            self.assertTrue(cmd["runner"])
            log = self.run_dir() / "logs" / f"{i}.log"
            self.assertTrue(log.is_file(), f"missing {log}")
            self.assertEqual(cmd["stdout_sha256"], sha256_file(log))

    def test_output_hash_covers_what_the_command_printed(self):
        spec = self.good_spec()
        spec["criteria"][0]["verify"]["cmd"] = "echo hello-from-verify"
        self.make_repo(spec)
        self.launch()
        self.build_impl()
        self.criteria("run", self.spec)
        log = (self.run_dir() / "logs" / "0.log").read_text()
        self.assertIn("hello-from-verify", log)

    def test_failing_criterion_is_fail_and_exit_nonzero(self):
        self.make_repo()
        self.launch()
        self.write("impl.txt", "feature\n")  # AC-1 passes, NC-1 (guard.txt) fails
        self.commit("half done")
        r = self.criteria("run", self.spec)
        self.assertNotEqual(r.rc, 0, r.text)
        got = {c["id"]: c["result"] for c in self.receipt_of()["criteria"]}
        self.assertEqual(got, {"AC-1": "pass", "NC-1": "fail"})

    def test_expect_exit_nonzero_is_honored(self):
        spec = self.good_spec()
        spec["criteria"][0]["verify"] = {"cmd": "exit 3", "expect_exit": 3}
        self.make_repo(spec)
        self.launch()
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual(self.receipt_of()["criteria"][0]["result"], "pass")

    def test_missing_command_is_incomplete_never_pass(self):
        spec = self.good_spec()
        spec["criteria"][0]["verify"] = {"cmd": "ccgm-no-such-command-xyz", "expect_exit": 0}
        spec["criteria"].append({"id": "AC-3", "text": "missing but expects 127",
                                 "verify": {"cmd": "ccgm-no-such-command-xyz", "expect_exit": 127}})
        self.make_repo(spec)
        self.launch()
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertNotEqual(r.rc, 0, r.text)
        got = {c["id"]: c["result"] for c in self.receipt_of()["criteria"]}
        self.assertEqual(got["AC-1"], "incomplete")
        self.assertEqual(got["AC-3"], "incomplete")
        self.assertEqual(got["NC-1"], "pass")

    def test_timed_out_command_is_incomplete_never_pass(self):
        spec = self.good_spec()
        spec["criteria"][0]["verify"] = {"cmd": "sleep 30", "expect_exit": 0}
        self.make_repo(spec)
        self.launch()
        self.build_impl()
        r = self.criteria("run", self.spec, "--timeout", "1", timeout=25)
        self.assertNotEqual(r.rc, 0, r.text)
        got = {c["id"]: c["result"] for c in self.receipt_of()["criteria"]}
        self.assertEqual(got["AC-1"], "incomplete")

    def test_judge_criterion_without_verdict_is_incomplete(self):
        spec = self.good_spec()
        spec["criteria"].append(
            {"id": "J-1", "text": "Looks consistent", "kind": "judge", "rubric": "rubrics/a.md"})
        self.make_repo(spec)
        self.launch()
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertNotEqual(r.rc, 0, r.text)
        got = {c["id"]: c["result"] for c in self.receipt_of()["criteria"]}
        self.assertEqual(got["J-1"], "incomplete")

    def test_run_requires_a_launch_record(self):
        self.make_repo()
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertFalse((self.run_dir() / "receipt.json").exists())

    def test_edited_spec_after_launch_is_recorded_with_its_new_hash(self):
        self.make_repo()
        launched = sha256_file(self.spec)
        self.launch()
        spec = self.good_spec()
        spec["criteria"][0]["verify"]["cmd"] = "true"
        self.spec.write_text(json.dumps(spec))
        self.build_impl()
        self.criteria("run", self.spec)
        rc = self.receipt_of()
        self.assertEqual(rc["spec_sha256"], sha256_file(self.spec))
        self.assertNotEqual(rc["spec_sha256"], launched)

    def test_protected_path_edit_is_listed_in_the_receipt(self):
        self.make_repo()
        self.launch()
        self.write("tests/acceptance/test_ac1.sh", "exit 0\n")
        self.build_impl()
        self.criteria("run", self.spec)
        self.assertEqual(self.receipt_of()["protected_paths_diff"],
                         ["tests/acceptance/test_ac1.sh"])

    def test_only_run_writes_receipts(self):
        self.make_repo()
        self.launch()
        self.criteria("lint", self.spec)
        self.criteria("red-proof", self.spec, "--base", self.base)
        self.criteria("baseline", "--check", "a=exit 0", "--write-baseline")
        self.build_impl()
        self.receipt_cli("--unit", UNIT)
        self.assertFalse((self.run_dir() / "receipt.json").exists())
        self.criteria("run", self.spec)
        self.assertTrue((self.run_dir() / "receipt.json").is_file())


class WeakeningGuardTests(KitCase):
    def setUp(self):
        super().setUp()
        self.make_repo()
        self.launch()

    def assertWeakened(self):
        r = self.criteria("run", self.spec)
        self.assertNotEqual(r.rc, 0, r.text)
        rc = json.loads((self.run_dir() / "receipt.json").read_text())
        self.assertNotIn("pass", [c["result"] for c in rc["criteria"]])
        self.assertNotEqual(self.receipt_cli("--unit", UNIT).rc, 0)

    def test_added_skip_fails(self):
        self.write("tests/unit/test_old.py",
                   "import unittest\n\n@unittest.skip('later')\ndef test_x():\n    pass\n")
        self.commit("add skipped test")
        self.build_impl()
        self.assertWeakened()

    def test_added_only_fails(self):
        self.write("tests/unit/old.test.js", "it.only('x', () => {})\n")
        self.build_impl()
        self.assertWeakened()

    def test_added_xfail_fails(self):
        self.write("tests/unit/test_new.py", "import pytest\n\n@pytest.mark.xfail\ndef test_y():\n    assert False\n")
        self.build_impl()
        self.assertWeakened()

    def test_deleted_test_file_fails(self):
        self.git("rm", "-q", "tests/unit/test_old.sh")
        self.build_impl()
        self.assertWeakened()

    def test_adding_a_plain_test_is_fine(self):
        self.write("tests/unit/test_new.sh", "exit 0\n")
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)


if __name__ == "__main__":
    unittest.main()
