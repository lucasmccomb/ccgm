"""Tests for app_improve.registry: the machine-local apps.json."""

import json
import os
import stat

import pytest

from app_improve import registry
from app_improve.registry import RegistryError


def test_empty_registry_has_defaults():
    reg = registry.load()
    assert reg["maxConcurrent"] == 1
    assert reg["dailyCapUsd"] > 0
    assert reg["apps"] == {}


def test_path_follows_env(tmp_path):
    assert registry.path() == tmp_path / "config" / "apps.json"


def test_register_and_lookup(tmp_path):
    repo = tmp_path / "checkout"
    repo.mkdir()
    registry.register("example-app", str(repo), ["http://localhost:5173"])
    app = registry.lookup("example-app")
    assert app == {"id": "example-app", "repo": str(repo), "devOrigins": ["http://localhost:5173"]}
    assert registry.lookup("missing") is None


def test_file_is_private(tmp_path):
    repo = tmp_path / "checkout"
    repo.mkdir()
    registry.register("example-app", str(repo), ["http://127.0.0.1:3000"])
    mode = stat.S_IMODE(os.stat(registry.path()).st_mode)
    assert mode == 0o600


def test_register_replaces_existing_entry(tmp_path):
    repo = tmp_path / "checkout"
    repo.mkdir()
    registry.register("example-app", str(repo), ["http://localhost:5173"])
    registry.register("example-app", str(repo), ["http://localhost:5174"])
    assert registry.lookup("example-app")["devOrigins"] == ["http://localhost:5174"]
    assert len(registry.load()["apps"]) == 1


def test_relative_repo_path_rejected():
    with pytest.raises(RegistryError, match="absolute"):
        registry.register("example-app", "relative/path", ["http://localhost:5173"])


@pytest.mark.parametrize(
    "origin",
    [
        "https://example.com",
        "http://localhost:5173/path",
        "localhost:5173",
        "http://10.0.0.5:5173",
        "javascript:alert(1)",
        "http://localhost.evil.test:5173",
    ],
)
def test_non_local_origin_rejected(tmp_path, origin):
    repo = tmp_path / "checkout"
    repo.mkdir()
    with pytest.raises(RegistryError, match="origin"):
        registry.register("example-app", str(repo), [origin])


def test_bad_app_id_rejected(tmp_path):
    with pytest.raises(RegistryError, match="id"):
        registry.register("Bad Id", str(tmp_path), ["http://localhost:5173"])


def test_settings_validated_on_load(tmp_path):
    registry.path().parent.mkdir(parents=True)
    registry.path().write_text(json.dumps({"maxConcurrent": 0, "apps": {}}))
    with pytest.raises(RegistryError, match="maxConcurrent"):
        registry.load()


def test_unknown_keys_rejected_so_no_token_can_be_stored(tmp_path):
    registry.path().parent.mkdir(parents=True)
    registry.path().write_text(json.dumps({"apps": {}, "token": "x"}))
    with pytest.raises(RegistryError, match="token"):
        registry.load()


def test_set_limits(tmp_path):
    registry.set_limits(max_concurrent=2, daily_cap_usd=12.5)
    reg = registry.load()
    assert reg["maxConcurrent"] == 2 and reg["dailyCapUsd"] == 12.5
    with pytest.raises(RegistryError):
        registry.set_limits(daily_cap_usd=0)


def test_corrupt_file_is_a_clear_error(tmp_path):
    registry.path().parent.mkdir(parents=True)
    registry.path().write_text("{")
    with pytest.raises(RegistryError, match="JSON"):
        registry.load()
