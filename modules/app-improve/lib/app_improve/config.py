"""Load and validate an app's `.app-improve.json`.

The file is read only from a git ref of the registered checkout (D6), never
from a working tree the agent could have touched. Commands are argv lists;
a shell string anywhere is rejected.
"""

from __future__ import annotations

import json
import re

from . import gitutil

FILENAME = ".app-improve.json"
LAND_MODES = {"pr-review", "dev-tree"}
MODES = {"local"}  # v1 ships local only; "deployed" is v2.
PACKAGE_MANAGERS = {"npm", "pnpm", "yarn", "bun"}
DEFAULT_BUDGET_USD = 3.0
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")

REQUIRED = ("version", "id", "modes", "packageManager", "worktreeSetup", "checks")
OPTIONAL_DEFAULTS = {
    "appDir": ".",
    "copyEnvFiles": [],
    "land": "pr-review",
    "budgetUsd": DEFAULT_BUDGET_USD,
    "allowWeb": False,
    "deny": [],
    "riskPaths": [],
}


class ConfigError(ValueError):
    """A config problem; the message names the bad field."""


def _fail(field, msg):
    raise ConfigError(f"{FILENAME}: field '{field}' {msg}")


def _str_list(field, value):
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        _fail(field, "must be a list of non-empty strings")
    return list(value)


def _argv_lists(field, value):
    if not isinstance(value, list):
        _fail(field, "must be a list of argv lists like [[\"npm\", \"test\"]], not a shell string")
    out = []
    for i, argv in enumerate(value):
        if not isinstance(argv, list) or not argv:
            _fail(field, f"entry {i} must be a non-empty argv list, not {type(argv).__name__}")
        if not all(isinstance(a, str) and a for a in argv):
            _fail(field, f"entry {i} must hold only non-empty strings")
        out.append(list(argv))
    return out


def _relative_path(field, value):
    if not isinstance(value, str) or not value:
        _fail(field, "must be a non-empty relative path")
    if value.startswith("/") or ".." in value.split("/"):
        _fail(field, f"must stay inside the repo (got {value!r})")
    return value


def _number(field, value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate(data):
    """Return a normalized copy of `data` or raise ConfigError naming the field."""
    if not isinstance(data, dict):
        raise ConfigError(f"{FILENAME}: top level must be a JSON object")
    unknown = sorted(set(data) - set(REQUIRED) - set(OPTIONAL_DEFAULTS))
    if unknown:
        _fail(unknown[0], "is not a known key")
    for field in REQUIRED:
        if field not in data:
            _fail(field, "is required")

    cfg = {**OPTIONAL_DEFAULTS, **data}

    if not _number("version", cfg["version"]) or cfg["version"] != 1:
        _fail("version", "must be the number 1")
    if not isinstance(cfg["id"], str) or not ID_RE.match(cfg["id"]):
        _fail("id", "must be lowercase letters, digits, '.', '_' or '-' (max 64)")
    modes = _str_list("modes", cfg["modes"])
    if not modes or any(m not in MODES for m in modes):
        _fail("modes", f"must be a non-empty list drawn from {sorted(MODES)}")
    cfg["appDir"] = _relative_path("appDir", cfg["appDir"])
    if cfg["packageManager"] not in PACKAGE_MANAGERS:
        _fail("packageManager", f"must be one of {sorted(PACKAGE_MANAGERS)}")
    cfg["worktreeSetup"] = _argv_lists("worktreeSetup", cfg["worktreeSetup"])
    cfg["checks"] = _argv_lists("checks", cfg["checks"])
    if cfg["land"] not in LAND_MODES:
        _fail("land", f"must be one of {sorted(LAND_MODES)}")
    if not _number("budgetUsd", cfg["budgetUsd"]) or cfg["budgetUsd"] <= 0:
        _fail("budgetUsd", "must be a number greater than 0")
    cfg["budgetUsd"] = float(cfg["budgetUsd"])
    if not isinstance(cfg["allowWeb"], bool):
        _fail("allowWeb", "must be true or false")
    cfg["deny"] = _str_list("deny", cfg["deny"])
    cfg["riskPaths"] = _str_list("riskPaths", cfg["riskPaths"])
    cfg["copyEnvFiles"] = [
        _relative_path("copyEnvFiles", p) for p in _str_list("copyEnvFiles", cfg["copyEnvFiles"])
    ]
    return cfg


def load_from_ref(repo, ref):
    """Read and validate `.app-improve.json` as committed at `ref` in `repo`."""
    try:
        gitutil.safe_ref(ref)
    except ValueError as exc:
        raise ConfigError(str(exc)) from None
    proc = gitutil.run(repo, "show", f"{ref}:{FILENAME}", check=False)
    if proc.returncode != 0:
        raise ConfigError(f"{FILENAME} not found at {ref}: {proc.stderr.strip()}")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{FILENAME} at {ref} is not valid JSON: {exc}") from None
    return validate(data)
