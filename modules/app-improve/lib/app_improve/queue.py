"""sqlite job store with an enforced state machine.

States: queued -> setup -> running -> checking -> landing -> landed, plus the
terminal failed, interrupted and refused. checking -> running is the one
retry edge. State lives under APP_IMPROVE_STATE_DIR (default
~/.local/state/app-improve).
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from .redact import mask_query

STATES = {
    "queued", "setup", "running", "checking", "landing",
    "landed", "failed", "interrupted", "refused",
}
TERMINAL = {"landed", "failed", "interrupted", "refused"}
TRANSITIONS = {
    "queued": {"setup", "refused", "failed", "interrupted"},
    "setup": {"running", "failed", "interrupted"},
    "running": {"checking", "failed", "interrupted"},
    "checking": {"running", "landing", "failed", "interrupted"},
    "landing": {"landed", "failed", "interrupted"},
}
# Fields a caller may set; state, cost and attempts have their own methods.
FIELDS = {
    "base_sha", "base_branch", "worktree", "git_dir", "git_file", "branch", "pgid",
    "landed_range", "pr_url", "issue_url", "error", "land_mode",
    "land_reason", "undo_status", "undo_reason",
}
DEFAULT_HOURLY_LIMIT = 10
SCHEMA_VERSION = 2  # 1: U1 jobs table; 2: land_reason and undo columns

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    app_id TEXT NOT NULL,
    state TEXT NOT NULL,
    request TEXT NOT NULL,
    land_mode TEXT,
    base_sha TEXT,
    base_branch TEXT,
    worktree TEXT,
    git_dir TEXT,
    git_file TEXT,
    branch TEXT,
    pgid INTEGER,
    cost_usd REAL NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    landed_range TEXT,
    pr_url TEXT,
    issue_url TEXT,
    error TEXT,
    land_reason TEXT,
    undo_status TEXT,
    undo_reason TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS jobs_app_created ON jobs (app_id, created_at);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs (state);
"""


class IllegalTransition(ValueError):
    pass


def state_dir():
    env = os.environ.get("APP_IMPROVE_STATE_DIR")
    return Path(env) if env else Path.home() / ".local" / "state" / "app-improve"


def _start_of_local_day(now):
    lt = time.localtime(now)
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


class JobStore:
    def __init__(self, path=None):
        if path is None:
            d = state_dir()
            d.mkdir(parents=True, exist_ok=True, mode=0o700)
            path = d / "queue.sqlite3"
        self.path = Path(path)
        # The runner records cost from a reader thread; one lock guards the connection.
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        self._migrate()
        os.chmod(self.path, 0o600)

    def _migrate(self):
        """Add any column SCHEMA has and an older jobs table lacks.

        The wanted columns come from SCHEMA itself (applied to an in-memory
        db), so a column added to SCHEMA later is migrated with no extra code.
        """
        mem = sqlite3.connect(":memory:")
        mem.executescript(SCHEMA)
        wanted = mem.execute("PRAGMA table_info(jobs)").fetchall()
        mem.close()
        have = {row[1] for row in self._db.execute("PRAGMA table_info(jobs)")}
        for _cid, name, ctype, notnull, default, _pk in wanted:
            if name in have:
                continue
            if notnull and default is None:
                raise RuntimeError(f"{self.path}: cannot add required column '{name}' to an old jobs table")
            col = f"{name} {ctype}"
            if notnull:
                col += " NOT NULL"
            if default is not None:
                col += f" DEFAULT {default}"
            self._db.execute(f"ALTER TABLE jobs ADD COLUMN {col}")
        self._db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def close(self):
        with self._lock:
            self._db.close()

    def _row(self, job_id):
        return self._db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()

    @staticmethod
    def _to_dict(row):
        job = dict(row)
        request = json.loads(job["request"])
        if request.get("route") is not None:
            # Every reader (brief, API record, issue) loads through here, so
            # rows queued before intake masked the route are masked too.
            request["route"] = mask_query(request["route"])
        job["request"] = request
        return job

    def create(self, app_id, request, land_mode=None, now=None):
        now = time.time() if now is None else now
        job_id = uuid.uuid4().hex
        with self._lock:
            self._db.execute(
                "INSERT INTO jobs (id, app_id, state, request, land_mode, created_at, updated_at)"
                " VALUES (?, ?, 'queued', ?, ?, ?, ?)",
                (job_id, app_id, json.dumps(request), land_mode, now, now),
            )
        return job_id

    def get(self, job_id):
        with self._lock:
            row = self._row(job_id)
        return self._to_dict(row) if row else None

    def _check_fields(self, fields):
        bad = sorted(set(fields) - FIELDS)
        if bad:
            raise ValueError(f"unknown job field '{bad[0]}'")

    def transition(self, job_id, new_state, **fields):
        """Move a job to `new_state` if legal, setting `fields` in the same write."""
        if new_state not in STATES:
            raise ValueError(f"unknown state '{new_state}'")
        self._check_fields(fields)
        now = time.time()
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(job_id)
                if row is None:
                    raise KeyError(job_id)
                old = row["state"]
                if new_state not in TRANSITIONS.get(old, set()):
                    raise IllegalTransition(f"job {job_id}: {old} -> {new_state} is not allowed")
                sets = {**fields, "state": new_state, "updated_at": now}
                if new_state in TERMINAL:
                    sets["finished_at"] = now
                cols = ", ".join(f"{k} = ?" for k in sets)
                self._db.execute(f"UPDATE jobs SET {cols} WHERE id = ?", (*sets.values(), job_id))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def update(self, job_id, **fields):
        self._check_fields(fields)
        if not fields:
            return
        sets = {**fields, "updated_at": time.time()}
        cols = ", ".join(f"{k} = ?" for k in sets)
        with self._lock:
            cur = self._db.execute(f"UPDATE jobs SET {cols} WHERE id = ?", (*sets.values(), job_id))
        if cur.rowcount == 0:
            raise KeyError(job_id)

    def add_cost(self, job_id, delta_usd):
        if delta_usd < 0:
            raise ValueError("cost delta must not be negative")
        with self._lock:
            self._db.execute(
                "UPDATE jobs SET cost_usd = cost_usd + ?, updated_at = ? WHERE id = ?",
                (float(delta_usd), time.time(), job_id),
            )

    def increment_attempts(self, job_id):
        with self._lock:
            self._db.execute("UPDATE jobs SET attempts = attempts + 1 WHERE id = ?", (job_id,))
            return self._row(job_id)["attempts"]

    def non_terminal(self):
        marks = ",".join("?" for _ in TERMINAL)
        with self._lock:
            rows = self._db.execute(
                f"SELECT * FROM jobs WHERE state NOT IN ({marks}) ORDER BY created_at", tuple(TERMINAL)
            ).fetchall()
        return [self._to_dict(r) for r in rows]

    def landed_after(self, app_id, created_at):
        """Landed jobs of `app_id` created after `created_at`, oldest first."""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM jobs WHERE app_id = ? AND state = 'landed' AND created_at > ?"
                " ORDER BY created_at", (app_id, created_at),
            ).fetchall()
        return [self._to_dict(r) for r in rows]

    def requests_in_last_hour(self, app_id, now=None):
        now = time.time() if now is None else now
        with self._lock:
            (n,) = self._db.execute(
                "SELECT COUNT(*) FROM jobs WHERE app_id = ? AND created_at > ?",
                (app_id, now - 3600),
            ).fetchone()
        return n

    def rate_limited(self, app_id, limit=DEFAULT_HOURLY_LIMIT, now=None):
        return self.requests_in_last_hour(app_id, now=now) >= limit

    def daily_spend(self, app_id=None, now=None):
        """Sum of cost_usd for jobs created since local midnight."""
        now = time.time() if now is None else now
        since = _start_of_local_day(now)
        sql = "SELECT COALESCE(SUM(cost_usd), 0) FROM jobs WHERE created_at >= ?"
        args = [since]
        if app_id is not None:
            sql += " AND app_id = ?"
            args.append(app_id)
        with self._lock:
            (total,) = self._db.execute(sql, args).fetchone()
        return float(total)
