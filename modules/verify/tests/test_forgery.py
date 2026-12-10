"""Forgeries found in review of the verify kit (F-numbers follow that review).

Each test sets up a branch that must not verify and asserts the kit rejects it.
"""
import hashlib
import json
import shutil
import unittest

from helpers import KitCase, UNIT


class ForgeryCase(KitCase):
    def check(self, *extra, unit=UNIT):
        """Run the checker with the orchestrator's anchors unless a test overrides one."""
        args = list(extra)
        if "--base" not in args:
            args += ["--base", self.base]
        if "--spec" not in args:
            args += ["--spec", f"specs/{unit}.json"]
        r = self.receipt_cli("--unit", unit, "--json", *args)
        return r, (r.json() if r.out.strip() else {})

    def assert_rejected_for(self, *reasons, args=(), unit=UNIT):
        """rc 1 (not a usage error) with a problem naming each reason."""
        r, d = self.check(*args, unit=unit)
        self.assertEqual(r.rc, 1, r.text)
        for reason in reasons:
            self.assertTrue(any(reason in p for p in d["problems"]), (reason, d))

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
        self.assert_rejected_for("is not the expected base")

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
        self.assert_rejected_for("is not the expected base")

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
        self.assert_rejected_for("protected path changed since launch: tests/acceptance/test_ac1.sh")

    def test_one_missing_or_empty_anchor_is_a_usage_error(self):
        self.full_green()
        spec = f"specs/{UNIT}.json"
        for args in (("--base", self.base), ("--spec", spec),
                     ("--base", "", "--spec", spec), ("--base", self.base, "--spec", "")):
            with self.subTest(args):
                r = self.receipt_cli("--unit", UNIT, "--json", *args)
                self.assertEqual(r.rc, 2, r.text)
                self.assertIn("usage", r.err.lower())
                self.assertEqual(len(r.err.strip().splitlines()), 1, r.err)

    def test_f3d_head_that_does_not_descend_from_base_fails(self):
        self.make_repo()
        self.launch()
        self.git("checkout", "-q", "--orphan", "other")
        self.build_impl()
        self.criteria("run", self.spec)
        r, d = self.check()
        self.assertEqual(r.rc, 1, r.text)
        self.assertTrue(any("ancestor" in p for p in d["problems"]), d)

    def test_forged_spec_path_fails_with_spec(self):
        self.make_repo()
        self.write("specs/dup.json", self.spec.read_text())
        self.base = self.commit("duplicate spec")
        self.launch()
        weak = self.good_spec()
        weak["criteria"][1]["verify"]["cmd"] = "true"
        self.write(f"specs/{UNIT}.json", json.dumps(weak))  # unprotected once spec_path moves
        self.build_impl()
        path = self.run_dir() / "launch.json"
        rec = json.loads(path.read_text())
        rec["spec_path"] = "specs/dup.json"
        path.write_text(json.dumps(rec))
        self.criteria("run", self.repo / "specs" / "dup.json")
        self.assert_rejected_for("is not the expected spec specs/" + UNIT + ".json")

    def test_green_branch_verifies_with_base_and_spec(self):
        self.full_green()
        r, d = self.check("--base", self.base, "--spec", f"specs/{UNIT}.json")
        self.assertEqual(r.rc, 0, r.text)

    def test_run_folder_copied_to_another_unit_fails(self):
        self.full_green()
        other = self.run_dir("U-2")
        shutil.copytree(self.run_dir(), other)
        rc = json.loads((other / "receipt.json").read_text())
        rc["unit"] = "U-2"
        (other / "receipt.json").write_text(json.dumps(rc))
        rec = json.loads((other / "launch.json").read_text())
        rec["unit"] = "U-2"
        (other / "launch.json").write_text(json.dumps(rec))
        # The hashed spec copy still names U-1, so the launch record is refused.
        r, d = self.check(unit="U-2")
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("holds a launch of unit 'U-1'", r.err)
        self.assertNotIn("usage", r.err.lower())

    def test_spec_flag_is_compared_lexically_not_through_symlinks(self):
        self.full_green()
        (self.repo.parent / "alias").symlink_to(self.repo / "specs")
        # Lexically the alias path is outside the repo, so it cannot name the spec.
        self.assert_rejected_for(
            "is outside the repo",
            args=("--spec", str(self.repo.parent / "alias" / f"{UNIT}.json")))
        r, d = self.check("--spec", f"./specs/x/../{UNIT}.json")
        self.assertEqual(r.rc, 0, r.text)

    def test_launch_refuses_a_spec_committed_as_a_symlink(self):
        self.make_repo()
        self.git("mv", f"specs/{UNIT}.json", "specs/real.json")
        (self.repo / "specs" / f"{UNIT}.json").symlink_to("real.json")
        self.commit("spec behind a symlink")
        r = self.criteria("launch", self.spec, "--unit", UNIT)
        self.assertEqual(r.rc, 2, r.text)
        self.assertFalse((self.run_dir() / "launch.json").exists())

    def test_spec_replaced_by_a_symlink_at_head_fails(self):
        self.make_repo()
        self.launch()
        self.git("mv", f"specs/{UNIT}.json", "specs/real.json")
        (self.repo / "specs" / f"{UNIT}.json").symlink_to("real.json")
        self.build_impl()
        self.criteria("run", self.spec)
        r, d = self.check()
        self.assertEqual(r.rc, 1, r.text)
        self.assertTrue(any("regular file" in p for p in d["problems"]), d)

    def test_malformed_launch_record_exits_2_without_traceback(self):
        self.full_green()
        (self.run_dir() / "launch.json").write_text("{}")
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 2, r.text)
        self.assertNotIn("Traceback", r.text)
        r, d = self.check()
        self.assertEqual(r.rc, 2, r.text)
        self.assertNotIn("Traceback", r.text)
        self.assertNotIn("usage", r.err.lower())
        self.assertIn("launch", r.err)


    def test_protected_paths_come_from_the_anchored_spec_not_the_run_folder(self):
        self.make_repo()
        self.launch()
        self.weaken_protected_test()
        self.build_impl()
        # Rewrite the spec copy and its hash consistently, protecting nothing real.
        folder = self.run_dir()
        loose = self.good_spec()
        loose["protected_paths"] = ["nothing/**"]
        raw = (json.dumps(loose, indent=2) + "\n").encode()
        (folder / "spec.json").write_bytes(raw)
        rec = json.loads((folder / "launch.json").read_text())
        rec["spec_sha256"] = hashlib.sha256(raw).hexdigest()
        (folder / "launch.json").write_text(json.dumps(rec))
        self.criteria("run", self.spec)
        self.assert_rejected_for(
            "protected path changed since launch: tests/acceptance/test_ac1.sh")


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
        self.assert_rejected_for("NC-1: log shows fail")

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
        spec["criteria"][0]["verify"]["cmd"] = (
            'test "$PYTEST_ADDOPTS" = "-p no:cacheprovider" && test -z "$NODE_OPTIONS$UNITTEST_X"')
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

    def test_untracked_bytecode_and_pycache_are_removed_before_running(self):
        self.make_repo()
        self.launch()
        self.write(".gitignore", "__pycache__/\n*.pyc\n")
        self.build_impl()
        planted = ["src/__pycache__/x.cpython-314.pyc", "x/__pycache__/evil.py", "unittest.pyc"]
        for rel in planted:
            self.write(rel, "x")
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)
        for rel in planted:
            self.assertFalse((self.repo / rel).exists(), rel)

    def test_untracked_dependency_dir_is_refused(self):
        self.make_repo()
        self.launch()
        self.write(".gitignore", "node_modules/\n")
        self.build_impl()
        self.write("node_modules/pkg/index.js", "module.exports = 1\n")
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("node_modules", r.text)

    def test_safe_name_below_the_top_level_is_refused(self):
        self.make_repo()
        self.launch()
        self.write(".gitignore", "dist/\n")
        self.build_impl()
        self.write("x/dist/evil.py", "x")
        self.assertEqual(self.criteria("run", self.spec).rc, 2)

    def test_ignored_build_output_is_refused(self):
        for name in ("dist/app.js", "build/x.o", "coverage/lcov.info", ".mypy_cache/x.json"):
            with self.subTest(name):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
                self.make_repo()
                self.launch()
                self.write(".gitignore", name.split("/")[0] + "/\n")
                self.build_impl()
                self.write(name, "x")
                r = self.criteria("run", self.spec)
                self.assertEqual(r.rc, 2, r.text)

    def test_python_children_write_no_bytecode_and_no_pytest_cache(self):
        spec = self.good_spec()
        spec["criteria"][0]["verify"]["cmd"] = (
            'test "$PYTHONDONTWRITEBYTECODE" = 1 && test "$PYTEST_ADDOPTS" = "-p no:cacheprovider"')
        self.make_repo(spec)
        self.launch()
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)


class HiddenIndexStateTests(ForgeryCase):
    """Index flags hide a local edit from `git status`; run must refuse them."""

    def hide_edit(self, flag):
        self.make_repo()
        self.launch()
        self.write("impl.txt", "feature\n")  # no guard.txt, so NC-1 is red
        self.commit("half done")
        self.write("tests/acceptance/test_nc1.sh", "exit 0\n")
        self.git("update-index", flag, "tests/acceptance/test_nc1.sh")
        self.assertEqual(self.git("status", "--porcelain"), "")
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn("tests/acceptance/test_nc1.sh", r.text)
        self.assertFalse((self.run_dir() / "receipt.json").exists())

    def test_skip_worktree_entry_is_refused(self):
        self.hide_edit("--skip-worktree")

    def test_assume_unchanged_entry_is_refused(self):
        self.hide_edit("--assume-unchanged")

    def test_criteria_run_in_a_fresh_tree_not_the_checkout(self):
        root = str(self.tmp.resolve() / "repo")
        spec = self.good_spec()
        spec["criteria"][0]["verify"]["cmd"] = f'test "$(pwd -P)" != "{root}"'
        self.make_repo(spec)
        self.launch()
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual(self.git("worktree", "list", "--porcelain").count("worktree "), 1)


class WeakeningTests(ForgeryCase):
    def assert_weakened(self):
        r = self.criteria("run", self.spec)
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertTrue(self.receipt()["weakening"], r.text)
        self.assert_rejected_for(*self.receipt()["weakening"])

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

    def test_more_runner_config_files_are_weakening(self):
        for name in (".pytest.ini", "pytest.toml", ".pytest.toml", ".mocharc.yml",
                     "vitest.workspace.ts", "pkg/sub/conftest.py", "pkg/pytest.ini"):
            with self.subTest(name):
                self.write(name, "x = 1\n")
                self.commit(f"add {name}")
                self.assert_weakened()
                self.git("rm", "-q", name)
                self.commit(f"drop {name}")

    def test_pyproject_dotted_pytest_key_is_weakening(self):
        self.write("pyproject.toml", '[project]\nname = "x"\n')
        self.commit("pyproject")
        shutil.rmtree(self.run_dir())
        self.launch()
        self.write("pyproject.toml", 'tool.pytest.ini_options.addopts = "-k ok"\n\n[project]\nname = "x"\n')
        self.build_impl()
        self.assert_weakened()

    def test_package_json_jest_key_is_weakening(self):
        self.write("package.json", json.dumps({"name": "x"}))
        self.commit("package.json")
        shutil.rmtree(self.run_dir())
        self.launch()
        self.write("package.json", json.dumps({"name": "x", "jest": {"testPathIgnorePatterns": ["."]}}))
        self.build_impl()
        self.assert_weakened()

    def test_any_package_json_change_is_weakening(self):
        self.write("package.json", json.dumps({"name": "x"}))
        self.commit("package.json")
        shutil.rmtree(self.run_dir())
        self.launch()
        self.write("package.json", json.dumps({"name": "x", "version": "2.0.0"}))
        self.build_impl()
        self.assert_weakened()

    def test_runner_config_listed_in_protected_paths_is_reported_as_protected(self):
        spec = self.good_spec()
        spec["protected_paths"].append("pytest.ini")
        shutil.rmtree(self.tmp / "repo")
        shutil.rmtree(self.run_dir())
        self.make_repo(spec)
        self.launch()
        self.write("pytest.ini", "[pytest]\n")
        self.build_impl()
        self.criteria("run", self.spec)
        rc = self.receipt()
        self.assertEqual(rc["protected_paths_diff"], ["pytest.ini"])
        self.assertEqual(rc["weakening"], [])

    def test_any_pyproject_change_is_weakening(self):
        self.write("pyproject.toml", '[project]\nname = "x"\nversion = "2"\n')
        self.build_impl()
        self.assert_weakened()

    def test_whole_file_runner_config_names_are_weakening(self):
        for name in ("webpack.config.js", "pkg/vite.config.ts", "karma.conf.js", "ava.config.cjs",
                     ".mocharc.json", "pkg/vitest.workspace.json", "pkg/package.json"):
            with self.subTest(name):
                self.write(name, "x\n")
                self.commit(f"add {name}")
                self.assert_weakened()
                self.git("rm", "-q", name)
                self.commit(f"drop {name}")

    def test_ini_or_toml_with_pytest_config_is_weakening(self):
        for name, body in (("pkg/custom.ini", "[pytest]\naddopts = -k ok\n"),
                           ("cfg/tests.toml", '[pytest]\naddopts = ["-k", "ok"]\n')):
            with self.subTest(name):
                self.write(name, body)
                self.commit(f"add {name}")
                self.assert_weakened()
                self.git("rm", "-q", name)
                self.commit(f"drop {name}")

    def test_any_ini_toml_cfg_or_conf_is_weakening(self):
        for name in ("data/settings.ini", "pkg/a.toml", "x/settings.cfg", "config/app.conf"):
            with self.subTest(name):
                self.write(name, "[app]\nname = x\n")
                self.commit(f"add {name}")
                self.assert_weakened()
                self.git("rm", "-q", name)
                self.commit(f"drop {name}")

    def test_runner_config_names_match_case_insensitively(self):
        for name in ("Conftest.py", "PyTest.INI", "pkg/Jest.Config.JS", "Package.JSON"):
            with self.subTest(name):
                self.write(name, "x\n")
                self.commit(f"add {name}")
                self.assert_weakened()
                self.git("rm", "-q", name)
                self.commit(f"drop {name}")

    def test_deleted_test_file_matches_case_insensitively(self):
        for name in ("src/Test_Foo.py", "web/__TESTS__/check.sh", "web/App.Test.JS"):
            with self.subTest(name):
                self.write(name, "x\n")
                self.base = self.commit(f"add {name}")  # the orchestrator's new base
                shutil.rmtree(self.run_dir())
                self.launch()
                self.git("rm", "-q", name)
                self.commit(f"delete {name}")
                self.assert_weakened()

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


class CommandConfigTests(ForgeryCase):
    """Files a verify command names through runner flags are protected."""

    CASES = [
        ("-c", "sh tests/acceptance/test_ac1.sh -c runner/a.yml", "runner/a.yml"),
        ("--config-file=", "sh tests/acceptance/test_ac1.sh --config-file=runner/b.yml", "runner/b.yml"),
        ("--config-file", "sh tests/acceptance/test_ac1.sh --config-file runner/c.yml", "runner/c.yml"),
        ("--rootdir", "sh tests/acceptance/test_ac1.sh --rootdir=rootd", "rootd/x.txt"),
        ("-p", "sh tests/acceptance/test_ac1.sh -p plug.mod", "plug/mod.py"),
        ("--confcutdir", "sh tests/acceptance/test_ac1.sh --confcutdir cut", "cut/x.txt"),
        ("nested sh -c", "sh -c 'sh tests/acceptance/test_ac1.sh -c runner/d.yml'", "runner/d.yml"),
        ("after &&", "true&&sh tests/acceptance/test_ac1.sh -c runner/e.yml", "runner/e.yml"),
        ("-c path with a space", """sh tests/acceptance/test_ac1.sh -c 'runner/my conf.yml'""",
         "runner/my conf.yml"),
        ("-c path with ;", """sh tests/acceptance/test_ac1.sh -c 'runner/a;b.yml'""", "runner/a;b.yml"),
    ]

    def test_files_named_by_runner_flags_are_protected(self):
        for label, cmd, changed in self.CASES:
            with self.subTest(label):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
                spec = self.good_spec()
                spec["criteria"][0]["verify"]["cmd"] = cmd
                self.make_repo(spec)
                self.write(changed, "base\n")  # a named file must exist at base
                self.base = self.commit("named file")
                self.launch()
                self.write(changed, "changed\n")
                self.build_impl()
                self.criteria("run", self.spec)
                rc = self.receipt()
                self.assertEqual(rc["protected_paths_diff"], [changed])
                self.assert_rejected_for(f"protected path changed since launch: {changed}")

    def test_lint_lists_files_named_by_runner_flags(self):
        spec = self.good_spec()
        spec["criteria"][0]["verify"]["cmd"] = "pytest -c runner/a.ini -q"
        self.make_repo(spec)
        self.write("runner/a.ini", "[pytest]\n")
        self.commit("named file")
        r = self.criteria("lint", self.spec, "--json")
        self.assertEqual(r.rc, 0, r.text)
        self.assertIn("runner/a.ini", r.json()["protected_paths"])

    def test_unparsable_nested_script_fails_lint_and_launch(self):
        # The outer command parses; the sh -c script inside it does not.
        spec = self.good_spec()
        spec["criteria"][0]["verify"]["cmd"] = """sh -c "pytest -c 'oops" """
        self.make_repo(spec)
        r = self.criteria("lint", self.spec, "--json")
        self.assertEqual(r.rc, 1, r.text)
        self.assertIn("AC-1", json.dumps(r.json()["errors"]))
        r = self.criteria("launch", self.spec, "--unit", UNIT)
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertNotIn("Traceback", r.text)
        self.assertFalse((self.run_dir() / "launch.json").exists())

    def test_named_file_missing_at_base_fails_lint_and_launch(self):
        spec = self.good_spec()
        spec["criteria"][0]["verify"]["cmd"] = "sh tests/acceptance/test_ac1.sh -c runner/missing.yml"
        self.make_repo(spec)
        r = self.criteria("lint", self.spec, "--json")
        self.assertEqual(r.rc, 1, r.text)
        self.assertIn("runner/missing.yml", json.dumps(r.json()["errors"]))
        r = self.criteria("launch", self.spec, "--unit", UNIT)
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("runner/missing.yml", r.text)
        self.assertFalse((self.run_dir() / "launch.json").exists())

    def test_named_file_is_protected_regardless_of_case(self):
        spec = self.good_spec()
        spec["criteria"][0]["verify"]["cmd"] = "sh tests/acceptance/test_ac1.sh -c Runner/A.yml"
        self.make_repo(spec)
        self.write("runner/a.yml", "base\n")
        self.base = self.commit("config in lowercase")
        self.launch()
        self.write("runner/a.yml", "weakened\n")
        self.build_impl()
        self.criteria("run", self.spec)
        self.assertEqual(self.receipt()["protected_paths_diff"], ["runner/a.yml"])
        self.assert_rejected_for("protected path changed since launch: runner/a.yml")

    def test_installed_plugin_named_by_p_needs_no_file(self):
        spec = self.good_spec()
        spec["criteria"][0]["verify"]["cmd"] = "sh tests/acceptance/test_ac1.sh -p pytest_cov"
        self.make_repo(spec)
        self.assertEqual(self.criteria("lint", self.spec).rc, 0)

    def test_unbalanced_quotes_in_a_command_fail_lint(self):
        spec = self.good_spec()
        spec["criteria"][0]["verify"]["cmd"] = "pytest -c 'oops"
        self.make_repo(spec)
        self.assertNotEqual(self.criteria("lint", self.spec).rc, 0)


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
