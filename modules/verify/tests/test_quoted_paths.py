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
        self.assertNotEqual(self.receipt_cli("--unit", UNIT).rc, 0)

    def test_skip_added_to_a_quoted_test_file_fails(self):
        self.write("tests/unit/test_ünï code.py", "import pytest\n\n@pytest.mark.skip\ndef test_z():\n    pass\n")
        self.build_impl()
        self.assertNotEqual(self.criteria("run", self.spec).rc, 0)
        self.assertNotIn("pass", self.results()[0])
        self.assertNotEqual(self.receipt_cli("--unit", UNIT).rc, 0)

    def test_editing_a_quoted_protected_path_is_caught(self):
        odd = "tests/acceptance/tést one.sh"
        self.write(odd, "exit 1\n")
        self.commit("more acceptance")
        # Relaunch from this base so the odd file is in the base tree.
        import shutil
        shutil.rmtree(self.run_dir())
        self.launch()
        self.write(odd, "exit 0\n")
        self.build_impl()
        self.criteria("run", self.spec)
        rc = json.loads((self.run_dir() / "receipt.json").read_text())
        self.assertEqual(rc["protected_paths_diff"], [odd])
        self.assertNotEqual(self.receipt_cli("--unit", UNIT).rc, 0)

    def test_untouched_quoted_test_file_does_not_block(self):
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual(self.receipt_cli("--unit", UNIT).rc, 0)


if __name__ == "__main__":
    unittest.main()
