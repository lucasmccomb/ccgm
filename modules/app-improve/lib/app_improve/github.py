"""Small GitHub wrapper for the daemon: issues, draft PRs, branch push/delete.

`gh` is an injectable absolute path (APP_IMPROVE_GH_BIN, else PATH). Every
title and body passes redact(). Returned URLs must match
https://github.com/<owner>/<repo>/(issues|pull)/<n>, and the registered repo
when one is given. Pushes skip hooks: a pre-push hook would run agent-edited
code outside the sandbox.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess

from . import gitutil
from .redact import redact

URL_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/(issues|pull)/(\d+)$")
TITLE_CAP = 120
BODY_CAP = 8000


class GitHubError(RuntimeError):
    pass


def resolve_gh_bin():
    env_bin = os.environ.get("APP_IMPROVE_GH_BIN")
    if env_bin:
        if not os.path.isabs(env_bin) or not os.access(env_bin, os.X_OK):
            raise GitHubError(f"APP_IMPROVE_GH_BIN must be an absolute path to an executable, got {env_bin!r}")
        return env_bin
    found = shutil.which("gh")
    if not found:
        raise GitHubError("gh not found on PATH; install the GitHub CLI or set APP_IMPROVE_GH_BIN")
    # abspath, not realpath: the realpath is a versioned Cellar folder that
    # vanishes on `brew upgrade`; the PATH entry stays put.
    return os.path.abspath(found)


def _title(text):
    line = " ".join(redact(text, limit=None).split())
    return line if len(line) <= TITLE_CAP else line[: TITLE_CAP - 3] + "..."


class GitHub:
    def __init__(self, repo, expected_repo=None, gh_bin=None):
        self.repo = str(repo)
        self.expected_repo = expected_repo
        self.gh_bin = gh_bin or resolve_gh_bin()

    def _gh(self, *args, body=None):
        proc = subprocess.run(
            [self.gh_bin, *args], cwd=self.repo, capture_output=True, text=True,
            input=body if body is not None else "",
        )
        if proc.returncode != 0:
            raise GitHubError(f"gh {args[0]} {args[1]} failed: {redact(proc.stderr.strip(), 500)}")
        return proc.stdout

    def check_url(self, url, kind):
        m = URL_RE.match(url.strip())
        if not m or m.group(2) != kind or (self.expected_repo and m.group(1) != self.expected_repo):
            raise GitHubError(f"unexpected GitHub URL from gh: {url.strip()[:200]!r}")
        return url.strip()

    def _url_from(self, stdout, kind):
        lines = [l for l in stdout.strip().splitlines() if l.strip()]
        if not lines:
            raise GitHubError("gh printed no URL")
        return self.check_url(lines[-1], kind)

    def create_issue(self, title, body):
        out = self._gh("issue", "create", "--title", _title(title), "--body-file", "-",
                       body=redact(body, BODY_CAP))
        return self._url_from(out, "issues")

    def create_draft_pr(self, branch, base, title, body):
        gitutil.safe_ref(branch)
        gitutil.safe_ref(base)
        out = self._gh("pr", "create", "--draft", "--head", branch, "--base", base,
                       "--title", _title(title), "--body-file", "-", body=redact(body, BODY_CAP))
        return self._url_from(out, "pull")

    def close_pr(self, pr_url, comment=None):
        args = ["pr", "close", self.check_url(pr_url, "pull")]
        if comment:
            args += ["--comment", redact(comment, BODY_CAP)]
        self._gh(*args)

    def close_issue(self, issue_url, comment):
        """Close an issue as not planned, with a comment saying why."""
        self._gh("issue", "close", self.check_url(issue_url, "issues"),
                 "--comment", redact(comment, BODY_CAP), "--reason", "not planned")

    def push_branch(self, branch, remote="origin"):
        gitutil.safe_ref(branch)
        gitutil.run(self.repo, "push", "--no-verify", "--quiet", remote,
                    f"refs/heads/{branch}:refs/heads/{branch}")

    def delete_branch(self, branch, remote="origin"):
        """Delete the remote branch, then the local one if it is not checked out."""
        gitutil.safe_ref(branch)
        gitutil.run(self.repo, "push", "--no-verify", "--quiet", remote, "--delete", branch, check=False)
        gitutil.run(self.repo, "branch", "-D", branch, check=False)
