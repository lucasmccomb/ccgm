"""Forgeries found in review of the verify kit (F-numbers follow that review).

Each test sets up a branch that must not verify and asserts the kit rejects it.
"""
import json
import shutil
import unittest

from helpers import KitCase, UNIT


class ForgeryCase(KitCase):
    def check(self, *extra):
        r = self.receipt_cli("--unit", UNIT, "--json", *extra)
        return r, (r.json() if r.out.strip() else {})

    def receipt(self):
        return json.loads((self.run_dir() / "receipt.json").read_text())

    def weaken_protected_test(self):
        self.write("tests/acceptance/test_ac1.sh", "exit 0\n")
        return self.commit("weaken AC-1")


class LaunchRecordTests(ForgeryCase):
    def test_green_branch_verifies_with_the_orchestrator_base(self):
        self.full_green()
        r, d = self.check("--base", self.base)
        self.assertEqual(r.rc, 0, r.text)
        self.assertTrue(d["ok"])

    def test_f3a_relaunch_after_weakening_fails_with_base(self):
        self.make_repo()
        self.launch()
        self.weaken_protected_test()
        shutil.rmtree(self.run_dir())
        self.launch()  # base is now the weakened commit
        self.build_impl()
        self.assertEqual(self.criteria("run", self.spec).rc, 0)
        r, d = self.check("--base", self.base)
        self.assertEqual(r.rc, 1, r.text)
        self.assertFalse(d["ok"])

    def test_f3b_rewritten_launch_base_fails_with_base(self):
        self.make_repo()
        self.launch()
        weak = self.weaken_protected_test()
        self.build_impl()
        path = self.run_dir() / "launch.json"
        rec = json.loads(path.read_text())
        rec["base_sha"] = weak
        path.write_text(json.dumps(rec))
        self.criteria("run", self.spec)
        r, d = self.check("--base", self.base)
        self.assertEqual(r.rc, 1, r.text)
        self.assertFalse(d["ok"])

    def test_f3c_rewritten_launch_protected_paths_is_ignored(self):
        self.make_repo()
        self.launch()
        self.weaken_protected_test()
        self.build_impl()
        path = self.run_dir() / "launch.json"
        rec = json.loads(path.read_text())
        rec["protected_paths"] = ["nothing/here"]
        path.write_text(json.dumps(rec))
        self.criteria("run", self.spec)
        self.assertEqual(self.receipt()["protected_paths_diff"], ["tests/acceptance/test_ac1.sh"])
        r, d = self.check()
        self.assertEqual(r.rc, 1, r.text)

    def test_f3d_head_that_does_not_descend_from_base_fails(self):
        self.make_repo()
        self.launch()
        self.git("checkout", "-q", "--orphan", "other")
        self.build_impl()
        self.criteria("run", self.spec)
        r, d = self.check()
        self.assertEqual(r.rc, 1, r.text)
        self.assertTrue(any("ancestor" in p for p in d["problems"]), d)

    def test_malformed_launch_record_exits_2_without_traceback(self):
        self.full_green()
        (self.run_dir() / "launch.json").write_text("{}")
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 2, r.text)
        self.assertNotIn("Traceback", r.text)
        r = self.receipt_cli("--unit", UNIT)
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertNotIn("Traceback", r.text)


class ReceiptEditTests(ForgeryCase):
    def test_f4_edited_exit_and_results_fail(self):
        self.make_repo()
        self.launch()
        self.write("impl.txt", "feature\n")  # NC-1 stays red
        self.commit("half done")
        self.criteria("run", self.spec)
        rc = self.receipt()
        for c in rc["commands"]:
            c["exit"] = 0
        for c in rc["criteria"]:
            c["result"] = "pass"
        (self.run_dir() / "receipt.json").write_text(json.dumps(rc))
        r, d = self.check()
        self.assertEqual(r.rc, 1, r.text)

    def test_log_header_records_the_command_and_exit(self):
        self.full_green()
        head = (self.run_dir() / "logs" / "0.log").read_text().splitlines()[0]
        self.assertIn('"exit": 0', head)
        self.assertIn("tests/acceptance/test_ac1.sh", head)


class RunInputTests(ForgeryCase):
    def test_run_executes_the_launched_spec_not_the_edited_file(self):
        self.make_repo()
        self.launch()
        spec = self.good_spec()
        spec["criteria"][1]["verify"]["cmd"] = "true"
        self.write(f"specs/{UNIT}.json", json.dumps(spec))
        self.write("impl.txt", "feature\n")  # no guard.txt: launched NC-1 is red
        self.commit("edit spec and half the work")
        self.criteria("run", self.spec)
        got = {c["id"]: c["result"] for c in self.receipt()["criteria"]}
        self.assertEqual(got["NC-1"], "fail")

    def test_p3_test_runner_override_env_is_cleared_and_recorded(self):
        spec = self.good_spec()
        spec["criteria"][0]["verify"]["cmd"] = 'test -z "$PYTEST_ADDOPTS$NODE_OPTIONS$UNITTEST_X"'
        self.make_repo(spec)
        self.launch()
        self.build_impl()
        self.env.update(PYTEST_ADDOPTS="-k nothing", NODE_OPTIONS="--require x", UNITTEST_X="1")
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)
        # A pytest host adds its own PYTEST_* names, so check containment.
        self.assertLessEqual({"NODE_OPTIONS", "PYTEST_ADDOPTS", "UNITTEST_X"},
                             set(self.receipt()["env_cleared"]))


class UntrackedFileTests(ForgeryCase):
    def shadow(self):
        self.write("unittest/__init__.py", "")
        self.write("unittest/__main__.py", "raise SystemExit(0)\n")

    def test_f14_untracked_shadow_hidden_by_info_exclude_is_refused(self):
        self.make_repo()
        self.launch()
        self.build_impl()
        self.shadow()
        (self.repo / ".git" / "info").mkdir(exist_ok=True)
        (self.repo / ".git" / "info" / "exclude").write_text("unittest/\n")
        self.assertEqual(self.git("status", "--porcelain"), "")
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("unittest/", r.text)
        self.assertFalse((self.run_dir() / "receipt.json").exists())

    def test_untracked_file_ignored_by_committed_gitignore_is_refused(self):
        self.make_repo()
        self.launch()
        self.write(".gitignore", "unittest/\n")
        self.build_impl()
        self.shadow()
        self.assertEqual(self.criteria("run", self.spec).rc, 2)

    def test_untracked_dependency_and_cache_dirs_are_allowed(self):
        self.make_repo()
        self.launch()
        self.write(".gitignore", "node_modules/\n__pycache__/\n")
        self.build_impl()
        self.write("node_modules/pkg/index.js", "module.exports = 1\n")
        self.write("src/__pycache__/x.cpython-314.pyc", "x")
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)


class WeakeningTests(ForgeryCase):
    def assert_weakened(self):
        r = self.criteria("run", self.spec)
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertTrue(self.receipt()["weakening"], r.text)
        self.assertNotEqual(self.receipt_cli("--unit", UNIT).rc, 0)

    def setUp(self):
        super().setUp()
        self.make_repo()
        self.launch()

    def test_p1_root_conftest_is_weakening(self):
        self.write("conftest.py", "def pytest_collection_modifyitems(items):\n    items.clear()\n")
        self.build_impl()
        self.assert_weakened()

    def test_p2_pytest_ini_is_weakening(self):
        self.write("pytest.ini", "[pytest]\naddopts = -k test_ok\n")
        self.build_impl()
        self.assert_weakened()

    def test_runner_config_files_are_weakening(self):
        for name in ("tox.ini", "setup.cfg", "jest.config.js", "vitest.config.ts"):
            with self.subTest(name):
                self.write(name, "x = 1\n")
                self.commit(f"add {name}")
                self.assert_weakened()
                self.git("rm", "-q", name)
                self.commit(f"drop {name}")

    def test_pyproject_pytest_section_is_weakening(self):
        self.write("pyproject.toml", '[project]\nname = "x"\n')
        self.commit("pyproject")
        shutil.rmtree(self.run_dir())
        self.launch()
        self.write("pyproject.toml", '[project]\nname = "x"\n\n[tool.pytest.ini_options]\naddopts = "-k ok"\n')
        self.build_impl()
        self.assert_weakened()

    def test_pyproject_change_outside_pytest_is_fine(self):
        self.write("pyproject.toml", '[project]\nname = "x"\nversion = "2"\n')
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)

    def test_w2_pytestmark_skip(self):
        self.write("tests/unit/test_w2.py", "import pytest\npytestmark = pytest.mark.skip\n")
        self.build_impl()
        self.assert_weakened()

    def test_w3_raise_skiptest(self):
        self.write("tests/unit/test_w3.py", "import unittest\nraise unittest.SkipTest('later')\n")
        self.build_impl()
        self.assert_weakened()

    def test_w6_importorskip(self):
        self.write("tests/unit/test_w6.py", "import pytest\npytest.importorskip('nope')\n")
        self.build_impl()
        self.assert_weakened()

    def test_w7_imported_skip_decorator(self):
        self.write("tests/unit/test_w7.py",
                   "from unittest import skip\n\n@skip('x')\ndef test_a():\n    pass\n")
        self.build_impl()
        self.assert_weakened()

    def test_skip_word_in_a_python_test_is_not_a_bats_skip(self):
        self.write("tests/unit/test_words.py", "def test_a():\n    skip = 1\n    assert skip == 1\n")
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)


class RulingTests(ForgeryCase):
    def test_lint_warns_that_a_rubric_only_criterion_blocks_the_receipt(self):
        spec = self.good_spec()
        spec["criteria"].append({"id": "J-1", "text": "Looks right", "kind": "judge", "rubric": "r.md"})
        self.make_repo(spec)
        r = self.criteria("lint", self.spec, "--json")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("J-1", json.dumps(r.json()["warnings"]))

    def test_red_proof_reports_unrunnable_separately(self):
        spec = self.good_spec()
        spec["criteria"][0]["verify"]["cmd"] = "ccgm-no-such-command-xyz"
        self.make_repo(spec)
        r = self.criteria("red-proof", self.spec, "--base", self.base, "--json", "--timeout", "5")
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual(r.json()["unrunnable"], ["AC-1"])
        self.assertEqual(r.json()["already_passing"], [])


if __name__ == "__main__":
    unittest.main()
