"""Commit verification stamp and gate (pure logic for the PreToolUse:Bash dispatcher).

A `git commit` run by the agent gets a `Verified: <list>` trailer built from
what the session ran since its previous commit, read from the transcript:

  verify   a Skill call to `verify` or `verify-*` (or the user's /verify)
  review   a Skill call to `ce-review`, `code-review` or `review-pr`
  tests    a Bash test run that did not fail (pytest, npm/pnpm test, vitest,
           jest, go test, cargo test, bats, tests/*.sh)
  none     none of the above

Mode comes from ~/.claude/verification-gate.json ({"mode": "off|observe|enforce"});
a missing or unreadable file means observe. Every commit appends one JSON line
to ~/.claude/verification-gate/log.jsonl. The caller (pretooluse_bash_checks.
verification_gate_check) owns git parsing and fails open on any error.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
import time

sys.path.insert(0, os.path.expanduser("~/.claude/lib"))
import hook_utils  # noqa: E402
from shell_segments import segment_command  # noqa: E402

MODES = ("off", "observe", "enforce")
DEFAULT_MODE = "observe"
MAX_BLOCKS = 2  # blocks per session before the next commit is let through

_REVIEW_SKILLS = frozenset({"ce-review", "code-review", "review-pr"})
_ASSIGN = r"(?:[A-Za-z_]\w*=\S*\s+)*"
_TEST_RES = [re.compile(_ASSIGN + p) for p in (
    r"(?:(?:uv|poetry|pipenv)\s+run\s+)?(?:python3?\s+(?:-\w+\s+)*-m\s+)?(?:pytest|py\.test|unittest)\b",
    r"(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?test(?::\S+)?(?:\s|$)",
    r"(?:(?:npx|pnpm\s+exec|pnpm|yarn|bunx)\s+)?(?:vitest|jest)\b",
    r"go\s+test\b",
    r"cargo\s+test\b",
    r"(?:npx\s+)?bats\b",
    r"(?:(?:bash|sh|zsh)\s+)?(?:\./)?(?:[\w.-]+/)*tests/[\w.-]+\.sh\b",
)]
_COMMAND_TAG = re.compile(r"<command-name>/?([\w:.-]+)</command-name>")
_VERIFIED_LINE = re.compile(r"(?mi)^[ \t]*Verified[ \t]*:")
_UNVERIFIED_LINE = re.compile(r"(?mi)^[ \t]*Unverified[ \t]*:[ \t]*\S")
_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")
# git global options that take their value in the next word when written without `=`.
_GLOBAL_WITH_VALUE = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"})


def home_dir() -> str:
    return os.path.expanduser("~/.claude")


def read_mode() -> str:
    try:
        with open(os.path.join(home_dir(), "verification-gate.json")) as fh:
            mode = json.load(fh).get("mode")
    except (OSError, ValueError, AttributeError):
        return DEFAULT_MODE
    return mode if mode in MODES else DEFAULT_MODE


def is_test_segment(segment: str) -> bool:
    text = segment.strip()
    return any(r.match(text) for r in _TEST_RES)


def _words(segment: str):
    """Yield (text, end) for each shell word of `segment`: quotes and
    backslashes are removed from text, end is the offset just past the word.
    Raises ValueError on an unterminated quote."""
    i, n = 0, len(segment)
    while i < n:
        if segment[i].isspace():
            i += 1
            continue
        out = []
        while i < n and not segment[i].isspace():
            c = segment[i]
            if c == "'":
                j = segment.find("'", i + 1)
                if j < 0:
                    raise ValueError("unterminated quote")
                out.append(segment[i + 1:j])
                i = j + 1
            elif c == '"':
                i += 1
                while i < n and segment[i] != '"':
                    if segment[i] == "\\" and i + 1 < n:
                        i += 1
                    out.append(segment[i])
                    i += 1
                if i >= n:
                    raise ValueError("unterminated quote")
                i += 1
            elif c == "\\" and i + 1 < n:
                out.append(segment[i + 1])
                i += 2
            else:
                out.append(c)
                i += 1
        yield "".join(out), i


def commit_end(segment: str) -> int | None:
    """Offset just past the `commit` word when the segment IS a git commit:
    optional `VAR=value` words and `command`/`env`, then `git`, then only
    global options, then `commit`. None otherwise (also on a quoting error),
    so `echo "git commit"`, `gh ... --body "git commit"` and `git commit-tree`
    never match."""
    try:
        state, skip = "pre", False
        for text, end in _words(segment):
            if skip:
                skip = False
            elif state == "pre":
                if _ASSIGNMENT.match(text) or text in ("command", "env"):
                    continue
                if text != "git" and not text.endswith("/git"):
                    return None
                state = "opts"
            elif text == "commit":
                return end
            elif text in _GLOBAL_WITH_VALUE:
                skip = True
            elif not text.startswith("-"):
                return None
        return None
    except ValueError:
        return None


def is_commit_segment(segment: str) -> bool:
    return commit_end(segment) is not None


def _kind_of_skill(name: str) -> str | None:
    name = name.split(":")[-1].lstrip("/")
    if name == "verify" or name.startswith("verify-"):
        return "verify"
    if name in _REVIEW_SKILLS:
        return "review"
    return None


def _events(path: str):
    """Yield (kind, payload) in transcript order: use, result, command."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if "tool_use" not in line and "tool_result" not in line and "command-name" not in line:
                continue
            try:
                msg = json.loads(line).get("message") or {}
            except ValueError:
                continue
            content = msg.get("content")
            if isinstance(content, str):
                content = [{"type": "text", "text": content}]
            for part in content if isinstance(content, list) else []:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "tool_use":
                    yield "use", part
                elif part.get("type") == "tool_result":
                    yield "result", part
                elif part.get("type") == "text" and msg.get("role") == "user":
                    for m in _COMMAND_TAG.finditer(part.get("text") or ""):
                        yield "command", m.group(1)


def observed_kinds(path: str, command: str = "", tool_use_id: str = "") -> list[str] | None:
    """Stamp kinds seen since the previous commit, or None when the
    transcript cannot be read (the caller then neither stamps nor gates).

    A commit that errored (hook block, failed commit) does not reset the
    window. The commit being judged may already be in the transcript; it is
    recognized by tool_use_id or as the last tool call with the same command.
    """
    try:
        events = list(_events(path))
    except OSError:
        return None
    errored = {p.get("tool_use_id") for k, p in events if k == "result" and p.get("is_error")}
    uses = [p for k, p in events if k == "use"]
    last_id = uses[-1].get("id") if uses else None
    seen: set[str] = set()
    for kind, part in events:
        if kind == "command":
            k = _kind_of_skill(part)
            if k:
                seen.add(k)
            continue
        if kind != "use":
            continue
        name, inp, uid = part.get("name"), part.get("input") or {}, part.get("id")
        if name == "Skill":
            k = _kind_of_skill(str(inp.get("skill") or ""))
            if k:
                seen.add(k)
        elif name == "Bash" and uid not in errored:
            segs = segment_command(str(inp.get("command") or ""))[0]
            current = uid == tool_use_id or (
                uid == last_id and str(inp.get("command") or "").strip() == command.strip()
            )
            if any(is_commit_segment(s) for s in segs):
                if not current:
                    seen.clear()
            elif any(is_test_segment(s) for s in segs):
                seen.add("tests")
    return [k for k in ("verify", "review", "tests") if k in seen]


def stamp_value(kinds: list[str]) -> str:
    return ",".join(kinds) if kinds else "none"


def has_verified_line(texts: list[str]) -> bool:
    return any(_VERIFIED_LINE.search(t) for t in texts)


def has_unverified_reason(texts: list[str]) -> bool:
    return any(_UNVERIFIED_LINE.search(t) for t in texts)


def argv_gains_only_trailer(segment: str, rewritten: str, end: int, value: str) -> bool:
    """True when `rewritten` tokenizes (shlex) as `segment`'s argv with exactly
    `--trailer` and `Verified: <value>` inserted right after the commit word
    that ends at offset `end`. A segment shlex cannot read (a heredoc body
    with an apostrophe) is checked on the prefix up to `commit` instead; the
    text after it is unchanged by construction."""
    inserted = ["--trailer", f"Verified: {value}"]
    cut = end + len(rewritten) - len(segment)  # end of the inserted text
    if rewritten[:end] != segment[:end] or rewritten[cut:] != segment[end:]:
        return False
    try:
        head = shlex.split(segment[:end])
        if shlex.split(rewritten[:cut]) != head + inserted:
            return False
    except ValueError:
        return False
    try:
        original = shlex.split(segment)
    except ValueError:
        return True
    try:
        return shlex.split(rewritten) == original[:len(head)] + inserted + original[len(head):]
    except ValueError:
        return False


def insert_trailer(command: str, segment: str, value: str) -> str | None:
    """`command` with `--trailer "Verified: value"` placed right after the
    `commit` word of `segment`; None when the segment is not found exactly
    once or the rewrite would change the argv in any other way."""
    if command.count(segment) != 1:
        return None
    end = commit_end(segment)
    if end is None:
        return None
    new = segment[:end] + f' --trailer "Verified: {value}"' + segment[end:]
    if not argv_gains_only_trailer(segment, new, end, value):
        return None
    return command.replace(segment, new, 1)


def log_commit(record: dict) -> None:
    record = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **record}
    hook_utils.file_locked_append(
        os.path.join(home_dir(), "verification-gate", "log.jsonl"),
        json.dumps(record, sort_keys=True),
    )


def should_block(session: str) -> bool:
    """Count a block for `session`. After MAX_BLOCKS blocks the next call
    returns False (the escape) and resets the count."""
    safe = re.sub(r"[^\w.-]", "_", session or "unknown")
    path = os.path.join(home_dir(), "verification-gate", "blocks", safe)
    try:
        with open(path) as fh:
            count = int(fh.read().strip() or 0)
    except (OSError, ValueError):
        count = 0
    if count >= MAX_BLOCKS:
        count, block = 0, False
    else:
        count, block = count + 1, True
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(str(count))
    return block
