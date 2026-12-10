"""Graders for the eval runner: regex, file_exists and command.

A case keeps one file per grader under graders/*.md. The frontmatter names the
type and its arguments:

    ---
    type: regex            # pattern, optional target: output | transcript | file:<path>
    pattern: answer is 42
    ---

    type: file_exists      # path, relative to the work repo
    type: command          # command, run without a shell in the work repo

Every grader returns pass, fail or incomplete. incomplete means the grader could
not decide (bad pattern, path outside the work repo, missing executable,
timeout, a missing required key or an unknown key). The runner never counts
incomplete as a pass.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path

PASS, FAIL, INCOMPLETE = "pass", "fail", "incomplete"


@dataclass
class Verdict:
    status: str
    detail: str = ""


@dataclass
class Context:
    workdir: Path
    output: str
    transcript: str
    case_dir: Path
    env: dict
    timeout_s: int = 120


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Split flat `key: value` frontmatter from the body. No nesting, no lists."""
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    meta = {}
    for line in text[4:end].splitlines():
        if not line.strip() or line.lstrip().startswith("#") or ":" not in line:
            continue
        key, value = line.split(":", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        meta[key.strip()] = value
    rest = text[end + 4:]
    return meta, rest[1:] if rest.startswith("\n") else rest


def load_graders(case_dir: Path) -> list[dict]:
    specs = []
    for path in sorted((Path(case_dir) / "graders").glob("*.md")):
        meta, _ = parse_frontmatter(path.read_text(encoding="utf-8"))
        meta["name"] = path.stem
        specs.append(meta)
    return specs


def _inside(workdir: Path, rel: str) -> Path | None:
    if not rel or os.path.isabs(rel):
        return None
    target = (workdir / rel).resolve()
    root = workdir.resolve()
    return target if target == root or root in target.parents else None


def _regex(spec: dict, ctx: Context) -> Verdict:
    try:
        pattern = re.compile(spec.get("pattern", ""), re.MULTILINE)
    except re.error as exc:
        return Verdict(INCOMPLETE, f"invalid pattern: {exc}")
    target = spec.get("target", "output")
    if target == "output":
        text = ctx.output
    elif target == "transcript":
        text = ctx.transcript
    elif target.startswith("file:"):
        path = _inside(ctx.workdir, target[5:])
        if path is None:
            return Verdict(INCOMPLETE, "file target outside the work repo")
        if not path.is_file():
            return Verdict(FAIL, "target file missing")
        text = path.read_text(encoding="utf-8", errors="replace")
    else:
        return Verdict(INCOMPLETE, f"unknown target {target!r}")
    return Verdict(PASS if pattern.search(text) else FAIL)


def _file_exists(spec: dict, ctx: Context) -> Verdict:
    path = _inside(ctx.workdir, spec.get("path", ""))
    if path is None:
        return Verdict(INCOMPLETE, "path empty or outside the work repo")
    return Verdict(PASS if path.exists() else FAIL)


def _command(spec: dict, ctx: Context) -> Verdict:
    env = dict(ctx.env)
    env.update({"WORK_DIR": str(ctx.workdir), "CASE_DIR": str(ctx.case_dir)})
    try:
        argv = shlex.split(spec.get("command", ""))
    except ValueError as exc:
        return Verdict(INCOMPLETE, f"unparsable command: {exc}")
    if not argv:
        return Verdict(INCOMPLETE, "empty command")
    argv = _expand(argv, env)
    try:
        proc = subprocess.run(argv, cwd=str(ctx.workdir), env=env, capture_output=True,
                              timeout=ctx.timeout_s, stdin=subprocess.DEVNULL)
    except OSError as exc:
        return Verdict(INCOMPLETE, f"cannot run command: {exc.__class__.__name__}")
    except subprocess.TimeoutExpired:
        return Verdict(INCOMPLETE, "command timed out")
    return Verdict(PASS if proc.returncode == 0 else FAIL, f"exit {proc.returncode}")


def _expand(argv: list[str], env: dict) -> list[str]:
    """Expand $WORK_DIR and $CASE_DIR only; leave every other $ alone."""
    out = []
    for arg in argv:
        for name in ("WORK_DIR", "CASE_DIR"):
            arg = arg.replace(f"${name}", env[name]).replace(f"${{{name}}}", env[name])
        out.append(arg)
    return out


GRADERS = {"regex": _regex, "file_exists": _file_exists, "command": _command}
# type -> (required keys, optional keys). `name` is set by load_graders.
KEYS = {"regex": (("pattern",), ("target",)), "file_exists": (("path",), ()), "command": (("command",), ())}


def _config_problem(spec: dict) -> str | None:
    required, optional = KEYS[spec["type"]]
    missing = [k for k in required if not spec.get(k)]
    unknown = sorted(set(spec) - {"type", "name", *required, *optional})
    if missing:
        return f"missing required key {', '.join(missing)}"
    if unknown:
        return f"unknown key {', '.join(unknown)}"
    return None


def grade(spec: dict, ctx: Context) -> Verdict:
    fn = GRADERS.get(spec.get("type", ""))
    if fn is None:
        return Verdict(INCOMPLETE, f"unsupported grader type {spec.get('type')!r}")
    problem = _config_problem(spec)
    if problem:
        return Verdict(INCOMPLETE, f"grader config error: {problem}")
    return fn(spec, ctx)
