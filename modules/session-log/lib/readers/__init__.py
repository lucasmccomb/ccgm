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
import json
import re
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


_TYPE_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_FORMATS: dict | None = None


def known_types() -> dict:
    """harness label -> type names formats.json lists. Installed next to the
    lib (lib/session_log/formats.json); in the repo, at the module root."""
    global _FORMATS
    if _FORMATS is None:
        here = Path(__file__).resolve().parents[1]
        for cand in (here / "formats.json", here.parent / "formats.json"):
            if cand.is_file():
                f = json.loads(cand.read_text())
                _FORMATS = {"claude": set(f["claude"]["event_types"]),
                            "codex": set(f["codex"]["event_types"]),
                            "codex-payload": set(f["codex"]["payload_types"])}
                break
        else:
            raise ImportError("session-log: cannot find formats.json; reinstall the"
                              " session-log module")
    return _FORMATS


def unknown_types(types) -> list[tuple[str, str, int]]:
    """(harness, type, count) for types formats.json does not list. A type
    that is not a short name (not a string, or text-like) is recorded as
    `<invalid>`, so no transcript text reaches the table."""
    known = known_types()
    out: dict = {}
    for (harness, typ), n in types.items():
        if isinstance(typ, str) and typ in known[harness]:
            continue
        name = typ if isinstance(typ, str) and _TYPE_RE.fullmatch(typ) else "<invalid>"
        out[(harness, name)] = out.get((harness, name), 0) + n
    return [(h, t, n) for (h, t), n in sorted(out.items())]


def process_file(task: dict) -> dict:
    """Worker entry point. `task`: harness, path, start, patterns_path."""
    path = Path(task["path"])
    start = task["start"]
    reader = READERS[task["harness"]]
    red = _redactor(task["patterns_path"])
    out = reader.read(path, start)
    out["path"] = str(path)
    out["start"] = start
    out["unknown"] = unknown_types(out.pop("types"))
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
