"""Redaction for the session log.

Built-in patterns come from the dreaming module's transcript miner
(`redact_secrets`, re-exported from hook_utils, then `redact_pii`), so the
index and the miner scrub the same shapes. Owner-supplied patterns live in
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


def _miner_dirs() -> list[Path]:
    """Places transcript_miner.py can live, most specific first.

    1. The repo checkout this file sits in (repo runs and symlink installs).
    2. An installed dreaming module (copy installs).
    3. The CCGM clone the install manifest names (copy installs without the
       dreaming module).
    """
    dirs = [Path(__file__).resolve().parents[2] / "dreaming" / "lib"]
    claude = Path(os.path.expanduser("~/.claude"))
    dirs.append(claude / "lib")
    manifest = claude / ".ccgm-manifest.json"
    try:
        root = json.loads(manifest.read_text()).get("ccgmRoot")
        if root:
            dirs.append(Path(root) / "modules" / "dreaming" / "lib")
    except (OSError, ValueError, AttributeError):
        pass
    return dirs


def _import_miner():
    for d in _miner_dirs():
        if (d / "transcript_miner.py").is_file():
            if str(d) not in sys.path:
                sys.path.insert(0, str(d))
            return importlib.import_module("transcript_miner")
    raise ImportError(
        "session-log: cannot find transcript_miner.py (the redaction source) "
        "in the CCGM checkout, ~/.claude/lib, or the manifest's ccgmRoot")


_miner = _import_miner()
iter_jsonl = _miner._iter_jsonl  # the miner's tolerant line reader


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
    return _miner.redact_pii(_miner.redact_secrets(text))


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
