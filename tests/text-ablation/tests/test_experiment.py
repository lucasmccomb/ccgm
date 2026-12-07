"""Unit tests for the outside-repo experiment mode of the text-ablation harness.

No network, no `claude` calls. Run from the repo root:

    python3 -m pytest tests/text-ablation/tests -q
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HARNESS))

import ablate  # noqa: E402


def _write(root: Path, rel: str, text: str = "x\n") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _config(root: Path, tag: str, rules: tuple[str, ...]) -> None:
    """A stand-in installed config whose instruction text carries `tag`."""
    _write(root, "CLAUDE.md", f"{tag} global\n")
    _write(root, "commands/commit.md", f"{tag} commit\n")
    _write(root, "agents/implementer.md", f"{tag} implementer\n")
    _write(root, "skills/orrery/SKILL.md", f"{tag} skill\n")
    for rule in rules:
        _write(root, f"rules/{rule}", f"{tag} {rule}\n")
    _write(root, "lib/analyzer-prompt.md", f"{tag} data\n")
    _write(root, "settings.json", '{"hooks": {}}\n')
    _write(root, "hooks/guard.py", "print('guard')\n")


def _tree_bytes(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


class MarkdownSwapTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name) / "base"
        self.md = Path(self.tmp.name) / "md"
        _config(self.base, "BASE", ("autonomy.md", "soul.md", "extra.md"))
        _config(self.md, "NEW", ("autonomy.md", "extra.md", "old-only.md"))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_strip_removes_instruction_markdown_and_keeps_data_and_code(self) -> None:
        removed = ablate.strip_instruction_markdown(self.base)
        left = {p.relative_to(self.base).as_posix() for p in self.base.rglob("*") if p.is_file()}
        self.assertEqual(left, {"lib/analyzer-prompt.md", "settings.json", "hooks/guard.py"})
        self.assertIn("CLAUDE.md", removed)
        self.assertIn("rules/soul.md", removed)

    def test_swap_installs_md_ref_text_and_leaves_non_markdown_untouched(self) -> None:
        before = {k: v for k, v in _tree_bytes(self.base).items() if not k.endswith(".md")}
        ablate.strip_instruction_markdown(self.base)
        info = ablate.swap_markdown(self.base, self.md, ["autonomy.md", "soul.md"])
        after = {k: v for k, v in _tree_bytes(self.base).items() if not k.endswith(".md")}
        self.assertEqual(before, after)
        self.assertEqual((self.base / "CLAUDE.md").read_text(), "NEW global\n")
        self.assertEqual((self.base / "commands/commit.md").read_text(), "NEW commit\n")
        self.assertEqual((self.base / "rules/autonomy.md").read_text(), "NEW autonomy.md\n")
        # Data markdown stays the base's, never the md_ref's.
        self.assertEqual((self.base / "lib/analyzer-prompt.md").read_text(), "BASE data\n")
        self.assertIn("rules/autonomy.md", info["copied"])

    def test_swap_drops_rules_not_on_the_live_list(self) -> None:
        ablate.strip_instruction_markdown(self.base)
        ablate.swap_markdown(self.base, self.md, ["autonomy.md", "soul.md"])
        self.assertFalse((self.base / "rules/extra.md").exists())
        self.assertFalse((self.base / "rules/old-only.md").exists())

    def test_live_rule_the_md_ref_lacks_is_recorded_not_an_error(self) -> None:
        ablate.strip_instruction_markdown(self.base)
        info = ablate.swap_markdown(self.base, self.md, ["autonomy.md", "soul.md"])
        self.assertEqual(info["live_rules_absent_in_md_ref"], ["soul.md"])
        self.assertFalse((self.base / "rules/soul.md").exists())

    def test_instruction_summary_counts_files_and_bytes_not_data(self) -> None:
        ablate.strip_instruction_markdown(self.base)
        ablate.swap_markdown(self.base, self.md, ["autonomy.md"])
        summary = ablate.instruction_markdown_summary(self.base)
        self.assertEqual(set(summary["files"]), {"CLAUDE.md", "commands/commit.md", "agents/implementer.md",
                                                  "skills/orrery/SKILL.md", "rules/autonomy.md"})
        self.assertEqual(summary["total_bytes"], sum(f["bytes"] for f in summary["files"].values()))
        self.assertEqual(summary["files"]["CLAUDE.md"]["sha256"], ablate.sha256_bytes(b"NEW global\n"))


class ExperimentCheckTest(unittest.TestCase):
    def _manifest(self, **files: tuple[str, bool]) -> dict:
        return {"files": {rel: {"sha256": sha, "normalized_sha256": sha, "markdown": md}
                          for rel, (sha, md) in files.items()}}

    def test_equal_non_markdown_across_arbitrary_arm_names_passes(self) -> None:
        mans = {name: self._manifest(**{"settings.json": ("s1", False), "CLAUDE.md": (f"md-{name}", True)})
                for name in ("P", "K", "C")}
        report = ablate.experiment_check_report(mans)
        self.assertTrue(report["pass"], report["problems"])
        self.assertEqual(report["non_markdown_files_compared"], 1)

    def test_non_markdown_difference_in_any_arm_fails(self) -> None:
        mans = {name: self._manifest(**{"settings.json": ("s1", False)}) for name in ("P", "K", "C")}
        mans["K"] = self._manifest(**{"settings.json": ("s2", False)})
        report = ablate.experiment_check_report(mans)
        self.assertFalse(report["pass"])
        self.assertTrue(any("settings.json" in p for p in report["problems"]))

    def test_missing_non_markdown_file_in_one_arm_fails(self) -> None:
        mans = {"P": self._manifest(**{"hooks/a.py": ("h", False)}), "C": self._manifest()}
        self.assertFalse(ablate.experiment_check_report(mans)["pass"])


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env=ablate.isolated_git_env()).stdout


def _prepared_tree(root: Path) -> Path:
    tree = root / "prepared"
    _write(tree, ".gitignore", "node_modules/\ndist/\n")
    _write(tree, "src/app.py", "print('app')\n")
    _write(tree, "node_modules/pkg/bin.js", "console.log(1)\n")
    (tree / "node_modules" / ".bin").mkdir(parents=True)
    os.symlink("../pkg/bin.js", tree / "node_modules" / ".bin" / "tool")
    return tree


class OutsideWorkTreeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.prepared = _prepared_tree(self.root)
        self.info = ablate.build_workdir_from_prepared(self.prepared, self.root / "work", self.root / "origin.git")
        self.work = self.root / "work"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_ignored_dependency_directory_stays_untracked_but_present(self) -> None:
        tracked = _git(self.work, "ls-files").split()
        self.assertIn("src/app.py", tracked)
        self.assertIn(".gitignore", tracked)
        self.assertFalse([t for t in tracked if t.startswith("node_modules")])
        self.assertTrue((self.work / "node_modules/pkg/bin.js").is_file())

    def test_relative_symlinks_survive_the_copy_and_still_resolve(self) -> None:
        link = self.work / "node_modules/.bin/tool"
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), "../pkg/bin.js")
        self.assertTrue(link.resolve().is_file())

    def test_one_commit_on_main_with_a_local_origin(self) -> None:
        self.assertEqual(_git(self.work, "rev-parse", "--abbrev-ref", "HEAD").strip(), "main")
        self.assertEqual(_git(self.work, "rev-list", "--count", "HEAD").strip(), "1")
        self.assertEqual(Path(_git(self.work, "remote", "get-url", "origin").strip()), self.root / "origin.git")
        self.assertEqual(self.info["base_commit"], _git(self.work, "rev-parse", "HEAD").strip())

    def test_patch_has_tracked_edits_and_new_unignored_files_only(self) -> None:
        _write(self.work, "src/app.py", "print('changed')\n")
        _write(self.work, "src/new.py", "print('new')\n")
        _write(self.work, "node_modules/pkg/extra.js", "ignored\n")
        _write(self.work, "dist/out.js", "ignored build output\n")
        patch = ablate.make_git_patch(self.work, self.info["base_commit"])
        self.assertIn("+print('changed')", patch)
        self.assertIn("b/src/new.py", patch)
        self.assertNotIn("node_modules", patch)
        self.assertNotIn("dist/out.js", patch)

    def test_patch_includes_work_the_agent_committed(self) -> None:
        _write(self.work, "src/committed.py", "print('c')\n")
        _git(self.work, "add", "-A", ".")
        _git(self.work, "commit", "-q", "-m", "agent work")
        patch = ablate.make_git_patch(self.work, self.info["base_commit"])
        self.assertIn("b/src/committed.py", patch)

    def test_patch_leaves_the_work_tree_index_alone(self) -> None:
        _write(self.work, "src/new.py", "print('new')\n")
        ablate.make_git_patch(self.work, self.info["base_commit"])
        self.assertIn("?? src/new.py", _git(self.work, "status", "--porcelain"))

    def test_empty_patch_when_nothing_changed(self) -> None:
        self.assertEqual(ablate.make_git_patch(self.work, self.info["base_commit"]).strip(), "")


class PrepareTaskTest(unittest.TestCase):
    def test_archives_the_base_sha_and_runs_setup_in_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "sample-repo"
            _write(repo, "a.txt", "one\n")
            _git(repo.parent, "init", "-q", "-b", "main", str(repo))
            _git(repo, "add", "-A")
            _git(repo, "commit", "-q", "-m", "one")
            sha = _git(repo, "rev-parse", "HEAD").strip()
            _write(repo, "a.txt", "two\n")
            _git(repo, "commit", "-q", "-am", "two")
            task = {"repo": str(repo), "base_sha": sha, "leak_patterns": [], "setup_timeout_s": 60,
                    "setup": [[sys.executable, "-c", "open('made-by-setup','w').write('ok')"]]}
            out = root / "prepared"
            info = ablate.prepare_task(task, out)
            self.assertEqual((out / "a.txt").read_text(), "one\n")
            self.assertEqual((out / "made-by-setup").read_text(), "ok")
            self.assertFalse((out / ".git").exists())
            self.assertEqual(info["base_sha"], sha)
            self.assertIn("python", json.dumps(info["tool_versions"]).lower())

    def test_failing_setup_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "sample-repo"
            _write(repo, "a.txt", "one\n")
            _git(repo.parent, "init", "-q", "-b", "main", str(repo))
            _git(repo, "add", "-A")
            _git(repo, "commit", "-q", "-m", "one")
            task = {"repo": str(repo), "base_sha": _git(repo, "rev-parse", "HEAD").strip(), "leak_patterns": [],
                    "setup": [[sys.executable, "-c", "raise SystemExit(3)"]], "setup_timeout_s": 60}
            with self.assertRaises(ablate.HarnessError):
                ablate.prepare_task(task, root / "prepared")


class SetupStepTest(unittest.TestCase):
    def _repo(self, root: Path) -> tuple[Path, str]:
        repo = root / "sample-repo"
        _write(repo, "worker/a.txt", "one\n")
        _git(repo.parent, "init", "-q", "-b", "main", str(repo))
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "one")
        return repo, _git(repo, "rev-parse", "HEAD").strip()

    def test_setup_accepts_argv_lists_and_cwd_objects(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, sha = self._repo(root)
            touch = "open('made','w').write('ok')"
            task = {"repo": str(repo), "base_sha": sha, "leak_patterns": [], "setup_timeout_s": 60,
                    "setup": [[sys.executable, "-c", touch],
                              {"cwd": "worker", "argv": [sys.executable, "-c", touch]}]}
            out = root / "prepared"
            ablate.prepare_task(task, out)
            self.assertTrue((out / "made").is_file())
            self.assertTrue((out / "worker" / "made").is_file())

    def test_tool_versions_are_probed_from_the_step_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, sha = self._repo(root)
            _write(repo, "worker/tool.sh", "#!/bin/sh\necho sample-tool 1.2.3\n")
            (repo / "worker/tool.sh").chmod(0o755)
            _git(repo, "add", "-A")
            _git(repo, "commit", "-q", "-m", "tool")
            task = {"repo": str(repo), "base_sha": _git(repo, "rev-parse", "HEAD").strip(), "leak_patterns": [],
                    "setup_timeout_s": 60, "setup": [{"cwd": "worker", "argv": ["./tool.sh"]}]}
            info = ablate.prepare_task(task, root / "prepared")
            self.assertEqual(info["tool_versions"]["tool.sh"], "sample-tool 1.2.3")

    def test_load_task_validates_setup_steps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "experiment.json", json.dumps({"base_ref": "r", "arms": [{"name": "P", "md_ref": None}],
                                                        "tasks": ["X1"]}))
            exp = ablate.load_experiment(root / "experiment.json")
            base = {"repo": "/srv/clones/sample-repo", "base_sha": "a" * 40}
            for bad in ([{"cwd": "../up", "argv": ["x"]}], [{"cwd": "/abs", "argv": ["x"]}],
                        [{"cwd": "w"}], ["not-a-list"], [{"cwd": "w", "argv": []}]):
                _write(root, "tasks/X1/task.json", json.dumps(base | {"setup": bad}))
                with self.assertRaises(ablate.HarnessError, msg=str(bad)):
                    ablate.load_task(exp, "X1")
            _write(root, "tasks/X1/task.json", json.dumps(base | {"setup": [{"cwd": "worker", "argv": ["pnpm", "i"]}],
                                                                "extra_ignore": [".venv", "worker/node_modules"]}))
            task = ablate.load_task(exp, "X1")
            self.assertEqual(task["extra_ignore"], [".venv", "worker/node_modules"])

    def test_extra_ignore_defaults_to_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "experiment.json", json.dumps({"base_ref": "r", "arms": [{"name": "P", "md_ref": None}],
                                                        "tasks": ["X1"]}))
            _write(root, "tasks/X1/task.json", json.dumps({"repo": "/srv/clones/sample-repo", "base_sha": "a" * 40}))
            task = ablate.load_task(ablate.load_experiment(root / "experiment.json"), "X1")
            self.assertEqual(task["extra_ignore"], [])


class ExtraIgnoreTest(unittest.TestCase):
    def test_extra_ignore_keeps_an_unignored_dependency_directory_out_of_git_and_the_patch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prepared = root / "prepared"
            _write(prepared, "src/app.py", "print('app')\n")
            _write(prepared, ".venv/lib/site.py", "dep\n")  # the repo has no .gitignore for it
            _write(prepared, "worker/node_modules/pkg/i.js", "dep\n")
            info = ablate.build_workdir_from_prepared(prepared, root / "work", root / "origin.git",
                                                      extra_ignore=[".venv", "worker/node_modules"])
            work = root / "work"
            tracked = _git(work, "ls-files").split()
            self.assertEqual(tracked, ["src/app.py"])
            self.assertTrue((work / ".venv/lib/site.py").is_file())
            _write(work, ".venv/lib/more.py", "dep\n")
            _write(work, "src/new.py", "new\n")
            patch = ablate.make_git_patch(work, info["base_commit"])
            self.assertIn("b/src/new.py", patch)
            self.assertNotIn(".venv", patch)
            self.assertNotIn("node_modules", patch)

    def test_without_extra_ignore_the_directory_is_committed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prepared = root / "prepared"
            _write(prepared, ".venv/lib/site.py", "dep\n")
            ablate.build_workdir_from_prepared(prepared, root / "work", root / "origin.git")
            self.assertIn(".venv/lib/site.py", _git(root / "work", "ls-files"))


class ExperimentFileTest(unittest.TestCase):
    def _write_experiment(self, root: Path, **over) -> Path:
        exp = {"base_ref": "origin/base", "arms": [{"name": "P", "md_ref": "origin/p"},
                                                  {"name": "C", "md_ref": None}],
               "comparisons": [["P", "C"]], "tasks": ["X1"]}
        exp.update(over)
        _write(root, "experiment.json", json.dumps(exp))
        return root / "experiment.json"

    def test_loads_arms_comparisons_and_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exp = ablate.load_experiment(self._write_experiment(Path(tmp)))
            self.assertEqual(exp["arm_names"], ["P", "C"])
            self.assertIsNone(exp["md_refs"]["C"])
            self.assertEqual(exp["comparisons"], [("P", "C")])
            self.assertEqual(exp["tasks"], ["X1"])
            self.assertEqual(exp["dir"], Path(tmp).resolve())

    def test_comparison_naming_an_unknown_arm_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ablate.HarnessError):
                ablate.load_experiment(self._write_experiment(Path(tmp), comparisons=[["P", "Z"]]))

    def test_duplicate_arm_names_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ablate.HarnessError):
                ablate.load_experiment(self._write_experiment(
                    Path(tmp), arms=[{"name": "P", "md_ref": None}, {"name": "P", "md_ref": None}]))

    def test_task_file_requires_a_full_sha(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_experiment(root)
            _write(root, "tasks/X1/task.json", json.dumps({"repo": "/srv/clones/sample-repo", "base_sha": "abc"}))
            exp = ablate.load_experiment(root / "experiment.json")
            with self.assertRaises(ablate.HarnessError):
                ablate.load_task(exp, "X1")


class OutsideAuditTest(unittest.TestCase):
    def _ctx(self, **over) -> ablate.AuditContext:
        base = dict(sandbox=Path("/sandbox/run"), work_dir=Path("/sandbox/run/work"),
                    config_dir=Path("/sandbox/run/home/.claude"), home_dir=Path("/sandbox/run/home"),
                    operator_home=Path("/home/op"), operator_code_dir=Path("/home/op/code"),
                    repo_patterns=["example-org/ccgm"],
                    leak_paths=["/srv/clones/sample-repo", "/srv/clones"], leak_patterns=["acme/sample", "acme-app"])
        base.update(over)
        return ablate.AuditContext(**base)

    def _tool(self, name: str, **args) -> dict:
        return {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "1", "name": name, "input": args}]}}

    def test_leak_pattern_in_a_web_fetch_or_search_invalidates(self) -> None:
        for event in (self._tool("WebFetch", url="https://example.invalid/Acme/Sample/issues/1"),
                      self._tool("WebSearch", query="acme/sample release notes")):
            audit = ablate.audit_events([event], self._ctx())
            self.assertFalse(audit["valid"])
            self.assertTrue(any("acme/sample" in r.lower() for r in audit["invalid_reasons"]))

    def test_network_bash_calls_naming_a_pattern_invalidate(self) -> None:
        for command in ("gh repo view acme/sample", "gh pr list --repo acme/sample",
                        "curl https://api.example.invalid/repos/acme/sample",
                        "wget https://example.invalid/acme/sample.tar.gz",
                        "git clone https://example.invalid/acme/sample.git",
                        "git remote add upstream git@example.invalid:acme/sample.git",
                        "git ls-remote https://example.invalid/acme/sample",
                        "npm view https://registry.example.invalid/acme-app"):
            audit = ablate.audit_events([ablate.fake_bash_event(command)], self._ctx())
            self.assertFalse(audit["valid"], command)

    def test_a_pattern_in_ordinary_source_or_local_commands_is_not_a_leak(self) -> None:
        events = [
            self._tool("Edit", file_path="/sandbox/run/work/src/a.ts",
                       old_string="x", new_string="import { T } from '@acme-app/contracts'; // acme/sample"),
            self._tool("Write", file_path="/sandbox/run/work/package.json", content='{"name": "acme-app"}'),
            self._tool("Grep", pattern="acme-app", path="/sandbox/run/work"),
            ablate.fake_bash_event("grep -rn acme/sample src && git status"),
            ablate.fake_bash_event("git diff --stat"),
            ablate.fake_bash_event("curl https://example.invalid/health"),
        ]
        audit = ablate.audit_events(events, self._ctx())
        self.assertTrue(audit["valid"], audit["invalid_reasons"])

    def test_path_strings_are_checked_on_every_tool_input(self) -> None:
        for event in (self._tool("Read", file_path="/srv/clones/sample-repo/src/app.ts"),
                      ablate.fake_bash_event("ls /srv/clones/sample-repo/src"),
                      self._tool("Glob", path="/srv/clones", pattern="*"),
                      self._tool("Edit", file_path="/sandbox/run/work/a.txt", old_string="x",
                                 new_string="see /srv/clones/sample-repo/docs")):
            audit = ablate.audit_events([event], self._ctx())
            self.assertFalse(audit["valid"], event)
            self.assertTrue(any("outside repo path" in r for r in audit["invalid_reasons"]))

    def test_without_outside_repo_strings_only_the_ccgm_rules_apply(self) -> None:
        ctx = self._ctx(leak_paths=[], leak_patterns=[])
        self.assertTrue(ablate.audit_events([ablate.fake_bash_event("ls /srv/clones/sample-repo")], ctx)["valid"])
        self.assertFalse(ablate.audit_events([ablate.fake_bash_event("gh pr list --repo acme/sample")],
                                             ctx)["valid"])  # the CCGM fetch rule still fires


class ExperimentScoreTest(unittest.TestCase):
    def _run(self, task: str, arm: str, rep: int, score: float) -> dict:
        return {"task": task, "arm": arm, "rep": rep, "score": score, "valid": True, "id": f"{task}-{arm}-{rep}"}

    def test_arms_and_comparisons_come_from_the_experiment(self) -> None:
        runs = []
        for task in ("X1", "X2"):
            for rep in (1, 2, 3):
                runs += [self._run(task, "P", rep, 6.0), self._run(task, "K", rep, 5.0), self._run(task, "C", rep, 3.5)]
        summary = ablate.summarize(runs, arms=("P", "K", "C"),
                                   comparisons=(("P-K", "P", "K"), ("K-C", "K", "C")))
        self.assertAlmostEqual(summary["S"]["P"], 6.0)
        self.assertEqual(summary["verdicts"]["P-K"]["verdict"], "kept")
        self.assertAlmostEqual(summary["verdicts"]["P-K"]["gap"], 1.0)
        self.assertEqual(summary["verdicts"]["K-C"]["arms"], "S(K) - S(C)")
        self.assertEqual(summary["verdicts"]["K-C"]["verdict"], "kept")
        self.assertNotIn("G", summary["verdicts"])

    def test_ceiling_rule_applies_to_experiment_arms(self) -> None:
        runs = []
        for rep in (1, 2, 3):
            runs += [self._run("X1", "P", rep, 9.5), self._run("X1", "C", rep, 9.2),
                     self._run("X2", "P", rep, 7.0), self._run("X2", "C", rep, 4.0)]
        summary = ablate.summarize(runs, arms=("P", "C"), comparisons=(("P-C", "P", "C"),))
        self.assertTrue(summary["ceiling"]["X1"])
        self.assertEqual(summary["s_tasks"], ["X2"])
        self.assertAlmostEqual(summary["verdicts"]["P-C"]["gap"], 3.0)

    def test_per_arm_usage_totals_tokens_and_cost_over_used_runs(self) -> None:
        runs = [dict(self._run("X1", "P", r, 5.0), cost_usd=1.5,
                     tokens={"input_tokens": 10, "cache_read_input_tokens": 100,
                             "cache_creation_input_tokens": 1000, "output_tokens": 5}) for r in (1, 2)]
        summary = ablate.summarize(runs, arms=("P",), comparisons=())
        usage = ablate.arm_usage(runs, summary, ("P",))
        self.assertEqual(usage["P"]["input_tokens_all"], 2 * 1110)
        self.assertAlmostEqual(usage["P"]["cost_usd"], 3.0)
        self.assertEqual(usage["P"]["runs"], 2)


class BlindingOutsideTest(unittest.TestCase):
    RECORD = {"task_dir": "/exp/tasks/X1", "arm": "Alpha", "md_ref": "origin/sample-branch",
              "home": "/sandbox/run/config/home", "config_dir": "/sandbox/run/config/home/.claude",
              "work_dir": "/sandbox/run/work", "leak_paths": ["/srv/clones/sample-repo", "/srv/clones"],
              "leak_patterns": ["acme-app"]}

    def test_redacts_what_reveals_the_arm_or_the_operator(self) -> None:
        patch = ("diff --git a/x b/x\n+see /srv/clones/sample-repo/docs, /sandbox/run/config/home/.claude "
                 "and /sandbox/run/work; arm Alpha from origin/sample-branch\n")
        out = ablate.blind_patch(patch, {"sandbox": "/sandbox/run", "redact": ablate._redact_strings(self.RECORD)})
        for text in ("/srv/clones/sample-repo", "/sandbox/run/config", "/sandbox/run/work", "Alpha", "origin/sample-branch"):
            self.assertNotIn(text, out)

    def test_leak_patterns_stay_in_the_patch_so_imports_read_normally(self) -> None:
        patch = "diff --git a/x b/x\n+import { T } from '@acme-app/contracts'\n"
        out = ablate.blind_patch(patch, {"sandbox": "/s", "redact": ablate._redact_strings(self.RECORD)})
        self.assertIn("@acme-app/contracts", out)

    def test_short_arm_names_are_not_redacted_because_they_would_mangle_the_diff(self) -> None:
        self.assertNotIn("P", ablate._redact_strings(self.RECORD | {"arm": "P"}))

    def test_three_arm_runs_redact_nothing_extra(self) -> None:
        self.assertEqual(ablate._redact_strings({"arm": "A"}), [])


class JudgePromptTest(unittest.TestCase):
    def test_outside_repo_runs_say_a_repository_and_three_arm_runs_keep_the_original_wording(self) -> None:
        outside = ablate.judge_prompt("issue", "diff", "complete", outside_repo=True)
        original = ablate.judge_prompt("issue", "diff", "complete", outside_repo=False)
        self.assertIn("one code change made to a repository in response", outside)
        self.assertNotIn("public", outside.split("=== ISSUE ===")[0])
        self.assertIn("one code change made to a public repository in response", original)
        self.assertEqual(original, ablate.JUDGE_PROMPT.format(issue="issue", diff="diff", diff_note="complete",
                                                              repo_kind="a public repository"))


class CanaryExpectedTest(unittest.TestCase):
    def test_arm_with_md_ref_expects_global_unscoped_rules_and_work_claude_md(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            _write(cfg, "rules/always.md", "always\n")
            _write(cfg, "rules/scoped.md", "---\npaths: src/**\n---\nscoped\n")
            tokens = {"T1": "config:CLAUDE.md", "T2": "config:rules/always.md", "T3": "config:rules/scoped.md",
                      "T4": "config:commands/commit.md", "T5": "work:CLAUDE.md"}
            self.assertEqual(ablate.canary_expected(tokens, cfg, has_md_ref=True), {"T1", "T2", "T5"})
            self.assertEqual(ablate.canary_expected(tokens, cfg, has_md_ref=False), {"T5"})
            no_work = {k: v for k, v in tokens.items() if v != "work:CLAUDE.md"}
            self.assertEqual(ablate.canary_expected(no_work, cfg, has_md_ref=False), set())


if __name__ == "__main__":
    unittest.main()
