"""Tests for app_improve.github with a recording `gh` shim and a bare remote."""

import json
import stat
import sys
import types

import pytest

from conftest import git
from app_improve import github
from app_improve.github import GitHubError

SHIM = r'''#!{python}
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
body = sys.stdin.read() if "-" in sys.argv else ""
with open(os.path.join(here, "calls.jsonl"), "a") as fh:
    fh.write(json.dumps({{"argv": sys.argv[1:], "stdin": body, "cwd": os.getcwd()}}) + "\n")
out = open(os.path.join(here, "reply.txt")).read() if os.path.exists(os.path.join(here, "reply.txt")) else ""
if sys.argv[1:3] == ["issue", "create"]:
    out = out or "https://github.com/example-owner/example-app/issues/7"
elif sys.argv[1:3] == ["pr", "create"]:
    out = out or "https://github.com/example-owner/example-app/pull/8"
print(out)
sys.exit(int(open(os.path.join(here, "exit.txt")).read()) if os.path.exists(os.path.join(here, "exit.txt")) else 0)
'''


@pytest.fixture
def gh(tmp_path, monkeypatch):
    d = tmp_path / "ghbin"
    d.mkdir()
    shim = d / "gh"
    shim.write_text(SHIM.format(python=sys.executable))
    shim.chmod(shim.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("APP_IMPROVE_GH_BIN", str(shim))

    def calls():
        p = d / "calls.jsonl"
        return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []

    return types.SimpleNamespace(path=shim, calls=calls, dir=d)


@pytest.fixture
def repo_with_remote(make_repo, tmp_path):
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    repo = make_repo()
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-q", "origin", "main")
    return repo, remote


def client(repo):
    return github.GitHub(repo, expected_repo="example-owner/example-app")


def test_resolve_gh_from_env(gh):
    assert github.resolve_gh_bin() == str(gh.path)


def test_resolve_gh_refuses_relative(monkeypatch):
    monkeypatch.setenv("APP_IMPROVE_GH_BIN", "gh")
    with pytest.raises(GitHubError):
        github.resolve_gh_bin()


def test_create_issue_redacts_and_returns_url(gh, repo_with_remote):
    repo, _ = repo_with_remote
    url = client(repo).create_issue("Make button blue", "route /x\nowner@example.com said so")
    assert url == "https://github.com/example-owner/example-app/issues/7"
    call = gh.calls()[0]
    assert call["argv"][:2] == ["issue", "create"]
    assert "owner@example.com" not in call["stdin"]
    assert "--body-file" in call["argv"]


def test_create_draft_pr(gh, repo_with_remote):
    repo, _ = repo_with_remote
    url = client(repo).create_draft_pr("app-improve/job1", "main", "Make button blue", "Closes #7")
    assert url.endswith("/pull/8")
    argv = gh.calls()[0]["argv"]
    assert argv[:3] == ["pr", "create", "--draft"]
    assert argv[argv.index("--head") + 1] == "app-improve/job1"
    assert argv[argv.index("--base") + 1] == "main"


def test_unexpected_url_is_refused(gh, repo_with_remote):
    repo, _ = repo_with_remote
    (gh.dir / "reply.txt").write_text("https://github.com/someone-else/other/issues/1")
    with pytest.raises(GitHubError, match="unexpected"):
        client(repo).create_issue("t", "b")
    (gh.dir / "reply.txt").write_text("javascript:alert(1)")
    with pytest.raises(GitHubError):
        github.GitHub(repo).create_issue("t", "b")


def test_gh_failure_raises(gh, repo_with_remote):
    repo, _ = repo_with_remote
    (gh.dir / "exit.txt").write_text("1")
    with pytest.raises(GitHubError):
        client(repo).create_issue("t", "b")


def test_push_and_delete_branch(gh, repo_with_remote):
    repo, remote = repo_with_remote
    git(repo, "branch", "app-improve/job1")
    gh_client = client(repo)
    gh_client.push_branch("app-improve/job1")
    assert git(remote, "rev-parse", "app-improve/job1") == git(repo, "rev-parse", "HEAD")
    gh_client.delete_branch("app-improve/job1")
    assert git(remote, "rev-parse", "--verify", "--quiet", "refs/heads/app-improve/job1", check=False) == ""
    assert git(repo, "rev-parse", "--verify", "--quiet", "refs/heads/app-improve/job1", check=False) == ""


def test_push_skips_pre_push_hook(gh, repo_with_remote):
    repo, _ = repo_with_remote
    hook = repo / ".git" / "hooks" / "pre-push"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    git(repo, "branch", "b2")
    client(repo).push_branch("b2")


def test_close_pr(gh, repo_with_remote):
    repo, _ = repo_with_remote
    client(repo).close_pr("https://github.com/example-owner/example-app/pull/8")
    assert gh.calls()[0]["argv"][:3] == ["pr", "close", "https://github.com/example-owner/example-app/pull/8"]


def test_close_pr_rejects_foreign_url(gh, repo_with_remote):
    repo, _ = repo_with_remote
    with pytest.raises(GitHubError):
        client(repo).close_pr("https://github.com/x/y/pull/1")


def test_title_is_capped_and_single_line(gh, repo_with_remote):
    repo, _ = repo_with_remote
    client(repo).create_issue("line one\nline two " + "x" * 500, "b")
    argv = gh.calls()[0]["argv"]
    title = argv[argv.index("--title") + 1]
    assert "\n" not in title and len(title) <= 120


def test_close_pr_with_comment(gh, repo_with_remote):
    repo, _ = repo_with_remote
    client(repo).close_pr("https://github.com/example-owner/example-app/pull/8", comment="reverted")
    assert gh.calls()[0]["argv"] == ["pr", "close", "https://github.com/example-owner/example-app/pull/8",
                                     "--comment", "reverted"]


def test_close_issue_not_planned_with_comment(gh, repo_with_remote):
    repo, _ = repo_with_remote
    client(repo).close_issue("https://github.com/example-owner/example-app/issues/7", "no PR; token ghp_" + "a" * 30)
    argv = gh.calls()[0]["argv"]
    assert argv[:3] == ["issue", "close", "https://github.com/example-owner/example-app/issues/7"]
    assert argv[argv.index("--reason") + 1] == "not planned"
    assert argv[argv.index("--comment") + 1] == "no PR; token [REDACTED_GITHUB_TOKEN]"


def test_close_issue_rejects_foreign_or_pr_url(gh, repo_with_remote):
    repo, _ = repo_with_remote
    with pytest.raises(GitHubError):
        client(repo).close_issue("https://github.com/x/y/issues/1", "c")
    with pytest.raises(GitHubError):
        client(repo).close_issue("https://github.com/example-owner/example-app/pull/8", "c")
    assert gh.calls() == []


def test_resolve_gh_keeps_the_symlink_folder(monkeypatch, tmp_path):
    """A brew install (bin/gh -> Cellar/gh/<version>/bin/gh) must resolve to the stable symlink."""
    target = tmp_path / "Cellar" / "gh" / "2.93.0" / "bin" / "gh"
    target.parent.mkdir(parents=True)
    target.write_text("#!/bin/sh\nexit 0\n")
    target.chmod(0o755)
    stable = tmp_path / "bin"
    stable.mkdir()
    (stable / "gh").symlink_to(target)
    monkeypatch.delenv("APP_IMPROVE_GH_BIN", raising=False)
    monkeypatch.setenv("PATH", str(stable))
    assert github.resolve_gh_bin() == str(stable / "gh")
