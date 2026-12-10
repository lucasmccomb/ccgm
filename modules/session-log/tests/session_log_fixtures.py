"""Shared helpers for the session-log tests (protected; not a test file).

Interfaces the tests assume (the builder must implement them):

  CLI      modules/session-log/bin/ccgm-log   (executable, shebang; run directly)
  Module   modules/session-log/lib/ingest.py  (importable; exports repo_slug)
  Env      HOME and CCGM_HOME are set per test to temp dirs.
  Sources  Claude Code: $HOME/.claude/projects/<dir>/<session>.jsonl and
                        $HOME/.claude/projects/<dir>/<session>/subagents/*.jsonl
           Codex:       $HOME/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl
  Store    $CCGM_HOME/session-log/log.db   (schema: plan section 3.3)
           $CCGM_HOME/session-log/raw/<harness>/...   (gzip copies, mode 0600)
  Config   $CCGM_HOME/session-log/redact-patterns.json
           {"patterns": [{"name": "...", "regex": "..."}]}  (extra patterns,
           applied by ingest, by reredact and again on output)
  Internal sessions: the first user event's text starts with the line
           "ccgm-internal-run: <eval|review|dreaming>"; ingest skips them.

All transcript text here is synthetic.
"""
from __future__ import annotations

import gzip
import unittest
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = MODULE_DIR.parents[1]
BIN = MODULE_DIR / "bin" / "ccgm-log"
LIB_DIR = MODULE_DIR / "lib"
FORMATS_JSON = MODULE_DIR / "formats.json"

# Fixture dates sit 100 days back so the 365-day retention default keeps them
# and a 30-day retention drops them, whatever day the suite runs.
BASE = (datetime.now(timezone.utc) - timedelta(days=100)).replace(
    microsecond=0
)

# Built at runtime so no key-shaped literal sits in the source.
FAKE_KEY = "ghp_" + "a1B2c3D4e5F6g7H8i9J0" * 2

CWD_CCGM = "/Users/x/code/ccgm-workspaces/ccgm-w0/ccgm-w0-c1"
CWD_OTHER = "/Users/x/code/other-app"
PROJ_DIR_CCGM = "-Users-x-code-ccgm-workspaces-ccgm-w0-ccgm-w0-c1"
PROJ_DIR_OTHER = "-Users-x-code-other-app"


def ts(n: int) -> str:
    """ISO timestamp n*10 seconds after BASE, millisecond precision, Z suffix."""
    t = BASE + timedelta(seconds=10 * n)
    return t.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def parse_ts(s: str) -> datetime:
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------- builders

def claude_line(kind, session, n, uuid, content, *, cwd=CWD_CCGM, sidechain=False,
                agent_id=None, parent=None, model=None, extra=None):
    role = "user" if kind == "user" else "assistant"
    msg = {"role": role, "content": content}
    if model:
        msg["model"] = model
    obj = {
        "type": kind, "uuid": uuid, "parentUuid": parent, "sessionId": session,
        "timestamp": ts(n), "cwd": cwd, "gitBranch": "main", "version": "2.1.0",
        "isSidechain": sidechain, "message": msg,
    }
    if agent_id:
        obj["agentId"] = agent_id
    if extra:
        obj.update(extra)
    return obj


def user(session, n, uuid, text, **kw):
    return claude_line("user", session, n, uuid, text, **kw)


def assistant_text(session, n, uuid, text, **kw):
    return claude_line("assistant", session, n, uuid,
                       [{"type": "text", "text": text}], model="claude-test", **kw)


def assistant_tool_use(session, n, uuid, tool_id, name, tool_input, **kw):
    return claude_line("assistant", session, n, uuid,
                       [{"type": "tool_use", "id": tool_id, "name": name,
                         "input": tool_input}], model="claude-test", **kw)


def tool_result(session, n, uuid, tool_id, output, **kw):
    return claude_line("user", session, n, uuid,
                       [{"type": "tool_result", "tool_use_id": tool_id,
                         "content": output}], **kw)


def noise_lines(session, n0):
    """Event types the reader must skip without error."""
    return [
        {"type": "api-request-blob", "uuid": f"{session}-blob", "sessionId": session,
         "timestamp": ts(n0), "blob": "BLOBMARK_" + "Q" * 400},
        {"type": "file-history-snapshot", "messageId": f"{session}-fh",
         "snapshot": {"trackedFileBackups": {}}},
        {"type": "ai-title", "sessionId": session, "aiTitle": "Synthetic title"},
    ]


def codex_lines(session_id, cwd, n0=0):
    def line(n, typ, payload):
        return {"timestamp": ts(n), "type": typ, "payload": payload}
    return [
        line(n0, "session_meta", {"id": session_id, "cwd": cwd,
                                  "git": {"branch": "main"}, "cli_version": "0.0.0"}),
        line(n0, "turn_context", {"cwd": cwd, "model": "codex-test"}),
        line(n0 + 1, "response_item", {
            "type": "message", "role": "user", "id": f"{session_id}-m1",
            "content": [{"type": "input_text", "text": "codexuserword please list files"}]}),
        line(n0 + 2, "response_item", {
            "type": "function_call", "name": "shell", "call_id": f"{session_id}-c1",
            "arguments": json.dumps({"command": ["ls", "codexcallword"]})}),
        line(n0 + 3, "response_item", {
            "type": "function_call_output", "call_id": f"{session_id}-c1",
            "output": "CODEXTOOLOUT_zz9 listing"}),
        line(n0 + 3, "event_msg", {"type": "token_count", "info": None}),
        line(n0 + 4, "response_item", {
            "type": "message", "role": "assistant", "id": f"{session_id}-m2",
            "content": [{"type": "output_text", "text": "codexassistword done"}]}),
    ]


def standard_claude_session(session, *, cwd=CWD_CCGM, n0=0, tag=""):
    """One authored exchange plus a Bash tool call and result."""
    return [
        user(session, n0, f"{session}-u1", f"authored{tag}marker start the task", cwd=cwd),
        assistant_text(session, n0 + 1, f"{session}-a1", f"assistant{tag}marker on it", cwd=cwd),
        assistant_tool_use(session, n0 + 2, f"{session}-a2", f"{session}-t1", "Bash",
                           {"command": "echo hi"}, cwd=cwd),
        tool_result(session, n0 + 3, f"{session}-u2", f"{session}-t1",
                    f"TOOLOUT{tag}marker output", cwd=cwd),
    ]


# -------------------------------------------------------------- environment

class LogEnv:
    """Temp HOME and CCGM_HOME plus helpers to write sources and run ccgm-log."""

    def __init__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sl-test-"))
        self.home = self.tmp / "home"
        self.ccgm = self.tmp / "ccgm"
        self.home.mkdir()
        self.ccgm.mkdir()
        self.projects = self.home / ".claude" / "projects"
        self.codex_root = self.home / ".codex" / "sessions"
        self.store = self.ccgm / "session-log"
        self.db_path = self.store / "log.db"
        self.raw = self.store / "raw"
        self.sources: list[Path] = []

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, **extra):
        e = dict(os.environ)
        e["HOME"] = str(self.home)
        e["CCGM_HOME"] = str(self.ccgm)
        e.pop("CCGM_LEARNINGS_PROJECT", None)
        e.update(extra)
        return e

    # -- writing sources
    def _write(self, path: Path, lines) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            for obj in lines:
                fh.write((obj if isinstance(obj, str) else json.dumps(obj)) + "\n")
        self.sources.append(path)
        return path

    def claude(self, session, lines, *, proj=PROJ_DIR_CCGM):
        return self._write(self.projects / proj / f"{session}.jsonl", lines)

    def claude_subagent(self, session, agent, lines, *, proj=PROJ_DIR_CCGM):
        return self._write(
            self.projects / proj / session / "subagents" / f"agent-{agent}.jsonl", lines)

    def codex(self, session_id, lines, *, day="2026/01/03"):
        return self._write(
            self.codex_root / day / f"rollout-{session_id}.jsonl", lines)

    def write_patterns(self, *regexes):
        self.store.mkdir(parents=True, exist_ok=True)
        data = {"patterns": [{"name": f"extra{i}", "regex": r}
                             for i, r in enumerate(regexes)]}
        (self.store / "redact-patterns.json").write_text(json.dumps(data))

    # -- running
    def run(self, *args, timeout=60, check=False):
        proc = subprocess.run([str(BIN), *map(str, args)], env=self.env(),
                              capture_output=True, text=True, timeout=timeout,
                              cwd=str(self.tmp))
        if check and proc.returncode != 0:
            raise AssertionError(
                f"ccgm-log {' '.join(map(str, args))} exit {proc.returncode}\n"
                f"stdout: {proc.stdout[:2000]}\nstderr: {proc.stderr[:2000]}")
        return proc

    def ingest(self):
        return self.run("ingest", check=True)

    def json(self, *args, check=True):
        proc = self.run(*args, "--json", check=check)
        return json.loads(proc.stdout)

    # -- inspecting the store
    def db(self, readonly=True):
        if readonly:
            return sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        return sqlite3.connect(str(self.db_path))

    def scalar(self, sql, params=()):
        con = self.db()
        try:
            return con.execute(sql, params).fetchone()[0]
        finally:
            con.close()

    def rows(self, sql, params=()):
        con = self.db()
        try:
            return con.execute(sql, params).fetchall()
        finally:
            con.close()

    def event_count(self):
        return self.scalar("SELECT count(*) FROM events")

    def archive_files(self):
        if not self.raw.exists():
            return []
        return sorted(p for p in self.raw.rglob("*") if p.is_file())

    def archive_text(self, path: Path) -> bytes:
        return gzip.open(path, "rb").read()

    def archives_containing(self, needle: str):
        out = []
        for p in self.archive_files():
            try:
                if needle.encode() in self.archive_text(p):
                    out.append(p)
            except OSError:
                pass
        return out

    def store_bytes_outside_raw(self) -> bytes:
        blob = b""
        for p in self.store.rglob("*"):
            if p.is_file() and self.raw not in p.parents:
                blob += p.read_bytes()
        return blob


def filler(n_chars: int) -> str:
    words = "alpha beta gamma delta epsilon zeta eta theta iota kappa ".split()
    out, i = [], 0
    while sum(len(w) + 1 for w in out) < n_chars:
        out.append(words[i % len(words)])
        i += 1
    return " ".join(out)[:n_chars]


S1 = "sess-main-0001"
S2 = "sess-resume-0002"
AGENT = "a1b2c3"
SUB_ONLY = "SUBONLY_tool_marker_5521"


class IngestBase(unittest.TestCase):
    def setUp(self):
        self.env = LogEnv()
        self.addCleanup(self.env.cleanup)

    def standard_fixture(self):
        e = self.env
        main = standard_claude_session(S1, tag="main") + noise_lines(S1, 9) + [
            user(S1, 5, f"{S1}-u3", f"leak check {FAKE_KEY} end"),
        ]
        e.claude(S1, main)
        e.claude_subagent(S1, AGENT, [
            user(S1, 6, "sa-u1", "subagent task", sidechain=True, agent_id=AGENT),
            assistant_tool_use(S1, 7, "sa-a1", "sa-t1", "Bash", {"command": "grep x"},
                                 sidechain=True, agent_id=AGENT),
            tool_result(S1, 8, "sa-u2", "sa-t1", f"found {SUB_ONLY} in output",
                          sidechain=True, agent_id=AGENT),
        ])
        e.codex("codex-0001", codex_lines("codex-0001", CWD_OTHER, n0=20))
