"""Run one agent attempt: `claude -p` in its own process group.

The child gets a reset environment (PATH, HOME, LANG, TMPDIR, USER and
CCGM_ADVISOR_AUTO=false), cwd = the job worktree, and the remaining job
budget. USER lets Claude Code find the owner's login in the keychain; without
it the agent reports "Not logged in". Any API key or token in the daemon's
environment is dropped, so the login is the only credential. Cost from each
stream-json result event is written to the queue as it arrives. A wall-clock
timeout kills the whole process group.
"""

from __future__ import annotations

import json
import os
import pwd
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass

from . import settings
from .prompt import TASK_PROMPT
from .redact import redact

DEFAULT_TIMEOUT_S = 900
DEFAULT_KILL_GRACE_S = 5
ENV_ALLOWLIST = ("PATH", "HOME", "LANG", "TMPDIR", "USER")
STDERR_CAP = 64 * 1024

# --- stream-json event shape, confirmed in the U0 spike ----------------------
EV_TYPE = "type"
EV_RESULT = "result"
EV_COST = "total_cost_usd"
EV_SUBTYPE = "subtype"
EV_SUCCESS = "success"
EV_IS_ERROR = "is_error"
EV_DENIALS = "permission_denials"
EV_RESULT_TEXT = "result"
EV_API_ERROR_STATUS = "api_error_status"
# --- end of the event-shape block --------------------------------------------


class RunnerError(RuntimeError):
    pass


@dataclass
class AgentResult:
    ok: bool
    reason: str | None = None
    exit_code: int | None = None
    timed_out: bool = False
    cost_usd: float = 0.0
    result_text: str = ""
    stderr_tail: str = ""


def resolve_claude_bin():
    """Absolute path to `claude`: APP_IMPROVE_CLAUDE_BIN, else PATH. Refuse if missing."""
    env_bin = os.environ.get("APP_IMPROVE_CLAUDE_BIN")
    if env_bin:
        if not os.path.isabs(env_bin):
            raise RunnerError(f"APP_IMPROVE_CLAUDE_BIN must be an absolute path, got {env_bin!r}")
        if not (os.path.isfile(env_bin) and os.access(env_bin, os.X_OK)):
            raise RunnerError(f"APP_IMPROVE_CLAUDE_BIN {env_bin} is not an executable file")
        return env_bin
    found = shutil.which("claude")
    if not found:
        raise RunnerError("claude binary not found on PATH; install Claude Code or set APP_IMPROVE_CLAUDE_BIN")
    # abspath, not realpath: a versioned install links claude to a file named for
    # the version, and its folder is useless on the LaunchAgent PATH.
    return os.path.abspath(found)


def agent_env():
    env = {k: os.environ[k] for k in ENV_ALLOWLIST if k in os.environ}
    if "USER" not in env:
        # Without USER the login lookup fails; never rely on launchd setting it.
        env["USER"] = pwd.getpwuid(os.getuid()).pw_name
    env["CCGM_ADVISOR_AUTO"] = "false"
    return env


def _group_alive(pgid):
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def kill_group(pgid, grace=DEFAULT_KILL_GRACE_S, proc=None):
    """SIGTERM the process group, wait up to `grace` seconds, then SIGKILL.

    Pass `proc` when the group leader is our own child, so it is reaped while
    waiting instead of lingering as a zombie that keeps the group alive.
    """
    if not pgid or pgid <= 1 or pgid == os.getpgrp():
        return
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        if proc is not None:
            proc.poll()
        if not _group_alive(pgid):
            return
        time.sleep(0.05)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


class _StreamState:
    def __init__(self, store, job_id):
        self.store, self.job_id = store, job_id
        self.seen_cost = 0.0
        self.result = None

    def feed(self, line):
        try:
            event = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            return
        if not isinstance(event, dict) or event.get(EV_TYPE) != EV_RESULT:
            return
        self.result = event
        cost = event.get(EV_COST)
        # total_cost_usd is cumulative for the session; record only the increase.
        if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost > self.seen_cost:
            self.store.add_cost(self.job_id, cost - self.seen_cost)
            self.seen_cost = float(cost)


def _verdict(state, exit_code, timed_out):
    if timed_out:
        return "timed out; process group killed"
    r = state.result
    if r is None:
        return f"no result event from the agent (exit {exit_code})"
    if r.get(EV_DENIALS):
        tools = ", ".join(sorted({str(d.get("tool_name", "?")) for d in r[EV_DENIALS] if isinstance(d, dict)}))
        return f"agent was blocked by a permission rule ({tools or 'unknown tool'})"
    if r.get(EV_SUBTYPE) != EV_SUCCESS:
        return f"agent ended with {r.get(EV_SUBTYPE)!s}"
    if r.get(EV_IS_ERROR):
        # An API failure (such as a rejected key) ends with subtype "success"
        # and is_error true; the status and result text name the cause.
        status = r.get(EV_API_ERROR_STATUS)
        where = f" (API status {status})" if status else ""
        return f"agent ended with an error{where}: {redact(r.get(EV_RESULT_TEXT, ''), limit=300)}"
    if exit_code != 0:
        return f"agent exited with status {exit_code}"
    return None


def run_agent(store, job_id, *, budget_usd, settings_path, brief_path, cwd, read_dirs=(),
              claude_bin=None, timeout=DEFAULT_TIMEOUT_S, kill_grace=DEFAULT_KILL_GRACE_S):
    """Run one attempt with the budget left on the job. Returns AgentResult."""
    remaining = float(budget_usd) - float(store.get(job_id)["cost_usd"])
    try:
        argv = settings.spawn_argv(claude_bin or resolve_claude_bin(), settings_path, brief_path, remaining,
                                   read_dirs=read_dirs)
    except ValueError as exc:
        return AgentResult(ok=False, reason=f"budget exhausted: {exc}")
    store.increment_attempts(job_id)

    try:
        proc = subprocess.Popen(
            argv, cwd=str(cwd), env=agent_env(), start_new_session=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
    except OSError as exc:
        return AgentResult(ok=False, reason=f"could not start {argv[0]}: {exc}")
    pgid = proc.pid
    store.update(job_id, pgid=pgid)
    state = _StreamState(store, job_id)
    stderr_buf = []

    def read_stdout():
        for raw in proc.stdout:
            state.feed(raw.decode("utf-8", errors="replace"))

    def read_stderr():
        size = 0
        for raw in proc.stderr:
            stderr_buf.append(raw)
            size += len(raw)
            while size > STDERR_CAP and len(stderr_buf) > 1:
                size -= len(stderr_buf.pop(0))

    readers = [threading.Thread(target=read_stdout, daemon=True), threading.Thread(target=read_stderr, daemon=True)]
    for t in readers:
        t.start()
    try:
        proc.stdin.write(TASK_PROMPT.encode())
        proc.stdin.close()
    except BrokenPipeError:
        pass

    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_group(pgid, grace=kill_grace, proc=proc)
        proc.wait()
    # Anything the agent left running in its group dies with the attempt.
    kill_group(pgid, grace=kill_grace, proc=proc)
    for t in readers:
        t.join(timeout=5)

    reason = _verdict(state, proc.returncode, timed_out)
    r = state.result or {}
    return AgentResult(
        ok=reason is None,
        reason=reason,
        exit_code=proc.returncode,
        timed_out=timed_out,
        cost_usd=state.seen_cost,
        result_text=redact(r.get(EV_RESULT_TEXT, "")),
        stderr_tail=redact(b"".join(stderr_buf).decode("utf-8", errors="replace"), keep="tail"),
    )
