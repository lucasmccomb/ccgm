"""Machine-local registry of apps: ~/.config/app-improve/apps.json.

Holds registered checkouts (id, absolute repo path, dev origins), the global
`maxConcurrent` and the daily spend cap. It never holds tokens: unknown keys
are rejected on load. APP_IMPROVE_CONFIG_DIR overrides the directory.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_MAX_CONCURRENT = 1
DEFAULT_DAILY_CAP_USD = 20.0
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
TOP_KEYS = {"maxConcurrent", "dailyCapUsd", "apps"}
APP_KEYS = {"repo", "devOrigins"}


class RegistryError(ValueError):
    pass


def config_dir():
    env = os.environ.get("APP_IMPROVE_CONFIG_DIR")
    return Path(env) if env else Path.home() / ".config" / "app-improve"


def path():
    return config_dir() / "apps.json"


def _check_origin(origin):
    if not isinstance(origin, str):
        raise RegistryError(f"dev origin must be a string, got {origin!r}")
    parts = urlsplit(origin)
    netloc_host = parts.netloc.rsplit(":", 1)[0] if parts.port is not None else parts.netloc
    ok = (
        parts.scheme in ("http", "https")
        and netloc_host in LOCAL_HOSTS
        and parts.path in ("", "/")
        and not parts.query
        and not parts.fragment
        and "@" not in parts.netloc
    )
    if not ok:
        raise RegistryError(
            f"dev origin {origin!r} must be http(s)://localhost, 127.0.0.1 or [::1] with an optional port"
        )
    return origin.rstrip("/")


def _check_app(app_id, entry):
    if not isinstance(app_id, str) or not ID_RE.match(app_id):
        raise RegistryError(f"app id {app_id!r} must be lowercase letters, digits, '.', '_' or '-'")
    if not isinstance(entry, dict):
        raise RegistryError(f"app '{app_id}' entry must be an object")
    unknown = sorted(set(entry) - APP_KEYS)
    if unknown:
        raise RegistryError(f"app '{app_id}': unknown key '{unknown[0]}'")
    repo = entry.get("repo")
    if not isinstance(repo, str) or not os.path.isabs(repo):
        raise RegistryError(f"app '{app_id}': repo must be an absolute path")
    origins = entry.get("devOrigins", [])
    if not isinstance(origins, list):
        raise RegistryError(f"app '{app_id}': devOrigins must be a list of origins")
    return {"repo": repo, "devOrigins": [_check_origin(o) for o in origins]}


def _validate(data):
    if not isinstance(data, dict):
        raise RegistryError("apps.json: top level must be an object")
    unknown = sorted(set(data) - TOP_KEYS)
    if unknown:
        raise RegistryError(f"apps.json: unknown key '{unknown[0]}'")
    out = {
        "maxConcurrent": data.get("maxConcurrent", DEFAULT_MAX_CONCURRENT),
        "dailyCapUsd": data.get("dailyCapUsd", DEFAULT_DAILY_CAP_USD),
        "apps": {},
    }
    mc = out["maxConcurrent"]
    if not isinstance(mc, int) or isinstance(mc, bool) or mc < 1:
        raise RegistryError("apps.json: maxConcurrent must be an integer of at least 1")
    cap = out["dailyCapUsd"]
    if not isinstance(cap, (int, float)) or isinstance(cap, bool) or cap <= 0:
        raise RegistryError("apps.json: dailyCapUsd must be a number greater than 0")
    out["dailyCapUsd"] = float(cap)
    apps = data.get("apps", {})
    if not isinstance(apps, dict):
        raise RegistryError("apps.json: apps must be an object keyed by app id")
    for app_id, entry in apps.items():
        out["apps"][app_id] = _check_app(app_id, entry)
    return out


def load():
    p = path()
    if not p.exists():
        return _validate({})
    try:
        data = json.loads(p.read_text())
    except json.JSONDecodeError as exc:
        raise RegistryError(f"{p} is not valid JSON: {exc}") from None
    return _validate(data)


def _save(data):
    data = _validate(data)
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".apps.", suffix=".json")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path())
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return data


def register(app_id, repo, dev_origins):
    """Add or replace an app entry. Returns the stored entry."""
    data = load()
    data["apps"][app_id] = {"repo": repo, "devOrigins": list(dev_origins)}
    _save(data)
    return lookup(app_id)


def lookup(app_id):
    entry = load()["apps"].get(app_id)
    if entry is None:
        return None
    return {"id": app_id, **entry}


def set_limits(max_concurrent=None, daily_cap_usd=None):
    data = load()
    if max_concurrent is not None:
        data["maxConcurrent"] = max_concurrent
    if daily_cap_usd is not None:
        data["dailyCapUsd"] = daily_cap_usd
    return _save(data)
