"""Claude Code transcripts: ~/.claude/projects/<dir>/<session>.jsonl and
<dir>/<session>/subagents/agent-*.jsonl.

Only `user` and `assistant` lines carry conversation. Their content blocks
become events: `text` (authored), `tool_use` (authored, the call and its
input) and `tool_result` (untrusted tool output). `thinking` and `image`
blocks and every other line type (api-request-blob, file-history-*, ...) are
skipped. formats.json lists the types the format is known to contain.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import redact
import store

HARNESS = "claude"
CONVERSATION_TYPES = ("user", "assistant")


def discover(home: Path) -> list[tuple[Path, Path]]:
    root = home / ".claude" / "projects"
    if not root.is_dir():
        return []
    files = sorted(root.glob("*/*.jsonl"))
    files += sorted(root.glob("*/*/subagents/*.jsonl"))
    return [(p, root) for p in files if p.is_file()]


def _block_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str):
                parts.append(b["text"])
            elif isinstance(b, str):
                parts.append(b)
        return "\n".join(parts)
    return ""


def session_identity(path: Path) -> tuple[str | None, str | None]:
    """(session id override, parent id) from the path. Subagent files share
    their parent's sessionId, so they get '<parent>/<file stem>'."""
    if path.parent.name == "subagents":
        parent = path.parent.parent.name
        return f"{parent}/{path.stem}", parent
    return None, None


def read(path: Path, start: int) -> dict:
    sid_override, parent = session_identity(path)
    sess = {"id": sid_override, "harness": HARNESS, "parent_id": parent,
            "cwd": None, "branch": None, "model": None,
            "proj_dir": (path.parent.parent.parent if parent else path.parent).name}
    events = []
    tool_names: dict[str, str] = {}
    types: Counter = Counter()
    first_user_text = None
    end = start
    for _lineno, obj, line_start, line_end in redact.iter_jsonl(path, start):
        end = line_end
        if obj is None:
            continue
        types[("claude", obj.get("type"))] += 1
        if sess["id"] is None and isinstance(obj.get("sessionId"), str):
            sess["id"] = obj["sessionId"]
        if obj.get("type") not in CONVERSATION_TYPES:
            continue
        sess["cwd"] = sess["cwd"] or obj.get("cwd")
        sess["branch"] = sess["branch"] or obj.get("gitBranch")
        msg = obj.get("message")
        if not isinstance(msg, dict):
            continue
        role = obj["type"]
        if role == "assistant" and msg.get("model"):
            sess["model"] = sess["model"] or msg["model"]
        ts = store.norm_ts(obj.get("timestamp"))
        uuid = obj.get("uuid") or f"{path.name}@{line_start}"
        content = msg.get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
        if not isinstance(blocks, list):
            continue
        for i, b in enumerate(blocks):
            if not isinstance(b, dict):
                continue
            btype = b.get("type")
            uid = f"claude:{uuid}:{i}"
            if btype == "text":
                text = b.get("text")
                if not isinstance(text, str) or not text.strip():
                    continue
                if role == "user" and first_user_text is None:
                    first_user_text = text
                events.append((uid, ts, role, "text", None, "authored", text, line_start))
            elif btype == "tool_use":
                name = str(b.get("name") or "")
                if b.get("id"):
                    tool_names[b["id"]] = name
                body = json.dumps(redact.redact_json_keys(b.get("input")), ensure_ascii=False)
                events.append((uid, ts, "assistant", "tool_use", name or None, "authored",
                               f"{name} {body}".strip(), line_start))
            elif btype == "tool_result":
                text = _block_text(b.get("content"))
                if not text.strip():
                    continue
                events.append((uid, ts, "tool", "tool_result",
                               tool_names.get(b.get("tool_use_id")), "untrusted",
                               text, line_start))
    if sess["id"] is None:
        sess["id"] = path.stem
    return {"session": sess, "events": events, "end": end, "types": types,
            "first_user_text": first_user_text}
