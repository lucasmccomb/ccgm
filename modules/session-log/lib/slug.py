"""Project slugs for the session log.

`repo_slug` is the one slug function the session log and the learnings store
share (plan, Epic 7). `ingest.repo_slug` re-exports it.
"""
from __future__ import annotations

import re

_WORKTREE = "/.claude/worktrees/"
_ENC_WORKTREE = "--claude-worktrees-"


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower().strip()).strip("-")
    return s or "unknown"


def repo_slug(cwd: str | None) -> str:
    """The project slug for a working directory or an encoded Claude Code
    project-dir name. Pure string work: no git, no filesystem, so a removed
    clone or worktree still maps to its repo.

    - `<repo>-workspaces/<repo>-wN/<repo>-wN-cM` (workspace clones) -> repo
    - `<repo>-repos/<repo>-N` (flat clones) -> repo
    - `.../.claude/worktrees/<name>` -> the repo the worktree hangs off
    - anything else -> the last path segment
    The encoded form ('/' and '.' turned into '-') is ambiguous; a bare
    `<repo>-workspaces` dir resolves through the text after the last '-code-'
    segment, else the last token. Replace with a lookup if repos outside
    ~/code start to collide.
    """
    if not cwd:
        return "unknown"
    s = cwd.rstrip("/")
    if "/" not in s and s.startswith("-"):
        return _slugify(_decode_slug(s))
    if _WORKTREE in s:
        s = s.split(_WORKTREE, 1)[0]
    parts = [p for p in s.split("/") if p]
    for p in parts:
        for suffix in ("-workspaces", "-repos"):
            if p.endswith(suffix) and len(p) > len(suffix):
                return _slugify(p[: -len(suffix)])
    return _slugify(parts[-1]) if parts else "unknown"


def _decode_slug(enc: str) -> str:
    if _ENC_WORKTREE in enc:
        enc = enc.split(_ENC_WORKTREE, 1)[0]
    for suffix, clone_re in (("-workspaces", r"(.+?)-w\d+(?:-|$)"), ("-repos", r"(.+)-\d+$")):
        if suffix + "-" in enc:
            m = re.match(clone_re, enc.split(suffix + "-", 1)[1])
            if m:
                return m.group(1)
        if enc.endswith(suffix):
            enc = enc[: -len(suffix)]
            break
    tail = enc.rsplit("-code-", 1)[1] if "-code-" in enc else enc.rsplit("-", 1)[-1]
    return tail or enc




def _encode(cwd: str) -> str:
    """Claude Code's project-dir name for a launch directory."""
    return re.sub(r"[^A-Za-z0-9]", "-", cwd.rstrip("/"))


def session_project(cwd: str | None, proj_dir: str | None) -> str:
    """The project for a session. The exact cwd wins when it is the launch
    directory the encoded project dir names; otherwise (the session `cd`-ed
    elsewhere first) the project dir does, since a `cd` must not move the
    session to another project."""
    if cwd and (not proj_dir or _encode(cwd) == proj_dir):
        return repo_slug(cwd)
    return repo_slug(proj_dir or cwd)
