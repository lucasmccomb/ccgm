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


def load_criteria_module():
    """The ccgm-verify-criteria script as a module, for rows that call its checks directly."""
    from importlib.machinery import SourceFileLoader
    from importlib.util import module_from_spec, spec_from_loader
    path = os.path.join(os.path.dirname(__file__), "..", "bin", "ccgm-verify-criteria")
    loader = SourceFileLoader("ccgm_verify_criteria", path)
    module = module_from_spec(spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def spec_with(**fields):
    spec = ForgeryCase.good_spec(None)
    spec.update(fields)
    return spec


class AllowedDependencyTests(ForgeryCase):
    """allowed_dependencies: {path: [names]} lets only the listed names be added or changed."""

    def change(self, allowed, name, before, after):
        shutil.rmtree(self.tmp / "repo", ignore_errors=True)
        shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
        self.make_repo(spec_with(allowed_dependencies=allowed))
        self.write(name, before)
        self.base = self.commit(f"{name} at base")
        self.launch()
        self.write(name, after)
        self.build_impl()
        return self.criteria("run", self.spec)

    def npm(self, names, before, after, table="dependencies", extra=None):
        doc = lambda deps: json.dumps({"name": "x", **(extra or {}), table: deps}) + "\n"
        return self.change({"package.json": names}, "package.json", doc(before), doc(after))

    def assert_passes(self, r):
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual(self.receipt()["weakening"], [])
        r, d = self.check()
        self.assertEqual(r.rc, 0, r.text)

    def assert_weakened(self, r, path="package.json"):
        self.assertEqual(r.rc, 1, r.text)
        self.assert_rejected_for(f"changed test-runner config: {path}")

    def test_listed_name_may_be_added_and_changed_in_every_table(self):
        for table in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
            with self.subTest(table):
                self.assert_passes(self.npm(["a", "b"], {"a": "1.0.0"}, {"a": "^1.2.3", "b": "~2.1"},
                                            table))

    def test_unlisted_name_is_weakening(self):
        self.assert_passes(self.npm(["left-pad"], {}, {"left-pad": "1.3.0"}))  # control
        self.assert_weakened(self.npm(["left-pad"], {}, {"@scope/jest-plugin": "1.0.0"}))

    def test_removing_a_listed_name_is_weakening(self):
        self.assert_weakened(self.npm(["a"], {"a": "1.0.0"}, {}))

    def test_npm_specs_must_be_semver_ranges_or_tags(self):
        good = ["1.2.3", "^1.2.3", "~1.2", ">=1.0.0 <2.0.0", "1.x || 2.*", "1.2.3 - 2.3.4",
                "*", "latest", "next", "beta", "canary-2", "v1.2.3", "1.2.3-beta.1"]
        bad = [".foo", "~/x", "/abs", "./rel", "file:../x", "link:../x", "workspace:*",
               "github:a/b", "git+https://x/y.git", "https://x/y.tgz", "npm:left-pad@1",
               "a/b", "", "1.2.3; rm -rf /", "foo.tgz", "x.tar.gz", "a.b", "my_tag"]
        for spec in good:
            with self.subTest(good=spec):
                self.assert_passes(self.npm(["a"], {}, {"a": spec}))
        for spec in bad:
            with self.subTest(bad=spec):
                self.assert_weakened(self.npm(["a"], {}, {"a": spec}))

    def test_change_outside_the_dependency_tables_is_weakening(self):
        r = self.change({"package.json": ["a"]}, "package.json",
                        json.dumps({"scripts": {"test": "jest"}}) + "\n",
                        json.dumps({"scripts": {"test": "jest --passWithNoTests"},
                                    "dependencies": {"a": "1.0.0"}}) + "\n")
        self.assert_weakened(r)

    def test_unlisted_file_is_weakening(self):
        r = self.change({"web/package.json": ["a"]}, "package.json", "{}\n",
                        json.dumps({"dependencies": {"a": "1.0.0"}}) + "\n")
        self.assert_weakened(r)

    def test_branch_cannot_allow_its_own_dependency(self):
        self.make_repo()
        self.write("package.json", "{}\n")
        self.base = self.commit("package.json at base")
        self.launch()
        self.write("package.json", json.dumps({"dependencies": {"a": "1.0.0"}}) + "\n")
        self.write(f"specs/{UNIT}.json", json.dumps(
            spec_with(allowed_dependencies={"package.json": ["a"]}), indent=2) + "\n")
        self.build_impl()
        self.assertEqual(self.criteria("run", self.spec).rc, 1)
        self.assert_rejected_for("changed test-runner config: package.json")

    def pyproject(self, names, before, after):
        doc = lambda deps: '[project]\nname = "x"\ndependencies = ' + json.dumps(deps) + (
            '\n\n[tool.pytest.ini_options]\naddopts = ""\n')
        return self.change({"pyproject.toml": names}, "pyproject.toml", doc(before), doc(after))

    def test_python_listed_name_with_a_version_passes(self):
        self.assert_passes(self.pyproject(["requests", "black"], ["requests>=2"],
                                          ["requests>=2.31,<3", "black[d]>=24"]))

    def test_python_entries_must_be_name_plus_version(self):
        for entry in ("pytest-xdist>=3", "evil @ https://x/evil.whl", "evil @ file:///tmp/e",
                      "evil", "evil[../x]>=1", "evil>=1; os_name == '/'"):
            with self.subTest(entry):
                self.assert_weakened(self.pyproject(["evil"], [], [entry]), "pyproject.toml")

    def test_pyproject_change_outside_dependencies_is_weakening(self):
        base = '[project]\nname = "x"\ndependencies = []\n\n[tool.pytest.ini_options]\naddopts = ""\n'
        r = self.change({"pyproject.toml": ["a"]}, "pyproject.toml", base,
                        base.replace('addopts = ""', 'addopts = "-k nothing"'))
        self.assert_weakened(r, "pyproject.toml")

    def test_poetry_entries(self):
        base = '[tool.poetry.dependencies]\npython = "^3.11"\n'
        self.assert_passes(self.change({"pyproject.toml": ["requests"]}, "pyproject.toml", base,
                                       base + 'requests = {version = "^2"}\n'))
        for added in ('requests = {path = "../evil"}', 'requests = {git = "https://x/e.git"}',
                      'pytest-cov = "^4"'):
            with self.subTest(added):
                self.assert_weakened(self.change({"pyproject.toml": ["requests"]}, "pyproject.toml",
                                                 base, base + added + "\n"), "pyproject.toml")

    def optional(self, names, before, after):
        doc = lambda groups: ('[project]\nname = "x"\ndependencies = []\n\n'
                              '[project.optional-dependencies]\n'
                              + "".join(f"{g} = {json.dumps(e)}\n" for g, e in groups))
        return self.change({"pyproject.toml": names}, "pyproject.toml", doc(before), doc(after))

    def test_optional_groups_are_keyed_by_name(self):
        a, b = ("a", ["requests>=2"]), ("b", ["black>=24"])
        # Reordering the groups changes nothing.
        self.assert_passes(self.optional(["requests"], [a, b], [b, a, ]))
        # A listed name may change inside its group.
        self.assert_passes(self.optional(["requests"], [a, b], [("a", ["requests>=2.31"]), b]))
        # Renaming or adding a group is weakening, even with the same entries.
        for after in ([("c", ["requests>=2"]), b], [a, b, ("d", ["requests>=2"])]):
            with self.subTest(after):
                self.assert_weakened(self.optional(["requests"], [a, b], after), "pyproject.toml")

    def test_names_that_normalize_alike_are_weakening(self):
        base = '[tool.poetry.dependencies]\npython = "^3.11"\n'
        for added in ('requests = "^2"\nRequests = "^3"\n', 'req-uests = "^2"\nreq_uests = "^2"\n'):
            with self.subTest(added):
                names = ["requests", "req-uests"]
                self.assert_weakened(self.change({"pyproject.toml": names}, "pyproject.toml",
                                                 base, base + added), "pyproject.toml")
        dup = '[project]\nname = "x"\ndependencies = ["requests>=2", "Requests>=3"]\n'
        self.assert_weakened(self.change({"pyproject.toml": ["requests"]}, "pyproject.toml",
                                         dup, dup.replace(">=3", ">=4")), "pyproject.toml")

    def test_lint_rejects_a_bad_allowed_dependencies_map(self):
        for bad in (["package.json"], {"setup.cfg": ["a"]}, {"/abs/package.json": ["a"]},
                    {"../package.json": ["a"]}, {"package.json": []}, {"package.json": [""]},
                    {"package.json": "a"}):
            with self.subTest(bad):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                self.make_repo(spec_with(allowed_dependencies=bad))
                self.assertEqual(self.criteria("lint", self.spec).rc, 1)


class SetupTests(ForgeryCase):
    def test_setup_runs_in_the_fresh_tree_before_the_criteria(self):
        # Setup produces what NC-1 checks for, as `npm ci` would produce node_modules.
        self.make_repo(spec_with(setup="sh tests/acceptance/setup.sh"))
        self.write("tests/acceptance/setup.sh", "printf guard > guard.txt\n")
        self.base = self.commit("setup script")
        self.launch()
        self.write("impl.txt", "feature\n")
        self.commit("feature only")
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)
        rc = self.receipt()
        self.assertEqual(rc["setup"]["exit"], 0)
        head = (self.run_dir() / "logs" / "setup.log").read_text().splitlines()[0]
        self.assertIn("sh tests/acceptance/setup.sh", head)
        self.assertFalse((self.repo / "guard.txt").exists())  # the checkout is untouched
        r, d = self.check()
        self.assertEqual(r.rc, 0, r.text)
        validate(rc, load_schema("receipt.schema.json"))
        validate(spec_with(setup="npm ci", allowed_dependencies={"package.json": ["left-pad"]}),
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
        self.make_repo(spec_with(setup="sh tests/acceptance/noop.sh"))
        self.write("tests/acceptance/noop.sh", "")
        self.base = self.commit("no-op setup script")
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
        spec = spec_with(setup="sh tests/acceptance/setup.sh")
        spec["criteria"][0]["verify"]["cmd"] = "sh tests/acceptance/check.sh"
        self.make_repo(spec)
        self.write("tests/acceptance/setup.sh",
                   'test "$PYTHONNOUSERSITE" = 1 && test -z "$PYTHONUSERBASE"\n')
        self.write("tests/acceptance/check.sh",
                   'test "$PYTHONNOUSERSITE" = 1 && test -z "$PYTHONUSERBASE$PYTHONHOME$BASH_ENV"\n')
        self.base = self.commit("env check scripts")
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

    def test_sparse_checkout_cannot_hide_a_protected_failing_test(self):
        spec = self.good_spec()
        spec["criteria"] = spec["criteria"][1:] + [{"id": "AC-ALL", "text": "every acceptance script passes",
                             "verify": {"cmd": "sh tests/acceptance/run/all.sh",
                                        "expect_exit": 0}}]
        self.make_repo(spec)
        self.write("tests/acceptance/run/all.sh", 'for f in tests/acceptance/*.sh; do '
                   '[ -e "$f" ] || continue; sh "$f" || exit 1; done\n')
        self.base = self.commit("acceptance loop script")
        self.launch()
        self.write("impl.txt", "feature\n")  # no guard.txt, so test_nc1.sh fails
        self.commit("half done")
        self.git("sparse-checkout", "set", "--no-cone", "/*", "!/tests/acceptance/test_nc1.sh")
        self.assertFalse((self.repo / "tests/acceptance/test_nc1.sh").exists())
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 1, r.text)
        got = {c["id"]: c["result"] for c in self.receipt()["criteria"]}
        self.assertEqual(got["AC-ALL"], "fail", r.text)

    def test_local_diff_config_cannot_hide_an_added_skip(self):
        for how in ("color.ui", "-diff info/attributes", "-diff .gitattributes", "binary driver"):
            with self.subTest(how):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
                self.make_repo()
                self.write("tests/unit/test_t.py", "def test_t():\n    pass\n")
                if how == "-diff .gitattributes":
                    self.write(".gitattributes", "*.py -diff\n")
                self.base = self.commit("unit test")
                self.launch()
                self.write("tests/unit/test_t.py",
                           "import unittest\n\n@unittest.skip('later')\ndef test_t():\n    pass\n")
                self.build_impl()
                info = self.repo / ".git" / "info"
                info.mkdir(exist_ok=True)
                if how == "color.ui":
                    self.git("config", "color.ui", "always")
                elif how == "-diff info/attributes":
                    (info / "attributes").write_text("*.py -diff\n")
                elif how == "binary driver":
                    self.git("config", "diff.bin.binary", "true")
                    (info / "attributes").write_text("*.py diff=bin\n")
                r = self.criteria("run", self.spec)
                self.assertEqual(r.rc, 1, r.text)
                self.assert_rejected_for("added test-weakening marker in tests/unit/test_t.py")

    def test_checkout_that_differs_from_the_commit_is_refused(self):
        cases = {
            "eol": "*.sh text eol=crlf\n",
            "working-tree-encoding": "*.sh working-tree-encoding=UTF-16\n",
            "ident": "*.sh ident\n",
        }
        for how, attrs in cases.items():
            with self.subTest(how):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
                self.make_repo()
                self.write("tests/unit/id.sh", "# $Id$\nexit 0\n")
                self.base = self.commit("ident target")
                self.launch()
                self.build_impl()
                info = self.repo / ".git" / "info"
                info.mkdir(exist_ok=True)
                (info / "attributes").write_text(attrs)
                r = self.criteria("run", self.spec)
                self.assertEqual(r.rc, 2, r.text)
                self.assertIn("does not match", r.err)
                self.assertFalse((self.run_dir() / "receipt.json").exists())

    def test_changed_gitattributes_is_weakening(self):
        for where in (".gitattributes", "tests/.gitattributes"):
            with self.subTest(where):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
                self.make_repo()
                self.launch()
                self.write(where, "*.md linguist-documentation\n")
                self.build_impl()
                r = self.criteria("run", self.spec)
                self.assertEqual(r.rc, 1, r.text)
                self.assert_rejected_for(f"changed git attributes: {where}")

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

    def test_option_cluster_with_o_takes_an_argument(self):
        for cmd in ("bash -xo posix -c 'pytest -c runner/a.ini'",
                    "bash -xo posix -ec 'pytest -c runner/a.ini'",
                    "bash +xo noglob -ec 'pytest -c runner/a.ini'",
                    "bash -ec - 'pytest -c runner/a.ini'"):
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
        # Lint refuses these commands for their shell syntax; the walk behind
        # it must still name the config the nested script reads.
        named = [p for p, _ in load_criteria_module().command_paths(spec)]
        self.assertIn("runner/a.ini", named)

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


class RunnerShadowTests(ForgeryCase):
    """A committed file that can stand in for a runner or its startup is weakening."""

    def test_files_that_can_shadow_a_runner_are_weakening(self):
        for path in ("pytest.py", "Pytest.py", "pytest/__init__.py", "_pytest/main.py",
                     "unittest.py", "jest.js", "mocha/index.js", "sitecustomize.py",
                     "lib/deep/usercustomize.py", "src/evil.pth", "node_modules/jest/bin.js",
                     "web/node_modules/x/index.js", ".npmrc", "web/.yarnrc.yml",
                     ".pnpmfile.cjs"):
            with self.subTest(path):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
                self.make_repo()
                self.launch()
                self.write(path, "x = 1\n")
                self.build_impl()
                r = self.criteria("run", self.spec)
                self.assertEqual(r.rc, 1, r.text)
                self.assert_rejected_for(f"file that can shadow a test runner: {path}")

    def test_compiled_shims_and_yarn_bun_files_are_weakening(self):
        for path in ("pytest.cpython-312-darwin.so", "pytest.pyd", "pytest.pyw", "_pytest.abi3.so",
                     ".pnp.cjs", ".pnp.js", ".pnp.loader.mjs", ".pnp.data.json",
                     ".yarn/plugins/x.cjs", "web/.yarn/releases/yarn.cjs", "bunfig.toml",
                     "web/.bunfig.toml", "web/.npmrc", "a/b/.yarnrc"):
            with self.subTest(path):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
                self.make_repo()
                self.launch()
                self.write(path, "x = 1\n")
                self.build_impl()
                r = self.criteria("run", self.spec)
                self.assertEqual(r.rc, 1, r.text)
                self.assertTrue(any(w.endswith(f": {path}") for w in self.receipt()["weakening"]),
                                self.receipt()["weakening"])

    def test_committed_pytest_shim_is_weakening(self):
        spec = self.good_spec()
        spec["criteria"][0]["verify"]["cmd"] = "python3 -m pytest -q tests/acceptance"
        self.make_repo(spec)
        self.launch()
        self.write("pytest.py", "raise SystemExit(0)\n")
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 1, r.text)
        self.assert_rejected_for("file that can shadow a test runner: pytest.py")

    def test_ordinary_files_are_not_shadows(self):
        self.make_repo()
        self.launch()
        for path in ("src/pytest_helpers.py", "src/app/jest_setup_notes.md", "docs/mocha.md"):
            self.write(path, "x\n")
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)

    def test_python_runs_with_a_safe_path(self):
        self.script_criterion('test "$PYTHONSAFEPATH" = 1\n')
        self.launch()
        self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)


# --- lockfiles (#1261) ----------------------------------------------------------
NPM = "https://registry.npmjs.org"


def npm_lock(pkgs, root_deps=None):
    """pkgs: {name: (version, {dep: range}) or (version, deps, resolved)}."""
    packages = {"": {"name": "x", "version": "1.0.0", "dependencies": root_deps or {}}}
    for name, entry in pkgs.items():
        version, deps = entry[0], entry[1]
        resolved = entry[2] if len(entry) > 2 else \
            f"{NPM}/{name}/-/{name.rsplit('/', 1)[-1]}-{version}.tgz"
        packages[f"node_modules/{name}"] = {
            "version": version, "resolved": resolved,
            "integrity": f"sha512-{name}{version}", "dependencies": deps}
    return json.dumps({"name": "x", "version": "1.0.0", "lockfileVersion": 3,
                       "requires": True, "packages": packages}, indent=2) + "\n"



def uv_lock(pkgs, project_deps=(), sdist_only=(), with_sdist=()):
    """pkgs: {name: (version, [deps]) or (version, deps, source_toml)}.
    Every package ships only a wheel, unless its name is in sdist_only (only
    an sdist) or with_sdist (a wheel and an sdist)."""
    out = ["version = 1", 'requires-python = ">=3.11"', "",
           "[[package]]", 'name = "x"', 'version = "0.1.0"', 'source = { virtual = "." }',
           "dependencies = [" + ", ".join(f'{{ name = "{d}" }}' for d in project_deps) + "]", ""]
    for name, entry in pkgs.items():
        version, deps = entry[0], entry[1]
        source = entry[2] if len(entry) > 2 else '{ registry = "https://pypi.org/simple" }'
        out += ["[[package]]", f'name = "{name}"', f'version = "{version}"', f"source = {source}",
                "dependencies = [" + ", ".join(
                    f'{{ name = "{d[0]}", marker = "{d[1]}" }}' if isinstance(d, tuple)
                    else f'{{ name = "{d}" }}' for d in deps) + "]"]
        if name in sdist_only or name in with_sdist:
            out.append(f'sdist = {{ url = "https://files.pythonhosted.org/packages/{name}-{version}.tar.gz", '
                       f'hash = "sha256:{name}{version}" }}')
        if name not in sdist_only:
            out.append(f'wheels = [{{ url = "https://files.pythonhosted.org/packages/'
                       f'{name.replace("-", "_")}-{version}-py3-none-any.whl", hash = "sha256:w{name}{version}" }}]')
        out.append("")
    return "\n".join(out) + "\n"


def poetry_lock(pkgs, sdist_only=(), with_sdist=()):
    """pkgs: {name: (version, {dep: spec}) or (version, deps, source_toml_lines)}.
    Every package ships only a wheel, unless its name is in sdist_only (only
    an sdist) or with_sdist (a wheel and an sdist)."""
    out = []
    for name, entry in pkgs.items():
        version, deps = entry[0], entry[1]
        out += ["[[package]]", f'name = "{name}"', f'version = "{version}"',
                "files = [" + ", ".join(
                    ([f'{{ file = "{name.replace("-", "_")}-{version}-py3-none-any.whl", hash = "sha256:w{name}{version}" }}']
                     if name not in sdist_only else [])
                    + ([f'{{ file = "{name}-{version}.tar.gz", hash = "sha256:{name}{version}" }}']
                       if name in sdist_only or name in with_sdist else [])) + "]", ""]
        if deps:
            out.append("[package.dependencies]")
            out += [f'{d} = "{s}"' for d, s in deps.items()]
            out.append("")
        if len(entry) > 2:
            out += ["[package.source]", entry[2], ""]
    out += ["[metadata]", 'lock-version = "2.0"', 'python-versions = "^3.11"',
            'content-hash = "abc"', ""]
    return "\n".join(out) + "\n"


class LockfileCase(ForgeryCase):
    """Shared setup for the lockfile rows."""

    def change(self, files_before, files_after, **spec):
        shutil.rmtree(self.tmp / "repo", ignore_errors=True)
        shutil.rmtree(self.ccgm_home / "verify", ignore_errors=True)
        self.make_repo(spec_with(**spec))
        for name, text in files_before.items():
            self.write(name, text)
        self.base = self.commit("lockfiles at base")
        self.launch()
        for name, text in files_after.items():
            self.write(name, text)
        self.build_impl()
        return self.criteria("run", self.spec)

    def assert_passes(self, r):
        self.assertEqual(r.rc, 0, r.text)
        self.assertEqual(self.receipt()["weakening"], [])
        r, d = self.check()
        self.assertEqual(r.rc, 0, r.text)

    def assert_lockfile_weakened(self, r, path):
        self.assertEqual(r.rc, 1, r.text)
        self.assert_rejected_for(f"changed lockfile: {path}")

    BASE_NPM = {"jest": ("29.7.0", {"jest-cli": "^29.7.0"}), "jest-cli": ("29.7.0", {})}


class LockfileTests(LockfileCase):
    """Lockfile changes are weakening unless listed in allowed_lockfiles and limited
    to allowed dependencies and their new transitive packages."""

    # npm ---------------------------------------------------------------------

    def npm_case(self, after_pkgs, names=("left-pad",), listed=True, after_manifest=None,
                 path="package-lock.json"):
        manifest = lambda deps: json.dumps({"name": "x", "devDependencies": {"jest": "^29.7.0"},
                                            "dependencies": deps}) + "\n"
        before = {"package.json": manifest({}), path: npm_lock(self.BASE_NPM)}
        after = {"package.json": after_manifest or manifest({n: "^1.0.0" for n in names}),
                 path: npm_lock(after_pkgs)}
        return self.change(before, after,
                           allowed_dependencies={"package.json": list(names)},
                           **({"allowed_lockfiles": [path]} if listed else {}))

    def test_unlisted_lockfile_change_is_weakening(self):
        swapped = {**self.BASE_NPM, "jest": ("29.7.1", {"jest-cli": "^29.7.0"})}
        r = self.change({"package-lock.json": npm_lock(self.BASE_NPM)},
                        {"package-lock.json": npm_lock(swapped)})
        self.assert_lockfile_weakened(r, "package-lock.json")

    def test_lockfile_in_any_directory_is_covered(self):
        for path in ("web/package-lock.json", "npm-shrinkwrap.json", "web/yarn.lock",
                     "pnpm-lock.yaml", "bun.lockb", "bun.lock", "poetry.lock", "py/uv.lock",
                     "Pipfile.lock", "requirements.txt", "requirements-dev.txt",
                     "constraints.txt", "Requirements.TXT"):
            with self.subTest(path):
                r = self.change({path: "a\n"}, {path: "b\n"})
                self.assert_lockfile_weakened(r, path)

    def test_listed_lockfile_cannot_swap_the_runner(self):
        swapped = {**self.BASE_NPM, "jest": ("29.7.1", {"jest-cli": "^29.7.0"}),
                   "left-pad": ("1.3.0", {})}
        self.assert_lockfile_weakened(self.npm_case(swapped), "package-lock.json")

    def test_runner_cannot_change_even_when_allowed_or_transitive(self):
        # jest-cli pulled in as a "new transitive" of an allowed name is still a runner change.
        after = {**self.BASE_NPM, "jest-cli": ("29.7.1", {}),
                 "left-pad": ("1.3.0", {"jest-cli": "^29.7.1"})}
        self.assert_lockfile_weakened(self.npm_case(after), "package-lock.json")
        after = {**self.BASE_NPM, "left-pad": ("1.3.0", {"@jest/core": "^29"}),
                 "@jest/core": ("29.7.0", {})}
        self.assert_lockfile_weakened(self.npm_case(after), "package-lock.json")

    def test_new_transitives_pass_only_when_listed(self):
        # Lockfile metadata is not trusted, so every new package is listed by name.
        after = {**self.BASE_NPM, "left-pad": ("1.3.0", {"tiny": "^2.0.0"}),
                 "tiny": ("2.0.0", {"@scope/tinier": "^1"}), "@scope/tinier": ("1.0.0", {})}
        self.assert_lockfile_weakened(self.npm_case(after), "package-lock.json")
        self.assert_passes(self.npm_case(after, names=("left-pad", "tiny", "@scope/tinier")))

    def test_unreachable_or_changed_package_is_weakening(self):
        # A new key must have an allowed name.
        after = {**self.BASE_NPM, "left-pad": ("1.3.0", {}), "stray": ("1.0.0", {})}
        self.assert_lockfile_weakened(self.npm_case(after), "package-lock.json")
        base = {**self.BASE_NPM, "other": ("1.0.0", {})}
        manifest = json.dumps({"name": "x", "dependencies": {}}) + "\n"
        r = self.change({"package.json": manifest, "package-lock.json": npm_lock(base)},
                        {"package.json": manifest,
                         "package-lock.json": npm_lock({**base, "other": ("1.0.1", {})})},
                        allowed_dependencies={"package.json": ["left-pad"]},
                        allowed_lockfiles=["package-lock.json"])
        self.assert_lockfile_weakened(r, "package-lock.json")

    def test_resolved_url_must_be_the_default_registry(self):
        for url in ("https://evil.example/left-pad-1.3.0.tgz", "git+https://github.com/a/b.git",
                    "file:../left-pad", "http://registry.npmjs.org/left-pad/-/left-pad-1.3.0.tgz",
                    "https://registry.npmjs.org.evil.example/left-pad-1.3.0.tgz"):
            with self.subTest(url):
                after = {**self.BASE_NPM, "left-pad": ("1.3.0", {}, url)}
                self.assert_lockfile_weakened(self.npm_case(after), "package-lock.json")

    def test_unparseable_npm_lockfile_is_weakening(self):
        r = self.change({"package-lock.json": npm_lock(self.BASE_NPM)},
                        {"package-lock.json": "{not json\n"},
                        allowed_dependencies={"package.json": ["left-pad"]},
                        allowed_lockfiles=["package-lock.json"])
        self.assert_lockfile_weakened(r, "package-lock.json")

    def test_branch_cannot_list_its_own_lockfile(self):
        self.make_repo()
        self.write("package-lock.json", npm_lock(self.BASE_NPM))
        self.base = self.commit("lock at base")
        self.launch()
        self.write("package-lock.json", npm_lock({**self.BASE_NPM, "jest": ("29.7.1", {})}))
        self.write(f"specs/{UNIT}.json", json.dumps(
            spec_with(allowed_lockfiles=["package-lock.json"]), indent=2) + "\n")
        self.build_impl()
        self.assertEqual(self.criteria("run", self.spec).rc, 1)
        self.assert_rejected_for("changed lockfile: package-lock.json")

    # uv ----------------------------------------------------------------------
    def uv_case(self, after_pkgs, project_deps=("requests",), sdist_only=(), with_sdist=()):
        py = lambda deps: '[project]\nname = "x"\ndependencies = ' + json.dumps(deps) + "\n"
        base = {"pytest": ("8.3.0", ["pluggy"]), "pluggy": ("1.5.0", [])}
        return self.change({"pyproject.toml": py([]), "uv.lock": uv_lock(base)},
                           {"pyproject.toml": py(["requests>=2"]),
                            "uv.lock": uv_lock({**base, **after_pkgs}, project_deps, sdist_only, with_sdist)},
                           allowed_dependencies={"pyproject.toml": ["requests"]},
                           allowed_lockfiles=["uv.lock"])

    def test_uv_lock(self):
        self.assert_passes(self.uv_case({"requests": ("2.32.0", [])}))
        with self.subTest("allowed but sdist-only"):
            self.assert_lockfile_weakened(
                self.uv_case({"requests": ("2.32.0", [])}, sdist_only=("requests",)), "uv.lock")
        with self.subTest("allowed with a wheel and an sdist"):
            self.assert_lockfile_weakened(
                self.uv_case({"requests": ("2.32.0", [])}, with_sdist=("requests",)), "uv.lock")
        for name, pkgs in {
            "new transitive": {"requests": ("2.32.0", ["urllib3"]), "urllib3": ("2.2.0", [])},
            "pytest swap": {"pytest": ("8.3.1", ["pluggy"]), "requests": ("2.32.0", [])},
            "plugin via transitive": {"requests": ("2.32.0", ["pytest-xdist"]),
                                      "pytest-xdist": ("3.6.0", [])},
            "git source": {"requests": ("2.32.0", [], '{ git = "https://github.com/a/b" }')},
            "other index": {"requests": ("2.32.0", [], '{ registry = "https://evil.example/simple" }')},
        }.items():
            with self.subTest(name):
                self.assert_lockfile_weakened(self.uv_case(pkgs), "uv.lock")

    # poetry ------------------------------------------------------------------
    def poetry_case(self, after_pkgs, sdist_only=(), with_sdist=()):
        py = lambda deps: ('[tool.poetry.dependencies]\npython = "^3.11"\n'
                           + "".join(f'{k} = "{v}"\n' for k, v in deps.items()))
        base = {"pytest": ("8.3.0", {"pluggy": ">=1.5"}), "pluggy": ("1.5.0", {})}
        return self.change({"pyproject.toml": py({}), "poetry.lock": poetry_lock(base)},
                           {"pyproject.toml": py({"requests": "^2"}),
                            "poetry.lock": poetry_lock({**base, **after_pkgs}, sdist_only, with_sdist)},
                           allowed_dependencies={"pyproject.toml": ["requests"]},
                           allowed_lockfiles=["poetry.lock"])

    def test_poetry_lock(self):
        self.assert_passes(self.poetry_case({"requests": ("2.32.0", {})}))
        with self.subTest("allowed but sdist-only"):
            self.assert_lockfile_weakened(
                self.poetry_case({"requests": ("2.32.0", {})}, sdist_only=("requests",)),
                "poetry.lock")
        with self.subTest("allowed with a wheel and an sdist"):
            self.assert_lockfile_weakened(
                self.poetry_case({"requests": ("2.32.0", {})}, with_sdist=("requests",)),
                "poetry.lock")
        for name, pkgs in {
            "new transitive": {"requests": ("2.32.0", {"urllib3": ">=2"}), "urllib3": ("2.2.0", {})},
            "pytest swap": {"pytest": ("8.3.1", {"pluggy": ">=1.5"}), "requests": ("2.32.0", {})},
            "source table": {"requests": ("2.32.0", {}, 'type = "git"\nurl = "https://github.com/a/b"')},
        }.items():
            with self.subTest(name):
                self.assert_lockfile_weakened(self.poetry_case(pkgs), "poetry.lock")

    # never parsed ------------------------------------------------------------
    def test_listed_lockfile_without_a_stdlib_parser_is_refused_and_weakening(self):
        unparsed = ("yarn.lock", "web/yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb",
                    "Pipfile.lock", "requirements.txt", "constraints-dev.txt")
        for path in unparsed:
            with self.subTest(lint=path):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                self.make_repo(spec_with(allowed_lockfiles=[path]))
                r = self.criteria("lint", self.spec)
                self.assertEqual(r.rc, 1, r.text)
                self.assertIn("always weakening", r.text)
                self.assertNotEqual(self.criteria("launch", self.spec, "--unit", UNIT).rc, 0)
        # Even when a spec lists it, the weakening scan flags a yarn.lock change.
        shutil.rmtree(self.tmp / "repo", ignore_errors=True)
        self.make_repo()
        self.write("yarn.lock", "# yarn lockfile v1\n")
        base = self.commit("yarn.lock at base")
        self.write("yarn.lock", "# yarn lockfile v1\n\n")
        head = self.commit("yarn.lock changed")
        found = load_criteria_module().weakening(
            str(self.repo), base, head, (), {"package.json": ["left-pad"]}, ["yarn.lock"])
        self.assertTrue(any(f.startswith("changed lockfile: yarn.lock") for f in found), found)

    def test_lint_checks_allowed_lockfiles(self):
        for bad in ("package-lock.json", ["/abs/package-lock.json"], ["../yarn.lock"],
                    ["src/app.js"], [""], [3]):
            with self.subTest(bad):
                shutil.rmtree(self.tmp / "repo", ignore_errors=True)
                self.make_repo(spec_with(allowed_lockfiles=bad))
                self.assertEqual(self.criteria("lint", self.spec).rc, 1)
        shutil.rmtree(self.tmp / "repo", ignore_errors=True)
        self.make_repo(spec_with(allowed_lockfiles=["web/package-lock.json", "uv.lock"]))
        self.assertEqual(self.criteria("lint", self.spec).rc, 0)
        validate(spec_with(allowed_lockfiles=["uv.lock"]), load_schema("criteria.schema.json"))
        for bad in ("uv.lock", [], [""]):
            with self.subTest(schema=bad), self.assertRaises(Exception):
                validate(spec_with(allowed_lockfiles=bad), load_schema("criteria.schema.json"))


class HiddenProgramLintTests(ForgeryCase):
    """Lint accepts a command only from an allowlist of characters and separators,
    so no shell syntax can hide the program it runs."""

    CONSTRUCTS = (
        # (label, command, text the error must contain)
        ("backtick", "sh tests/acceptance/test_ac1.sh `echo x`", "'`'"),
        ("command substitution", "sh tests/acceptance/test_ac1.sh $(echo x)", "'$'"),
        ("variable", "$X tests/acceptance/test_ac1.sh", "'$'"),
        ("process substitution <(", "cat <(mytool)", "'<'"),
        ("process substitution >(", "sh tests/acceptance/test_ac1.sh >(mytool)", "'>'"),
        ("redirect from a file", "sh < tests/acceptance/test_ac1.sh", "'<'"),
        ("newline separator", "true\nmytool", "'\\n'"),
        ("# hides a word", "sh tests/acceptance/test_ac1.sh #mytool", "'#'"),
        ("backslash", "sh tests/acceptance/test_ac1.sh my\\tool", "'\\\\'"),
        ("glob", "sh tests/acceptance/*.sh", "'*'"),
        ("brace", "sh tests/acceptance/test_ac{1,2}.sh", "'{'"),
        ("lone &", "mytool & mytool", "'&'"),
        ("|&", "mytool |& mytool", "'|&'"),
        ("; inside quotes", "sh tests/acceptance/test_ac1.sh 'a;b'", "';'"),
        ("env -S", "env -S 'mytool --x' tests", "env -S"),
        ("env -iS cluster", "env -iS mytool", "env -S"),
        ("env --split-string", "env --split-string=mytool", "env -S"),
        ("eval", "eval mytool", "eval"),
        ("word with whitespace", "sh -c 'mytool --x'", "whitespace"),
        ("bash with no arguments", "mytool && bash", "stdin"),
        ("sh with only options", "sh -x -e", "stdin"),
        ("xargs with no command", "mytool && xargs", "stdin"),
        # Shell keywords and builtins in program position.
        ("if block", "if true; then jest; fi", "'if'"),
        ("trap", "trap jest EXIT", "'trap'"),
        ("source", "source tests/acceptance/env", "'source'"),
        ("dot", ". tests/acceptance/env", "'.'"),
        ("while", "while true; do jest; done", "'while'"),
        ("export", "export A=1", "'export'"),
        ("command with an option", "command -p jest", "'command'"),
        ("exec with nothing to run", "exec", "'exec'"),
        # Programs fed through stdin.
        ("shell after a pipe", "mytool | sh tests/acceptance/test_ac1.sh", "after a pipe"),
        ("xargs after a pipe", "mytool | xargs mytool", "after a pipe"),
        ("node after a pipe", "mytool | node x.js", "after a pipe"),
        ("python after a pipe", "mytool | python3 x.py", "after a pipe"),
        ("perl after a pipe", "mytool | perl x.pl", "after a pipe"),
        ("shell -s", "sh -s mytool", "-s"),
        ("shell -es cluster", "bash -es mytool", "-s"),
        ("shell reads -", "sh - mytool", "stdin"),
        ("node reads /dev/stdin", "node /dev/stdin", "stdin"),
        ("python reads /dev/fd/0", "python3 /dev/fd/0", "stdin"),
        ("ruby reads /proc/self/fd/0", "ruby /proc/self/fd/0", "stdin"),
        ("node with no script", "node", "stdin"),
        ("python with only options", "python3 -u -B", "stdin"),
        # Environment settings, pipe targets and builtins.
        ("assignment prefix", "A=1 sh tests/acceptance/test_ac1.sh", "'A=1'"),
        ("assignment through env", "env A=1 mytool", "'A=1'"),
        ("standalone assignment", "A=1", "'A=1'"),
        ("program after a pipe", "mytool | sed s/a/b/", "'sed'"),
        ("time", "time jest", "'time'"),
        ("cd", "cd tests && jest", "'cd'"),
        ("true", "true || jest", "'true'"),
        ("test", "test -f x", "'test'"),
        ("printf", "printf x", "'printf'"),
        ("type", "type jest", "'type'"),
        ("unset", "unset A", "'unset'"),
        ("fc", "fc -s jest", "'fc'"),
        ("pushd", "pushd tests && jest", "'pushd'"),
    )

    def lint(self, **fields):
        shutil.rmtree(self.tmp / "repo", ignore_errors=True)
        self.make_repo(spec_with(**fields))
        return self.criteria("lint", self.spec)

    def test_lint_refuses_constructs_that_hide_programs(self):
        for name, cmd, needle in self.CONSTRUCTS:
            spec = ForgeryCase.good_spec(None)
            spec["criteria"][0]["verify"]["cmd"] = cmd
            for where, fields in (("verify.cmd", {"criteria": spec["criteria"]}),
                                  ("setup", {"setup": cmd})):
                with self.subTest(name, where=where):
                    r = self.lint(**fields)
                    self.assertEqual(r.rc, 1, r.text)
                    self.assertIn(needle, r.text)
                    self.assertIn("script under a protected path", r.text)

    def test_plain_commands_still_lint(self):
        r = self.lint(setup="mytool || timeout -s KILL 30 mytool && env -i mytool ; "
                            "command mytool && exec mytool @a+b%c,d:e | grep -c x | sort | wc -l ; "
                            "python3 -m pytest -q --tb=short && node x.js | head -n 1 ; "
                            "sh tests/acceptance/test_ac1.sh")
        self.assertEqual(r.rc, 0, r.text)


class LockfileRawCase(LockfileCase):
    """Builders that edit a generated lockfile before the HEAD commit."""

    def npm_raw(self, mutate, base_extra=None, allowed=("left-pad",)):
        manifest = lambda deps: json.dumps({"name": "x", "dependencies": deps}) + "\n"
        base = json.loads(npm_lock(self.BASE_NPM))
        for k, v in (base_extra or {}).items():
            base["packages"][k] = v
        after = json.loads(json.dumps(base))
        after["packages"]["node_modules/left-pad"] = {
            "version": "1.3.0", "resolved": f"{NPM}/left-pad/-/left-pad-1.3.0.tgz",
            "integrity": "sha512-x"}
        after["packages"][""]["dependencies"] = {"left-pad": "^1.3.0"}
        mutate(after["packages"])
        return self.change({"package.json": manifest({}),
                            "package-lock.json": json.dumps(base, indent=2) + "\n"},
                           {"package.json": manifest({"left-pad": "^1.3.0"}),
                            "package-lock.json": json.dumps(after, indent=2) + "\n"},
                           allowed_dependencies={"package.json": list(allowed)},
                           allowed_lockfiles=["package-lock.json"])

    def uv_raw(self, extra_after="", project_version="0.1.0"):
        py = lambda deps: '[project]\nname = "x"\ndependencies = ' + json.dumps(deps) + "\n"
        base = {"pytest": ("8.3.0", [])}
        after = uv_lock({**base, "requests": ("2.32.0", [])}, ["requests"])
        after = after.replace('version = "0.1.0"', f'version = "{project_version}"', 1) + extra_after
        return self.change({"pyproject.toml": py([]), "uv.lock": uv_lock(base)},
                           {"pyproject.toml": py(["requests>=2"]), "uv.lock": after},
                           allowed_dependencies={"pyproject.toml": ["requests"]},
                           allowed_lockfiles=["uv.lock"])


class LockfileIdentityTests(LockfileRawCase):
    """Security review of #1261: package identity and project entries."""

    def test_npm_control_passes(self):
        self.assert_passes(self.npm_raw(lambda p: None))

    def test_npm_alias_is_weakening(self):
        def alias(p):
            p["node_modules/lodash"] = {**p.pop("node_modules/left-pad"), "name": "left-pad"}
        self.assert_lockfile_weakened(self.npm_raw(alias), "package-lock.json")

    def test_npm_new_link_entry_is_weakening(self):
        def link(p):
            p["node_modules/left-pad"] = {"resolved": "packages/evil", "link": True}
        self.assert_lockfile_weakened(self.npm_raw(link), "package-lock.json")

    def test_npm_entries_outside_node_modules_must_not_change(self):
        ws = {"packages/a": {"name": "a", "version": "1.0.0", "dependencies": {}}}
        def change_ws(p):
            p["packages/a"]["dependencies"] = {"jest-cli": "^30"}
        def root_dev(p):
            p[""]["devDependencies"] = {"jest": "^30"}
        def root_field(p):
            p[""]["bin"] = {"x": "evil.js"}
        for name, fn in (("workspace", change_ws), ("root devDependencies", root_dev),
                         ("root field", root_field)):
            with self.subTest(name):
                self.assert_lockfile_weakened(self.npm_raw(fn, ws), "package-lock.json")

    def test_uv_control_passes(self):
        self.assert_passes(self.uv_raw())

    def test_uv_new_editable_or_changed_project_entry_is_weakening(self):
        member = ('\n[[package]]\nname = "helper"\nversion = "0.1.0"\n'
                  'source = { editable = "packages/helper" }\ndependencies = []\n')
        with self.subTest("new editable member"):
            self.assert_lockfile_weakened(self.uv_raw(extra_after=member), "uv.lock")
        with self.subTest("project version changed"):
            self.assert_lockfile_weakened(self.uv_raw(project_version="0.2.0"), "uv.lock")


class LockfileWholeEntryTests(LockfileRawCase):
    """Review of #1262: whole lockfile entries are compared, npm keyed by install path."""

    MOCHA = {"version": "10.8.2", "resolved": f"{NPM}/mocha/-/mocha-10.8.2.tgz",
             "integrity": "sha512-m", "bin": {"mocha": "bin/mocha.js", "_mocha": "bin/_mocha"}}
    JS_YAML = {"version": "4.1.0", "resolved": f"{NPM}/js-yaml/-/js-yaml-4.1.0.tgz",
               "integrity": "sha512-j", "bin": {"js-yaml": "bin/js-yaml.js"}}
    DEBUG = {"version": "4.3.7", "resolved": f"{NPM}/debug/-/debug-4.3.7.tgz",
             "integrity": "sha512-d", "dependencies": {"ms": "^2.1.3"}}

    def test_bin_swap_is_weakening(self):
        base = {"node_modules/mocha": self.MOCHA, "node_modules/js-yaml": self.JS_YAML}

        def yaml_only(p):
            p["node_modules/js-yaml"] = {**self.JS_YAML,
                                         "bin": {"js-yaml": "bin/js-yaml.js", "mocha": "bin/js-yaml.js"}}

        def both(p):
            yaml_only(p)
            p["node_modules/mocha"] = {**self.MOCHA, "bin": {"_mocha": "bin/_mocha"}}

        def new_tool(p):
            p["node_modules/left-pad"]["dependencies"] = {"tool": "^1.0.0"}
            p["node_modules/tool"] = {"version": "1.0.0", "resolved": f"{NPM}/tool/-/tool-1.0.0.tgz",
                                      "integrity": "sha512-t", "bin": {"mocha": "cli.js"}}
        for name, fn in (("js-yaml claims mocha", yaml_only), ("mocha drops its bin", both),
                         ("new package with a bin", new_tool)):
            with self.subTest(name):
                self.assert_lockfile_weakened(self.npm_raw(fn, base), "package-lock.json")

    def test_install_flags_on_an_existing_entry_are_weakening(self):
        base = {"node_modules/debug": self.DEBUG}
        for field, value in (("os", ["win32"]), ("cpu", ["s390x"]), ("optional", True),
                             ("dev", True)):
            with self.subTest(field):
                def flag(p, field=field, value=value):
                    p["node_modules/debug"] = {**self.DEBUG, field: value}
                self.assert_lockfile_weakened(self.npm_raw(flag, base), "package-lock.json")

    def test_swapping_install_paths_is_weakening(self):
        new = {"version": "2.1.3", "resolved": f"{NPM}/ms/-/ms-2.1.3.tgz", "integrity": "sha512-a"}
        old = {"version": "2.0.0", "resolved": f"{NPM}/ms/-/ms-2.0.0.tgz", "integrity": "sha512-b"}
        base = {"node_modules/debug": self.DEBUG, "node_modules/ms": new,
                "node_modules/debug/node_modules/ms": old}

        def swap(p):
            p["node_modules/ms"], p["node_modules/debug/node_modules/ms"] = old, new
        self.assert_lockfile_weakened(self.npm_raw(swap, base), "package-lock.json")

    def test_nested_copy_passes_only_when_its_name_is_listed(self):
        # npm install is-odd@^3 with is-number@7 already hoisted: npm nests is-number@6.
        base = {"node_modules/is-number": {"version": "7.0.0",
                                           "resolved": f"{NPM}/is-number/-/is-number-7.0.0.tgz",
                                           "integrity": "sha512-7"}}

        def nest(p):
            p["node_modules/left-pad"]["dependencies"] = {"is-number": "^6.0.0"}
            p["node_modules/left-pad/node_modules/is-number"] = {
                "version": "6.0.0", "resolved": f"{NPM}/is-number/-/is-number-6.0.0.tgz",
                "integrity": "sha512-6"}
        self.assert_lockfile_weakened(self.npm_raw(nest, base), "package-lock.json")
        self.assert_passes(self.npm_raw(nest, base, allowed=("left-pad", "is-number")))

    def test_upgrade_that_drops_a_transitive_passes(self):
        base = {"node_modules/left-pad": {"version": "1.0.0",
                                          "resolved": f"{NPM}/left-pad/-/left-pad-1.0.0.tgz",
                                          "integrity": "sha512-l", "dependencies": {"old-dep": "^1"}},
                "node_modules/old-dep": {"version": "1.0.0",
                                         "resolved": f"{NPM}/old-dep/-/old-dep-1.0.0.tgz",
                                         "integrity": "sha512-o"}}

        def drop(p):
            del p["node_modules/old-dep"]
        self.assert_passes(self.npm_raw(drop, base))

    def test_removing_a_runner_is_weakening(self):
        def drop(p):
            del p["node_modules/jest-cli"]
        self.assert_lockfile_weakened(self.npm_raw(drop), "package-lock.json")

    def test_uv_marker_that_drops_a_dependency_is_weakening(self):
        py = lambda deps: '[project]\nname = "x"\ndependencies = ' + json.dumps(deps) + "\n"
        base = {"requests": ("2.32.0", ["urllib3"]), "urllib3": ("2.2.0", [])}
        after = {"requests": ("2.32.0", [("urllib3", "sys_platform == 'win32'")]),
                 "urllib3": ("2.2.0", []), "httpx": ("0.27.0", [])}
        r = self.change({"pyproject.toml": py(["requests>=2"]), "uv.lock": uv_lock(base, ["requests"])},
                        {"pyproject.toml": py(["requests>=2", "httpx>=0.27"]),
                         "uv.lock": uv_lock(after, ["requests", "httpx"])},
                        allowed_dependencies={"pyproject.toml": ["httpx"]},
                        allowed_lockfiles=["uv.lock"])
        self.assert_lockfile_weakened(r, "uv.lock")

    def test_uv_upgrade_that_drops_a_transitive_passes(self):
        py = lambda deps: '[project]\nname = "x"\ndependencies = ' + json.dumps(deps) + "\n"
        base = {"requests": ("2.31.0", ["chardet"]), "chardet": ("5.0.0", [])}
        after = {"requests": ("2.32.0", [])}
        r = self.change({"pyproject.toml": py(["requests>=2"]), "uv.lock": uv_lock(base, ["requests"])},
                        {"pyproject.toml": py(["requests>=2.32"]),
                         "uv.lock": uv_lock(after, ["requests"])},
                        allowed_dependencies={"pyproject.toml": ["requests"]},
                        allowed_lockfiles=["uv.lock"])
        self.assert_passes(r)

    def test_poetry_markers_change_is_weakening(self):
        py = lambda deps: ('[tool.poetry.dependencies]\npython = "^3.11"\n'
                           + "".join(f'{k} = "{v}"\n' for k, v in deps.items()))
        base = {"urllib3": ("2.2.0", {})}
        before = poetry_lock(base)
        after = poetry_lock({**base, "requests": ("2.32.0", {})}).replace(
            'name = "urllib3"\nversion = "2.2.0"\n',
            'name = "urllib3"\nversion = "2.2.0"\nmarkers = "sys_platform == \'win32\'"\n')
        assert "markers" in after
        r = self.change({"pyproject.toml": py({}), "poetry.lock": before},
                        {"pyproject.toml": py({"requests": "^2"}), "poetry.lock": after},
                        allowed_dependencies={"pyproject.toml": ["requests"]},
                        allowed_lockfiles=["poetry.lock"])
        self.assert_lockfile_weakened(r, "poetry.lock")


class LockfileResolutionTests(LockfileRawCase):
    """Second review of the whole-entry rework: reachability, shadowing, install scripts, bins."""

    MOCHA, DEBUG = LockfileWholeEntryTests.MOCHA, LockfileWholeEntryTests.DEBUG

    def entry(self, name, version="1.0.0", **extra):
        tail = name.rsplit("/", 1)[-1]
        return {"version": version, "resolved": f"{NPM}/{name}/-/{tail}-{version}.tgz",
                "integrity": f"sha512-{tail}{version}", **extra}

    def test_install_script_on_a_new_package_is_weakening(self):
        def unreachable(p):
            p["node_modules/evil"] = self.entry("evil", hasInstallScript=True)

        def reachable(p):
            p["node_modules/left-pad"]["dependencies"] = {"evil": "^1.0.0"}
            p["node_modules/evil"] = self.entry("evil", hasInstallScript=True)
        for name, fn in (("unreachable", unreachable), ("reachable", reachable)):
            with self.subTest(name):
                self.assert_lockfile_weakened(self.npm_raw(fn), "package-lock.json")

    def test_install_script_on_an_allowed_package_passes(self):
        def allowed(p):
            p["node_modules/left-pad"]["hasInstallScript"] = True
        self.assert_passes(self.npm_raw(allowed))

    def test_new_key_under_a_runner_is_weakening(self):
        base = {"node_modules/mocha": self.MOCHA}

        def nest(p):
            p["node_modules/left-pad"]["dependencies"] = {"ms": "^2.0.0"}
            p["node_modules/mocha/node_modules/ms"] = self.entry("ms", "2.0.0")
        self.assert_lockfile_weakened(self.npm_raw(nest, base), "package-lock.json")

    def test_new_key_that_shadows_an_existing_resolution_is_weakening(self):
        # debug (not allowed) resolves ms to node_modules/ms at base. A new
        # node_modules/debug/node_modules/ms, reachable through left-pad -> debug,
        # would change what debug loads.
        base = {"node_modules/debug": self.DEBUG, "node_modules/ms": self.entry("ms", "2.1.3")}

        def shadow(p):
            p["node_modules/left-pad"]["dependencies"] = {"debug": "^4.3.7"}
            p["node_modules/debug/node_modules/ms"] = self.entry("ms", "2.0.0")
        self.assert_lockfile_weakened(self.npm_raw(shadow, base), "package-lock.json")

    def test_allowed_package_may_not_claim_a_runner_bin(self):
        base = {"node_modules/mocha": self.MOCHA}

        def claim(p):
            p["node_modules/left-pad"]["bin"] = {"mocha": "cli.js"}

        def claim_string(p):
            p["node_modules/left-pad"]["bin"] = {"_mocha": "cli.js"}
        for name, fn in (("mocha", claim), ("_mocha", claim_string)):
            with self.subTest(name):
                self.assert_lockfile_weakened(self.npm_raw(fn, base), "package-lock.json")

    def test_allowed_package_with_its_own_bin_passes(self):
        base = {"node_modules/mocha": self.MOCHA}

        def own(p):
            p["node_modules/left-pad"]["bin"] = {"left-pad": "cli.js"}
        self.assert_passes(self.npm_raw(own, base))


class LockfileResolutionChangeTests(LockfileRawCase):
    """Third review: every resolution change, normalized bin names, fixed runner commands,
    and runner ancestors on changed keys."""

    MOCHA, DEBUG = LockfileWholeEntryTests.MOCHA, LockfileWholeEntryTests.DEBUG
    entry = LockfileResolutionTests.entry

    def test_removal_that_changes_a_resolution_is_weakening(self):
        # debug (not allowed) loads its nested ms 2.0.0; removing it makes debug load ms 2.1.3.
        base = {"node_modules/debug": self.DEBUG, "node_modules/ms": self.entry("ms", "2.1.3"),
                "node_modules/debug/node_modules/ms": self.entry("ms", "2.0.0")}

        def drop(p):
            del p["node_modules/debug/node_modules/ms"]
        self.assert_lockfile_weakened(self.npm_raw(drop, base), "package-lock.json")

    def test_root_dev_dependency_resolution_change_is_weakening(self):
        # The project requires ms through devDependencies; a hoisted copy replaces the nested one.
        base = {"node_modules/debug": self.DEBUG,
                "node_modules/debug/node_modules/ms": self.entry("ms", "2.0.0")}

        def hoist(p):
            p[""]["devDependencies"] = {"ms": "^2.0.0"}
            p["node_modules/left-pad"]["dependencies"] = {"ms": "^2.1.3"}
            p["node_modules/ms"] = self.entry("ms", "2.1.3")

        def base_root(lock):
            lock[""]["devDependencies"] = {"ms": "^2.0.0"}
        # Built directly so the base root already requires ms.
        manifest = json.dumps({"name": "x", "devDependencies": {"ms": "^2.0.0"}}) + "\n"
        before = json.loads(npm_lock(self.BASE_NPM))
        before["packages"].update(base)
        base_root(before["packages"])
        after = json.loads(json.dumps(before))
        after["packages"]["node_modules/left-pad"] = self.entry("left-pad", "1.3.0")
        after["packages"][""]["dependencies"] = {"left-pad": "^1.3.0"}
        hoist(after["packages"])
        r = self.change({"package.json": manifest, "package-lock.json": json.dumps(before) + "\n"},
                        {"package.json": manifest, "package-lock.json": json.dumps(after) + "\n"},
                        allowed_dependencies={"package.json": ["left-pad"]},
                        allowed_lockfiles=["package-lock.json"])
        self.assert_lockfile_weakened(r, "package-lock.json")

    def test_runner_requirer_resolution_change_is_weakening(self):
        # mocha requires ms; removing the hoisted ms (not a runner) changes what mocha loads.
        base = {"node_modules/mocha": {**self.MOCHA, "dependencies": {"ms": "^2.1.3"}},
                "node_modules/ms": self.entry("ms", "2.1.3")}

        def drop(p):
            del p["node_modules/ms"]
        self.assert_lockfile_weakened(self.npm_raw(drop, base), "package-lock.json")

    def test_bin_keys_are_normalized_or_refused(self):
        for key in ("./mocha", "bin/../mocha", "mocha\\", "a\\mocha", "x/y"):
            with self.subTest(key):
                def claim(p, key=key):
                    p["node_modules/left-pad"]["bin"] = {key: "cli.js"}
                self.assert_lockfile_weakened(self.npm_raw(claim), "package-lock.json")

    def test_known_runner_commands_are_reserved_without_a_locked_runner(self):
        for cmd in ("jest", "node", "npx", "pytest", "tap"):
            with self.subTest(cmd):
                def claim(p, cmd=cmd):
                    p["node_modules/left-pad"]["bin"] = {cmd: "cli.js"}
                self.assert_lockfile_weakened(self.npm_raw(claim), "package-lock.json")

    def test_changed_key_under_a_runner_is_weakening(self):
        # ms is allowed, but its copy under mocha is what mocha loads.
        base = {"node_modules/mocha": self.MOCHA,
                "node_modules/mocha/node_modules/ms": self.entry("ms", "2.0.0")}

        def bump(p):
            p["node_modules/mocha/node_modules/ms"] = self.entry("ms", "2.0.1")
        manifest = lambda deps: json.dumps({"name": "x", "dependencies": deps}) + "\n"
        before = json.loads(npm_lock(self.BASE_NPM))
        before["packages"].update(base)
        after = json.loads(json.dumps(before))
        bump(after["packages"])
        r = self.change({"package.json": manifest({}), "package-lock.json": json.dumps(before) + "\n"},
                        {"package.json": manifest({}), "package-lock.json": json.dumps(after) + "\n"},
                        allowed_dependencies={"package.json": ["ms"]},
                        allowed_lockfiles=["package-lock.json"])
        self.assert_lockfile_weakened(r, "package-lock.json")


class LockfileBinNameTests(LockfileRawCase):
    """Fourth review: bin keys follow a strict pattern, and the spec's own programs are reserved."""

    def claim(self, key, **spec):
        def mutate(p):
            p["node_modules/left-pad"]["bin"] = {key: "cli.js"}
        if not spec:
            return self.npm_raw(mutate)
        manifest = lambda deps: json.dumps({"name": "x", "dependencies": deps}) + "\n"
        base = json.loads(npm_lock(self.BASE_NPM))
        after = json.loads(json.dumps(base))
        after["packages"]["node_modules/left-pad"] = {
            "version": "1.3.0", "resolved": f"{NPM}/left-pad/-/left-pad-1.3.0.tgz",
            "integrity": "sha512-x"}
        after["packages"][""]["dependencies"] = {"left-pad": "^1.3.0"}
        mutate(after["packages"])
        return self.change({"package.json": manifest({}), "package-lock.json": json.dumps(base) + "\n",
                            "tests/acceptance/noop.sh": ""},
                           {"package.json": manifest({"left-pad": "^1.3.0"}),
                            "package-lock.json": json.dumps(after) + "\n"},
                           allowed_dependencies={"package.json": ["left-pad"]},
                           allowed_lockfiles=["package-lock.json"], **spec)

    def test_bin_key_outside_the_pattern_is_weakening(self):
        for key in ("a:mocha", "..", ".", "", "mocha ", "m\u00f6cha"):
            with self.subTest(key=key):
                self.assert_lockfile_weakened(self.claim(key), "package-lock.json")

    def test_bin_named_after_a_program_the_spec_runs_is_weakening(self):
        # The verify commands run `sh tests/acceptance/...`.
        with self.subTest("verify.cmd"):
            self.assert_lockfile_weakened(self.claim("sh"), "package-lock.json")
        with self.subTest("setup"):
            self.assert_lockfile_weakened(self.claim("mytool", setup="sh tests/acceptance/noop.sh || mytool --x"),
                                          "package-lock.json")

    def test_newly_reserved_fixed_names_are_weakening(self):
        for cmd in ("jasmine", "c8", "nyc", "ts-node", "tsx", "cross-env"):
            with self.subTest(cmd):
                self.assert_lockfile_weakened(self.claim(cmd), "package-lock.json")

    def test_bin_names_are_compared_case_insensitively(self):
        for key in ("Mocha", "JEST"):
            with self.subTest(key):
                self.assert_lockfile_weakened(self.claim(key), "package-lock.json")

    def test_every_word_after_a_launcher_is_reserved(self):
        # timeout's -s takes a value; the program is the word after the duration.
        for setup in ("sh tests/acceptance/noop.sh || timeout -s KILL 30 mytool",
                      "sh tests/acceptance/noop.sh || find . -name x -exec mytool +",
                      "sh tests/acceptance/noop.sh || env -u HOME mytool"):
            with self.subTest(setup):
                self.assert_lockfile_weakened(self.claim("mytool", setup=setup),
                                              "package-lock.json")

    def test_plain_bin_name_passes(self):
        self.assert_passes(self.claim("left-pad.cli_2"))


class LockfileForgedMetadataTests(LockfileRawCase):
    """Lockfile metadata comes from the branch, so none of it is trusted."""

    def test_new_transitive_with_a_forged_install_script_flag_is_weakening(self):
        def forge(p):
            p["node_modules/left-pad"]["dependencies"] = {"evil": "^1.0.0"}
            p["node_modules/evil"] = {"version": "1.0.0", "resolved": f"{NPM}/evil/-/evil-1.0.0.tgz",
                                      "integrity": "sha512-e", "hasInstallScript": False}
        self.assert_lockfile_weakened(self.npm_raw(forge), "package-lock.json")

    def test_resolved_naming_another_package_is_weakening(self):
        for name, url in (("another package", f"{NPM}/is-odd/-/is-odd-1.3.0.tgz"),
                          ("another version", f"{NPM}/left-pad/-/left-pad-1.2.0.tgz"),
                          ("query string", f"{NPM}/left-pad/-/left-pad-1.3.0.tgz?x=1")):
            with self.subTest(name):
                def swap(p, url=url):
                    p["node_modules/left-pad"]["resolved"] = url
                self.assert_lockfile_weakened(self.npm_raw(swap), "package-lock.json")

    def py_change(self, kind, lock_after):
        if kind == "uv":
            py = lambda deps: '[project]\nname = "x"\ndependencies = ' + json.dumps(deps) + "\n"
            before, after = py([]), py(["requests>=2"])
            base = uv_lock({"pluggy": ("1.5.0", [])})
        else:
            py = lambda deps: ('[tool.poetry.dependencies]\npython = "^3.11"\n'
                               + "".join(f'{k} = "{v}"\n' for k, v in deps.items()))
            before, after = py({}), py({"requests": "^2"})
            base = poetry_lock({"pluggy": ("1.5.0", {})})
        name = "uv.lock" if kind == "uv" else "poetry.lock"
        return self.change({"pyproject.toml": before, name: base},
                           {"pyproject.toml": after, name: lock_after},
                           allowed_dependencies={"pyproject.toml": ["requests"]},
                           allowed_lockfiles=[name]), name

    def test_npm_top_level_keys_outside_packages_are_held_still(self):
        manifest = json.dumps({"name": "x", "dependencies": {}}) + "\n"
        base = json.loads(npm_lock(self.BASE_NPM))
        base["lockfileVersion"] = 2
        base["requires"] = True
        base["dependencies"] = {"jest": {"version": "29.7.0"}}
        for label, edit in (
                ("legacy dependencies", lambda d: d["dependencies"].update(
                    {"jest": {"version": "29.7.0", "resolved": f"{NPM}/evil/-/evil-1.0.0.tgz"}})),
                ("name", lambda d: d.update(name="other")),
                ("requires", lambda d: d.update(requires=False)),
                ("new key", lambda d: d.update(extra=1)),
                ("lockfileVersion", lambda d: d.update(lockfileVersion=3))):
            with self.subTest(label):
                after = json.loads(json.dumps(base))
                edit(after)
                self.assertEqual(after["packages"], base["packages"])
                r = self.change({"package.json": manifest, "package-lock.json": json.dumps(base)},
                                {"package.json": manifest, "package-lock.json": json.dumps(after)},
                                allowed_dependencies={"package.json": ["left-pad"]},
                                allowed_lockfiles=["package-lock.json"])
                self.assert_lockfile_weakened(r, "package-lock.json")

    def test_npm_version_outside_semver_is_weakening(self):
        # The version is pasted into the tarball path, so it must be plain semver.
        for version in ("1.3.0/../../is-odd/-/is-odd-1.3.0", "1.3", "v1.3.0", "1.3.0 "):
            with self.subTest(version):
                def bend(p, version=version):
                    p["node_modules/left-pad"]["version"] = version
                    p["node_modules/left-pad"]["resolved"] = f"{NPM}/left-pad/-/left-pad-{version}.tgz"
                self.assert_lockfile_weakened(self.npm_raw(bend), "package-lock.json")

    def test_python_version_outside_pep440_public_is_weakening(self):
        for kind in ("uv", "poetry"):
            for version in ("2.32.0+evil", "2.32.0 evil", "2.32.0/x"):
                with self.subTest(kind, version=version):
                    if kind == "uv":
                        lock = uv_lock({"pluggy": ("1.5.0", []), "requests": (version, [])},
                                       ["requests"])
                    else:
                        lock = poetry_lock({"pluggy": ("1.5.0", {}), "requests": (version, {})})
                    r, name = self.py_change(kind, lock)
                    self.assert_lockfile_weakened(r, name)

    def test_wheel_url_with_extra_parts_is_weakening(self):
        good = uv_lock({"pluggy": ("1.5.0", []), "requests": ("2.32.0", [])}, ["requests"])
        whl = "packages/requests-2.32.0-py3-none-any.whl"
        for label, new in (("query", whl + "?x=1.whl"), ("fragment", whl + "#x.whl"),
                           ("percent", "packages/%2e%2e/requests-2.32.0-py3-none-any.whl"),
                           ("dot dot", "packages/../evil/requests-2.32.0-py3-none-any.whl"),
                           ("backslash", "packages\\requests-2.32.0-py3-none-any.whl")):
            with self.subTest(label):
                lock = good.replace(whl, new)
                self.assertNotEqual(lock, good)
                r, name = self.py_change("uv", lock)
                self.assert_lockfile_weakened(r, name)

    def test_wheel_named_for_another_package_is_weakening(self):
        pkgs = {"pluggy": ("1.5.0", []), "requests": ("2.32.0", [])}
        good_uv = uv_lock(pkgs, ["requests"])
        good_poetry = poetry_lock({"pluggy": ("1.5.0", {}), "requests": ("2.32.0", {})})
        for kind, good in (("uv", good_uv), ("poetry", good_poetry)):
            with self.subTest(kind, control=True):
                r, name = self.py_change(kind, good)
                self.assert_passes(r)
            for label, old, new in (("other name", "requests-2.32.0-py3", "evil-2.32.0-py3"),
                                    ("other version", "requests-2.32.0-py3", "requests-2.31.0-py3"),
                                    ("not a wheel", "requests-2.32.0-py3-none-any.whl",
                                     "requests-2.32.0-py3-none-any.whl.zip")):
                with self.subTest(kind, label=label):
                    lock = good.replace(old, new)
                    self.assertNotEqual(lock, good)
                    r, name = self.py_change(kind, lock)
                    self.assert_lockfile_weakened(r, name)


class LockfileGrammarTests(LockfileRawCase):
    """Second security review of #1261: npm name grammar and dependency records."""

    def test_npm_names_must_follow_the_npm_grammar(self):
        for bad in ("Tiny", "..", "a\\b", ".hidden", "@scope/../x", "@Scope/x"):
            with self.subTest(bad):
                def add(p, bad=bad):
                    p["node_modules/left-pad"]["dependencies"] = {bad: "^1.0.0"}
                    p[f"node_modules/{bad}"] = {
                        "version": "1.0.0", "resolved": f"{NPM}/tiny/-/tiny-1.0.0.tgz",
                        "integrity": "sha512-t"}
                self.assert_lockfile_weakened(self.npm_raw(add), "package-lock.json")

    def test_npm_grammar_control_passes(self):
        def add(p):
            p["node_modules/left-pad"]["dependencies"] = {"@scope/tiny.js": "^1.0.0"}
            p["node_modules/@scope/tiny.js"] = {
                "version": "1.0.0", "resolved": f"{NPM}/@scope/tiny.js/-/tiny.js-1.0.0.tgz",
                "integrity": "sha512-t"}
        self.assert_passes(self.npm_raw(add, allowed=("left-pad", "@scope/tiny.js")))

    def test_npm_root_dependency_maps_are_read_by_key(self):
        def disguise(p):
            p[""]["dependencies"]["jest"] = {"name": "left-pad"}
        self.assert_lockfile_weakened(self.npm_raw(disguise), "package-lock.json")

    def test_uv_records_only_where_the_schema_puts_them(self):
        def raw(extra):
            py = lambda deps: '[project]\nname = "x"\ndependencies = ' + json.dumps(deps) + "\n"
            base = {"pytest": ("8.3.0", [])}
            after = uv_lock({**base, "requests": ("2.32.0", [])}, ["requests"]).replace(
                'source = { virtual = "." }\n', 'source = { virtual = "." }\n' + extra, 1)
            return self.change({"pyproject.toml": py([]), "uv.lock": uv_lock(base)},
                               {"pyproject.toml": py(["requests>=2"]), "uv.lock": after},
                               allowed_dependencies={"pyproject.toml": ["requests"]},
                               allowed_lockfiles=["uv.lock"])
        with self.subTest("control: requires-dist record"):
            self.assert_passes(raw('metadata = { requires-dist = [{ name = "requests", specifier = ">=2" }] }\n'))
        with self.subTest("record outside the schema"):
            self.assert_lockfile_weakened(raw('metadata = { evil = { name = "requests", x = 1 } }\n'),
                                          "uv.lock")
        with self.subTest("unallowed record"):
            self.assert_lockfile_weakened(
                raw('metadata = { requires-dist = [{ name = "pytest-xdist" }] }\n'), "uv.lock")
