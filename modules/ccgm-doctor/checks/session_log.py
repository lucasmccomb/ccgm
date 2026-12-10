"""ccgm-doctor check: the session log (modules/session-log).

Silent when `ccgm-log` is not installed. Otherwise:
- warn when the store does not exist yet (no ingest has run)
- error when a table or an append-only trigger is missing
- warn when the database or the archive folder is readable by others
- warn when the last ingest is more than three days old
"""
from __future__ import annotations

import os
import sqlite3
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path

NAME = "session_log"
TABLES = ("sessions", "events", "events_fts", "events_code_fts", "ingest_state", "access",
          "unknown_formats")
TRIGGERS = ("events_no_update", "events_no_delete", "events_no_replace")
STALE_DAYS = 3


def _finding(severity: str, path: Path, detail: str) -> dict:
    return {"check": NAME, "severity": severity, "path": str(path), "detail": detail}


def run(claude_dir: Path) -> list:
    if not (claude_dir / "bin" / "ccgm-log").exists():
        return []
    store = Path(os.environ.get("CCGM_HOME") or claude_dir) / "session-log"
    db = store / "log.db"
    if not db.exists():
        return [_finding("warn", db, "no session log yet; run `ccgm-log ingest`")]
    out = []
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        names = {r[0] for r in con.execute("SELECT name FROM sqlite_master")}
        for t in TABLES + TRIGGERS:
            if t not in names:
                out.append(_finding("error", db, f"missing {t}; events may not be "
                                    "append-only. Rebuild: move log.db aside, run `ccgm-log ingest`"))
        row = con.execute("SELECT value FROM meta WHERE key='last_ingest'").fetchone() \
            if "meta" in names else None
        # Format canary: ingest records types formats.json lacks, from real
        # transcripts on this machine.
        unknown = con.execute("SELECT harness, type, count FROM unknown_formats ORDER BY"
                              " harness, type").fetchall() if "unknown_formats" in names else []
    finally:
        con.close()
    if unknown:
        seen = ", ".join(f"{h} {t} (x{n})" for h, t, n in unknown)
        out.append(_finding("error", db, f"transcript types missing from session-log"
                            f" formats.json: {seen}. Their events are not indexed; add them"
                            " to formats.json (and a reader if they carry text); the next"
                            " `ccgm-log ingest` clears them"))
    for path, want in ((db, 0o600), (store / "raw", 0o700)):
        if path.exists() and stat.S_IMODE(path.stat().st_mode) & 0o077:
            out.append(_finding("warn", path, f"readable by others; chmod {want:04o}"))
    if row and row[0]:
        last = datetime.fromisoformat(row[0].replace("Z", "+00:00"))
        if datetime.now(timezone.utc) - last > timedelta(days=STALE_DAYS):
            out.append(_finding("warn", db, f"last ingest {row[0]}; is the SessionEnd hook "
                                "registered? Run `ccgm-log ingest`"))
    return out
