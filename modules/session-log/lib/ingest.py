"""Ingest Claude Code and Codex transcripts into the session log.

One writer: this process holds an exclusive lock and the only read-write
connection. Parsing, redaction and archive compression run in worker
processes when there is enough new data to pay for them; the writer only
inserts. Ingest is incremental by `ingest_state` (byte offset per source).
"""
from __future__ import annotations

import fcntl
import multiprocessing
import os
import re
import sys
from collections import deque
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import store  # noqa: E402

# Below this much new data the worker pool costs more than it saves.
POOL_MIN_BYTES = 32 * 1024 * 1024


# ------------------------------------------------------------------ slug

_WORKTREE = "/.claude/worktrees/"
_ENC_WORKTREE = "--claude-worktrees-"


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower().strip()).strip("-")
    return s or "unknown"


def repo_slug(cwd: str | None) -> str:
    """The project slug for a working directory or an encoded Claude Code
    project-dir name. Pure string work: no git, no filesystem, so a removed
    clone or worktree still maps to its repo.

    - `<repo>-workspaces/<repo>-wN/<repo>-wN-cM` (workspace clones) -> repo
    - `<repo>-repos/<repo>-N` (flat clones) -> repo
    - `.../.claude/worktrees/<name>` -> the repo the worktree hangs off
    - anything else -> the last path segment
    The encoded form ('/' and '.' turned into '-') is ambiguous; a bare
    `<repo>-workspaces` dir resolves through the text after the last '-code-'
    segment, else the last token. Replace with a lookup if repos outside
    ~/code start to collide.
    """
    if not cwd:
        return "unknown"
    s = cwd.rstrip("/")
    if "/" not in s and s.startswith("-"):
        return _slugify(_decode_slug(s))
    if _WORKTREE in s:
        s = s.split(_WORKTREE, 1)[0]
    parts = [p for p in s.split("/") if p]
    for p in parts:
        for suffix in ("-workspaces", "-repos"):
            if p.endswith(suffix) and len(p) > len(suffix):
                return _slugify(p[: -len(suffix)])
    return _slugify(parts[-1]) if parts else "unknown"


def _decode_slug(enc: str) -> str:
    if _ENC_WORKTREE in enc:
        enc = enc.split(_ENC_WORKTREE, 1)[0]
    for suffix, clone_re in (("-workspaces", r"(.+?)-w\d+(?:-|$)"), ("-repos", r"(.+)-\d+$")):
        if suffix + "-" in enc:
            m = re.match(clone_re, enc.split(suffix + "-", 1)[1])
            if m:
                return m.group(1)
        if enc.endswith(suffix):
            enc = enc[: -len(suffix)]
            break
    tail = enc.rsplit("-code-", 1)[1] if "-code-" in enc else enc.rsplit("-", 1)[-1]
    return tail or enc


# ------------------------------------------------------------------ lock

@contextmanager
def store_lock(blocking: bool):
    """Ingest and maintenance exclude each other. Ingest does not wait: a
    second ingest (hook plus daily run) simply has nothing to do."""
    store.store_dir().mkdir(parents=True, exist_ok=True)
    fd = os.open(store.store_dir() / "ingest.lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        yield True
    finally:
        os.close(fd)


# ---------------------------------------------------------------- ingest

def _sources(home: Path):
    import readers
    for harness, reader in readers.READERS.items():
        for path, root in reader.discover(home):
            yield harness, path, root


def _archive_rel(harness: str, path: Path, root: Path) -> str:
    return str(Path(harness) / (str(path.relative_to(root)) + ".gz"))


def _write_archive(rel: str, data: bytes, reset: bool) -> None:
    dest = store.raw_dir() / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    for d in [dest.parent, *dest.parent.parents]:
        if d == store.raw_dir().parent:
            break
        os.chmod(d, 0o700)
    flags = os.O_CREAT | os.O_WRONLY | (os.O_TRUNC if reset else os.O_APPEND)
    fd = os.open(dest, flags, 0o600)
    try:
        os.write(fd, data)  # a gzip member; members concatenate
    finally:
        os.close(fd)
    os.chmod(dest, 0o600)


def _parent_state(con, path: Path):
    """For a subagent file, the ingest_state of its parent's main file."""
    main = path.parent.parent.parent / (path.parent.parent.name + ".jsonl")
    row = con.execute("SELECT skipped FROM ingest_state WHERE source_path = ?",
                      (str(main),)).fetchone()
    return row[0] if row else None


def _apply(con, task: dict, res: dict, stats: dict) -> None:
    path = Path(res["path"])
    prior = task["prior"]
    sess = res["session"]

    def record(session_id, skipped=None):
        con.execute(
            "INSERT INTO ingest_state(source_path, harness, session_id, archive_path, size,"
            " mtime, offset, skipped) VALUES (?,?,?,?,?,?,?,?)"
            " ON CONFLICT(source_path) DO UPDATE SET session_id=excluded.session_id,"
            " archive_path=excluded.archive_path, size=excluded.size, mtime=excluded.mtime,"
            " offset=excluded.offset, skipped=excluded.skipped",
            (str(path), task["harness"], session_id, task["archive_rel"], task["size"],
             task["mtime"], res["end"], skipped))

    con.execute("BEGIN IMMEDIATE")
    try:
        parent_skip = _parent_state(con, path) if sess.get("parent_id") else None
        if res["internal"] or parent_skip:
            record(sess["id"], res["internal"] and "internal" or parent_skip)
            stats["skipped"] += 1
            con.execute("COMMIT")
            return
        sid = prior["session_id"] if prior and prior["session_id"] and task["start"] > 0 else sess["id"]
        # Claude's project dir encodes the launch directory, which a `cd`
        # inside the session does not change; Codex only records cwd.
        project = repo_slug(sess.get("proj_dir") or sess["cwd"])
        con.execute(
            "INSERT OR IGNORE INTO sessions(id, harness, project, cwd, branch, model,"
            " source_path, parent_id) VALUES (?,?,?,?,?,?,?,?)",
            (sid, task["harness"], project, sess["cwd"], sess["branch"], sess["model"],
             str(path), sess["parent_id"]))
        con.execute(
            "UPDATE sessions SET cwd=COALESCE(cwd, ?), branch=COALESCE(branch, ?),"
            " model=COALESCE(model, ?),"
            " source_sha256=CASE WHEN source_path=? THEN ? ELSE source_sha256 END WHERE id=?",
            (sess["cwd"], sess["branch"], sess["model"], str(path), res.get("sha256"), sid))
        seq = con.execute("SELECT COALESCE(MAX(seq) + 1, 0) FROM events WHERE session_id=?",
                          (sid,)).fetchone()[0]
        lo = hi = None
        sql = ("INSERT INTO events(event_uid, session_id, seq, ts, role, kind, tool_name,"
               " trust, text, code_text, raw_offset) VALUES (?,?,?,?,?,?,?,?,?,?,?)"
               " ON CONFLICT(event_uid) DO NOTHING")
        for uid, ts, role, kind, tool, trust, text, code, off in res["events"]:
            cur = con.execute(sql, (uid, sid, seq, ts, role, kind, tool, trust, text, code, off))
            if cur.rowcount == 1:
                seq += 1
                stats["events"] += 1
                if ts:
                    lo = ts if lo is None or ts < lo else lo
                    hi = ts if hi is None or ts > hi else hi
        if lo:
            con.execute(
                "UPDATE sessions SET started_at = CASE WHEN started_at IS NULL OR started_at > ?"
                " THEN ? ELSE started_at END, ended_at = CASE WHEN ended_at IS NULL OR"
                " ended_at < ? THEN ? ELSE ended_at END WHERE id = ?", (lo, lo, hi, hi, sid))
        if res["archive"]:
            _write_archive(task["archive_rel"], res["archive"], reset=task["start"] == 0)
        record(sid)
        con.execute("COMMIT")
        stats["files"] += 1
    except BaseException:
        con.execute("ROLLBACK")
        raise


def _plan(con, home: Path) -> list[dict]:
    state = {r[0]: {"session_id": r[1], "size": r[2], "mtime": r[3], "offset": r[4],
                    "skipped": r[5]}
             for r in con.execute("SELECT source_path, session_id, size, mtime, offset,"
                                  " skipped FROM ingest_state")}
    pats = str(store.patterns_path())
    tasks = []
    for harness, path, root in _sources(home):
        try:
            st = path.stat()
        except OSError:
            continue
        prior = state.get(str(path))
        if prior and prior["skipped"]:
            continue  # internal run, purged, or past retention
        if prior and prior["size"] == st.st_size and prior["mtime"] == st.st_mtime:
            continue
        start = prior["offset"] if prior else 0
        if st.st_size < start:  # truncated or replaced: read it again
            start = 0
        tasks.append({"harness": harness, "path": str(path), "start": start,
                      "size": st.st_size, "mtime": st.st_mtime, "prior": prior,
                      "patterns_path": pats,
                      "archive_rel": _archive_rel(harness, path, root)})
    return tasks


def _worker_init(paths: list[str]) -> None:
    for p in reversed(paths):
        if p not in sys.path:
            sys.path.insert(0, p)


def ingest(home: Path | None = None) -> dict:
    import readers
    home = home or Path(os.path.expanduser("~"))
    stats = {"files": 0, "events": 0, "skipped": 0, "locked": False}
    with store_lock(blocking=False) as got:
        if not got:
            stats["locked"] = True
            return stats
        con = store.connect_rw()
        try:
            tasks = _plan(con, home)
            new_bytes = sum(t["size"] - t["start"] for t in tasks)
            if len(tasks) > 1 and new_bytes >= POOL_MIN_BYTES:
                ctx = multiprocessing.get_context("spawn")
                n = max(1, min(os.cpu_count() or 2, 12) - 1)
                with ctx.Pool(n, initializer=_worker_init, initargs=(sys.path[:],)) as pool:
                    it = iter(tasks)
                    pending = deque()
                    for t in it:
                        pending.append((t, pool.apply_async(readers.process_file, (t,))))
                        if len(pending) >= 2 * n:
                            break
                    while pending:
                        t, fut = pending.popleft()
                        res = fut.get()
                        nxt = next(it, None)
                        if nxt is not None:
                            pending.append((nxt, pool.apply_async(readers.process_file, (nxt,))))
                        _apply(con, t, res, stats)
            else:
                for t in tasks:
                    _apply(con, t, readers.process_file(t), stats)
            con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('last_ingest', ?)",
                        (store.now_ts(),))
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            con.close()
    return stats
