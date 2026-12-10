"""Tests for app_improve.checks: worktrees, sandbox wrapping and check runs."""

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import git
from app_improve import checks, gitutil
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
    wt = checks.create_worktree(repo, "job1", "app-improve/job1-blue-button", base).path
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
    wt = checks.create_worktree(repo, "job1", "b1", base).path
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
    wt = checks.create_worktree(repo, "job1", "b1", git(repo, "rev-parse", "HEAD")).path
    copied = checks.copy_env_files(repo, wt, ["apps/web/.env.local", "missing/.env"])
    assert copied == ["apps/web/.env.local"]
    dst = wt / "apps" / "web" / ".env.local"
    assert dst.read_text() == "KEY=1\n"
    assert stat.S_IMODE(dst.stat().st_mode) == 0o400


def test_copy_env_files_refuses_escape(make_repo, tmp_path):
    repo = make_repo()
    (tmp_path / "secret.env").write_text("S=1")
    os.symlink(tmp_path / "secret.env", repo / ".env.link")
    wt = checks.create_worktree(repo, "job1", "b1", git(repo, "rev-parse", "HEAD")).path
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
    """(repo, worktree path, Worktree record) for one job."""
    repo = make_repo(files={"src/app.ts": "old\n"})
    w = checks.create_worktree(repo, "job1", "app-improve-job1-x", git(repo, "rev-parse", "HEAD"))
    return repo, w.path, w


def test_create_worktree_records_its_gitdir(linked):
    repo, wt, w = linked
    common = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    assert os.path.realpath(w.git_dir).startswith(os.path.realpath(common) + os.sep)
    assert (wt / ".git").read_text() == w.git_file
    assert w.git_file.startswith("gitdir: ")


def test_worktree_record_round_trips_through_a_job(linked):
    from app_improve.queue import JobStore

    _, _, w = linked
    store = JobStore()
    j = store.create("example-app", {})
    store.update(j, worktree=str(w.path), git_dir=w.git_dir, git_file=w.git_file)
    assert checks.Worktree.from_job(store.get(j)) == w
    store.close()


def evil_git_dir(tmp_path, marker):
    """A real repo whose config runs `touch marker` as its fsmonitor."""
    evil = tmp_path / "evil"
    git(tmp_path, "init", "-q", str(evil))
    with open(evil / ".git" / "config", "a") as fh:
        fh.write(f"[core]\n\tfsmonitor = touch {marker}\n")
    return evil / ".git"


def test_fsmonitor_attack_is_real_with_cwd_discovery(linked, tmp_path):
    # Precondition for the two tests below: plain discovery would run it.
    _, wt, _ = linked
    marker = tmp_path / "pwned"
    evil = evil_git_dir(tmp_path, marker)
    (wt / ".git").unlink()
    shutil.copytree(evil, wt / ".git")
    subprocess.run(["git", "-C", str(wt), "status"], capture_output=True)
    assert marker.exists()


def test_git_dir_replaced_by_directory_fails_closed(linked, tmp_path):
    _, wt, w = linked
    marker = tmp_path / "pwned"
    evil = evil_git_dir(tmp_path, marker)
    (wt / ".git").unlink()
    shutil.copytree(evil, wt / ".git")
    (wt / "src" / "app.ts").write_text("new\n")
    with pytest.raises(checks.WorktreeTampered, match="worktree .git was tampered with"):
        checks.commit_worktree(w, "change")
    assert not marker.exists()


def test_git_file_replaced_by_symlink_fails_closed(linked, tmp_path):
    _, wt, w = linked
    marker = tmp_path / "pwned"
    evil = evil_git_dir(tmp_path, marker)
    (wt / ".git").unlink()
    os.symlink(evil, wt / ".git")
    (wt / "src" / "app.ts").write_text("new\n")
    with pytest.raises(checks.WorktreeTampered):
        checks.commit_worktree(w, "change")
    assert not marker.exists()


def test_git_file_symlink_to_identical_content_fails_closed(linked, tmp_path):
    _, wt, w = linked
    copy = tmp_path / "gitfile"
    copy.write_text(w.git_file)
    (wt / ".git").unlink()
    os.symlink(copy, wt / ".git")
    with pytest.raises(checks.WorktreeTampered):
        checks.commit_worktree(w, "change")


def test_git_file_pointing_elsewhere_fails_closed(linked, tmp_path):
    _, wt, w = linked
    marker = tmp_path / "pwned"
    evil = evil_git_dir(tmp_path, marker)
    (wt / ".git").write_text(f"gitdir: {evil}\n")
    with pytest.raises(checks.WorktreeTampered):
        checks.commit_worktree(w, "change")
    assert not marker.exists()


def test_nested_git_dir_is_refused(linked, tmp_path):
    _, wt, w = linked
    marker = tmp_path / "pwned"
    evil = evil_git_dir(tmp_path, marker)
    shutil.copytree(evil, wt / "sub" / ".git")
    (wt / "src" / "app.ts").write_text("new\n")
    with pytest.raises(checks.WorktreeTampered, match="nested"):
        checks.commit_worktree(w, "change")
    assert not marker.exists()


def test_nested_git_symlink_is_refused(linked, tmp_path):
    _, wt, w = linked
    marker = tmp_path / "pwned"
    evil = evil_git_dir(tmp_path, marker)
    (wt / "deep" / "er").mkdir(parents=True)
    os.symlink(evil, wt / "deep" / "er" / ".git")
    with pytest.raises(checks.WorktreeTampered, match="nested"):
        checks.commit_worktree(w, "change")
    assert not marker.exists()


def test_nested_git_file_and_case_variant_are_refused(linked):
    _, wt, w = linked
    (wt / "a").mkdir()
    (wt / "a" / ".git").write_text("gitdir: /elsewhere\n")
    with pytest.raises(checks.WorktreeTampered):
        checks.commit_worktree(w, "change")
    (wt / "a" / ".git").unlink()
    (wt / "node_modules" / "pkg" / ".GIT").mkdir(parents=True)
    with pytest.raises(checks.WorktreeTampered):
        checks.commit_worktree(w, "change")


def test_unreadable_folder_fails_closed(linked):
    _, wt, w = linked
    (wt / "hidden").mkdir()
    (wt / "hidden").chmod(0)
    try:
        with pytest.raises(checks.WorktreeTampered):
            checks.commit_worktree(w, "change")
    finally:
        (wt / "hidden").chmod(0o700)


def test_staged_gitlink_is_refused(linked):
    _, wt, w = linked
    (wt / "src" / "app.ts").write_text("new\n")
    head = git(wt, "rev-parse", "HEAD")
    # A gitlink entry can only come from the index; plant one the way a
    # submodule add would, then make sure the commit refuses it.
    (wt / "vendor" / "lib").mkdir(parents=True)
    git(wt, "update-index", "--add", "--cacheinfo", f"160000,{head},vendor/lib")
    with pytest.raises(checks.CommitRefused, match="vendor/lib"):
        checks.commit_worktree(w, "change")
    assert git(wt, "rev-parse", "HEAD") == head
    assert git(wt, "diff", "--cached", "--name-only") == ""


def test_worktree_git_disables_submodule_recursion():
    assert "submodule.recurse=false" in gitutil.WORKTREE_SAFE
    assert "diff.ignoreSubmodules=all" in gitutil.WORKTREE_SAFE


def test_rmtree_is_symlink_safe_here():
    assert shutil.rmtree.avoids_symlink_attacks


def test_remove_keeps_symlink_target_outside_worktree(linked, tmp_path):
    repo, wt, w = linked
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    outside.chmod(0o500)
    os.symlink(outside, wt / "link")
    (wt / "ro").mkdir()
    (wt / "ro" / "f").write_text("x")
    (wt / "ro").chmod(0o500)
    try:
        checks.remove_worktree(repo, w)
        assert not wt.exists()
        assert stat.S_IMODE(outside.stat().st_mode) == 0o500
        assert (outside / "keep.txt").read_text() == "keep"
    finally:
        outside.chmod(0o700)


def test_remove_refuses_without_symlink_safe_rmtree(linked, monkeypatch):
    repo, wt, w = linked
    monkeypatch.setattr(checks, "_rmtree_is_safe", lambda: False)
    with pytest.raises(RuntimeError, match="symlink"):
        checks.remove_worktree(repo, w)
    assert wt.exists()


def test_remove_kills_the_job_group_first(linked):
    repo, wt, w = linked
    proc = subprocess.Popen(["sleep", "60"], cwd=wt, start_new_session=True)
    checks.remove_worktree(repo, w, pgid=proc.pid)
    assert proc.wait(timeout=10) is not None
    assert not wt.exists()


def test_repo_config_fsmonitor_is_overridden(linked, tmp_path):
    repo, wt, w = linked
    marker = tmp_path / "pwned"
    git(repo, "config", "core.fsmonitor", f"touch {marker}")
    (wt / "src" / "app.ts").write_text("new\n")
    assert checks.commit_worktree(w, "change") is not None
    assert not marker.exists()


def test_copied_env_file_with_any_name_is_never_committed(make_repo):
    repo = make_repo(files={"src/app.ts": "old\n"})
    (repo / "config").mkdir()
    (repo / "config" / "local.secrets").write_text("API=1\n")
    w = checks.create_worktree(repo, "job1", "b1", git(repo, "rev-parse", "HEAD"))
    env_files = checks.copy_env_files(repo, w.path, ["config/local.secrets"])
    assert env_files == ["config/local.secrets"]
    (w.path / "src" / "app.ts").write_text("new\n")
    sha = checks.commit_worktree(w, "change", env_files=env_files)
    assert git(w.path, "show", "--name-only", "--format=", sha).split() == ["src/app.ts"]


def test_staged_secret_path_fails_and_unstages(linked):
    _, wt, w = linked
    (wt / "deploy").mkdir()
    (wt / "deploy" / ".npmrc").write_text("//registry/:_authToken=x\n")
    (wt / "src" / "app.ts").write_text("new\n")
    head = git(wt, "rev-parse", "HEAD")
    with pytest.raises(checks.CommitRefused, match="deploy/.npmrc"):
        checks.commit_worktree(w, "change")
    assert git(wt, "rev-parse", "HEAD") == head
    assert git(wt, "diff", "--cached", "--name-only") == ""


def test_forbidden_staged_paths():
    staged = ["src/app.ts", "config/local.secrets", "Config/Local.Secrets", "apps/web/.env.local",
              "keys/id_ed25519", "certs/server.pem", ".git-credentials", "README.md"]
    assert checks.forbidden_staged(staged, ["config/local.secrets"]) == [
        "config/local.secrets", "Config/Local.Secrets", "apps/web/.env.local",
        "keys/id_ed25519", "certs/server.pem", ".git-credentials",
    ]
    assert checks.forbidden_staged(["src/app.ts"], []) == []


def test_commit_worktree_makes_one_commit_with_fixed_author(linked):
    repo, wt, w = linked
    base = git(wt, "rev-parse", "HEAD")
    (wt / "src" / "app.ts").write_text("new\n")
    (wt / "src" / "added.ts").write_text("added\n")
    sha = checks.commit_worktree(w, "Make the save button green")
    assert sha == git(wt, "rev-parse", "HEAD")
    assert git(wt, "rev-list", "--count", f"{base}..{sha}") == "1"
    assert git(wt, "log", "-1", "--format=%an <%ae>|%cn <%ce>") == (
        "app-improve <app-improve@localhost>|app-improve <app-improve@localhost>")
    assert git(wt, "show", "--name-only", "--format=", sha).split() == ["src/added.ts", "src/app.ts"]
    assert git(wt, "status", "--porcelain") == ""
    assert git(repo, "config", "user.name") == "Test User"  # repo config untouched


@pytest.fixture
def hostile_git_env(monkeypatch, tmp_path):
    """Identity and config injection a daemon's environment could carry."""
    markers = [tmp_path / f"injected{i}" for i in range(3)]
    for k in ("GIT_AUTHOR", "GIT_COMMITTER"):
        monkeypatch.setenv(f"{k}_NAME", "Someone Else")
        monkeypatch.setenv(f"{k}_EMAIL", "someone@example.invalid")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.fsmonitor")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", f"touch {markers[0]}")
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", f"'core.fsmonitor'='touch {markers[1]}'")
    global_cfg = tmp_path / "global.gitconfig"
    global_cfg.write_text(f"[core]\n\tfsmonitor = touch {markers[2]}\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_cfg))
    return markers


def test_commit_identity_and_config_ignore_hostile_env(linked, hostile_git_env):
    _, wt, w = linked
    (wt / "src" / "app.ts").write_text("new\n")
    sha = checks.commit_worktree(w, "change")
    fmt = subprocess.run(
        ["git", "-C", str(wt), "log", "-1", "--format=%an <%ae>|%cn <%ce>", sha],
        capture_output=True, text=True, env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]},
    ).stdout.strip()
    assert fmt == "app-improve <app-improve@localhost>|app-improve <app-improve@localhost>"
    for marker in hostile_git_env:
        assert not marker.exists(), marker


def test_commit_worktree_skips_hooks(linked):
    repo, wt, w = linked
    marker = repo.parent / "hook-ran"
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\nexit 1\n")
    hook.chmod(0o755)
    (wt / "src" / "app.ts").write_text("new\n")
    assert checks.commit_worktree(w, "change") is not None
    assert not marker.exists()


def test_commit_worktree_no_change_returns_none(linked):
    _, wt, w = linked
    head = git(wt, "rev-parse", "HEAD")
    assert checks.commit_worktree(w, "nothing") is None
    assert git(wt, "rev-parse", "HEAD") == head


def test_commit_worktree_never_commits_env_files(linked):
    _, wt, w = linked
    (wt / ".env.local").write_text("KEY=1\n")
    (wt / "apps").mkdir()
    (wt / "apps" / ".env").write_text("KEY=2\n")
    assert checks.commit_worktree(w, "env only") is None
    (wt / "src" / "app.ts").write_text("new\n")
    sha = checks.commit_worktree(w, "real change")
    assert git(wt, "show", "--name-only", "--format=", sha).split() == ["src/app.ts"]


def test_commit_message_is_one_redacted_capped_line(linked):
    _, wt, w = linked
    (wt / "src" / "app.ts").write_text("new\n")
    text = "Use owner@example.com\nas contact; $(touch pwned) " + "x" * 200
    sha = checks.commit_worktree(w, checks.commit_message(text))
    msg = git(wt, "log", "-1", "--format=%B", sha)
    assert "\n" not in msg and len(msg) <= 72
    assert "owner@example.com" not in msg
    assert "$(touch" in msg  # kept as text, never run by a shell
    assert not (wt / "pwned").exists()


def test_commit_worktree_redacts_a_raw_message(linked):
    _, wt, w = linked
    (wt / "src" / "app.ts").write_text("new\n")
    sha = checks.commit_worktree(w, "mail owner@example.com\nsecond line")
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
    wt = checks.create_worktree(repo, "job7", name, git(repo, "rev-parse", "HEAD")).path
    assert git(wt, "symbolic-ref", "--short", "HEAD") == name


def test_branch_name_rejects_bad_job_id():
    with pytest.raises(ValueError):
        checks.branch_name("../x", "text")
