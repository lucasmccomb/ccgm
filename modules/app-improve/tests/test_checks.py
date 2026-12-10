"""Tests for app_improve.checks: worktrees, sandbox wrapping and check runs."""

import os
import shutil
import stat
import sys
from pathlib import Path

import pytest

from conftest import git
from app_improve import checks
from app_improve.checks import SandboxError

darwin_only = pytest.mark.skipif(sys.platform != "darwin", reason="sandbox-exec is macOS only")


@pytest.fixture
def no_sandbox(monkeypatch):
    monkeypatch.setenv("APP_IMPROVE_TESTING", "1")
    monkeypatch.setenv("APP_IMPROVE_TEST_NO_SANDBOX", "1")


def py(code):
    return [sys.executable, "-c", code]


# --- worktrees ---------------------------------------------------------------

def test_create_worktree_outside_repo_on_new_branch(make_repo, tmp_path):
    repo = make_repo()
    base = git(repo, "rev-parse", "HEAD")
    wt = checks.create_worktree(repo, "job1", "app-improve/job1-blue-button", base)
    assert wt == tmp_path / "state" / "worktrees" / "job1"
    assert git(wt, "rev-parse", "HEAD") == base
    assert git(wt, "symbolic-ref", "--short", "HEAD") == "app-improve/job1-blue-button"
    assert not str(wt).startswith(str(repo))


def test_create_worktree_rejects_bad_names(make_repo):
    repo = make_repo()
    base = git(repo, "rev-parse", "HEAD")
    with pytest.raises(ValueError):
        checks.create_worktree(repo, "../escape", "b1", base)
    with pytest.raises(ValueError):
        checks.create_worktree(repo, "job2", "bad..branch", base)
    with pytest.raises(ValueError):
        checks.create_worktree(repo, "job3", "-b", base)


def test_remove_worktree_keeps_branch(make_repo):
    repo = make_repo()
    base = git(repo, "rev-parse", "HEAD")
    wt = checks.create_worktree(repo, "job1", "b1", base)
    (wt / "dirty.txt").write_text("x")
    checks.remove_worktree(repo, wt)
    assert not wt.exists()
    assert str(wt) not in git(repo, "worktree", "list")
    assert git(repo, "rev-parse", "--verify", "b1") == base


def test_remove_worktree_refuses_paths_outside_state(make_repo, tmp_path):
    repo = make_repo()
    with pytest.raises(ValueError):
        checks.remove_worktree(repo, tmp_path / "elsewhere")


def test_copy_env_files_read_only(make_repo):
    repo = make_repo()
    (repo / "apps" / "web").mkdir(parents=True)
    (repo / "apps" / "web" / ".env.local").write_text("KEY=1\n")
    wt = checks.create_worktree(repo, "job1", "b1", git(repo, "rev-parse", "HEAD"))
    copied = checks.copy_env_files(repo, wt, ["apps/web/.env.local", "missing/.env"])
    assert copied == ["apps/web/.env.local"]
    dst = wt / "apps" / "web" / ".env.local"
    assert dst.read_text() == "KEY=1\n"
    assert stat.S_IMODE(dst.stat().st_mode) == 0o400


def test_copy_env_files_refuses_escape(make_repo, tmp_path):
    repo = make_repo()
    (tmp_path / "secret.env").write_text("S=1")
    os.symlink(tmp_path / "secret.env", repo / ".env.link")
    wt = checks.create_worktree(repo, "job1", "b1", git(repo, "rev-parse", "HEAD"))
    with pytest.raises(ValueError):
        checks.copy_env_files(repo, wt, [".env.link"])
    with pytest.raises(ValueError):
        checks.copy_env_files(repo, wt, ["../secret.env"])


# --- sandbox wrapper ---------------------------------------------------------

def test_profile_denies_network_and_limits_writes(tmp_path):
    prof = checks.sbpl_profile(tmp_path / "wt", tmp_path / "tmp", "/Users/someone", network=False)
    assert "(deny network*)" in prof
    assert "(deny file-write*)" in prof
    assert str(Path(os.path.realpath(tmp_path / "wt"))) in prof
    assert '"/Users/someone/.ssh"' in prof


def test_profile_quotes_paths(tmp_path):
    prof = checks.sbpl_profile(tmp_path / 'w"t', tmp_path / "t", "/h", network=False)
    assert 'w\\"t' in prof


def test_setup_profile_allows_network():
    prof = checks.sbpl_profile("/w", "/t", "/h", network=True)
    assert "(deny network*)" not in prof


def test_bwrap_argv_shape():
    argv = checks.bwrap_argv("/usr/bin/bwrap", ["npm", "test"], "/w", "/t", "/h", network=False)
    assert argv[0] == "/usr/bin/bwrap"
    assert "--unshare-net" in argv
    assert argv[argv.index("--chdir") + 1] == "/w"
    assert argv[-3:] == ["--", "npm", "test"]
    i = argv.index("--bind")
    assert argv[i + 1 : i + 3] == ["/w", "/w"]
    assert "--unshare-net" not in checks.bwrap_argv("/b", ["x"], "/w", "/t", "/h", network=True)


def test_linux_without_bwrap_refuses(monkeypatch):
    monkeypatch.delenv("APP_IMPROVE_TEST_NO_SANDBOX", raising=False)
    monkeypatch.setattr(checks.sys, "platform", "linux")
    monkeypatch.setattr(checks.shutil, "which", lambda name: None)
    with pytest.raises(SandboxError, match="bwrap"):
        checks.sandbox_argv(["npm", "test"], "/w", "/t", "/h", network=False)


def test_linux_with_bwrap_wraps(monkeypatch):
    monkeypatch.delenv("APP_IMPROVE_TEST_NO_SANDBOX", raising=False)
    monkeypatch.setattr(checks.sys, "platform", "linux")
    monkeypatch.setattr(checks.shutil, "which", lambda name: "/usr/bin/bwrap" if name == "bwrap" else None)
    assert checks.sandbox_argv(["npm", "test"], "/w", "/t", "/h", network=False)[0] == "/usr/bin/bwrap"


def test_unknown_platform_refuses(monkeypatch):
    monkeypatch.delenv("APP_IMPROVE_TEST_NO_SANDBOX", raising=False)
    monkeypatch.setattr(checks.sys, "platform", "win32")
    monkeypatch.setattr(checks.shutil, "which", lambda name: None)
    with pytest.raises(SandboxError):
        checks.sandbox_argv(["x"], "/w", "/t", "/h", network=False)


def test_test_escape_needs_both_flags(monkeypatch):
    monkeypatch.setenv("APP_IMPROVE_TEST_NO_SANDBOX", "1")
    monkeypatch.delenv("APP_IMPROVE_TESTING", raising=False)
    with pytest.raises(SandboxError, match="APP_IMPROVE_TESTING"):
        checks.sandbox_argv(["x"], "/w", "/t", "/h", network=False)
    monkeypatch.setenv("APP_IMPROVE_TESTING", "1")
    assert checks.sandbox_argv(["x"], "/w", "/t", "/h", network=False) == ["x"]


# --- running commands --------------------------------------------------------

def test_run_commands_in_order_and_captures_output(no_sandbox, tmp_path):
    wt = tmp_path / "wt"
    wt.mkdir()
    res = checks.run_commands([py("print('one')"), py("print('two')")], wt)
    assert res.ok
    assert res.output.index("one") < res.output.index("two")


def test_run_commands_stops_at_first_failure(no_sandbox, tmp_path):
    wt = tmp_path / "wt"
    wt.mkdir()
    res = checks.run_commands(
        [py("import sys; print('lint ok')"), py("import sys; print('FAIL a.test'); sys.exit(2)"), py("open('ran3','w')")],
        wt,
    )
    assert not res.ok and res.exit_code == 2
    assert res.failed_command[-1].endswith("sys.exit(2)")
    assert "FAIL a.test" in res.output
    assert not (wt / "ran3").exists()


def test_run_commands_env_is_allowlisted_and_redacted(no_sandbox, tmp_path, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "should-not-leak")
    wt = tmp_path / "wt"
    wt.mkdir()
    token = "ghp_" + "z" * 36
    res = checks.run_commands([py(f"import os; print(sorted(os.environ)); print('{token}')")], wt)
    assert "GH_TOKEN" not in res.output
    assert "'CI'" in res.output
    assert token not in res.output


def test_run_commands_timeout(no_sandbox, tmp_path):
    wt = tmp_path / "wt"
    wt.mkdir()
    res = checks.run_commands([py("import time; time.sleep(60)")], wt, timeout=1)
    assert not res.ok and res.timed_out


def test_run_commands_reports_pgid(no_sandbox, tmp_path):
    wt = tmp_path / "wt"
    wt.mkdir()
    seen = []
    checks.run_commands([py("pass")], wt, on_start=seen.append)
    assert seen and seen[0] > 1


def test_missing_binary_is_a_failure_not_a_crash(no_sandbox, tmp_path):
    wt = tmp_path / "wt"
    wt.mkdir()
    res = checks.run_commands([["definitely-not-a-binary-xyz"]], wt)
    assert not res.ok and "definitely-not-a-binary-xyz" in res.output


# --- real sandbox-exec (macOS) -----------------------------------------------

@darwin_only
def test_sandbox_allows_worktree_writes_and_blocks_others(tmp_path, monkeypatch):
    monkeypatch.delenv("APP_IMPROVE_TEST_NO_SANDBOX", raising=False)
    wt, sbtmp, outside = tmp_path / "wt", tmp_path / "sbtmp", tmp_path / "outside"
    for d in (wt, sbtmp, outside):
        d.mkdir()
    ok = checks.run_commands([py("open('inside.txt','w').write('x')")], wt, tmpdir=sbtmp)
    assert ok.ok, ok.output
    assert (wt / "inside.txt").exists()
    bad = checks.run_commands([py(f"open({str(outside / 'x.txt')!r},'w').write('x')")], wt, tmpdir=sbtmp)
    assert not bad.ok
    assert not (outside / "x.txt").exists()


@darwin_only
def test_sandbox_blocks_network(tmp_path, monkeypatch):
    monkeypatch.delenv("APP_IMPROVE_TEST_NO_SANDBOX", raising=False)
    wt = tmp_path / "wt"
    wt.mkdir()
    code = "import socket; socket.create_connection(('127.0.0.1', 9), timeout=2)"
    res = checks.run_commands([py(code)], wt, tmpdir=tmp_path)
    assert not res.ok
    assert "not permitted" in res.output.lower()


@darwin_only
def test_sandbox_blocks_reading_home_secrets(tmp_path, monkeypatch):
    monkeypatch.delenv("APP_IMPROVE_TEST_NO_SANDBOX", raising=False)
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_test").write_text("secret-key-material")
    wt = tmp_path / "wt"
    wt.mkdir()
    res = checks.run_commands([py(f"print(open({str(home / '.ssh' / 'id_test')!r}).read())")], wt,
                              tmpdir=tmp_path / "t", home=str(home))
    assert not res.ok
    assert "secret-key-material" not in res.output
