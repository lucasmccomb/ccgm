"""Paths git would C-quote (non-ASCII, spaces, tabs) cannot slip past the guards."""
import json
import unittest

from helpers import KitCase, UNIT

ODD_TEST = "tests/unit/test_tést case.sh"


class QuotedPathTests(KitCase):
    def setUp(self):
        super().setUp()
        self.make_repo()
        self.write(ODD_TEST, "exit 0\n")
        self.base = self.commit("test author adds an oddly named test")
        self.launch()

    def check(self):
        r = self.receipt_cli("--unit", UNIT, "--base", self.base,
                             "--spec", f"specs/{UNIT}.json", "--json")
        return r, r.json()

    def assert_rejected_for(self, reason):
        r, d = self.check()
        self.assertEqual(r.rc, 1, r.text)
        self.assertTrue(any(reason in p for p in d["problems"]), (reason, d))

    def results(self):
        rc = json.loads((self.run_dir() / "receipt.json").read_text())
        return [c["result"] for c in rc["criteria"]], rc

    def test_deleting_a_quoted_test_file_fails_run_and_check(self):
        self.git("rm", "-q", ODD_TEST)
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertNotEqual(r.rc, 0, r.text)
        results, rc = self.results()
        self.assertNotIn("pass", results)
        self.assertIn(ODD_TEST, json.dumps(rc["weakening"], ensure_ascii=False))
        self.assert_rejected_for(f"deleted test file: {ODD_TEST}")

    def test_skip_added_to_a_quoted_test_file_fails(self):
        self.write("tests/unit/test_ünï code.py", "import pytest\n\n@pytest.mark.skip\ndef test_z():\n    pass\n")
        self.build_impl()
        self.assertNotEqual(self.criteria("run", self.spec).rc, 0)
        self.assertNotIn("pass", self.results()[0])
        self.assert_rejected_for("added test-weakening marker in tests/unit/test_ünï code.py")

    def test_skip_added_to_a_test_file_with_quotes_in_its_name_fails(self):
        odd = "tests/unit/test_\"q'\u00e9.py"
        self.write(odd, "def test_q():\n    pass\n")
        self.base = self.commit("quoted test file")
        import shutil
        shutil.rmtree(self.run_dir())
        self.launch()
        self.write(odd, "import pytest\n\n@pytest.mark.skip\ndef test_q():\n    pass\n")
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertTrue(any(odd in w for w in self.results()[1]["weakening"]), r.text)
        self.assert_rejected_for(f"added test-weakening marker in {odd}")

    def test_editing_a_quoted_protected_path_is_caught(self):
        odd = "tests/acceptance/tést one.sh"
        self.write(odd, "exit 1\n")
        self.base = self.commit("more acceptance")
        # Relaunch from this base so the odd file is in the base tree.
        import shutil
        shutil.rmtree(self.run_dir())
        self.launch()
        self.write(odd, "exit 0\n")
        self.build_impl()
        self.criteria("run", self.spec)
        rc = json.loads((self.run_dir() / "receipt.json").read_text())
        self.assertEqual(rc["protected_paths_diff"], [odd])
        self.assert_rejected_for(f"protected path changed since launch: {odd}")

    def test_untouched_quoted_test_file_does_not_block(self):
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)
        r, d = self.check()
        self.assertEqual(r.rc, 0, r.text)


if __name__ == "__main__":
    unittest.main()
