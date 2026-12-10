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


def test_profile_and_bwrap_use_the_shared_secret_list(tmp_path):
    from app_improve.paths import SECRET_PATHS

    prof = checks.sbpl_profile("/w", "/t", "/Users/someone", network=False)
    for p in SECRET_PATHS:
        assert f'"/Users/someone/{p}"' in prof, p
    home = tmp_path / "home"
    for p in SECRET_PATHS:
        (home / p).mkdir(parents=True, exist_ok=True)
    argv = checks.bwrap_argv("/b", ["x"], "/w", "/t", str(home), network=False)
    for p in SECRET_PATHS:
        assert str(home / p) in argv, p


def test_profile_denies_gui_and_apple_events():
    prof = checks.sbpl_profile("/w", "/t", "/h", network=True)
    assert "(allow default)" in prof
    assert "(deny appleevent-send)" in prof
    assert '(global-name "com.apple.coreservices.launchservicesd")' in prof
    assert '(global-name "com.apple.coreservices.appleevents")' in prof
    for binary in ("/usr/bin/open", "/usr/bin/osascript", "/usr/bin/osacompile"):
        assert f'(literal "{binary}")' in prof


# These two use calls that touch no GUI even if the deny failed: `open --help`
# prints usage, and `osascript -e 'return 1'` sends no Apple event.
@darwin_only
def test_sandbox_blocks_open(tmp_path, monkeypatch):
    monkeypatch.delenv("APP_IMPROVE_TEST_NO_SANDBOX", raising=False)
    wt = tmp_path / "wt"
    wt.mkdir()
    res = checks.run_commands([["/usr/bin/open", "--help"]], wt, tmpdir=tmp_path / "t")
    assert not res.ok
    assert "not permitted" in res.output.lower()


@darwin_only
def test_sandbox_blocks_osascript(tmp_path, monkeypatch):
    monkeypatch.delenv("APP_IMPROVE_TEST_NO_SANDBOX", raising=False)
    wt = tmp_path / "wt"
    wt.mkdir()
    res = checks.run_commands([["/usr/bin/osascript", "-e", "return 1"]], wt, tmpdir=tmp_path / "t")
    assert not res.ok
    assert "not permitted" in res.output.lower()


# --- daemon-side commit (the agent never commits) ----------------------------

@pytest.fixture
def linked(make_repo):
    repo = make_repo(files={"src/app.ts": "old\n"})
    wt = checks.create_worktree(repo, "job1", "app-improve-job1-x", git(repo, "rev-parse", "HEAD"))
    return repo, wt


def test_commit_worktree_makes_one_commit_with_fixed_author(linked):
    repo, wt = linked
    base = git(wt, "rev-parse", "HEAD")
    (wt / "src" / "app.ts").write_text("new\n")
    (wt / "src" / "added.ts").write_text("added\n")
    sha = checks.commit_worktree(wt, "Make the save button green")
    assert sha == git(wt, "rev-parse", "HEAD")
    assert git(wt, "rev-list", "--count", f"{base}..{sha}") == "1"
    assert git(wt, "log", "-1", "--format=%an <%ae>|%cn <%ce>") == (
        "app-improve <app-improve@localhost>|app-improve <app-improve@localhost>")
    assert git(wt, "show", "--name-only", "--format=", sha).split() == ["src/added.ts", "src/app.ts"]
    assert git(wt, "status", "--porcelain") == ""
    assert git(repo, "config", "user.name") == "Test User"  # repo config untouched


def test_commit_worktree_skips_hooks(linked):
    repo, wt = linked
    marker = repo.parent / "hook-ran"
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\nexit 1\n")
    hook.chmod(0o755)
    (wt / "src" / "app.ts").write_text("new\n")
    assert checks.commit_worktree(wt, "change") is not None
    assert not marker.exists()


def test_commit_worktree_no_change_returns_none(linked):
    _, wt = linked
    head = git(wt, "rev-parse", "HEAD")
    assert checks.commit_worktree(wt, "nothing") is None
    assert git(wt, "rev-parse", "HEAD") == head


def test_commit_worktree_never_commits_env_files(linked):
    _, wt = linked
    (wt / ".env.local").write_text("KEY=1\n")
    (wt / "apps").mkdir()
    (wt / "apps" / ".env").write_text("KEY=2\n")
    assert checks.commit_worktree(wt, "env only") is None
    (wt / "src" / "app.ts").write_text("new\n")
    sha = checks.commit_worktree(wt, "real change")
    assert git(wt, "show", "--name-only", "--format=", sha).split() == ["src/app.ts"]


def test_commit_message_is_one_redacted_capped_line(linked):
    _, wt = linked
    (wt / "src" / "app.ts").write_text("new\n")
    text = "Use owner@example.com\nas contact; $(touch pwned) " + "x" * 200
    sha = checks.commit_worktree(wt, checks.commit_message(text))
    msg = git(wt, "log", "-1", "--format=%B", sha)
    assert "\n" not in msg and len(msg) <= 72
    assert "owner@example.com" not in msg
    assert "$(touch" in msg  # kept as text, never run by a shell
    assert not (wt / "pwned").exists()


def test_commit_worktree_redacts_a_raw_message(linked):
    _, wt = linked
    (wt / "src" / "app.ts").write_text("new\n")
    sha = checks.commit_worktree(wt, "mail owner@example.com\nsecond line")
    assert git(wt, "log", "-1", "--format=%B", sha) == "mail [REDACTED_EMAIL] second line"


def test_commit_message_fallback():
    assert checks.commit_message("   ") == "app-improve change"


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Make the Save button GREEN please now", "app-improve-abc123-make-the-save-button-green"),
        ("   ", "app-improve-abc123-change"),
        ("¿¡!! ???", "app-improve-abc123-change"),
        ("café déjà vu", "app-improve-abc123-caf-d-j-vu"),
        ("a" * 100, "app-improve-abc123-" + "a" * 40),
        ("fix .. the ~^: lock", "app-improve-abc123-fix-the-lock"),
    ],
)
def test_branch_name(text, expected):
    assert checks.branch_name("abc123", text) == expected


def test_branch_name_slug_limits():
    name = checks.branch_name("j1", "alpha beta gamma delta epsilon zeta eta theta")
    slug = name[len("app-improve-j1-"):]
    assert len(slug.split("-")) <= 5 and len(slug) <= 40


def test_branch_name_is_a_valid_ref_and_usable(make_repo):
    repo = make_repo()
    name = checks.branch_name("job7", "Make the header blue")
    wt = checks.create_worktree(repo, "job7", name, git(repo, "rev-parse", "HEAD"))
    assert git(wt, "symbolic-ref", "--short", "HEAD") == name


def test_branch_name_rejects_bad_job_id():
    with pytest.raises(ValueError):
        checks.branch_name("../x", "text")
