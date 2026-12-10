"""The app-improve daemon: HTTP over a 0600 unix socket (D2, D14).

No browser can open a unix socket, so this server never sees a browser: the
dev-server middleware (U3) proxies same-origin `/__app-improve/*` here. It
sends no CORS headers.

  POST /requests              {appId, text, route?, selector?, domSubtree?,
                               consoleErrors?, screenshotPngBase64?, buildSha?}
                              -> 202 {id} | 400 | 404 unknown app | 429
  GET  /requests/<id>         -> the job (no local paths)
  GET  /requests/<id>/events  -> text/event-stream: past events, then live
                                 ones until the job ends; heartbeat comments
  POST /requests/<id>/undo    -> 202 | 409 when not landed
  GET  /health                -> {ok, version}

POST needs Content-Type application/json and a body of at most 8 MiB.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import socketserver
import stat
import threading
import time
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlsplit

from . import github, gitutil, queue, runner
from .pipeline import IntakeError, Pipeline, UndoRefused, public_record

API_VERSION = 1
MAX_BODY_BYTES = 8 * 1024 * 1024
HEARTBEAT_S = 15.0
SOCKET_NAME = "daemon.sock"
LOG_NAME = "daemon.log"


class DaemonError(RuntimeError):
    """The daemon cannot start; the message says why."""


def resolve_git_bin():
    cand = gitutil.GIT_BIN
    found = cand if os.path.isabs(cand) else shutil.which(cand)
    if not found or not (os.path.isfile(found) and os.access(found, os.X_OK)):
        raise DaemonError("git not found; install git or set APP_IMPROVE_GIT_BIN to its absolute path")
    return found


class UnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    block_on_close = False  # SSE readers must not hold up shutdown

    def __init__(self, path, daemon):
        self.daemon = daemon
        super().__init__(path, Handler)

    def server_bind(self):
        old = os.umask(0o177)  # the socket is created 0600
        try:
            super().server_bind()
        finally:
            os.umask(old)
        os.chmod(self.server_address, 0o600)


class Handler(BaseHTTPRequestHandler):
    server_version = "app-improve"
    sys_version = ""
    protocol_version = "HTTP/1.0"

    # --- logging: one line per request, to the daemon log ---

    def address_string(self):
        return "unix"

    def log_request(self, code="-", size="-"):
        code = getattr(code, "value", code)
        path = "".join(c if c.isprintable() else "?" for c in (self.path or ""))[:200]
        self.server.daemon.log(f"{self.command} {path} {code}")

    def log_message(self, fmt, *args):
        pass  # log_request writes the one line; no stderr chatter

    # --- responses ---

    def _json(self, status, obj):
        body = (json.dumps(obj) + "\n").encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, message):
        self._json(status, {"error": message})

    def _read_json(self, allow_empty=False):
        """Return the parsed body, or None after sending an error response."""
        ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._error(415, "Content-Type must be application/json")
            return None
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            if allow_empty:
                return {}
            self._error(411, "Content-Length is required")
            return None
        try:
            length = int(raw_len)
        except ValueError:
            length = -1
        if length < 0:
            self._error(400, "bad Content-Length")
            return None
        if length > MAX_BODY_BYTES:
            self._error(413, f"body is larger than {MAX_BODY_BYTES} bytes")
            return None
        if length == 0 and allow_empty:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._error(400, "body is not valid JSON")
            return None

    # --- routing ---

    def _route(self):
        return [p for p in urlsplit(self.path).path.split("/") if p]

    def do_GET(self):
        parts = self._route()
        pipeline = self.server.daemon.pipeline
        if parts == ["health"]:
            return self._json(200, {"ok": True, "version": API_VERSION})
        if len(parts) in (2, 3) and parts[0] == "requests":
            job = pipeline.get(parts[1])
            if job is None:
                return self._error(404, "no such request")
            if len(parts) == 2:
                return self._json(200, public_record(job))
            if parts[2] == "events":
                return self._events(job)
        return self._error(404, "not found")

    def do_POST(self):
        parts = self._route()
        pipeline = self.server.daemon.pipeline
        if parts == ["requests"]:
            body = self._read_json()
            if body is None:
                return
            try:
                job_id = pipeline.submit(body)
            except IntakeError as exc:
                return self._error(exc.status, str(exc))
            return self._json(202, {"id": job_id})
        if len(parts) == 3 and parts[0] == "requests" and parts[2] == "undo":
            if pipeline.get(parts[1]) is None:
                return self._error(404, "no such request")
            if self._read_json(allow_empty=True) is None:
                return
            try:
                pipeline.request_undo(parts[1])
            except UndoRefused as exc:
                return self._error(409, str(exc))
            except KeyError:
                return self._error(404, "no such request")
            return self._json(202, {"id": parts[1]})
        return self._error(404, "not found")

    def _not_found(self):
        self._error(404, "not found")

    do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _not_found

    # --- server-sent events ---

    def _send_event(self, ev):
        data = json.dumps(ev)
        self.wfile.write(f"id: {ev['seq']}\nevent: {ev['type']}\ndata: {data}\n\n".encode())
        self.wfile.flush()

    def _events(self, job):
        daemon = self.server.daemon
        pipeline = daemon.pipeline
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            past = pipeline.bus.since(job["id"], 0, timeout=0)
            if not past:
                past = [pipeline.snapshot_event(job)]
            for ev in past:
                self._send_event(ev)
            if past[-1]["terminal"]:
                return
            seq = past[-1]["seq"]
            while True:
                new = pipeline.bus.since(job["id"], seq, timeout=daemon.heartbeat_s)
                for ev in new:
                    self._send_event(ev)
                    seq = ev["seq"]
                if new and new[-1]["terminal"]:
                    return
                if pipeline.bus.closed:
                    return
                if not new:
                    self.wfile.write(b": heartbeat\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return


class Daemon:
    """The socket server, the job pipeline and their shared state dir."""

    def __init__(self, *, claude_bin, gh_bin, heartbeat_s=HEARTBEAT_S, **pipeline_opts):
        self.state_dir = queue.state_dir()
        self.socket_path = self.state_dir / SOCKET_NAME
        self.log_path = self.state_dir / LOG_NAME
        self.claude_bin = claude_bin
        self.gh_bin = gh_bin
        self.heartbeat_s = heartbeat_s
        self.pipeline_opts = pipeline_opts
        self.store = None
        self.pipeline = None
        self.httpd = None
        self._log_lock = threading.Lock()
        self._stop_lock = threading.Lock()
        self._serve_thread = None
        self._socket_ino = None
        self.stopped = threading.Event()

    def log(self, line):
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        with self._log_lock:
            fd = os.open(str(self.log_path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a") as fh:
                fh.write(f"{stamp} {line}\n")

    def _prepare_dir(self):
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.state_dir, 0o700)

    def _claim_socket(self):
        """Refuse if a live daemon answers on the socket; remove a stale one."""
        path = str(self.socket_path)
        if not os.path.lexists(path):
            return
        if not stat.S_ISSOCK(os.lstat(path).st_mode):
            raise DaemonError(f"{path} exists and is not a socket; refusing to remove it")
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(2)
        try:
            probe.connect(path)
        except (ConnectionRefusedError, FileNotFoundError):
            os.unlink(path)  # stale: nothing is listening
            return
        except OSError as exc:
            raise DaemonError(f"cannot probe {path}: {exc}") from None
        finally:
            probe.close()
        raise DaemonError(f"another app-improve daemon is already listening on {path}")

    def start(self):
        """Bind the socket, recover, start the worker, then serve in a thread.

        The socket is claimed before recovery, so a second daemon refuses to
        start instead of interrupting a live daemon's jobs.
        """
        self._prepare_dir()
        self._claim_socket()
        try:
            self.httpd = UnixHTTPServer(str(self.socket_path), self)
        except OSError as exc:
            raise DaemonError(f"cannot bind {self.socket_path}: {exc}") from None
        self._socket_ino = os.lstat(self.socket_path).st_ino
        self.store = queue.JobStore()
        self.pipeline = Pipeline(self.store, claude_bin=self.claude_bin, gh_bin=self.gh_bin, log=self.log,
                                 **self.pipeline_opts)
        interrupted = self.pipeline.recover()
        if interrupted:
            self.log(f"recovery: interrupted {len(interrupted)} unfinished job(s)")
        self.pipeline.start()
        self._serve_thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.2},
                                              name="app-improve-http", daemon=True)
        self._serve_thread.start()
        self.log(f"daemon started (pid {os.getpid()})")
        return self

    def stop(self, join_timeout=30.0):
        """Stop accepting, interrupt jobs (kill their process groups, remove
        their worktrees), then remove the socket."""
        with self._stop_lock:
            if self.stopped.is_set():
                return
            if self.httpd:
                self.httpd.shutdown()
                self.httpd.server_close()
            if self.pipeline:
                self.pipeline.stop(join_timeout=join_timeout)
            try:
                if os.lstat(self.socket_path).st_ino == self._socket_ino:
                    os.unlink(self.socket_path)
            except FileNotFoundError:
                pass
            self.log("daemon stopped")
            self.stopped.set()


def serve(install_signals=True):
    """Entry point for the CLI. Resolves claude, gh and git to absolute paths
    (refusing to start when one is missing), then runs until SIGTERM or SIGINT."""
    try:
        claude_bin = runner.resolve_claude_bin()
        gh_bin = github.resolve_gh_bin()
    except (runner.RunnerError, github.GitHubError) as exc:
        raise DaemonError(str(exc)) from None
    gitutil.GIT_BIN = resolve_git_bin()
    daemon = Daemon(claude_bin=claude_bin, gh_bin=gh_bin).start()
    if install_signals:
        def on_signal(signum, _frame):
            threading.Thread(target=daemon.stop, name="app-improve-stop", daemon=True).start()
        signal.signal(signal.SIGTERM, on_signal)
        signal.signal(signal.SIGINT, on_signal)
    while not daemon.stopped.wait(0.5):
        pass
    return 0
