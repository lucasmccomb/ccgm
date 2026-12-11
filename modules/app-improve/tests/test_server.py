"""Tests for the daemon (server.py) and the job pipeline (pipeline.py).

Real git in temp repos with a bare "origin", a fake `claude` that edits the
worktree per attempt, and a recording `gh` shim. Checks run under
sandbox-exec on macOS and under the test-only no-sandbox escape elsewhere.
The state dir is short-pathed under /tmp: unix socket paths are capped at
104 bytes on macOS.
"""

import base64
import http.client
import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

import pytest

from conftest import LIB, commit_file, git
from app_improve import checks, pipeline, queue, registry, server
from app_improve.queue import JobStore

PY = sys.executable
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32

CHECK_PY = 'import sys\nsys.exit(1 if open("src/app.txt").read().strip() == "bad" else 0)\n'

FAKE_CLAUDE = r'''#!{python}
import json, os, re, subprocess, sys, time
here = os.path.dirname(os.path.abspath(__file__))
beh = json.load(open(os.path.join(here, "behavior.json")))
calls = os.path.join(here, "calls.jsonl")
n = sum(1 for _ in open(calls)) if os.path.exists(calls) else 0
brief = open(sys.argv[sys.argv.index("--append-system-prompt-file") + 1]).read()
m = re.search(r"## Screenshot file\n(\S+)", brief)
shot = None
if m:
    p = m.group(1)
    shot = {{"path": p, "png": os.path.exists(p) and open(p, "rb").read(8) == b"\x89PNG\r\n\x1a\n"}}
with open(calls, "a") as fh:
    fh.write(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd(), "brief": brief, "shot": shot}}) + "\n")
attempts = beh.get("attempts", [])
b = attempts[n] if n < len(attempts) else beh.get("default", {{}})
for rel, content in b.get("write", {{}}).items():
    if os.path.dirname(rel):
        os.makedirs(os.path.dirname(rel), exist_ok=True)
    open(rel, "w").write(content)
if b.get("tamper"):
    open(".git", "w").write("gitdir: /nonexistent\n")
if b.get("pidfile"):
    child = subprocess.Popen(["sleep", "60"])
    open(b["pidfile"], "w").write(str(child.pid))
time.sleep(b.get("sleep", 0))
print(json.dumps({{"type": "system", "subtype": "init"}}), flush=True)
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False,
                  "total_cost_usd": b.get("cost", 0.1), "result": "ok", "permission_denials": []}}), flush=True)
sys.exit(b.get("exit", 0))
'''

FAKE_GH = r'''#!{python}
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
body = sys.stdin.read() if "-" in sys.argv else ""
with open(os.path.join(here, "calls.jsonl"), "a") as fh:
    fh.write(json.dumps({{"argv": sys.argv[1:], "stdin": body}}) + "\n")
fail = os.path.join(here, "fail.txt")
if os.path.exists(fail) and " ".join(sys.argv[1:3]) == open(fail).read().strip():
    print("gh: simulated failure", file=sys.stderr)
    sys.exit(1)
repo = "https://github.com/example-owner/" + os.path.basename(os.getcwd())
if sys.argv[1:3] == ["issue", "create"]:
    print(repo + "/issues/7")
elif sys.argv[1:3] == ["pr", "create"]:
    print(repo + "/pull/8")
'''


def _script(path, text):
    path.write_text(text.format(python=PY))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _jsonl(path):
    return [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []


# --- fixtures ----------------------------------------------------------------

@pytest.fixture(autouse=True)
def short_state(monkeypatch):
    top = tempfile.mkdtemp(prefix="aid-", dir="/tmp")
    state = Path(top) / "state"
    monkeypatch.setenv("APP_IMPROVE_STATE_DIR", str(state))
    if sys.platform != "darwin":
        monkeypatch.setenv("APP_IMPROVE_TESTING", "1")
        monkeypatch.setenv("APP_IMPROVE_TEST_NO_SANDBOX", "1")
    yield state
    shutil.rmtree(top, ignore_errors=True)


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    d = tmp_path / "claudebin"
    d.mkdir()
    path = _script(d / "claude", FAKE_CLAUDE)
    monkeypatch.setenv("APP_IMPROVE_CLAUDE_BIN", str(path))

    def configure(attempts=None, default=None):
        (d / "behavior.json").write_text(json.dumps({"attempts": attempts or [], "default": default or {}}))

    configure(default={"write": {"src/app.txt": "new\n"}})
    return types.SimpleNamespace(path=str(path), configure=configure, calls=lambda: _jsonl(d / "calls.jsonl"))


@pytest.fixture
def fake_gh(tmp_path, monkeypatch):
    d = tmp_path / "ghbin"
    d.mkdir()
    path = _script(d / "gh", FAKE_GH)
    monkeypatch.setenv("APP_IMPROVE_GH_BIN", str(path))
    return types.SimpleNamespace(path=str(path), calls=lambda: _jsonl(d / "calls.jsonl"),
                                 fail=lambda sub: (d / "fail.txt").write_text(sub))


@pytest.fixture
def make_app(make_repo, tmp_path):
    def _make(app_id="example-app", land="pr-review", on_github=True, **cfg_over):
        cfg = {"version": 1, "id": app_id, "modes": ["local"], "packageManager": "npm",
               "worktreeSetup": [[PY, "-c", "pass"]], "checks": [[PY, "check.py"]],
               "land": land, "budgetUsd": 3, **cfg_over}
        repo = make_repo(name=app_id, files={
            ".app-improve.json": json.dumps(cfg), "check.py": CHECK_PY, "src/app.txt": "old\n",
            "package.json": "{}\n", "CLAUDE.md": "# Example app\nKeep it small.\n",
        })
        remote = tmp_path / f"{app_id}-remote.git"
        git(tmp_path, "init", "-q", "--bare", str(remote))
        if on_github:
            # origin is a GitHub URL; insteadOf sends pushes to the local bare repo.
            url = f"https://github.com/example-owner/{app_id}.git"
            git(repo, "remote", "add", "origin", url)
            git(repo, "config", f"url.{remote}.insteadOf", url)
        else:
            git(repo, "remote", "add", "origin", str(remote))
        git(repo, "push", "-q", "origin", "main")
        registry.register(app_id, str(repo), ["http://localhost:5173"])
        return types.SimpleNamespace(id=app_id, repo=repo, remote=remote)

    return _make


@pytest.fixture
def start_daemon(fake_claude, fake_gh):
    started = []

    def _start(**opts):
        opts.setdefault("heartbeat_s", 0.2)
        opts.setdefault("kill_grace", 0.5)
        d = server.Daemon(claude_bin=fake_claude.path, gh_bin=fake_gh.path, **opts).start()
        started.append(d)
        return d

    yield _start
    for d in started:
        d.stop(join_timeout=10)


# --- client ------------------------------------------------------------------

class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout=30):
        super().__init__("localhost", timeout=timeout)
        self.unix_path = str(path)

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self.unix_path)
        self.sock = s


def call(d, method, path, body=None, headers=None, raw=None):
    conn = UnixConnection(d.socket_path)
    hdrs = {"Content-Type": "application/json"} if method == "POST" else {}
    hdrs.update(headers or {})
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    conn.request(method, path, body=data, headers=hdrs)
    resp = conn.getresponse()
    payload = resp.read()
    conn.close()
    try:
        parsed = json.loads(payload)
    except ValueError:
        parsed = payload
    return resp.status, parsed, dict(resp.getheaders())


def submit(d, app_id="example-app", **fields):
    status, body, _ = call(d, "POST", "/requests", {"appId": app_id, "text": "Make the button blue", **fields})
    assert status == 202, body
    return body["id"]


def read_sse(d, job_id, timeout=60):
    """Read the whole event stream; return (events, heartbeat count)."""
    conn = UnixConnection(d.socket_path, timeout=timeout)
    conn.request("GET", f"/requests/{job_id}/events")
    resp = conn.getresponse()
    assert resp.status == 200
    assert resp.getheader("Content-Type") == "text/event-stream"
    text = resp.read().decode()
    conn.close()
    events, beats = [], 0
    for block in text.split("\n\n"):
        if block.startswith(":"):
            beats += 1
        for line in block.splitlines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return events, beats


def wait_for(pred, timeout=60, what="condition"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = pred()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def job_of(d, job_id):
    return d.store.get(job_id)


def wait_state(d, job_id, states, timeout=60):
    states = {states} if isinstance(states, str) else set(states)
    return wait_for(lambda: job_of(d, job_id) if job_of(d, job_id)["state"] in states else None,
                    timeout, f"job {job_id} in {states}")


def wait_done(d, job_id):
    return wait_state(d, job_id, queue.TERMINAL)


def states_of(events):
    return [e["state"] for e in events if e["type"] == "state"]


def worktree_of(job_id):
    return checks.worktrees_root() / job_id


def wait_gone(path):
    """Cleanup runs right after the terminal state is written; wait for it."""
    wait_for(lambda: not Path(path).exists(), 10, f"{path} to be removed")


# --- happy paths -------------------------------------------------------------

def test_pr_review_happy_path(make_app, start_daemon, fake_gh, fake_claude):
    app = make_app()
    d = start_daemon()
    job_id = submit(d, route="/settings", buildSha="abc123")
    job = wait_done(d, job_id)
    assert job["state"] == "landed", job["error"]
    assert job["land_mode"] == "pr-review"

    events, _ = read_sse(d, job_id)
    assert states_of(events) == ["queued", "setup", "running", "checking", "landing", "landed"]
    assert events[-1]["terminal"] and events[-1]["prUrl"].endswith("/pull/8")

    calls = fake_gh.calls()
    assert [c["argv"][:2] for c in calls] == [["issue", "create"], ["pr", "create"]]
    issue = calls[0]
    assert issue["argv"][issue["argv"].index("--title") + 1] == "Make the button blue"
    assert issue["stdin"] == "Route: /settings\nBuild: abc123\n"
    pr = calls[1]["argv"]
    assert "--draft" in pr and pr[pr.index("--base") + 1] == "main"
    assert calls[1]["stdin"].startswith("Closes #7")

    branch = job["branch"]
    assert branch.startswith(f"app-improve-{job_id}-make-the-button-blue")
    assert git(app.remote, "rev-parse", branch) == job["landed_range"].split("..")[1]
    assert git(app.repo, "show", f"{branch}:src/app.txt") == "new"
    assert git(app.repo, "rev-parse", "HEAD") == job["base_sha"]  # checkout untouched
    wait_gone(worktree_of(job_id))
    wait_gone(d.state_dir / "jobs" / job_id)

    # The agent got the repo's CLAUDE.md and the remaining budget.
    agent = fake_claude.calls()[0]
    assert "Keep it small." in agent["brief"]
    assert agent["argv"][agent["argv"].index("--max-budget-usd") + 1] == "3.00"

    status, record, _ = call(d, "GET", f"/requests/{job_id}")
    assert status == 200 and record["state"] == "landed" and record["prUrl"].endswith("/pull/8")
    flat = json.dumps(record)
    assert "git_dir" not in flat and "worktree" not in flat and str(d.state_dir) not in flat


def test_route_query_values_never_reach_the_issue_or_brief(make_app, start_daemon, fake_gh, fake_claude):
    """An old widget sends the raw query; the daemon keeps only the names."""
    make_app()
    d = start_daemon()
    token = "eyJhbGciOiJIUzI1NiJ9" + "." + "eyJzdWIiOiIxIn0" + "." + "c2lnbmF0dXJlc2ln"
    job_id = submit(d, route=f"/cb?code=oauth-code-123&session={token}#frag", buildSha="abc123")
    job = wait_done(d, job_id)
    assert job["state"] == "landed", job["error"]
    issue = fake_gh.calls()[0]
    assert issue["stdin"] == "Route: /cb?code=…&session=…\nBuild: abc123\n"
    brief = fake_claude.calls()[0]["brief"]
    assert "/cb?code=…&session=…" in brief
    assert "oauth-code-123" not in brief and token not in brief
    _, record, _ = call(d, "GET", f"/requests/{job_id}")
    assert record["route"] == "/cb?code=…&session=…"


def test_route_is_masked_where_a_stored_job_is_loaded(make_app, start_daemon, fake_gh, fake_claude):
    """A job row written before intake masked the route still keeps its raw
    query out of the brief, the API record and the issue."""
    app = make_app()
    d = start_daemon()
    path_token = "ghp_" + "Z" * 36
    key_token = "eyJhbGciOiJIUzI1NiJ9" + "." + "eyJzdWIiOiIxIn0" + "." + "c2lnbmF0dXJlc2ln"
    raw_route = f"/reset/{path_token}?code=raw-oauth-value-789&{key_token}&page=2#frag"
    with d.pipeline._wake:
        job_id = d.store.create(app.id, {"text": "Make the button blue", "route": raw_route, "buildSha": "abc123"})
        d.pipeline._wake.notify_all()
    job = wait_done(d, job_id)
    assert job["state"] == "landed", job["error"]
    assert job["request"]["route"] == f"/reset/{path_token}?code=…&…=…&page=…"
    brief = fake_claude.calls()[0]["brief"]
    _, record, _ = call(d, "GET", f"/requests/{job_id}")
    issue = fake_gh.calls()[0]["stdin"]
    for secret in ("raw-oauth-value-789", key_token, "frag"):
        assert secret not in brief
        assert secret not in json.dumps(record)
        assert secret not in issue
    assert path_token not in issue
    assert issue.startswith("Route: /reset/[REDACTED_GITHUB_TOKEN]?code=…&…=…&page=…\n")


def test_dev_tree_happy_path_fast_forwards_checkout(make_app, start_daemon, fake_gh):
    app = make_app(land="dev-tree")
    d = start_daemon()
    job_id = submit(d)
    job = wait_done(d, job_id)
    assert job["state"] == "landed", job["error"]
    assert job["land_mode"] == "dev-tree"
    assert (app.repo / "src" / "app.txt").read_text() == "new\n"
    assert git(app.repo, "rev-parse", "HEAD") == job["landed_range"].split("..")[1]
    assert [c["argv"][:2] for c in fake_gh.calls()] == [["issue", "create"], ["pr", "create"]]
    assert "Land mode: dev-tree" in fake_gh.calls()[1]["stdin"]


def test_dev_tree_falls_back_to_pr_review_on_risky_path(make_app, start_daemon, fake_claude):
    app = make_app(land="dev-tree")
    fake_claude.configure(default={"write": {"src/app.txt": "new\n", "package.json": '{"x": 1}\n'}})
    d = start_daemon()
    job_id = submit(d)
    job = wait_done(d, job_id)
    assert job["state"] == "landed", job["error"]
    assert job["land_mode"] == "pr-review"
    assert "package.json" in job["land_reason"]
    assert (app.repo / "src" / "app.txt").read_text() == "old\n"


def test_screenshot_written_to_job_state_dir(make_app, start_daemon, fake_claude):
    make_app()
    d = start_daemon()
    job_id = submit(d, screenshotPngBase64=base64.b64encode(PNG).decode())
    assert wait_done(d, job_id)["state"] == "landed"
    call = fake_claude.calls()[0]
    shot = call["shot"]
    assert shot["png"] is True
    attach_dir = d.state_dir / "jobs" / job_id / "attachments"
    assert Path(shot["path"]).parent == attach_dir
    # --restricted confines the file tools; only the screenshot's folder is added.
    argv = call["argv"]
    assert argv[argv.index("--add-dir") + 1] == str(attach_dir)
    wait_gone(shot["path"])  # job dir removed at the end


# --- failures ----------------------------------------------------------------

def test_no_change_fails_without_issue(make_app, start_daemon, fake_claude, fake_gh):
    make_app()
    fake_claude.configure(default={})
    d = start_daemon()
    job_id = submit(d)
    job = wait_done(d, job_id)
    assert job["state"] == "failed"
    assert job["error"] == "agent made no changes"
    assert fake_gh.calls() == []
    wait_gone(worktree_of(job_id))


def test_checks_red_twice_fails(make_app, start_daemon, fake_claude, fake_gh):
    make_app()
    fake_claude.configure(default={"write": {"src/app.txt": "bad\n"}})
    d = start_daemon()
    job_id = submit(d)
    job = wait_done(d, job_id)
    assert job["state"] == "failed"
    assert job["error"].startswith("checks failed 2 times")
    assert job["attempts"] == 2
    assert fake_gh.calls() == []
    events, _ = read_sse(d, job_id)
    assert states_of(events) == ["queued", "setup", "running", "checking", "running", "checking", "failed"]


def test_retry_gets_check_output_and_remaining_budget(make_app, start_daemon, fake_claude):
    make_app()
    fake_claude.configure(attempts=[{"write": {"src/app.txt": "bad\n"}, "cost": 1.25},
                                    {"write": {"src/app.txt": "good\n"}, "cost": 0.5}])
    d = start_daemon()
    job_id = submit(d)
    job = wait_done(d, job_id)
    assert job["state"] == "landed", job["error"]
    calls = fake_claude.calls()
    budgets = [c["argv"][c["argv"].index("--max-budget-usd") + 1] for c in calls]
    assert budgets == ["3.00", "1.75"]
    assert "previous attempt failed the checks" in calls[1]["brief"]
    assert "exit status 1" in calls[1]["brief"]
    assert job["cost_usd"] == pytest.approx(1.75)


def test_tampered_git_file_fails(make_app, start_daemon, fake_claude, fake_gh):
    make_app()
    fake_claude.configure(default={"write": {"src/app.txt": "new\n"}, "tamper": True})
    d = start_daemon()
    job_id = submit(d)
    job = wait_done(d, job_id)
    assert job["state"] == "failed"
    assert "tampered" in job["error"]
    assert fake_gh.calls() == []
    wait_gone(worktree_of(job_id))


# --- intake ------------------------------------------------------------------

def test_rate_limit_returns_429(make_app, start_daemon):
    app = make_app()
    d = start_daemon()
    for _ in range(10):
        jid = d.store.create(app.id, {"text": "x"})
        d.store.transition(jid, "failed", error="seeded")
    status, body, _ = call(d, "POST", "/requests", {"appId": app.id, "text": "one more"})
    assert status == 429 and "per hour" in body["error"]


def test_daily_cap_returns_429(make_app, start_daemon):
    app = make_app()
    registry.set_limits(daily_cap_usd=1.0)
    d = start_daemon()
    jid = d.store.create(app.id, {"text": "x"})
    d.store.add_cost(jid, 1.0)
    d.store.transition(jid, "failed", error="seeded")
    status, body, _ = call(d, "POST", "/requests", {"appId": app.id, "text": "more"})
    assert status == 429 and "daily" in body["error"]


def test_unknown_app_404(start_daemon):
    d = start_daemon()
    status, body, _ = call(d, "POST", "/requests", {"appId": "no-such-app", "text": "x"})
    assert status == 404 and "unknown app" in body["error"]


@pytest.mark.parametrize("body, needle", [
    ({"appId": "example-app"}, "'text' is required"),
    ({"appId": "example-app", "text": "   "}, "'text' is required"),
    ({"appId": "example-app", "text": "x" * (8 * 1024 + 1)}, "longer than"),
    ({"appId": "example-app", "text": "x", "extra": 1}, "unknown field"),
    ({"appId": "example-app", "text": "x", "route": 5}, "'route' must be a string"),
    ({"appId": "example-app", "text": "x", "domSubtree": "d" * (16 * 1024 + 1)}, "longer than"),
    ({"appId": "example-app", "text": "x", "screenshotPngBase64": "not base64!"}, "not valid base64"),
    ({"appId": "example-app", "text": "x", "screenshotPngBase64": base64.b64encode(b"GIF89a").decode()},
     "not a PNG"),
    (["not", "an", "object"], "JSON object"),
])
def test_validation_400(make_app, start_daemon, body, needle):
    make_app()
    d = start_daemon()
    status, resp, _ = call(d, "POST", "/requests", body)
    assert status == 400 and needle in resp["error"]


def test_oversized_screenshot_rejected():
    big = PNG + b"\0" * pipeline.SCREENSHOT_MAX_BYTES
    with pytest.raises(pipeline.IntakeError, match="larger than"):
        pipeline.decode_screenshot(base64.b64encode(big).decode())


def test_non_json_content_type_415(make_app, start_daemon):
    make_app()
    d = start_daemon()
    status, body, _ = call(d, "POST", "/requests", raw=b"text=x", headers={"Content-Type": "text/plain"})
    assert status == 415
    status, _, _ = call(d, "POST", "/requests", raw=b"{}", headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert status == 415


def test_invalid_json_400(make_app, start_daemon):
    make_app()
    d = start_daemon()
    status, body, _ = call(d, "POST", "/requests", raw=b"{not json")
    assert status == 400 and "JSON" in body["error"]


def test_oversized_body_413(start_daemon):
    d = start_daemon()
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(10)
    s.connect(str(d.socket_path))
    s.sendall(b"POST /requests HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
              + f"Content-Length: {server.MAX_BODY_BYTES + 1}\r\n\r\n{{}}".encode())
    reply = b""
    while True:
        chunk = s.recv(4096)
        if not chunk:
            break
        reply += chunk
    s.close()
    assert reply.startswith(b"HTTP/1.0 413")


# --- socket and routes -------------------------------------------------------

def test_socket_mode_health_and_unknown_routes(start_daemon):
    d = start_daemon()
    assert stat.S_IMODE(os.stat(d.socket_path).st_mode) == 0o600
    assert stat.S_ISSOCK(os.stat(d.socket_path).st_mode)
    assert stat.S_IMODE(os.stat(d.state_dir).st_mode) == 0o700
    status, body, headers = call(d, "GET", "/health")
    assert status == 200 and body == {"ok": True, "version": server.API_VERSION}
    assert not any(h.lower().startswith("access-control") for h in headers)
    assert call(d, "GET", "/nope")[0] == 404
    assert call(d, "GET", "/requests/" + "0" * 32)[0] == 404
    assert call(d, "GET", "/requests/../../etc")[0] == 404
    assert call(d, "DELETE", "/requests")[0] == 404
    log = (d.state_dir / server.LOG_NAME).read_text()
    assert "GET /health 200" in log and "GET /nope 404" in log
    assert stat.S_IMODE(os.stat(d.state_dir / server.LOG_NAME).st_mode) == 0o600


def test_second_daemon_refuses_and_stale_socket_is_removed(start_daemon, fake_claude, fake_gh):
    d = start_daemon()
    with pytest.raises(server.DaemonError, match="already listening"):
        server.Daemon(claude_bin=fake_claude.path, gh_bin=fake_gh.path).start()
    d.stop()
    assert not d.socket_path.exists()
    # A socket left by a crashed daemon: bound, never listening.
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(str(d.socket_path))
    stale.close()
    assert d.socket_path.exists()
    d2 = start_daemon()
    assert call(d2, "GET", "/health")[0] == 200


def test_serve_refuses_when_a_tool_is_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_IMPROVE_CLAUDE_BIN", str(tmp_path / "missing-claude"))
    with pytest.raises(server.DaemonError, match="APP_IMPROVE_CLAUDE_BIN"):
        server.serve(install_signals=False)


# --- events ------------------------------------------------------------------

def test_sse_replays_then_streams_to_terminal(make_app, start_daemon, fake_claude):
    make_app()
    fake_claude.configure(default={"write": {"src/app.txt": "new\n"}, "sleep": 1.0})
    d = start_daemon(heartbeat_s=0.2)
    job_id = submit(d)
    wait_state(d, job_id, "running")
    events, beats = read_sse(d, job_id)
    assert states_of(events) == ["queued", "setup", "running", "checking", "landing", "landed"]
    assert beats >= 1  # the agent sleeps 1 s; heartbeats every 0.2 s
    assert [e["seq"] for e in events] == sorted(e["seq"] for e in events)
    # After the end, a new reader gets the full replay and the stream closes.
    again, _ = read_sse(d, job_id)
    assert again == events


def test_sse_for_unknown_job_404(start_daemon):
    d = start_daemon()
    assert call(d, "GET", f"/requests/{'a' * 32}/events")[0] == 404


# --- undo --------------------------------------------------------------------

def wait_undo(d, job_id):
    return wait_for(lambda: job_of(d, job_id) if job_of(d, job_id)["undo_status"] in ("done", "failed") else None,
                    60, "undo")


def test_undo_dev_tree(make_app, start_daemon, fake_gh):
    app = make_app(land="dev-tree")
    d = start_daemon()
    job_id = submit(d)
    assert wait_done(d, job_id)["land_mode"] == "dev-tree"
    assert (app.repo / "src" / "app.txt").read_text() == "new\n"
    status, _, _ = call(d, "POST", f"/requests/{job_id}/undo")
    assert status == 202
    job = wait_undo(d, job_id)
    assert job["undo_status"] == "done", job["undo_reason"]
    assert (app.repo / "src" / "app.txt").read_text() == "old\n"
    events, _ = read_sse(d, job_id)
    assert [e["status"] for e in events if e["type"] == "undo"] == ["running", "done"]
    assert events[-1]["terminal"]
    assert call(d, "POST", f"/requests/{job_id}/undo")[0] == 409
    # The draft history PR is closed with a note.
    close = [c["argv"] for c in fake_gh.calls() if c["argv"][:2] == ["pr", "close"]]
    assert close == [["pr", "close", "https://github.com/example-owner/example-app/pull/8",
                      "--comment", pipeline.UNDO_PR_COMMENT]]


def test_undo_dev_tree_retry_after_conflict_is_cleared(make_app, start_daemon):
    app = make_app(land="dev-tree")
    d = start_daemon()
    job_id = submit(d)
    assert wait_done(d, job_id)["land_mode"] == "dev-tree"
    commit_file(app.repo, "src/app.txt", "owner edit\n", "owner edit")
    assert call(d, "POST", f"/requests/{job_id}/undo")[0] == 202
    job = wait_undo(d, job_id)
    assert job["undo_status"] == "failed" and "conflicts" in job["undo_reason"]
    assert (app.repo / "src" / "app.txt").read_text() == "owner edit\n"
    # The owner puts the job's text back; the second undo now applies.
    commit_file(app.repo, "src/app.txt", "new\n", "owner restores")
    assert call(d, "POST", f"/requests/{job_id}/undo")[0] == 202
    wait_for(lambda: job_of(d, job_id)["undo_status"] != "running", 60, "second undo")
    job = job_of(d, job_id)
    assert job["undo_status"] == "done", job["undo_reason"]
    assert (app.repo / "src" / "app.txt").read_text() == "old\n"
    assert git(app.repo, "branch", "--list", f"app-improve/undo-{job_id}") == ""


def test_undo_pr_review(make_app, start_daemon, fake_gh):
    app = make_app()
    d = start_daemon()
    job_id = submit(d)
    job = wait_done(d, job_id)
    assert git(app.remote, "rev-parse", "--verify", "--quiet", job["branch"], check=False)
    assert call(d, "POST", f"/requests/{job_id}/undo")[0] == 202
    job = wait_undo(d, job_id)
    assert job["undo_status"] == "done", job["undo_reason"]
    assert ["pr", "close", "https://github.com/example-owner/example-app/pull/8"] in [c["argv"] for c in fake_gh.calls()]
    assert git(app.remote, "branch", "--list", job["branch"]) == ""


def test_undo_not_landed_409(make_app, start_daemon, fake_claude):
    make_app()
    fake_claude.configure(default={})
    d = start_daemon()
    job_id = submit(d)
    assert wait_done(d, job_id)["state"] == "failed"
    status, body, _ = call(d, "POST", f"/requests/{job_id}/undo")
    assert status == 409 and "not landed" in body["error"]
    assert call(d, "POST", f"/requests/{'b' * 32}/undo")[0] == 404


# --- scheduling --------------------------------------------------------------

def test_one_job_per_app_even_with_room(make_app, start_daemon, fake_claude):
    make_app()
    registry.set_limits(max_concurrent=2)
    fake_claude.configure(default={"write": {"src/app.txt": "new\n"}, "sleep": 1.0})
    d = start_daemon()
    first, second = submit(d), submit(d, text="Second change")
    wait_state(d, first, "running")
    assert job_of(d, second)["state"] == "queued"
    assert wait_done(d, first)["state"] == "landed"
    assert wait_done(d, second)["state"] == "landed"


def test_max_concurrent_across_apps(make_app, start_daemon, fake_claude):
    make_app("app-one")
    make_app("app-two")
    fake_claude.configure(default={"write": {"src/app.txt": "new\n"}, "sleep": 1.0})
    d = start_daemon()
    one, two = submit(d, "app-one"), submit(d, "app-two")
    wait_state(d, one, "running")
    assert job_of(d, two)["state"] == "queued"
    assert wait_done(d, one)["state"] == "landed"
    assert wait_done(d, two)["state"] == "landed"


# --- shutdown and recovery ---------------------------------------------------

def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A zombie still answers kill(0); ps shows its state.
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(st) and not st.startswith("Z")


def test_stop_mid_job_interrupts_and_removes_worktree(make_app, start_daemon, fake_claude, tmp_path):
    make_app()
    pidfile = tmp_path / "child.pid"
    fake_claude.configure(default={"pidfile": str(pidfile), "sleep": 60})
    d = start_daemon()
    job_id = submit(d)
    wait_state(d, job_id, "running")
    wait_for(lambda: pidfile.exists() and pidfile.read_text(), what="agent child")
    child = int(pidfile.read_text())
    assert worktree_of(job_id).exists()
    d.stop(join_timeout=15)
    job = d.store.get(job_id)
    assert job["state"] == "interrupted"
    assert "daemon stopped" in job["error"]
    assert not worktree_of(job_id).exists()
    wait_for(lambda: not _alive(child), 10, "agent child to die")
    assert not d.socket_path.exists()


def test_sigterm_mid_job(make_app, fake_claude, fake_gh, tmp_path, short_state):
    make_app()
    fake_claude.configure(default={"sleep": 60})
    code = f"import sys; sys.path.insert(0, {str(LIB)!r}); from app_improve import server; sys.exit(server.serve())"
    proc = subprocess.Popen([PY, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        sock = short_state / server.SOCKET_NAME
        wait_for(lambda: sock.exists(), 20, "daemon socket")
        d = types.SimpleNamespace(socket_path=sock)
        job_id = submit(d)
        wait_for(lambda: call(d, "GET", f"/requests/{job_id}")[1]["state"] == "running", 30, "running")
        wait_for(lambda: worktree_of(job_id).exists(), 10, "worktree")
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=30) == 0, proc.stderr.read()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    store = JobStore()
    job = store.get(job_id)
    store.close()
    assert job["state"] == "interrupted"
    assert not worktree_of(job_id).exists()
    assert not sock.exists()


def test_restart_recovery_interrupts_unfinished_jobs(make_app, start_daemon):
    app = make_app()
    store = JobStore()
    job_id = store.create(app.id, {"text": "left over"})
    store.transition(job_id, "setup")
    base = git(app.repo, "rev-parse", "HEAD")
    wt = checks.create_worktree(app.repo, job_id, f"app-improve-{job_id}-left-over", base)
    store.update(job_id, worktree=str(wt.path), git_dir=wt.git_dir, git_file=wt.git_file)
    store.transition(job_id, "running")
    queued = store.create(app.id, {"text": "never started"})
    store.close()
    assert wt.path.exists()

    d = start_daemon()
    job = d.store.get(job_id)
    assert job["state"] == "interrupted"
    assert "daemon restarted" in job["error"]
    assert not wt.path.exists()
    assert d.store.get(queued)["state"] == "interrupted"
    # A reader of an ended job from before the restart gets one snapshot event.
    events, _ = read_sse(d, job_id)
    assert len(events) == 1 and events[0]["state"] == "interrupted" and events[0]["terminal"]


def test_landed_after_lists_later_landed_jobs_of_one_app():
    store = JobStore()
    ids = []
    for i, app in enumerate(["example-app", "example-app", "other-app", "example-app"]):
        jid = store.create(app, {"text": str(i)}, now=1000 + i)
        for s in ("setup", "running", "checking", "landing", "landed"):
            store.transition(jid, s)
        ids.append(jid)
    store.transition(store.create("example-app", {"text": "q"}, now=2000), "failed")
    assert [j["id"] for j in store.landed_after("example-app", 1000)] == [ids[1], ids[3]]
    store.close()


# --- lead review fixes -------------------------------------------------------

def test_pr_creation_failure_closes_the_issue(make_app, start_daemon, fake_gh):
    make_app()
    fake_gh.fail("pr create")
    d = start_daemon()
    job_id = submit(d)
    job = wait_done(d, job_id)
    assert job["state"] == "failed"
    assert "GitHub step failed" in job["error"] and job["issue_url"] is None
    argvs = [c["argv"] for c in fake_gh.calls()]
    assert [a[:2] for a in argvs] == [["issue", "create"], ["pr", "create"], ["issue", "close"]]
    close = argvs[2]
    assert close[2] == "https://github.com/example-owner/example-app/issues/7"
    assert close[close.index("--reason") + 1] == "not planned"
    assert "could not open the pull request" in close[close.index("--comment") + 1]


@pytest.mark.parametrize("url, slug", [
    ("https://github.com/example-owner/example-app.git", "example-owner/example-app"),
    ("https://github.com/example-owner/example-app", "example-owner/example-app"),
    ("git@github.com:example-owner/example-app.git", "example-owner/example-app"),
    ("ssh://git@github.com/example-owner/example-app.git", "example-owner/example-app"),
    ("https://gitlab.com/example-owner/example-app.git", None),
    ("https://github.com.example.invalid/example-owner/example-app.git", None),
    ("/srv/git/example-app.git", None),
])
def test_github_slug_forms(make_repo, url, slug):
    repo = make_repo()
    git(repo, "remote", "add", "origin", url)
    assert pipeline.github_slug(repo) == slug


def test_origin_not_on_github_fails_at_setup(make_app, start_daemon, fake_claude, fake_gh):
    make_app(on_github=False)
    d = start_daemon()
    job_id = submit(d)
    job = wait_done(d, job_id)
    assert job["state"] == "failed"
    assert job["error"] == pipeline.NOT_GITHUB
    assert job["worktree"] is None
    assert fake_claude.calls() == [] and fake_gh.calls() == []


def test_budget_is_lowered_to_what_is_left_of_the_daily_cap(make_app, start_daemon, fake_claude):
    app = make_app()
    registry.set_limits(daily_cap_usd=2.0)
    d = start_daemon()
    seeded = d.store.create(app.id, {"text": "earlier"})
    d.store.add_cost(seeded, 1.5)
    d.store.transition(seeded, "failed", error="seeded")
    job_id = submit(d)
    assert wait_done(d, job_id)["state"] == "landed"
    argv = fake_claude.calls()[0]["argv"]
    assert argv[argv.index("--max-budget-usd") + 1] == "0.50"


def test_daily_cap_reached_at_run_time_fails_without_spawning(make_app, start_daemon, fake_claude):
    make_app("app-one")
    make_app("app-two")
    registry.set_limits(daily_cap_usd=5.0)
    fake_claude.configure(default={"write": {"src/app.txt": "new\n"}, "sleep": 1.0, "cost": 0.1})
    d = start_daemon()
    first = submit(d, "app-one")
    second = submit(d, "app-two")  # waits behind the first: maxConcurrent is 1
    wait_state(d, first, "running")
    seeded = d.store.create("app-one", {"text": "spent elsewhere"})
    d.store.add_cost(seeded, 5.0)
    d.store.transition(seeded, "failed", error="seeded")
    assert wait_done(d, first)["state"] == "landed"
    job = wait_done(d, second)
    assert job["state"] == "failed" and job["error"] == pipeline.DAILY_CAP_REACHED
    assert len(fake_claude.calls()) == 1
