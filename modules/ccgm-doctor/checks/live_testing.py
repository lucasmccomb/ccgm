"""ccgm-doctor check: the live-testing gate (modules/live-testing-guard).

Silent when the gate hook is not installed. Otherwise:
- warn when ~/.claude/live-testing.json does not exist (the gate is off)
- error when the file cannot be read, is not JSON, or has no runner_uuid
  (the gate then denies every deny-table command)
"""
from __future__ import annotations

import json
from pathlib import Path

NAME = "live_testing"


def _finding(severity: str, path: Path, detail: str) -> dict:
    return {"check": NAME, "severity": severity, "path": str(path), "detail": detail}


def run(claude_dir: Path) -> list:
    if not (claude_dir / "hooks" / "live-testing-gate.py").exists():
        return []
    config = claude_dir / "live-testing.json"
    try:
        text = config.read_text()
    except FileNotFoundError:
        if config.is_symlink():
            return [_finding("error", config, "live-testing.json is a link to a missing file; the gate denies "
                             "every live-testing command")]
        return [_finding("warn", config, "live-testing.json is missing, so the live-testing gate is off. "
                         "On the runner machine, run `ccgm-machine-id --write-runner <uuid>`.")]
    except (OSError, ValueError) as exc:  # ValueError covers UnicodeDecodeError
        return [_finding("error", config, f"live-testing.json cannot be read ({exc}); the gate denies every "
                         "live-testing command")]
    try:
        runner = json.loads(text).get("runner_uuid")
    except (ValueError, AttributeError):
        runner = None
    if not (isinstance(runner, str) and runner.strip()):
        return [_finding("error", config, "live-testing.json is not valid JSON with a runner_uuid; the gate "
                         "denies every live-testing command. Rewrite it with `ccgm-machine-id --write-runner <uuid>`.")]
    return []
