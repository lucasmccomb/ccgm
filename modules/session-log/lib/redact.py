"""Redaction for the session log.

Built-in patterns: hooks' `hook_utils.redact_secrets`, then `redact_pii`
from `session_log_scrub` (shared with the dreaming miner), so the index and
the miner scrub the same shapes. Owner-supplied patterns live in
`<store>/redact-patterns.json` as {"patterns": [{"name": ..., "regex": ...}]}.

- Index text gets built-ins plus extras at ingest and again at reredact.
- Output gets built-ins plus extras again, because the index can lag the
  pattern file.
- The raw archive gets extras only, so it stays byte-exact until the owner
  names something to remove.
"""
from __future__ import annotations

import importlib
import json
import os
import re
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
# Repo: modules/session-log/lib and modules/hooks/lib. Installed:
# ~/.claude/lib/session_log, whose parent ~/.claude/lib holds both files.
_SEARCH = (_HERE, _HERE.parent, _HERE.parents[1] / "hooks" / "lib")


def _import(name: str, module: str):
    for d in _SEARCH:
        if (d / f"{name}.py").is_file():
            if str(d) not in sys.path:
                sys.path.insert(0, str(d))
            return importlib.import_module(name)
    raise ImportError(f"session-log: cannot find {name}.py; install the {module} module"
                      f" (bash start.sh --add {module})")


_hook_utils = _import("hook_utils", "hooks")
_scrub = _import("session_log_scrub", "session-log")
iter_jsonl = _scrub.iter_jsonl


# Keys whose values are secrets whatever the value looks like. Tool inputs
# are JSON, and the shared patterns expect `key=value`, so a quoted
# `"password": "..."` slips past them.
_SECRET_KEY = (r"passw(?:or)?d|secret|token|api[_-]?key|apikey|auth|credential"
               r"|private[_-]?key")
_SECRET_KEY_RE = re.compile(_SECRET_KEY, re.IGNORECASE)
_JSON_KV_RE = re.compile(
    r'("[^"\\\n]{0,80}(?:' + _SECRET_KEY + r')[^"\\\n]{0,80}"\s*:\s*)"(?:[^"\\\n]|\\.){4,}"',
    re.IGNORECASE)
JSON_KEY_MARK = "[REDACTED:json_key]"


def redact_json_keys(obj):
    """Replace every string value whose key names a secret, at any depth."""
    if isinstance(obj, dict):
        return {k: (JSON_KEY_MARK if isinstance(v, str) and v and _SECRET_KEY_RE.search(str(k))
                    else redact_json_keys(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_json_keys(v) for v in obj]
    return obj


def builtin(text: str) -> str:
    if not text:
        return text
    return _scrub.redact_pii(_hook_utils.redact_secrets(text))


class Redactor:
    """Built-in plus extra patterns, loaded once per process."""

    def __init__(self, patterns_path: Path):
        self.extras: list[tuple[str, re.Pattern[str]]] = []
        self.extras_bytes: list[tuple[bytes, re.Pattern[bytes]]] = []
        if patterns_path.is_file():
            data = json.loads(patterns_path.read_text())
            for i, spec in enumerate(data.get("patterns", [])):
                name = str(spec.get("name") or f"extra{i}")
                rx = spec["regex"]
                self.extras.append((name, re.compile(rx)))
                self.extras_bytes.append(
                    (f"[REDACTED:{name}]".encode(), re.compile(rx.encode())))

    def text(self, text: str | None) -> str | None:
        """Built-ins plus extras: index text and every output."""
        if not text:
            return text
        out = builtin(text)
        if '"' in out:
            out = _JSON_KV_RE.sub(r'\1"' + JSON_KEY_MARK + '"', out)
        for name, rx in self.extras:
            out = rx.sub(f"[REDACTED:{name}]", out)
        return out

    def archive_bytes(self, data: bytes) -> bytes:
        """Extras only: the archive stays byte-exact until a pattern names
        something to remove."""
        for repl, rx in self.extras_bytes:
            data = rx.sub(repl, data)
        return data
