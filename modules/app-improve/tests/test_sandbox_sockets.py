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


@pytest.fixture
def layout(monkeypatch):
    """A short state dir under /tmp (socket paths are capped at 104 bytes on
    macOS), a job worktree inside it, and a listening socket standing in for
    daemon.sock plus one directly under /tmp."""
    monkeypatch.delenv("APP_IMPROVE_TEST_NO_SANDBOX", raising=False)
    top = Path(tempfile.mkdtemp(prefix="aisb-", dir="/tmp"))
    state = top / "state"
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
    assert argv[first_bind + 1 : first_bind + 3] == [str(wt), str(wt)]
    assert argv[-3:] == ["--", "npm", "test"]


def test_hidden_dirs_skips_symlinks_missing_and_nested(tmp_path, monkeypatch):
    real_run = tmp_path / "run"
    real_run.mkdir()
    link = tmp_path / "var-run"
    link.symlink_to(real_run)
    monkeypatch.setattr(checks, "HIDDEN_DIRS", (str(link), str(tmp_path / "missing"), str(real_run)))
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    nested_state = real_run / "app-improve"
    nested_state.mkdir()
    assert checks.hidden_dirs(nested_state) == [os.path.realpath(real_run)]
