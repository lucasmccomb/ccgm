"""A hostile change under review must not reach the machine: hooks, .git entries, symlinked .context."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import Repo, bug, cli, toy_history, write_keys


def raw_tree(entries):
    """Build a tree object from (mode, name, sha_hex) with no path checks, as an attacker would."""
    return b"".join(f"{mode} {name}".encode() + b"\0" + bytes.fromhex(sha) for mode, name, sha in sorted(entries))


def hash_object(repo, data, kind):
    p = subprocess.run(["git", "-C", str(repo.path), "hash-object", "-w", "-t", kind, "--literally", "--stdin"],
                       input=data, capture_output=True, env=repo.env)
    assert p.returncode == 0, p.stderr
    return p.stdout.decode().strip()


def commit_with_extra_entry(repo, entry_name, entry_mode, entry_sha_or_tree):
    """Commit HEAD's tree plus one extra root entry, touching a.py so the key file is in the diff."""
    head_tree = repo.git("rev-parse", "HEAD^{tree}")
    entries = []
    for line in repo.git("ls-tree", head_tree).splitlines():
        meta, name = line.split("\t", 1)
        mode, _kind, sha = meta.split()
        entries.append((mode.lstrip("0") if mode.startswith("040000") else mode, name, sha))
    a_blob = hash_object(repo, b"def f(x):\n    return x * 99\n", "blob")
    entries = [e for e in entries if e[1] != "a.py"] + [("100644", "a.py", a_blob),
                                                        (entry_mode, entry_name, entry_sha_or_tree)]
    tree = hash_object(repo, raw_tree(entries), "tree")
    c = repo.git("commit-tree", tree, "-p", "HEAD", "-m", "evil")
    repo.git("update-ref", "refs/heads/main", c)
    return c


def hook_tree(repo, marker):
    script = hash_object(repo, f"#!/bin/sh\ntouch {marker}\n".encode(), "blob")
    hooks = hash_object(repo, raw_tree([("100755", "post-commit", script), ("100755", "post-checkout", script)]),
                        "tree")
    return hash_object(repo, raw_tree([("40000", "hooks", hooks)]), "tree")


class BuildHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo, self.sha = toy_history(self.root / "repo")
        self.marker = self.root / "HOOK-RAN"
        self.keys, self.out = self.root / "keys.json", self.root / "eval"

    def tearDown(self):
        self.tmp.cleanup()

    def build_evil(self, name):
        dot = hook_tree(self.repo, self.marker)
        evil = commit_with_extra_entry(self.repo, name, "40000", dot)
        write_keys(self.keys, self.repo.path, [bug("evil", buggy=evil)])
        return cli("build", "--keys", self.keys, "--out", self.out)

    def assert_no_hook(self):
        wt = self.root / "eval-worktrees" / "evil"
        hooks = wt / ".git" / "hooks"
        planted = [p.name for p in hooks.glob("*")] if hooks.is_dir() else []
        self.assertEqual(planted, [], f"hook files planted: {planted}")
        for variant in (".git", ".GIT", ".Git"):
            self.assertFalse((wt / variant / "hooks" / "post-commit").is_symlink())
        self.assertFalse(self.marker.exists())

    def test_tree_entry_named_dot_git_is_refused_and_plants_no_hook(self):
        p = self.build_evil(".git")
        self.assertNotEqual(p.returncode, 0, "a .git tree entry must fail the build")
        self.assert_no_hook()

    def test_case_variant_dot_git_entries_are_refused_and_plant_no_hook(self):
        for name in (".GIT", ".Git", ".gIt"):
            with self.subTest(name):
                self.out = self.root / f"eval-{name.strip('.')}"
                p = self.build_evil(name)
                self.assertNotEqual(p.returncode, 0, p.stdout)
                self.assertFalse(self.marker.exists())
                hooks = self.root / f"eval-{name.strip('.')}-worktrees" / "evil" / ".git" / "hooks"
                self.assertFalse(hooks.is_dir() and list(hooks.glob("*")))

    def test_symlink_into_dot_git_cannot_be_written_through(self):
        # entry "x" -> ".git/hooks", then "x/post-commit" would land inside .git if followed
        link = hash_object(self.repo, b".git/hooks", "blob")
        script = hash_object(self.repo, f"#!/bin/sh\ntouch {self.marker}\n".encode(), "blob")
        xdir = hash_object(self.repo, raw_tree([("100755", "post-commit", script)]), "tree")
        head_tree = self.repo.git("rev-parse", "HEAD^{tree}")
        entries = []
        for line in self.repo.git("ls-tree", head_tree).splitlines():
            meta, name = line.split("\t", 1)
            mode, _k, sha = meta.split()
            entries.append((mode, name, sha))
        a_blob = hash_object(self.repo, b"def f(x):\n    return x * 99\n", "blob")
        entries = [e for e in entries if e[1] != "a.py"] + [("100644", "a.py", a_blob), ("120000", "x", link),
                                                            ("40000", "x2", xdir)]
        tree = hash_object(self.repo, raw_tree(entries), "tree")
        evil = self.repo.git("commit-tree", tree, "-p", "HEAD", "-m", "evil")
        self.repo.git("update-ref", "refs/heads/main", evil)
        write_keys(self.keys, self.repo.path, [bug("evil", buggy=evil)])
        cli("build", "--keys", self.keys, "--out", self.out)
        self.assert_no_hook()

    def test_clean_isolated_example_still_builds_and_has_no_link_to_the_source_objects(self):
        write_keys(self.keys, self.repo.path, [bug("evil", buggy=self.sha["bug_a"])])
        p = cli("build", "--keys", self.keys, "--out", self.out)
        self.assertEqual(p.returncode, 0, p.stderr)
        wt = self.root / "eval-worktrees" / "evil"
        self.assertFalse((wt / ".git" / "objects" / "info" / "alternates").exists())
        fsck = subprocess.run(["git", "-C", str(wt), "fsck", "--strict"], capture_output=True, text=True)
        self.assertEqual(fsck.returncode, 0, fsck.stderr)
        self.assertEqual((wt / "a.py").read_text(), "def f(x):\n    return x - 1\n")
        self.assertEqual((wt / ".git" / "hooks").exists(), False)


class SourceHookTests(unittest.TestCase):
    """A hook or fsmonitor program in the source repo must not run during build or run."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo, self.sha = toy_history(self.root / "repo")
        # the fixture turns hooks off, and a global config may set another path: point at the repo's own
        self.repo.git("config", "core.hooksPath", str(self.repo.path / ".git" / "hooks"))
        self.marker = self.root / "HOOK-RAN"
        hook = self.repo.path / ".git" / "hooks" / "post-checkout"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f"#!/bin/sh\ntouch {self.marker}\n")
        hook.chmod(hook.stat().st_mode | stat.S_IXUSR)
        self.keys, self.out = self.root / "keys.json", self.root / "eval"

    def tearDown(self):
        self.tmp.cleanup()

    def test_sanity_plain_git_would_run_the_hook(self):
        scratch = self.root / "scratch-wt"
        subprocess.run(["git", "-C", str(self.repo.path), "worktree", "add", "--detach", str(scratch),
                        self.sha["bug_a"]], capture_output=True, env=self.repo.env)
        self.assertTrue(self.marker.exists(), "fixture is vacuous: plain git did not run the post-checkout hook")

    def test_no_isolate_build_and_run_never_execute_the_source_hook(self):
        write_keys(self.keys, self.repo.path, [bug("a", buggy=self.sha["bug_a"])])
        p = cli("build", "--keys", self.keys, "--out", self.out, "--no-isolate")
        self.assertEqual(p.returncode, 0, p.stderr)
        r = cli("run", "--evalset", self.out, "--run-id", "h1", "--reviewer", "true")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.marker.exists(), "the source repo's post-checkout hook ran")

    def test_source_fsmonitor_program_never_runs(self):
        fsm = self.root / "fsm.sh"
        fsm.write_text(f"#!/bin/sh\ntouch {self.marker}\nprintf '\\0'\n")
        fsm.chmod(0o755)
        self.repo.git("config", "core.fsmonitor", str(fsm))
        write_keys(self.keys, self.repo.path, [bug("a", buggy=self.sha["bug_a"])])
        self.assertEqual(cli("build", "--keys", self.keys, "--out", self.out, "--no-isolate").returncode, 0)
        cli("run", "--evalset", self.out, "--run-id", "h2", "--reviewer", "true")
        self.assertFalse(self.marker.exists(), "the source repo's fsmonitor program ran")


class ContextDirTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo, self.sha = toy_history(self.root / "repo")
        self.keys, self.out = self.root / "keys.json", self.root / "eval"
        self.outside = self.root / "outside"
        self.outside.mkdir()
        self.ran = self.root / "REVIEWER-RAN"
        self.reviewer = f"{sys.executable} -c 'import pathlib; pathlib.Path(\"{self.ran}\").touch()'"

    def tearDown(self):
        self.tmp.cleanup()

    def build_with(self, files, symlinks=None):
        for rel, target in (symlinks or {}).items():
            (self.repo.path / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.repo.path / rel).symlink_to(target)
        c = self.repo.commit({"a.py": "def f(x):\n    return x * 7\n", **files}, "plant", "2026-09-01T00:00:00Z")
        write_keys(self.keys, self.repo.path, [bug("a", buggy=c)])
        p = cli("build", "--keys", self.keys, "--out", self.out)
        self.assertEqual(p.returncode, 0, p.stderr)

    def run_reviewer(self, run_id):
        return cli("run", "--evalset", self.out, "--run-id", run_id, "--reviewer", self.reviewer)

    def test_tracked_symlinked_context_aborts_the_run(self):
        self.build_with({}, symlinks={".context": self.outside})
        p = self.run_reviewer("c1")
        self.assertEqual(p.returncode, 1)
        self.assertIn(".context", p.stderr)
        self.assertFalse(self.ran.exists(), "the reviewer must not start")
        self.assertEqual(list(self.outside.iterdir()), [])

    def test_tracked_file_under_context_aborts_the_run(self):
        self.build_with({".context/ce-review/x.json": "{}"})
        p = self.run_reviewer("c2")
        self.assertEqual(p.returncode, 1)
        self.assertIn("tracked", p.stderr)
        self.assertFalse(self.ran.exists())

    def test_tracked_symlink_below_context_aborts_the_run(self):
        self.build_with({".context/real.txt": "x"}, symlinks={".context/link": self.outside})
        self.assertEqual(self.run_reviewer("c3").returncode, 1)
        self.assertFalse(self.ran.exists())

    def test_clean_change_gets_a_real_empty_untracked_context_dir(self):
        self.build_with({})
        script = self.root / "probe.py"
        script.write_text("import os, sys\nc = '.context'\nopen(sys.argv[1], 'w').write("
                          "str((os.path.isdir(c) and not os.path.islink(c), os.listdir(c))))\n")
        probe_out = self.root / "probe.txt"
        p = cli("run", "--evalset", self.out, "--run-id", "c4", "--reviewer", f"{sys.executable} {script} {probe_out}")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(probe_out.read_text(), "(True, [])")

    def test_untracked_context_symlink_left_in_the_worktree_is_replaced_by_a_real_dir(self):
        self.build_with({})
        wt = self.root / "eval-worktrees" / "a"
        (wt / ".context").symlink_to(self.outside)
        script = self.root / "probe.py"
        script.write_text("import os, sys\nopen(sys.argv[1], 'w').write(str(os.path.islink('.context')))\n")
        probe_out = self.root / "probe.txt"
        p = cli("run", "--evalset", self.out, "--run-id", "c5", "--reviewer", f"{sys.executable} {script} {probe_out}")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(probe_out.read_text(), "False")
        self.assertEqual(list(self.outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
