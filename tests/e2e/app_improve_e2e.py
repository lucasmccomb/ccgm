"""Plain-HTTP helpers for test-app-improve-e2e.sh (standard library only).

Every call talks to a Vite dev server running the app-improve plugin, or to
the daemon's unix socket for /health. Each subcommand exits 0 on success and
prints one line, or exits 1 with the reason.

  wait-health SOCKET                 the daemon answers GET /health
  wait-page PORT                     the dev page is served with the widget script
  matrix PORT                        the intake rejection matrix
  submit PORT TEXT                   POST a request the way the widget does; print the id
  wait-job PORT ID                   poll GET /requests/<id> until terminal; print the JSON
  gh-calls CALLS_FILE REPO_DIR       print the recorded gh subcommands run in REPO_DIR
"""

import http.client
import json
import os
import socket
import sys
import time

PREFIX = "/__app-improve"
MAX_BODY = 8 * 1024 * 1024
TERMINAL = {"landed", "failed", "interrupted", "refused"}


def fail(msg):
    print(f"FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def wait_for(pred, timeout, what):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            value = pred()
        except OSError as exc:
            value, last = None, exc
        if value:
            return value
        time.sleep(0.1)
    fail(f"timed out after {timeout}s waiting for {what}" + (f" (last error: {last})" if last else ""))


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout=5):
        super().__init__("localhost", timeout=timeout)
        self.unix_path = path

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self.unix_path)
        self.sock = s


def request(port, method, path, body=None, headers=None, host=None, timeout=30):
    """Send one request with exactly the headers given; return (status, parsed body)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    conn.putheader("Host", host or f"127.0.0.1:{port}")
    for k, v in (headers or {}).items():
        conn.putheader(k, v)
    if body is not None:
        conn.putheader("Content-Length", str(len(body)))
    conn.endheaders()
    if body is not None:
        try:
            conn.send(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the server may answer 413 and stop reading early
    resp = conn.getresponse()
    raw = resp.read()
    conn.close()
    try:
        return resp.status, json.loads(raw)
    except ValueError:
        return resp.status, raw.decode("utf-8", "replace")


def origin(port):
    return f"http://127.0.0.1:{port}"


def cmd_wait_health(sock):
    def ok():
        conn = UnixConnection(sock)
        conn.request("GET", "/health")
        resp = conn.getresponse()
        data = json.loads(resp.read())
        conn.close()
        return resp.status == 200 and data.get("ok")

    wait_for(ok, 30, f"the daemon at {sock}")
    print("daemon healthy")


def cmd_wait_page(port):
    def ok():
        status, body = request(int(port), "GET", "/", timeout=5)
        return status == 200 and f"{PREFIX}/widget.js" in str(body)

    wait_for(ok, 60, f"the dev page on port {port} with the widget script")
    print("dev page serves the widget")


def cmd_matrix(port):
    port = int(port)
    good = {"Origin": origin(port), "Content-Type": "application/json"}
    body = json.dumps({"text": "matrix probe"}).encode()
    cases = [
        ("foreign Origin", "POST", f"{PREFIX}/requests", body,
         {**good, "Origin": "http://evil.example"}, None, 403),
        ("missing Origin", "POST", f"{PREFIX}/requests", body,
         {"Content-Type": "application/json"}, None, 403),
        ("rebinding Host", "POST", f"{PREFIX}/requests", body,
         {**good, "Origin": f"http://evil.example:{port}"}, f"evil.example:{port}", 403),
        ("bad Host on GET", "GET", f"{PREFIX}/widget.js", None, {}, f"evil.example:{port}", 403),
        ("non-JSON content type", "POST", f"{PREFIX}/requests", b"text=hi",
         {**good, "Content-Type": "text/plain"}, None, 415),
        ("malformed JSON", "POST", f"{PREFIX}/requests", b"{not json", good, None, 400),
        ("oversized body", "POST", f"{PREFIX}/requests", b"x" * (MAX_BODY + 1), good, None, 413),
        ("bad id (events)", "GET", f"{PREFIX}/requests/bad.id/events", None, {}, None, 400),
        ("bad id (undo)", "POST", f"{PREFIX}/requests/..%2Fhealth/undo", b"{}", good, None, 400),
    ]
    failures = []
    for name, method, path, data, headers, host, want in cases:
        status, resp = request(port, method, path, data, headers, host)
        line = f"  {name}: {method} {path[:40]} -> {status} (want {want})"
        print(line)
        if status != want:
            failures.append(f"{line} body={str(resp)[:200]}")
    if failures:
        fail("intake matrix:\n" + "\n".join(failures))
    print(f"intake matrix: {len(cases)} rejections as expected")


def cmd_submit(port, text):
    port = int(port)
    payload = {"text": text, "route": "/", "buildSha": "e2e"}
    status, resp = request(port, "POST", f"{PREFIX}/requests", json.dumps(payload).encode(),
                           {"Origin": origin(port), "Content-Type": "application/json"})
    if status != 202 or not isinstance(resp, dict) or "id" not in resp:
        fail(f"submit: HTTP {status} {resp}")
    print(resp["id"])


def cmd_wait_job(port, job_id):
    port = int(port)

    def done():
        status, resp = request(port, "GET", f"{PREFIX}/requests/{job_id}", timeout=10)
        if status != 200:
            fail(f"GET job {job_id}: HTTP {status} {resp}")
        return resp if resp.get("state") in TERMINAL else None

    print(json.dumps(wait_for(done, 180, f"job {job_id} to finish")))


def cmd_gh_calls(calls_file, repo_dir):
    repo_dir = os.path.realpath(repo_dir)
    calls = []
    if os.path.exists(calls_file):
        with open(calls_file) as fh:
            calls = [json.loads(line) for line in fh if line.strip()]
    for c in calls:
        if os.path.realpath(c["cwd"]) == repo_dir:
            argv = c["argv"]
            flags = " --draft" if "--draft" in argv else ""
            print(" ".join(argv[:2]) + flags)


COMMANDS = {
    "wait-health": cmd_wait_health,
    "wait-page": cmd_wait_page,
    "matrix": cmd_matrix,
    "submit": cmd_submit,
    "wait-job": cmd_wait_job,
    "gh-calls": cmd_gh_calls,
}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        fail(f"usage: {sys.argv[0]} {'|'.join(COMMANDS)} ARGS...")
    COMMANDS[sys.argv[1]](*sys.argv[2:])
