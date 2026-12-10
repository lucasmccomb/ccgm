"""Tests for app_improve.config: schema validation and loading from a git ref."""

import json

import pytest

from conftest import commit_file, git
from app_improve import config
from app_improve.config import ConfigError


def valid():
    return {
        "version": 1,
        "id": "example-app",
        "modes": ["local"],
        "appDir": "apps/web",
        "packageManager": "npm",
        "worktreeSetup": [["npm", "ci"]],
        "copyEnvFiles": ["apps/web/.env.local"],
        "checks": [["npm", "run", "lint"], ["npm", "test"]],
        "land": "pr-review",
        "budgetUsd": 3,
        "allowWeb": False,
        "deny": ["supabase/migrations/**"],
        "riskPaths": [],
    }


def test_valid_config_round_trips():
    cfg = config.validate(valid())
    assert cfg["id"] == "example-app"
    assert cfg["checks"] == [["npm", "run", "lint"], ["npm", "test"]]
    assert cfg["budgetUsd"] == 3.0


def test_optional_fields_get_defaults():
    data = valid()
    for key in ("appDir", "copyEnvFiles", "land", "budgetUsd", "allowWeb", "deny", "riskPaths"):
        del data[key]
    cfg = config.validate(data)
    assert cfg["land"] == "pr-review"
    assert cfg["allowWeb"] is False
    assert cfg["appDir"] == "."
    assert cfg["deny"] == [] and cfg["riskPaths"] == [] and cfg["copyEnvFiles"] == []
    assert cfg["budgetUsd"] > 0


@pytest.mark.parametrize(
    "field,value",
    [
        ("version", 2),
        ("version", "1"),
        ("version", True),
        ("id", ""),
        ("id", "Has Spaces"),
        ("id", 5),
        ("modes", []),
        ("modes", "local"),
        ("modes", ["deployed"]),
        ("appDir", "/abs/path"),
        ("appDir", "../outside"),
        ("packageManager", "pip"),
        ("worktreeSetup", "npm ci"),
        ("worktreeSetup", ["npm ci"]),
        ("worktreeSetup", [[]]),
        ("worktreeSetup", [["npm", 1]]),
        ("checks", "npm test"),
        ("checks", [["npm test"], "npm run lint"]),
        ("land", "main"),
        ("budgetUsd", 0),
        ("budgetUsd", -1),
        ("budgetUsd", "3"),
        ("budgetUsd", True),
        ("allowWeb", "yes"),
        ("allowWeb", 1),
        ("deny", "x/**"),
        ("deny", [1]),
        ("riskPaths", "x"),
        ("copyEnvFiles", ["../secrets.env"]),
        ("copyEnvFiles", ["/etc/passwd"]),
    ],
)
def test_bad_field_is_rejected_and_named(field, value):
    data = valid()
    data[field] = value
    with pytest.raises(ConfigError) as exc:
        config.validate(data)
    assert field in str(exc.value)


@pytest.mark.parametrize("field", ["version", "id", "modes", "packageManager", "worktreeSetup", "checks"])
def test_missing_required_field_is_named(field):
    data = valid()
    del data[field]
    with pytest.raises(ConfigError) as exc:
        config.validate(data)
    assert field in str(exc.value)


def test_unknown_key_is_rejected():
    data = valid()
    data["token"] = "abc"
    with pytest.raises(ConfigError) as exc:
        config.validate(data)
    assert "token" in str(exc.value)


def test_top_level_must_be_object():
    with pytest.raises(ConfigError):
        config.validate([1, 2])


def test_check_argv_with_shell_metacharacters_stays_one_argument():
    data = valid()
    data["checks"] = [["npm", "test", "--", "a && b"]]
    assert config.validate(data)["checks"] == [["npm", "test", "--", "a && b"]]


def test_load_from_ref_reads_committed_file_not_working_tree(make_repo):
    repo = make_repo()
    commit_file(repo, ".app-improve.json", json.dumps(valid()))
    # A working-tree edit must be ignored (D6).
    tampered = valid()
    tampered["land"] = "dev-tree"
    (repo / ".app-improve.json").write_text(json.dumps(tampered))
    cfg = config.load_from_ref(repo, "main")
    assert cfg["land"] == "pr-review"


def test_load_from_ref_reads_the_named_ref(make_repo):
    repo = make_repo()
    commit_file(repo, ".app-improve.json", json.dumps(valid()))
    git(repo, "checkout", "-q", "-b", "other")
    changed = valid()
    changed["budgetUsd"] = 7
    commit_file(repo, ".app-improve.json", json.dumps(changed))
    assert config.load_from_ref(repo, "main")["budgetUsd"] == 3.0
    assert config.load_from_ref(repo, "other")["budgetUsd"] == 7.0


def test_load_from_ref_missing_file(make_repo):
    repo = make_repo()
    with pytest.raises(ConfigError) as exc:
        config.load_from_ref(repo, "main")
    assert ".app-improve.json" in str(exc.value)


def test_load_from_ref_bad_json(make_repo):
    repo = make_repo()
    commit_file(repo, ".app-improve.json", "{not json")
    with pytest.raises(ConfigError) as exc:
        config.load_from_ref(repo, "main")
    assert "JSON" in str(exc.value)


def test_load_from_ref_rejects_option_like_ref(make_repo):
    repo = make_repo()
    with pytest.raises(ConfigError):
        config.load_from_ref(repo, "--output=/tmp/x")
