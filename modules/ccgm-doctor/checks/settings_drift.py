"""settings_drift: live settings.json hooks against what installed modules declare.

Reports three kinds of row, each an `error`:

- a hook an installed module's settings partial declares that the live settings lack;
- a live hook CCGM owns that no installed module declares;
- the same (event, matcher, script) registered more than once.

A live hook is CCGM's when its script sits under `<claude-dir>/hooks` and is a
symlink into the CCGM root (live, or dangling after a delete upstream), or the
install manifest `files` names it. Every other hook is foreign and never listed
as stale. `python3 $HOME/x.py` and `$HOME/x.py` count as one script.

lib/merge.sh `prune_settings_hooks` applies the same rules when the installer runs.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

CHECK = "settings_drift"
SCRIPT_RE = re.compile(r"/\.claude/hooks/([A-Za-z0-9_.@+-]+(?:/[A-Za-z0-9_.@+-]+)*)")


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


def _script(command: str) -> str | None:
    found = SCRIPT_RE.search(command)
    return found.group(1) if found else None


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
        return _under(target, root) or _under(Path(os.path.realpath(target)), root)
    return False


def _declared(root: Path, modules: list[str]) -> dict[tuple[str, str, str], str]:
    """(event, matcher, script) -> module name, from each installed module's partials."""
    declared: dict[tuple[str, str, str], str] = {}
    for name in modules:
        mod = root / "modules" / name
        sources = [mod / "settings.partial.json"]
        meta = _load(mod / "module.json")
        for src, spec in ((meta or {}).get("files") or {}).items():
            if isinstance(spec, dict) and spec.get("merge") is True and spec.get("target") == "settings.json":
                sources.append(mod / src)
        for src in sources:
            partial = _load(src) if src.is_file() else None
            if not isinstance(partial, dict):
                continue
            for event, matcher, command in _hook_entries(partial):
                script = _script(command)
                if script:
                    declared.setdefault((event, matcher, script), name)
    return declared


def run(claude_dir: Path) -> list[dict]:
    manifest = _load(claude_dir / ".ccgm-manifest.json")
    settings_path = claude_dir / "settings.json"
    if not isinstance(manifest, dict):
        return []
    settings = _load(settings_path) if settings_path.is_file() else {}
    if not isinstance(settings, dict):
        settings = {}

    root = Path(manifest["ccgmRoot"]).expanduser() if manifest.get("ccgmRoot") else None
    root_real = Path(os.path.realpath(root)) if root else None
    modules = [m for m in manifest.get("modules") or [] if isinstance(m, str)]
    manifest_files = {str(f) for f in manifest.get("files") or [] if isinstance(f, str)}
    declared = _declared(root, modules) if root else {}

    findings: list[dict] = []

    def add(detail: str) -> None:
        findings.append({"check": CHECK, "severity": "error", "path": str(settings_path), "detail": detail})

    live = list(_hook_entries(settings))
    live_keys = {(e, m, _script(c)) for e, m, c in live if _script(c)}

    for (event, matcher, script), module in sorted(declared.items()):
        if (event, matcher, script) not in live_keys:
            add(f"{script}: module {module} declares it for {event} (matcher '{matcher}') but live settings do not register it")

    seen: dict[tuple[str, str, str], int] = {}
    reported: set[str] = set()
    for event, matcher, command in live:
        script = _script(command)
        key = (event, matcher, script or command)
        seen[key] = seen.get(key, 0) + 1
        if script and (event, matcher, script) not in declared and script not in reported:
            if _owned(claude_dir, script, root_real, manifest_files) or _owned(claude_dir, script, root, manifest_files):
                reported.add(script)
                add(f"{script}: a CCGM hook registered for {event} (matcher '{matcher}') that no installed module declares")
    for (event, matcher, what), count in sorted(seen.items()):
        if count > 1:
            add(f"{what}: registered {count} times for {event} (matcher '{matcher}')")

    return findings
