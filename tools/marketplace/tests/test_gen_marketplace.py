#!/usr/bin/env python3
"""Tests for the plugin-marketplace generator + validator (issue #703).

These pin the projection's invariants:
  * The generator is deterministic and in sync with what is committed (--check
    passes against the live repo).
  * The committed marketplace.json + per-module plugin.json files are
    structurally valid (validate_marketplace passes).
  * Every module has a generated plugin.json; rules-bearing modules get the
    rule-injection hook wired and a copy of the hook on disk.
  * The marketplace name is not a reserved Anthropic name.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
LIB = REPO_ROOT / "tools" / "marketplace" / "lib"
SHARED_HOOK = REPO_ROOT / "tools" / "marketplace" / "plugin-rule-inject.py"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gen = _load_module("gen_marketplace", LIB / "gen_marketplace.py")
validator = _load_module("validate_marketplace", LIB / "validate_marketplace.py")


def _module_names() -> "list[str]":
    return [
        c.name
        for c in (REPO_ROOT / "modules").iterdir()
        if (c / "module.json").is_file()
    ]


def _manifest(name: str) -> dict:
    return json.loads(
        (REPO_ROOT / "modules" / name / "module.json").read_text(encoding="utf-8")
    )


def test_plugin_name_defaults_to_module_dir():
    assert gen.plugin_name("autonomy", {"name": "autonomy"}) == "autonomy"


def test_plugin_name_honors_override():
    assert gen.plugin_name("foo", {"pluginName": "bar"}) == "bar"


def test_marketplace_entry_uses_override_name_but_dir_source():
    market = gen.build_marketplace([("foo", {"pluginName": "bar", "description": "d"})])
    entry = market["plugins"][0]
    assert entry["name"] == "bar"
    assert entry["source"] == "./foo"


def test_plugin_manifest_uses_override_name():
    assert gen.build_plugin_manifest("foo", {"pluginName": "bar"})["name"] == "bar"


def test_no_plugin_name_reads_as_anthropic_own():
    """`claude plugin validate --strict` warns on these; CI has no claude CLI."""
    for n in _module_names():
        pname = gen.plugin_name(n, _manifest(n))
        assert "claude" not in pname and "anthropic" not in pname, (
            f"plugin name '{pname}' (module {n}) would fail claude plugin validate "
            "--strict; set pluginName in its module.json"
        )


def test_generator_check_is_clean():
    """Committed marketplace files must be in sync with module.json."""
    changed = gen.generate(check=True)
    assert changed == [], (
        "Generated marketplace files are stale. Run "
        "python3 tools/marketplace/lib/gen_marketplace.py. Stale: "
        + ", ".join(changed)
    )


def test_generator_is_deterministic():
    """Two check runs produce the same (empty) diff."""
    assert gen.generate(check=True) == gen.generate(check=True)


def test_marketplace_exists_and_valid_json():
    market = REPO_ROOT / ".claude-plugin" / "marketplace.json"
    assert market.is_file()
    data = json.loads(market.read_text(encoding="utf-8"))
    assert data["name"] == gen.MARKETPLACE_NAME
    assert isinstance(data["plugins"], list)
    assert data["metadata"]["pluginRoot"] == "./modules"


def test_marketplace_name_not_reserved():
    assert gen.MARKETPLACE_NAME not in validator.RESERVED_MARKETPLACE_NAMES


def test_every_module_has_plugin_manifest():
    for name in _module_names():
        manifest = REPO_ROOT / "modules" / name / ".claude-plugin" / "plugin.json"
        assert manifest.is_file(), f"{name} is missing .claude-plugin/plugin.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        assert data["name"] == gen.plugin_name(name, _manifest(name))


def test_marketplace_lists_every_module():
    market = json.loads(
        (REPO_ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8")
    )
    listed = {p["name"] for p in market["plugins"]}
    assert listed == {gen.plugin_name(n, _manifest(n)) for n in _module_names()}


def test_rules_bearing_plugins_wire_the_hook():
    for name in _module_names():
        manifest_path = REPO_ROOT / "modules" / name / "module.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plugin = json.loads(
            (REPO_ROOT / "modules" / name / ".claude-plugin" / "plugin.json").read_text(
                encoding="utf-8"
            )
        )
        has_rule = gen._has_rule(manifest)
        if has_rule:
            assert "hooks" in plugin, f"{name} has rules but no SessionStart hook wired"
            cmd = plugin["hooks"]["SessionStart"][0]["hooks"][0]["command"]
            # the command stays inside the plugin; the file there is a link to the shared hook
            assert cmd == gen.HOOK_COMMAND
            link = REPO_ROOT / "modules" / name / gen.HOOK_LINK
            assert link.is_symlink(), f"{name} has no {gen.HOOK_LINK} link"
            assert link.resolve() == SHARED_HOOK.resolve(), f"{name} link points at {os.readlink(link)}"
        else:
            assert "hooks" not in plugin, f"{name} has no rules but a hook is wired"


def test_no_module_carries_a_hook_copy():
    copies = sorted((REPO_ROOT / "modules").glob("*/hooks/plugin-rule-inject.py"))
    assert copies == [], f"hook copies remain: {copies}"
    assert SHARED_HOOK.is_file()


def test_plugin_copied_alone_still_runs_the_hook(tmp_path):
    # Claude Code copies one plugin into its cache, dereferencing links, and sets
    # CLAUDE_PLUGIN_ROOT there. Nothing outside the plugin exists in that copy.
    src = REPO_ROOT / "modules" / "verification"
    dst = tmp_path / "cache" / "ccgm" / "verification" / "0123456789ab"
    dst.parent.mkdir(parents=True)
    subprocess.run(["cp", "-RL", str(src), str(dst)], check=True)
    plugin = json.loads((dst / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    cmd = plugin["hooks"]["SessionStart"][0]["hooks"][0]["command"]
    env = {**os.environ, "CLAUDE_PLUGIN_ROOT": str(dst), "HOME": str(tmp_path)}
    env.pop("CCGM_PLUGIN_RULE_INJECTION", None)
    done = subprocess.run(["sh", "-c", cmd], input='{"source": "startup"}', env=env,
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    # with the opt-in set, the plugin's own rules come out
    env["CCGM_PLUGIN_RULE_INJECTION"] = "true"
    done = subprocess.run(["sh", "-c", cmd], input='{"source": "startup"}', env=env,
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert "ccgm-plugin-rules" in done.stdout


def _mini_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(REPO_ROOT / "modules" / "verification", root / "modules" / "verification", symlinks=True)
    (root / "tools" / "marketplace").mkdir(parents=True)
    shutil.copy(SHARED_HOOK, root / "tools" / "marketplace" / "plugin-rule-inject.py")
    return root


def test_check_flags_a_missing_or_wrong_hook_link(tmp_path, monkeypatch):
    root = _mini_repo(tmp_path)
    monkeypatch.setattr(gen, "REPO_ROOT", root)
    gen.generate()
    assert gen.generate(check=True) == [], "fresh output should be clean"
    link = root / "modules" / "verification" / gen.HOOK_LINK
    assert link.is_symlink()
    link.unlink()
    assert str(link.relative_to(root)) in gen.generate(check=True)
    link.symlink_to("../../../tools/elsewhere.py")
    assert str(link.relative_to(root)) in gen.generate(check=True)
    gen.generate()
    assert gen.generate(check=True) == []


def test_validator_passes_on_committed_output():
    r = validator.Result()
    market_path = REPO_ROOT / ".claude-plugin" / "marketplace.json"
    manifests = validator.validate_marketplace(r, market_path)
    for m in manifests:
        validator.validate_plugin(r, Path(m))
    assert r.errors == [], "validate_marketplace found errors: " + "; ".join(r.errors)
    assert len(manifests) == len(_module_names())
