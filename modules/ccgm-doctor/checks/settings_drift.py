"""settings_drift: live settings.json hooks against what installed modules declare.

Reports three kinds of row, each an `error`:

- a hook an installed module's settings partial declares that the live settings lack;
- a stale live registration of a CCGM script (see below);
- the same (event, matcher, command) registered more than once.

A script is CCGM's when it sits under `<claude-dir>/hooks` and is a symlink into
the CCGM root (live or dangling) or the install manifest `files` names it.
A live registration of a CCGM script is stale when no installed module declares
the script, or a module declares it for the same event and matcher with another
command (changed arguments). A registration under an event and matcher no module
declares for the script is hand-added and is never listed. A command whose script
path does not start with `$HOME/.claude/hooks/` (or `~` or the expanded
form) is foreign. `python3 X` and `X` are one command; arguments are significant.

lib/merge.sh `prune_settings_hooks` applies the same rules when the installer runs.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

CHECK = "settings_drift"
INTERPRETER_RE = re.compile(r"^(?:python3?|bash|sh|zsh|node)\s+")


def _script_res(claude_dir: Path) -> tuple[re.Pattern, re.Pattern]:
    anchors = "|".join(re.escape(a) for a in (
        "$HOME/.claude/hooks/", "${HOME}/.claude/hooks/", "~/.claude/hooks/", f"{claude_dir}/hooks/"))
    quoted = re.compile(r"[\"'](?:" + anchors + r")([^\"']+)[\"']")
    bare = re.compile(r"(?:^|\s)(?:" + anchors + r")(\S+)")
    return quoted, bare


def _load(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _hook_entries(settings: dict):
    """Yield (event, matcher, command) for every registered command hook."""
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            continue
        for group in groups:
            if not isinstance(group, dict):
                continue
            matcher = group.get("matcher") or ""
            for hook in group.get("hooks") or []:
                if isinstance(hook, dict) and isinstance(hook.get("command"), str):
                    yield event, matcher, hook["command"]


def _script(command: str, res: tuple[re.Pattern, re.Pattern]) -> str | None:
    for rx in res:
        found = rx.search(command)
        if found:
            return found.group(1)
    return None


def _key(command: str) -> str:
    return INTERPRETER_RE.sub("", command, count=1)


def _under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _owned(claude_dir: Path, rel: str, root: Path | None, manifest_files: set[str]) -> bool:
    live = claude_dir / "hooks" / rel
    if str(live) in manifest_files:
        return True
    if root is not None and live.is_symlink():
        target = Path(os.readlink(live))
        if not target.is_absolute():
            target = live.parent / target
        return (_under(target, root) or _under(target, Path(os.path.realpath(root)))
                or _under(Path(os.path.realpath(target)), Path(os.path.realpath(root))))
    return False


def _declared(root: Path, modules: list[str], res) -> list[tuple[str, str, str, str, str]]:
    """(event, matcher, script, key, module) from each installed module's partials."""
    declared: list[tuple[str, str, str, str, str]] = []
    for name in modules:
        mod = root / "modules" / name
        sources = [mod / "settings.partial.json"]
        meta = _load(mod / "module.json")
        for src, spec in ((meta or {}).get("files") or {}).items():
            if isinstance(spec, dict) and spec.get("merge") is True and spec.get("target") == "settings.json":
                sources.append(mod / src)
        for src in dict.fromkeys(sources):
            partial = _load(src) if src.is_file() else None
            if not isinstance(partial, dict):
                continue
            for event, matcher, command in _hook_entries(partial):
                script = _script(command, res)
                if script:
                    declared.append((event, matcher, script, _key(command), name))
    return declared


def run(claude_dir: Path) -> list[dict]:
    manifest = _load(claude_dir / ".ccgm-manifest.json")
    settings_path = claude_dir / "settings.json"
    if not isinstance(manifest, dict):
        return []
    settings = _load(settings_path) if settings_path.is_file() else {}
    if not isinstance(settings, dict):
        settings = {}

    res = _script_res(claude_dir)
    root = Path(manifest["ccgmRoot"]).expanduser() if manifest.get("ccgmRoot") else None
    modules = [m for m in manifest.get("modules") or [] if isinstance(m, str)]
    manifest_files = {str(f) for f in manifest.get("files") or [] if isinstance(f, str)}
    declared = _declared(root, modules, res) if root else []

    findings: list[dict] = []

    def add(detail: str) -> None:
        findings.append({"check": CHECK, "severity": "error", "path": str(settings_path), "detail": detail})

    live = list(_hook_entries(settings))
    live_keys = {(e, m, _key(c)) for e, m, c in live}
    declared_scripts = {d[2] for d in declared}

    for event, matcher, script, key, module in dict.fromkeys(declared):
        if (event, matcher, key) not in live_keys:
            add(f"{script}: module {module} declares `{key}` for {event} (matcher '{matcher}') but live settings do not register it")

    seen: dict[tuple[str, str, str], int] = {}
    for event, matcher, command in live:
        key = _key(command)
        seen[(event, matcher, key)] = seen.get((event, matcher, key), 0) + 1
        script = _script(command, res)
        if not script or not (_owned(claude_dir, script, root, manifest_files)):
            continue
        same_slot = [d for d in declared if d[0] == event and d[1] == matcher and d[2] == script]
        if script not in declared_scripts:
            add(f"{script}: a CCGM hook registered for {event} (matcher '{matcher}') that no installed module declares")
        elif same_slot and key not in {d[3] for d in same_slot}:
            add(f"{script}: live command `{key}` for {event} (matcher '{matcher}') differs from what module {same_slot[0][4]} declares")
    for (event, matcher, key), count in sorted(seen.items()):
        if count > 1:
            add(f"{key}: registered {count} times for {event} (matcher '{matcher}')")

    return findings
