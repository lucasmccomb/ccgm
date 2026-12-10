"""Codex CLI rollouts: ~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl.

`session_meta` names the session and its cwd; `turn_context` the model.
`response_item` payloads become events: `message` (user and assistant only;
developer and system messages are harness instructions), `function_call` and
`custom_tool_call` (authored tool calls), and their `*_output` payloads
(untrusted). `reasoning`, `event_msg` (which repeats response items),
`token_usage_record` and the rest are skipped.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import redact
import store

HARNESS = "codex"
CALLS = ("function_call", "custom_tool_call")
OUTPUTS = ("function_call_output", "custom_tool_call_output")


def discover(home: Path) -> list[tuple[Path, Path]]:
    root = home / ".codex" / "sessions"
    if not root.is_dir():
        return []
    return [(p, root) for p in sorted(root.rglob("rollout-*.jsonl")) if p.is_file()]


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        return _text(content.get("output") or content.get("text") or "")
    if isinstance(content, list):
        return "\n".join(t for t in (_text(b) for b in content) if t)
    return ""


def read(path: Path, start: int) -> dict:
    sess = {"id": None, "harness": HARNESS, "parent_id": None,
            "cwd": None, "branch": None, "model": None, "proj_dir": None}
    events = []
    tool_names: dict[str, str] = {}
    types: Counter = Counter()
    first_user_text = None
    end = start
    for _lineno, obj, line_start, line_end in redact.iter_jsonl(path, start):
        end = line_end
        if obj is None:
            continue
        payload = obj.get("payload")
        typ = obj.get("type")
        types[("codex", typ)] += 1
        if typ == "response_item" and isinstance(payload, dict):
            types[("codex-payload", payload.get("type"))] += 1
        if not isinstance(payload, dict):
            continue
        if typ == "session_meta":
            sess["id"] = sess["id"] or payload.get("id") or payload.get("session_id")
            sess["cwd"] = sess["cwd"] or payload.get("cwd")
            git = payload.get("git")
            if isinstance(git, dict):
                sess["branch"] = sess["branch"] or git.get("branch")
            continue
        if typ == "turn_context":
            sess["model"] = sess["model"] or payload.get("model")
            sess["cwd"] = sess["cwd"] or payload.get("cwd")
            continue
        if typ != "response_item":
            continue
        ptype = payload.get("type")
        ts = store.norm_ts(obj.get("timestamp"))
        call_id = payload.get("call_id")
        if payload.get("id"):
            uid = f"codex:{payload['id']}"
        elif call_id:
            uid = f"codex:{call_id}:{ptype}"
        else:
            uid = f"codex:{path.name}@{line_start}"
        if ptype == "message":
            role = payload.get("role")
            if role not in ("user", "assistant"):
                continue
            text = _text(payload.get("content"))
            if not text.strip():
                continue
            if role == "user" and first_user_text is None:
                first_user_text = text
            events.append((uid, ts, role, "text", None, "authored", text, line_start))
        elif ptype in CALLS:
            name = str(payload.get("name") or "")
            if call_id:
                tool_names[call_id] = name
            args = payload.get("arguments", payload.get("input"))
            if isinstance(args, str):
                try:
                    args = json.dumps(redact.redact_json_keys(json.loads(args)), ensure_ascii=False)
                except ValueError:
                    pass  # free-form input (custom tools): text redaction covers it
            else:
                args = json.dumps(redact.redact_json_keys(args), ensure_ascii=False)
            events.append((uid, ts, "assistant", "tool_use", name or None, "authored",
                           f"{name} {args}".strip(), line_start))
        elif ptype in OUTPUTS:
            text = _text(payload.get("output"))
            if not text.strip():
                continue
            events.append((uid, ts, "tool", "tool_result", tool_names.get(call_id),
                           "untrusted", text, line_start))
    if sess["id"] is None:
        sess["id"] = path.stem
    return {"session": sess, "events": events, "end": end, "types": types,
            "first_user_text": first_user_text}
