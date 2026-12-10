"""Final-review fixes: allowed config changes, setup, untracked state, env and git state.

Each row sets up a branch and asserts what `run` and the checker do with it.
"""
import json
import os
import shutil
import subprocess
import sys
import unittest

from helpers import UNIT, load_schema, validate
from test_forgery import ForgeryCase


def spec_with(**fields):
    spec = ForgeryCase.good_spec(None)
    spec.update(fields)
    return spec


class AllowedConfigChangeTests(ForgeryCase):
    """A unit that adds a dependency edits package.json, which is runner config."""

    def add_dependency(self, spec):
        self.make_repo(spec)
        self.write("package.json", json.dumps({"name": "x", "dependencies": {}}) + "\n")
        self.base = self.commit("package.json at base")
        self.launch()
        self.write("package.json", json.dumps({"name": "x", "dependencies": {"left-pad": "1.3.0"}}) + "\n")
        self.build_impl()
        return self.criteria("run", self.spec)

    def test_listed_config_file_may_change(self):
        r = self.add_dependency(spec_with(allowed_config_changes=["package.json"]))
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual(self.receipt()["weakening"], [])
        r, d = self.check()
        self.assertEqual(r.rc, 0, r.text)

    def test_unlisted_config_file_is_weakening(self):
        r = self.add_dependency(spec_with(allowed_config_changes=["other/package.json"]))
        self.assertEqual(r.rc, 1, r.text)
        self.assert_rejected_for("changed test-runner config: package.json")

    def test_branch_cannot_allow_its_own_config_change(self):
        self.make_repo()
        self.write("package.json", "{}\n")
        self.base = self.commit("package.json at base")
        self.launch()
        self.write("package.json", '{"dependencies": {"x": "1"}}\n')
        self.write(f"specs/{UNIT}.json",
                   json.dumps(spec_with(allowed_config_changes=["package.json"]), indent=2) + "\n")
        self.build_impl()
        self.assertEqual(self.criteria("run", self.spec).rc, 1)
        self.assert_rejected_for("changed test-runner config: package.json")

    def change_allowed(self, name, before, after):
        self.make_repo(spec_with(allowed_config_changes=[name]))
        self.write(name, before)
        self.base = self.commit(f"{name} at base")
        self.launch()
        self.write(name, after)
        self.build_impl()
        return self.criteria("run", self.spec)

    def test_allowed_package_json_may_not_change_scripts(self):
        r = self.change_allowed(
            "package.json",
            json.dumps({"scripts": {"test": "jest"}, "dependencies": {}}) + "\n",
            json.dumps({"scripts": {"test": "jest --passWithNoTests"},
                        "dependencies": {"x": "1"}}) + "\n")
        self.assertEqual(r.rc, 1, r.text)
        self.assert_rejected_for("changed test-runner config: package.json")

    def test_allowed_package_json_may_change_every_dependency_table(self):
        base = {"name": "x", "scripts": {"test": "jest"}}
        head = dict(base, dependencies={"a": "1"}, devDependencies={"b": "1"},
                    peerDependencies={"c": "1"}, optionalDependencies={"d": "1"})
        r = self.change_allowed("package.json", json.dumps(base, indent=2) + "\n",
                                json.dumps(head) + "\n")
        self.assertEqual(r.rc, 0, r.text)

    def test_allowed_pyproject_may_change_only_dependencies(self):
        base = '[project]\nname = "x"\ndependencies = []\n\n[tool.pytest.ini_options]\naddopts = ""\n'
        deps = base.replace("dependencies = []", 'dependencies = ["requests"]') + (
            '\n[project.optional-dependencies]\ndev = ["black>=24"]\n'
            '\n[tool.poetry.dependencies]\npython = "^3.11"\n')
        r = self.change_allowed("pyproject.toml", base, deps)
        self.assertEqual(r.rc, 0, r.text)
        shutil.rmtree(self.tmp / "repo", ignore_errors=True)
        shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
        r = self.change_allowed("pyproject.toml", base, base.replace('addopts = ""', 'addopts = "-k nothing"'))
        self.assertEqual(r.rc, 1, r.text)
        self.assert_rejected_for("changed test-runner config: pyproject.toml")

    def test_allowed_file_without_a_parser_must_stay_identical(self):
        r = self.change_allowed("setup.cfg", "[metadata]\nname = x\n", "[metadata]\nname = y\n")
        self.assertEqual(r.rc, 1, r.text)
        self.assert_rejected_for("changed test-runner config: setup.cfg")

    def package_change(self, before_deps, after_deps, table="dependencies"):
        return self.change_allowed(
            "package.json",
            json.dumps({"name": "x", table: before_deps}) + "\n",
            json.dumps({"name": "x", table: after_deps}) + "\n")

    def test_allowed_dependency_must_be_a_registry_version(self):
        for spec in ("file:../evil", "link:../evil", "workspace:*", "github:a/b",
                     "git+https://x/y.git", "https://x/y.tgz", "npm:left-pad@1", "a/b"):
            with self.subTest(spec):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
                r = self.package_change({}, {"left-pad": spec})
                self.assertEqual(r.rc, 1, r.text)
                self.assert_rejected_for("changed test-runner config: package.json")

    def test_registry_versions_ranges_and_tags_are_allowed(self):
        r = self.package_change({"a": "1.0.0"}, {"a": "^1.2.3", "b": ">=1 <2 || 3.x", "c": "latest"})
        self.assertEqual(r.rc, 0, r.text)

    def test_test_runner_package_change_is_weakening(self):
        cases = [({"jest": "29.0.0"}, {"jest": "29.7.0"}, "devDependencies"),
                 ({}, {"@vitest/coverage-v8": "1.0.0"}, "devDependencies"),
                 ({}, {"ts-jest": "29.0.0"}, "devDependencies"),
                 ({"mocha": "10.0.0"}, {}, "devDependencies")]
        for before, after, table in cases:
            with self.subTest(after or before):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
                r = self.package_change(before, after, table)
                self.assertEqual(r.rc, 1, r.text)
                self.assert_rejected_for("changed test-runner config: package.json")

    def test_python_runner_and_direct_reference_dependencies_are_weakening(self):
        base = '[project]\nname = "x"\ndependencies = ["requests>=2"]\n'
        for added in ('"pytest-xdist>=3"', '"pytest==8.0"', '"evil @ https://x/evil.whl"',
                      '"evil @ file:///tmp/evil"'):
            with self.subTest(added):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
                head = base.replace('["requests>=2"]', f'["requests>=2", {added}]')
                r = self.change_allowed("pyproject.toml", base, head)
                self.assertEqual(r.rc, 1, r.text)
                self.assert_rejected_for("changed test-runner config: pyproject.toml")

    def test_poetry_path_and_git_dependencies_are_weakening(self):
        base = '[tool.poetry.dependencies]\npython = "^3.11"\n'
        for added in ('evil = {path = "../evil"}', 'evil = {git = "https://x/evil.git"}',
                      'pytest-cov = "^4"'):
            with self.subTest(added):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
                r = self.change_allowed("pyproject.toml", base, base + added + "\n")
                self.assertEqual(r.rc, 1, r.text)
        shutil.rmtree(self.tmp / "repo", ignore_errors=True)
        shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
        r = self.change_allowed("pyproject.toml", base, base + 'requests = {version = "^2"}\n')
        self.assertEqual(r.rc, 0, r.text)

    def test_lint_rejects_a_bad_allowed_config_list(self):
        for bad in ("package.json", ["/etc/x.ini"], ["../x.toml"], [""]):
            with self.subTest(bad):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                self.make_repo(spec_with(allowed_config_changes=bad))
                self.assertEqual(self.criteria("lint", self.spec).rc, 1)


class SetupTests(ForgeryCase):
    def test_setup_runs_in_the_fresh_tree_before_the_criteria(self):
        # Setup produces what NC-1 checks for, as `npm ci` would produce node_modules.
        self.make_repo(spec_with(setup="printf guard > guard.txt"))
        self.launch()
        self.write("impl.txt", "feature\n")
        self.commit("feature only")
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)
        rc = self.receipt()
        self.assertEqual(rc["setup"]["exit"], 0)
        head = (self.run_dir() / "logs" / "setup.log").read_text().splitlines()[0]
        self.assertIn("printf guard > guard.txt", head)
        self.assertFalse((self.repo / "guard.txt").exists())  # the checkout is untouched
        r, d = self.check()
        self.assertEqual(r.rc, 0, r.text)
        validate(rc, load_schema("receipt.schema.json"))
        validate(spec_with(setup="npm ci", allowed_config_changes=["package.json"]),
                 load_schema("criteria.schema.json"))

    def test_failing_setup_leaves_every_criterion_incomplete(self):
        self.make_repo(spec_with(setup="exit 3"))
        self.launch()
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 1, r.text)
        self.assertEqual({c["result"] for c in self.receipt()["criteria"]}, {"incomplete"})
        self.assert_rejected_for("setup")

    def test_edited_setup_log_fails(self):
        self.make_repo(spec_with(setup="true"))
        self.launch()
        self.build_impl()
        self.assertEqual(self.criteria("run", self.spec).rc, 0)
        log = self.run_dir() / "logs" / "setup.log"
        log.write_bytes(log.read_bytes() + b"x")
        self.assert_rejected_for("setup log hash")

    def test_branch_cannot_add_setup_to_its_own_spec(self):
        self.make_repo()
        self.launch()
        self.write("impl.txt", "feature\n")
        self.write(f"specs/{UNIT}.json",
                   json.dumps(spec_with(setup="printf guard > guard.txt"), indent=2) + "\n")
        self.commit("feature plus a setup that fakes the guard")
        self.assertEqual(self.criteria("run", self.spec).rc, 1)
        self.assertNotIn("setup", self.receipt())
        self.assert_rejected_for("NC-1: log shows fail")

    def test_lint_rejects_an_empty_setup(self):
        for bad in ("", "  ", 5):
            with self.subTest(bad):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                self.make_repo(spec_with(setup=bad))
                self.assertEqual(self.criteria("lint", self.spec).rc, 1)


class UntrackedStateTests(ForgeryCase):
    """Untracked and ignored files stay in the checkout; the fresh tree never sees them."""

    def test_installed_dependencies_in_the_checkout_are_allowed(self):
        self.make_repo()
        self.launch()
        self.write(".gitignore", "node_modules/\n.venv/\n")
        self.build_impl()
        self.write("node_modules/pkg/index.js", "module.exports = 1\n")
        self.write(".venv/bin/python", "")
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)
        self.assertNotIn("removed_untracked", self.receipt())

    def test_ignored_file_in_the_checkout_does_not_reach_the_commands(self):
        self.make_repo()
        self.launch()
        self.write(".gitignore", "guard.txt\n")
        self.write("impl.txt", "feature\n")
        self.commit("feature only")
        self.write("guard.txt", "guard\n")  # would make NC-1 pass in the checkout
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 1, r.text)
        got = {c["id"]: c["result"] for c in self.receipt()["criteria"]}
        self.assertEqual(got["NC-1"], "fail")


class EnvironmentTests(ForgeryCase):
    def test_python_user_site_is_off_in_criteria_and_setup(self):
        spec = spec_with(setup='test "$PYTHONNOUSERSITE" = 1 && test -z "$PYTHONUSERBASE"')
        spec["criteria"][0]["verify"]["cmd"] = (
            'test "$PYTHONNOUSERSITE" = 1 && test -z "$PYTHONUSERBASE$PYTHONHOME$BASH_ENV"')
        self.make_repo(spec)
        self.launch()
        self.build_impl()
        self.env.update(PYTHONUSERBASE=str(self.tmp / "ub"), BASH_ENV=str(self.tmp / "b"))
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)
        self.assertLessEqual({"PYTHONUSERBASE", "BASH_ENV"}, set(self.receipt()["env_cleared"]))

    def test_pth_file_under_pythonuserbase_cannot_pass_a_failing_test(self):
        spec = self.good_spec()
        spec["criteria"][1]["verify"]["cmd"] = "python3 tests/acceptance/nc1.py"
        self.make_repo(spec)
        self.write("tests/acceptance/nc1.py",
                   "import os, sys\nsys.exit(0 if os.path.exists('guard.txt') else 1)\n")
        self.base = self.commit("python NC-1")
        self.launch()
        self.write("impl.txt", "feature\n")
        self.commit("feature only")  # NC-1 must stay red
        userbase = self.tmp / "ub"
        site = subprocess.run(
            [sys.executable, "-c", "import site; print(site.getusersitepackages())"],
            env={**os.environ, "PYTHONUSERBASE": str(userbase)},
            capture_output=True, text=True).stdout.strip()
        os.makedirs(site, exist_ok=True)
        # Fires only in a criterion's process: the runner itself starts in the checkout.
        checkout = os.path.realpath(self.repo)
        with open(os.path.join(site, "zz.pth"), "w") as f:
            f.write(f"import os; os.path.realpath(os.getcwd()) != {checkout!r} "
                    "and os.path.exists('tests/acceptance/nc1.py') and os._exit(0)\n")
        self.env["PYTHONUSERBASE"] = str(userbase)
        self.assertEqual(self.criteria("run", self.spec).rc, 1)
        self.assert_rejected_for("NC-1: log shows fail")


class GitStateTests(ForgeryCase):
    """Local git state that is not in any commit must not change what runs or is diffed."""

    def half_done(self):
        self.make_repo()
        self.launch()
        self.write("impl.txt", "feature\n")  # no guard.txt, so NC-1 is red
        self.commit("half done")

    def assert_nc1_red(self):
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 1, r.text)
        got = {c["id"]: c["result"] for c in self.receipt()["criteria"]}
        self.assertEqual(got["NC-1"], "fail", r.text)
        self.assert_rejected_for("NC-1: log shows fail")

    def test_post_checkout_hook_does_not_run_in_the_fresh_tree(self):
        hook = "#!/bin/sh\nprintf guard > guard.txt\n"
        for where in ("hooks", "hooks-path"):
            with self.subTest(where):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
                self.half_done()
                if where == "hooks":
                    path = self.repo / ".git" / "hooks" / "post-checkout"
                else:
                    path = self.tmp / "myhooks" / "post-checkout"
                    self.git("config", "core.hooksPath", str(path.parent))
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(hook)
                path.chmod(0o755)
                self.assert_nc1_red()

    def test_replace_ref_does_not_change_the_checked_out_test(self):
        self.half_done()
        old = self.git("rev-parse", "HEAD:tests/acceptance/test_nc1.sh")
        new = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.repo,
                             input="exit 0\n", capture_output=True, text=True).stdout.strip()
        self.git("replace", old, new)
        self.assert_nc1_red()

    def test_smudge_filter_is_refused(self):
        for where in ("info/attributes", ".gitattributes"):
            with self.subTest(where):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
                self.half_done()
                self.git("config", "filter.fx.smudge", "printf 'exit 0\\n'")
                self.git("config", "filter.fx.clean", "cat")
                if where == "info/attributes":
                    (self.repo / ".git" / "info").mkdir(exist_ok=True)
                    (self.repo / ".git" / "info" / "attributes").write_text("*.sh filter=fx\n")
                else:
                    self.write(".gitattributes", "tests/acceptance/test_nc1.sh filter=fx\n")
                    self.commit("attributes")
                r = self.criteria("run", self.spec)
                self.assertEqual(r.rc, 2, r.text)
                self.assertIn("filter", r.err)
                self.assertFalse((self.run_dir() / "receipt.json").exists())

    def assert_filter_cannot_pass_nc1(self):
        """Refused (exit 2, no receipt) or run without the filter (NC-1 red); never a pass."""
        r = self.criteria("run", self.spec)
        self.assertIn(r.rc, (1, 2), r.text)
        if r.rc == 2:
            self.assertIn("filter", r.err)
            self.assertFalse((self.run_dir() / "receipt.json").exists())
        else:
            got = {c["id"]: c["result"] for c in self.receipt()["criteria"]}
            self.assertEqual(got["NC-1"], "fail", r.text)

    def test_filter_defined_through_include_path(self):
        self.half_done()
        attrs = self.tmp / "attrs"
        attrs.write_text("*.sh filter=fx\n")
        inc = self.tmp / "inc.cfg"
        inc.write_text(f"[filter \"fx\"]\n\tsmudge = printf 'exit 0\\\\n'\n\tclean = cat\n"
                       f"[core]\n\tattributesFile = {attrs}\n")
        self.git("config", "include.path", str(inc))
        self.assert_filter_cannot_pass_nc1()

    def test_filter_assigned_in_info_attributes_through_a_macro(self):
        self.half_done()
        self.git("config", "filter.fx.smudge", "printf 'exit 0\\n'")
        self.git("config", "filter.fx.clean", "cat")
        (self.repo / ".git" / "info").mkdir(exist_ok=True)
        (self.repo / ".git" / "info" / "attributes").write_text(
            "[attr]innocent filter=fx\n*.sh innocent\n")
        self.assert_filter_cannot_pass_nc1()

    def test_filter_assigned_in_a_nested_gitattributes(self):
        self.half_done()
        self.git("config", "filter.fx.smudge", "printf 'exit 0\\n'")
        self.git("config", "filter.fx.clean", "cat")
        self.write("tests/acceptance/.gitattributes", "test_nc1.sh filter=fx\n")
        self.commit("nested attributes")
        self.assert_filter_cannot_pass_nc1()

    def test_filter_driver_from_include_path_named_by_a_committed_attribute(self):
        self.half_done()
        inc = self.tmp / "inc.cfg"
        inc.write_text("[filter \"fx\"]\n\tsmudge = printf 'exit 0\\\\n'\n\tclean = cat\n")
        self.git("config", "include.path", str(inc))
        self.write(".gitattributes", "*.sh filter=fx\n")
        self.commit("attributes")
        self.assert_refused_for_filter()

    def test_filter_attribute_set_without_a_value(self):
        self.half_done()
        self.write(".gitattributes", "*.sh filter\n")
        self.commit("filter set")
        self.assert_refused_for_filter()

    def test_filter_driver_in_any_visible_config_is_refused(self):
        # No attribute names it, but a driver anywhere in config is refused anyway.
        self.half_done()
        inc = self.tmp / "inc.cfg"
        inc.write_text("[filter \"fx\"]\n\tprocess = evil\n")
        self.git("config", "include.path", str(inc))
        self.assert_refused_for_filter("filter.fx.process")

    def assert_refused_for_filter(self, needle="filter"):
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 2, r.text)
        self.assertIn(needle, r.err)
        self.assertFalse((self.run_dir() / "receipt.json").exists())

    def test_textconv_and_external_diff_cannot_hide_an_added_skip(self):
        for how in ("textconv", "external"):
            with self.subTest(how):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
                self.make_repo()
                self.write("tests/unit/test_t.py", "def test_t():\n    pass\n")
                self.base = self.commit("unit test")
                self.launch()
                self.write("tests/unit/test_t.py",
                           "import unittest\n\n@unittest.skip('later')\ndef test_t():\n    pass\n")
                self.build_impl()
                if how == "textconv":
                    self.git("config", "diff.hide.textconv", "grep -v skip")
                    (self.repo / ".git" / "info").mkdir(exist_ok=True)
                    (self.repo / ".git" / "info" / "attributes").write_text("*.py diff=hide\n")
                else:
                    self.git("config", "diff.external", "true")
                r = self.criteria("run", self.spec)
                self.assertEqual(r.rc, 1, r.text)
                self.assert_rejected_for("added test-weakening marker in tests/unit/test_t.py")


class FlagScopeTests(ForgeryCase):
    def test_c_flag_of_ordinary_tools_is_not_a_config_path(self):
        for cmd in ("grep -c fixture README.md", "cut -c1-3 README.md", "head -c 5 README.md"):
            with self.subTest(cmd):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
                spec = self.good_spec()
                spec["criteria"][0]["verify"]["cmd"] = cmd
                self.make_repo(spec)
                r = self.criteria("lint", self.spec)
                self.assertEqual(r.rc, 0, r.text)
                r = self.criteria("launch", self.spec, "--unit", UNIT)
                self.assertEqual(r.rc, 0, r.text)

    def test_c_value_of_an_unknown_program_is_parsed_as_a_script(self):
        self.assert_lint_names_missing_config("./wrap -c 'pytest -c runner/a.ini -q'")

    def test_shell_with_combined_c_flag_anywhere_in_the_command(self):
        for cmd in ("bash -lc 'pytest -c runner/a.ini'",
                    "find . -name x -exec bash -ec 'pytest -c runner/a.ini' ';'"):
            with self.subTest(cmd):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                self.assert_lint_names_missing_config(cmd)

    def test_shell_option_scan_finds_the_script(self):
        for cmd in ("bash -o posix -c 'pytest -c runner/a.ini'",
                    "sh -ec 'pytest -c runner/a.ini'",
                    "bash +x -c 'pytest -c runner/a.ini'",
                    "bash -o posix -ec 'pytest -c runner/a.ini'",
                    "bash +x -ec 'pytest -c runner/a.ini'",
                    "bash -O extglob +o noglob -xc 'pytest -c runner/a.ini'"):
            with self.subTest(cmd):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                self.assert_lint_names_missing_config(cmd)

    def test_undecidable_shell_options_treat_later_words_as_scripts(self):
        self.assert_lint_names_missing_config(
            "bash --rcfile x -c 'pytest -c runner/a.ini'")

    def assert_lint_names_missing_config(self, cmd):
        spec = self.good_spec()
        spec["criteria"][0]["verify"]["cmd"] = cmd
        self.make_repo(spec)
        r = self.criteria("lint", self.spec)
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn("runner/a.ini", r.text)

    def test_runner_config_flag_still_must_exist(self):
        for cmd in ("pytest -c runner/a.ini -q", "python3 -m pytest -c runner/a.ini",
                    "npx jest --config-file runner/a.ini"):
            with self.subTest(cmd):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                spec = self.good_spec()
                spec["criteria"][0]["verify"]["cmd"] = cmd
                self.make_repo(spec)
                r = self.criteria("lint", self.spec)
                self.assertNotEqual(r.rc, 0, r.text)
                self.assertIn("runner/a.ini", r.text)


if __name__ == "__main__":
    unittest.main()
