#!/usr/bin/env python3
"""Keep the session log current.

- SessionEnd: start `ccgm-log ingest` in the background.
- SessionStart: once a day (stamp file `<store>/daily.stamp`), start the
  daily job in the background: `ccgm-log ingest`, then `ccgm-log gc` at the
  default retention. This also picks up Codex sessions, which have no
  SessionEnd hook.

The hook never waits for the work and always exits 0, so a slow or failing
ingest cannot hold up a session.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

DAY_S = 86400


def _bin() -> Path | None:
    for cand in (Path(__file__).resolve().parent.parent / "bin" / "ccgm-log",
                 Path(os.path.expanduser("~/.claude/bin/ccgm-log"))):
        if cand.is_file():
            return cand
    return None


def _store() -> Path:
    base = os.environ.get("CCGM_HOME") or os.path.expanduser("~/.claude")
    return Path(base) / "session-log"


def _spawn(args: list[str]) -> None:
    subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def _daily_due() -> bool:
    stamp = _store() / "daily.stamp"
    try:
        if time.time() - stamp.stat().st_mtime < DAY_S:
            return False
    except FileNotFoundError:
        pass
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.touch()
    os.utime(stamp, None)
    return True


def run_daily(binary: str) -> int:
    subprocess.run([binary, "ingest"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run([binary, "gc"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return 0


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--daily":
        return run_daily(sys.argv[2])
    try:
        event = json.loads(sys.stdin.read() or "{}").get("hook_event_name")
    except (ValueError, AttributeError):
        return 0
    binary = _bin()
    if binary is None:
        return 0
    if event == "SessionEnd":
        _spawn([str(binary), "ingest"])
    elif event == "SessionStart" and _daily_due():
        _spawn([sys.executable, str(Path(__file__).resolve()), "--daily", str(binary)])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # a hook must never break the session
        sys.exit(0)
