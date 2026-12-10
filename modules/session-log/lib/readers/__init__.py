"""Transcript readers. One file per harness; each exposes

    HARNESS: str
    discover(home: Path) -> list[(path, root)]      source files and their root
    read(path, start) -> dict                       raw events from byte `start`

`read` returns {"session": {...}, "events": [Event...], "end": int,
"first_user_text": str | None}. `process_file` runs in worker processes: it
calls the reader, redacts every event, and compresses the archive chunk, so
the single writer only inserts rows.
"""
from __future__ import annotations

import gzip
import hashlib
from pathlib import Path

import redact
import slug
import store
from readers import claude, codex

READERS = {claude.HARNESS: claude, codex.HARNESS: codex}

INTERNAL_MARKER = "ccgm-internal-run:"
INTERNAL_KINDS = ("eval", "review", "dreaming")

_redactors: dict[str, redact.Redactor] = {}


def _redactor(patterns_path: str) -> redact.Redactor:
    r = _redactors.get(patterns_path)
    if r is None:
        r = _redactors[patterns_path] = redact.Redactor(Path(patterns_path))
    return r


def is_internal(first_user_text: str | None) -> bool:
    """CCGM's own eval, review and dreaming runs open with this line."""
    if not first_user_text:
        return False
    first = first_user_text.lstrip().split("\n", 1)[0].strip()
    if not first.startswith(INTERNAL_MARKER):
        return False
    return first[len(INTERNAL_MARKER):].strip() in INTERNAL_KINDS


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def process_file(task: dict) -> dict:
    """Worker entry point. `task`: harness, path, start, patterns_path."""
    path = Path(task["path"])
    start = task["start"]
    reader = READERS[task["harness"]]
    red = _redactor(task["patterns_path"])
    out = reader.read(path, start)
    out["path"] = str(path)
    out["start"] = start
    out["internal"] = start == 0 and is_internal(out.get("first_user_text"))
    if out["internal"]:
        out["events"] = []
        out["archive"] = None
        return out
    sess = out["session"]
    sess["project"] = red.text(slug.session_project(sess["cwd"], sess.get("proj_dir")))
    for key in ("cwd", "branch", "model"):
        sess[key] = red.text(sess[key])
    events = []
    for ev in out["events"]:
        uid, ts, role, kind, tool, trust, text, offset = ev
        text = red.text(text)
        events.append((uid, ts, role, kind, red.text(tool), trust, text,
                       store.code_tokens(text), offset))
    out["events"] = events
    out["archive"] = None
    if out["end"] > start:
        with open(path, "rb") as fh:
            fh.seek(start)
            data = fh.read(out["end"] - start)
        out["archive"] = gzip.compress(red.archive_bytes(data), compresslevel=6, mtime=0)
    out["sha256"] = _sha256(path)
    return out
