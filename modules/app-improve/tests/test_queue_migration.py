"""JobStore opens job databases written by older schemas and adds the missing columns."""

import sqlite3

import pytest

from app_improve import queue
from app_improve.queue import JobStore

# The jobs table as U1 first wrote it, before git_dir and git_file.
U1_EARLY = """
CREATE TABLE jobs (
    id TEXT PRIMARY KEY, app_id TEXT NOT NULL, state TEXT NOT NULL, request TEXT NOT NULL,
    land_mode TEXT, base_sha TEXT, base_branch TEXT, worktree TEXT, branch TEXT, pgid INTEGER,
    cost_usd REAL NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
    landed_range TEXT, pr_url TEXT, issue_url TEXT, error TEXT,
    created_at REAL NOT NULL, updated_at REAL NOT NULL, finished_at REAL
);
CREATE INDEX jobs_app_created ON jobs (app_id, created_at);
CREATE INDEX jobs_state ON jobs (state);
INSERT INTO jobs (id, app_id, state, request, landed_range, created_at, updated_at, finished_at)
VALUES ('old1', 'example-app', 'landed', '{"text": "old"}', 'aaaaaaa..bbbbbbb', 1000, 1000, 1000);
"""

# The jobs table as merged in U1 (git_dir and git_file, no U2 columns).
U1_MERGED = U1_EARLY.replace("worktree TEXT,", "worktree TEXT, git_dir TEXT, git_file TEXT,")
# A column that once had a default must come back with it.
NO_COST = U1_EARLY.replace("cost_usd REAL NOT NULL DEFAULT 0, ", "")


def _columns(path):
    db = sqlite3.connect(str(path))
    cols = {row[1] for row in db.execute("PRAGMA table_info(jobs)")}
    version = db.execute("PRAGMA user_version").fetchone()[0]
    db.close()
    return cols, version


@pytest.mark.parametrize("old_sql", [U1_EARLY, U1_MERGED, NO_COST], ids=["early", "merged", "no-cost"])
def test_old_schema_is_migrated(tmp_path, old_sql):
    path = tmp_path / "queue.sqlite3"
    db = sqlite3.connect(str(path))
    db.executescript(old_sql)
    db.close()

    store = JobStore(path)
    cols, version = _columns(path)
    for name in ("git_dir", "git_file", "land_reason", "undo_status", "undo_reason", "cost_usd"):
        assert name in cols
    assert version == queue.SCHEMA_VERSION

    old = store.get("old1")
    assert old["request"] == {"text": "old"} and old["landed_range"] == "aaaaaaa..bbbbbbb"
    assert old["cost_usd"] == 0
    store.update("old1", undo_status="done", git_dir="/x", land_reason="r")
    assert store.get("old1")["undo_status"] == "done"
    assert [j["id"] for j in store.landed_after("example-app", 0)] == ["old1"]
    new = store.create("example-app", {"text": "new"})
    store.add_cost(new, 0.5)
    assert store.get(new)["cost_usd"] == 0.5
    store.close()

    JobStore(path).close()  # a second open is a no-op
    assert _columns(path) == (cols, version)


def test_required_column_without_default_is_refused(tmp_path):
    path = tmp_path / "queue.sqlite3"
    db = sqlite3.connect(str(path))
    db.executescript(U1_EARLY.replace("request TEXT NOT NULL,", "").replace(", request,", ",")
                     .replace("'{\"text\": \"old\"}', ", ""))
    db.close()
    with pytest.raises(RuntimeError, match="required column 'request'"):
        JobStore(path)
