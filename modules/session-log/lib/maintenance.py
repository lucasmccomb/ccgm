"""purge, gc and reredact: the only paths that remove stored text.

Each runs under the ingest lock, inside `store.maintenance` (the guard row
the events triggers check), and removes the matching archive files too.
A purged or expired source stays in `ingest_state` marked skipped, so the
next ingest does not bring it back.
"""
from __future__ import annotations

import gzip
import os
from datetime import datetime, timedelta, timezone

import store
from ingest import store_lock


def _select_sessions(con, *, session=None, project=None, before=None,
                     retention_days=None) -> list[str]:
    where, args = [], []
    if session:
        where.append("id = ?")
        args.append(session)
    if project:
        where.append("project = ?")
        args.append(project)
    if before:
        where.append("COALESCE(ended_at, started_at) < ?")
        args.append(before)
    if retention_days is not None:
        cut = store.norm_ts((datetime.now(timezone.utc)
                             - timedelta(days=retention_days)).isoformat())
        where.append("COALESCE(ended_at, started_at) < ?")
        args.append(cut)
    if not where:
        raise ValueError("no selector")
    ids = [r[0] for r in con.execute(
        f"SELECT id FROM sessions WHERE {' AND '.join(where)}", args)]
    # A purged session takes its subagent sessions with it.
    seen, queue = set(ids), list(ids)
    while queue:
        sid = queue.pop()
        for (child,) in con.execute("SELECT id FROM sessions WHERE parent_id = ?", (sid,)):
            if child not in seen:
                seen.add(child)
                queue.append(child)
    return sorted(seen)


def _remove(sessions: list[str], reason: str) -> dict:
    out = {"sessions": 0, "events": 0, "archives": 0}
    if not sessions:
        return out
    con = store.connect_rw()
    try:
        archives = []
        with store.maintenance(con):
            for sid in sessions:
                out["events"] += con.execute("DELETE FROM events WHERE session_id = ?",
                                             (sid,)).rowcount
                out["sessions"] += con.execute("DELETE FROM sessions WHERE id = ?",
                                               (sid,)).rowcount
                for (rel,) in con.execute(
                        "SELECT archive_path FROM ingest_state WHERE session_id = ?", (sid,)):
                    if rel:
                        archives.append(rel)
                con.execute("UPDATE ingest_state SET skipped = ? WHERE session_id = ?",
                            (reason, sid))
        for rel in archives:
            try:
                os.remove(store.raw_dir() / rel)
                out["archives"] += 1
            except FileNotFoundError:
                pass
        if reason == "purged":
            store.compact(con)
    finally:
        con.close()
    return out


def purge(*, session=None, project=None, before=None) -> dict:
    with store_lock(blocking=True):
        con = store.connect_rw()
        try:
            ids = _select_sessions(con, session=session, project=project, before=before)
        finally:
            con.close()
        return _remove(ids, "purged")


def gc(retention_days: int) -> dict:
    with store_lock(blocking=True):
        con = store.connect_rw()
        try:
            ids = _select_sessions(con, retention_days=retention_days)
        finally:
            con.close()
        return _remove(ids, "expired")


def reredact(redactor) -> dict:
    """Apply the current patterns to every stored row (built-ins plus extras)
    and the extras to every archive file."""
    out = {"events": 0, "archives": 0}
    with store_lock(blocking=True):
        con = store.connect_rw()
        try:
            with store.maintenance(con):
                last = 0
                while True:
                    rows = con.execute("SELECT id, text FROM events WHERE id > ? ORDER BY id"
                                       " LIMIT 2000", (last,)).fetchall()
                    if not rows:
                        break
                    for eid, text in rows:
                        new = redactor.text(text)
                        if new != text:
                            con.execute("UPDATE events SET text = ?, code_text = ? WHERE id = ?",
                                        (new, store.code_tokens(new), eid))
                            out["events"] += 1
                    last = rows[-1][0]
            store.compact(con)
        finally:
            con.close()
        if redactor.extras_bytes and store.raw_dir().is_dir():
            for path in sorted(store.raw_dir().rglob("*.gz")):
                data = gzip.open(path, "rb").read()
                new = redactor.archive_bytes(data)
                if new == data:
                    continue
                tmp = path.with_name(path.name + ".tmp")
                fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(gzip.compress(new, compresslevel=6, mtime=0))
                os.chmod(tmp, 0o600)
                os.replace(tmp, path)
                out["archives"] += 1
    return out
