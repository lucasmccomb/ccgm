"""Check and setup sandboxes block unix-socket connects and the state dir.

A check script must not reach the daemon socket (it could submit a new
request), docker.sock, an ssh agent or dbus. Network unsharing does not stop
AF_UNIX connects to filesystem sockets, so each sandbox blocks them itself.
Real-sandbox tests run under sandbox-exec on macOS and under bwrap on Linux
when bwrap works there; argv and profile shape tests run everywhere.
"""

import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from app_improve import checks

PY = sys.executable


def _bwrap_works():
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return False
    proc = subprocess.run([bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-pid",
                           "--unshare-ipc", "--new-session", "true"], capture_output=True)
    return proc.returncode == 0


REAL_SANDBOX = sys.platform == "darwin" or (sys.platform.startswith("linux") and _bwrap_works())
real_sandbox = pytest.mark.skipif(not REAL_SANDBOX, reason="needs sandbox-exec (macOS) or a working bwrap (Linux)")


@pytest.fixture(params=["direct", "via-symlink"])
def layout(monkeypatch, request):
    """A short state dir under /tmp (socket paths are capped at 104 bytes on
    macOS), a job worktree inside it, and a listening socket standing in for
    daemon.sock plus one directly under /tmp. In the "via-symlink" case the
    state dir is reached through a symlink, as the daemon may see it."""
    monkeypatch.delenv("APP_IMPROVE_TEST_NO_SANDBOX", raising=False)
    top = Path(tempfile.mkdtemp(prefix="aisb-", dir="/tmp"))
    state = top / "state"
    if request.param == "via-symlink":
        (top / "real-state").mkdir()
        state.symlink_to(top / "real-state")
    worktree = state / "worktrees" / "job1"
    worktree.mkdir(parents=True)
    (state / "jobs" / "job1").mkdir(parents=True)
    (state / "jobs" / "job1" / "settings.json").write_text("{}")
    monkeypatch.setenv("APP_IMPROVE_STATE_DIR", str(state))
    listeners = {}
    for name, path in {"daemon": state / "daemon.sock", "tmp": top / "other.sock"}.items():
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(path))
        srv.listen(5)
        srv.settimeout(0.3)
        listeners[name] = (path, srv)
    yield {"state": state, "worktree": worktree, "listeners": listeners}
    for _path, srv in listeners.values():
        srv.close()
    shutil.rmtree(top, ignore_errors=True)


def _accepted(srv):
    try:
        conn, _ = srv.accept()
    except socket.timeout:
        return False
    conn.close()
    return True


def _connect(path):
    return [PY, "-c", f"import socket; s=socket.socket(socket.AF_UNIX); s.connect({str(path)!r}); print('CONN' + 'ECTED')"]


@real_sandbox
@pytest.mark.parametrize("network", [False, True], ids=["checks", "setup"])
@pytest.mark.parametrize("which", ["daemon", "tmp"])
def test_sandbox_blocks_unix_socket_connect(layout, network, which):
    path, srv = layout["listeners"][which]
    res = checks.run_commands([_connect(path)], layout["worktree"], network=network, timeout=30)
    assert not res.ok, res.output
    assert "CONNECTED" not in res.output
    assert not _accepted(srv)


def test_unsandboxed_connect_reaches_the_listener(layout):
    """Control: the same command outside the sandbox does connect."""
    path, srv = layout["listeners"]["daemon"]
    proc = subprocess.run(_connect(path), capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0 and _accepted(srv)


@real_sandbox
@pytest.mark.parametrize("network", [False, True], ids=["checks", "setup"])
def test_sandbox_still_writes_in_worktree_but_not_elsewhere_in_state(layout, network):
    wt, state = layout["worktree"], layout["state"]
    write = [PY, "-c", "open('built.txt', 'w').write('ok')"]
    assert checks.run_commands([write], wt, network=network, timeout=30).ok
    assert (wt / "built.txt").read_text() == "ok"
    settings = state / "jobs" / "job1" / "settings.json"
    read = [PY, "-c", f"print(open({str(settings)!r}).read())"]
    assert not checks.run_commands([read], wt, network=network, timeout=30).ok
    outside = state / "jobs" / "job1" / "planted.txt"
    plant = [PY, "-c", f"open({str(outside)!r}, 'w').write('x')"]
    assert not checks.run_commands([plant], wt, network=network, timeout=30).ok
    assert not outside.exists()


@real_sandbox
@pytest.mark.parametrize("network", [False, True], ids=["checks", "setup"])
def test_sandbox_resolves_worktree_path_but_cannot_list_state(layout, network):
    """node resolves its main module with realpath, which lstat's every
    folder above the worktree; that must work, while the state dir's other
    entries stay hidden. Commands run at the worktree's real path (bwrap
    binds only that path, so a symlinked state path does not exist inside)."""
    wt = Path(os.path.realpath(layout["worktree"]))
    state = wt.parent.parent
    (wt / "main.py").write_text("print('ran')\n")
    resolve = [PY, "-c", f"import os; print(os.path.realpath({str(wt / 'main.py')!r}))"]
    res = checks.run_commands([resolve], wt, network=network, timeout=30)
    assert res.ok, res.output
    stat_parents = [PY, "-c", f"import os; os.lstat({str(state)!r}); os.lstat({str(state / 'worktrees')!r})"]
    res = checks.run_commands([stat_parents], wt, network=network, timeout=30)
    assert res.ok, res.output
    # macOS denies the listing; bwrap shows an empty tmpfs holding only the
    # bound worktree path. Either way the jobs folder is not visible.
    listing = [PY, "-c", f"import os; print('ENTRIES', sorted(os.listdir({str(state)!r})))"]
    res = checks.run_commands([listing], wt, network=network, timeout=30)
    assert not res.ok or "'jobs'" not in res.output, res.output


@real_sandbox
def test_setup_runs_when_a_writable_cache_folder_is_missing(layout, tmp_path):
    """Setup lists home cache folders as writable; most do not exist on a
    given machine (Library/Caches on Linux), and that must not stop it."""
    wt = layout["worktree"]
    missing = tmp_path / "no-such-cache"
    res = checks.run_commands([[PY, "-c", "print('ok')"]], wt, network=True, extra_write=[missing], timeout=30)
    assert res.ok, res.output


# --- shape (every platform) --------------------------------------------------

@pytest.mark.parametrize("network", [False, True])
def test_sbpl_profile_denies_unix_sockets_and_state_dir(tmp_path, network):
    state = tmp_path / "state"
    wt = state / "worktrees" / "job1"
    wt.mkdir(parents=True)
    lines = checks.sbpl_profile(wt, tmp_path, tmp_path, network, state=state).splitlines()
    unix = lines.index("(deny network-outbound (remote unix-socket))")
    if not network:
        assert lines.index("(deny network*)") < unix
    deny_state = lines.index(f'(deny file-read* file-write* (subpath "{os.path.realpath(state)}"))')
    allow_wt = lines.index(f'(allow file-read* file-write* (subpath "{os.path.realpath(wt)}"))')
    assert deny_state < allow_wt  # last match wins: the worktree allow must follow
    assert lines[-1].startswith("(deny file-read* file-write* (subpath")  # home secrets stay last


def test_bwrap_argv_hides_socket_dirs_before_binding_worktree(tmp_path, monkeypatch):
    run, var_run, tmp = (tmp_path / n for n in ("run", "var-run", "tmp"))
    for d in (run, var_run, tmp):
        d.mkdir()
    monkeypatch.setattr(checks, "HIDDEN_DIRS", (str(run), str(var_run), str(tmp)))
    xdg = run / "user" / "1000"
    xdg.mkdir(parents=True)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(xdg))
    state = tmp_path / "state"
    wt = state / "worktrees" / "job1"
    wt.mkdir(parents=True)
    argv = checks.bwrap_argv("/usr/bin/bwrap", ["npm", "test"], wt, tmp / "t1", tmp_path / "home", network=True,
                             state=state)
    for flag in ("--new-session", "--unshare-ipc", "--unshare-pid", "--die-with-parent"):
        assert flag in argv
    assert "--unshare-net" not in argv  # setup keeps network; sockets are still hidden
    tmpfs = [argv[i + 1] for i, a in enumerate(argv) if a == "--tmpfs"]
    real = lambda p: os.path.realpath(p)
    for d in (run, var_run, tmp, state):
        assert real(d) in tmpfs
    assert real(xdg) not in tmpfs  # inside /run's tmpfs already
    first_bind = argv.index("--bind")
    assert all(argv.index(d) < first_bind for d in (real(run), real(var_run), real(tmp), real(state)))
    assert argv[first_bind + 1 : first_bind + 3] == [real(wt), real(wt)]
    assert argv[-3:] == ["--", "npm", "test"]


def test_bwrap_binds_extra_write_folders_only_if_present(tmp_path):
    """The worktree and tmpdir must exist (--bind); cache folders may not (--bind-try)."""
    cache = tmp_path / "home" / "Library" / "Caches"
    argv = checks.bwrap_argv("/b", ["npm", "ci"], tmp_path / "w", tmp_path / "t", tmp_path / "home",
                             network=True, extra_write=[cache], state=tmp_path / "state")
    binds = [(argv[i], argv[i + 1]) for i, a in enumerate(argv) if a.startswith("--bind")]
    real = os.path.realpath
    assert binds == [("--bind", real(tmp_path / "w")), ("--bind", real(tmp_path / "t")),
                     ("--bind-try", real(cache))]


def test_bwrap_binds_worktree_at_real_path_under_symlinked_state(tmp_path, monkeypatch):
    monkeypatch.setattr(checks, "HIDDEN_DIRS", ())
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    (tmp_path / "real-state" / "worktrees" / "job1").mkdir(parents=True)
    link = tmp_path / "state"
    link.symlink_to(tmp_path / "real-state")
    wt = link / "worktrees" / "job1"
    argv = checks.bwrap_argv("/b", ["x"], wt, tmp_path, tmp_path, network=False, state=link)
    real_state = os.path.realpath(tmp_path / "real-state")
    real_wt = os.path.join(real_state, "worktrees", "job1")
    assert argv[argv.index("--tmpfs") + 1] == real_state
    assert argv[argv.index("--bind") + 1 : argv.index("--bind") + 3] == [real_wt, real_wt]
    assert argv[argv.index("--chdir") + 1] == real_wt


def test_hidden_dirs_follows_symlinks_and_skips_missing(tmp_path, monkeypatch):
    real_run = tmp_path / "run"
    real_run.mkdir()
    var_run = tmp_path / "var-run"
    var_run.symlink_to(real_run)  # like /var/run -> /run on Linux
    real_tmp = tmp_path / "private-tmp"
    real_tmp.mkdir()
    tmp = tmp_path / "tmp"
    tmp.symlink_to(real_tmp)  # like /tmp -> /private/tmp on macOS
    dangling = tmp_path / "dangling"
    dangling.symlink_to(tmp_path / "gone")
    monkeypatch.setattr(checks, "HIDDEN_DIRS", (str(var_run), str(tmp_path / "missing"), str(dangling), str(tmp)))
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    real_state = tmp_path / "real-state"
    real_state.mkdir()
    state = tmp_path / "state"
    state.symlink_to(real_state)
    real = os.path.realpath
    assert sorted(checks.hidden_dirs(state)) == sorted([real(real_run), real(real_tmp), real(real_state)])


def test_hidden_dirs_dedupes_and_nests(tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(run)
    monkeypatch.setattr(checks, "HIDDEN_DIRS", (str(run), str(alias)))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(run / "user"))  # missing: skipped
    nested_state = run / "app-improve"
    nested_state.mkdir()
    assert checks.hidden_dirs(nested_state) == [os.path.realpath(run)]


def test_hidden_dirs_missing_state_is_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(checks, "HIDDEN_DIRS", ())
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    assert checks.hidden_dirs(tmp_path / "no-state-yet") == []


@pytest.mark.parametrize("kind", ["dangling-link", "file"])
def test_state_dir_that_cannot_be_hidden_fails_closed(tmp_path, monkeypatch, kind):
    monkeypatch.setattr(checks, "HIDDEN_DIRS", ())
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    state = tmp_path / "state"
    if kind == "dangling-link":
        state.symlink_to(tmp_path / "gone")
    else:
        state.write_text("not a folder")
    with pytest.raises(checks.SandboxError, match="cannot hide the app-improve state dir"):
        checks.hidden_dirs(state)
    with pytest.raises(checks.SandboxError):
        checks.bwrap_argv("/b", ["x"], tmp_path, tmp_path, tmp_path, network=False, state=state)
