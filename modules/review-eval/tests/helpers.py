"""Shared fixtures for the review-eval tests: load the CLI, build small git repos."""
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

MODULE = Path(__file__).resolve().parent.parent
CLI = MODULE / "bin" / "ccgm-review-eval"


def load_cli():
    loader = importlib.machinery.SourceFileLoader("ccgm_review_eval", str(CLI))
    spec = importlib.util.spec_from_loader("ccgm_review_eval", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def cli(*args, cwd=None):
    """Run the CLI as a subprocess. Returns CompletedProcess."""
    return subprocess.run([sys.executable, str(CLI), *map(str, args)], capture_output=True, text=True, cwd=cwd)


class Repo:
    """A throwaway git repo with dated commits. Hooks are off so global hooks cannot interfere."""

    def __init__(self, root):
        self.path = Path(root)
        self.path.mkdir(parents=True, exist_ok=True)
        self.env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        self.git("init", "-q", "-b", "main")
        self.git("config", "core.hooksPath", "/dev/null")

    def git(self, *args):
        p = subprocess.run(["git", "-C", str(self.path), *args], capture_output=True, text=True, env=self.env)
        assert p.returncode == 0, p.stderr
        return p.stdout.strip()

    def commit(self, files, msg, date):
        for name, text in files.items():
            f = self.path / name
            f.parent.mkdir(parents=True, exist_ok=True)
            if text is None:
                f.unlink()
            else:
                f.write_text(text)
        self.git("add", "-A")
        env = {**self.env, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
        p = subprocess.run(["git", "-C", str(self.path), "commit", "-q", "-m", msg], capture_output=True,
                           text=True, env=env)
        assert p.returncode == 0, p.stderr
        return self.git("rev-parse", "HEAD")


def toy_history(root):
    """Return (repo, shas). Two seeded bugs, each fixed later; clean commits of varied size."""
    r = Repo(root)
    s = {}
    s["init"] = r.commit({"a.py": "def f(x):\n    return x + 1\n", "b.py": "def g(x):\n    return x * 2\n"},
                         "init", "2026-01-01T00:00:00Z")
    s["bug_a"] = r.commit({"a.py": "def f(x):\n    return x - 1\n"}, "tweak f (#1)", "2026-01-15T00:00:00Z")
    s["clean_small"] = r.commit({"c.py": "x = 1\ny = 2\n"}, "add c (#2)", "2026-02-01T00:00:00Z")
    s["fix_a"] = r.commit({"a.py": "def f(x):\n    return x + 1\n"}, "fix: f subtracted (#3)",
                          "2026-02-10T00:00:00Z")
    s["bug_b"] = r.commit({"b.py": "def g(x):\n    return x * 3\n" + "# pad\n" * 8}, "change g (#4)",
                          "2026-03-01T00:00:00Z")
    s["revert_b"] = r.commit({"b.py": "def g(x):\n    return x * 2\n"},
                             f"Revert \"change g (#4)\"\n\nThis reverts commit {s['bug_b']}.",
                             "2026-03-05T00:00:00Z")
    s["clean_big"] = r.commit({"d.py": "".join(f"v{i} = {i}\n" for i in range(9))}, "add d (#5)",
                              "2026-04-01T00:00:00Z")
    s["later_fix_d"] = r.commit({"d.py": "".join(f"v{i} = {i}\n" for i in range(8))}, "fix d off by one (#6)",
                                "2026-04-10T00:00:00Z")
    s["clean_late"] = r.commit({"e.py": "z = 1\n"}, "add e (#7)", "2026-06-01T00:00:00Z")
    s["tip"] = r.commit({"README.md": "toy\n"}, "readme (#8)", "2026-08-01T00:00:00Z")
    return r, s


def write_keys(path, repo, examples):
    Path(path).write_text(json.dumps({"repo": str(repo), "examples": examples}))


def bug(id_, split="tune", **kw):
    base = {"id": id_, "kind": "bug", "split": split, "key": "The bug in one sentence.", "files": ["a.py"],
            "approved": True}
    base.update(kw)
    return base


def tmpdir():
    return tempfile.TemporaryDirectory()
