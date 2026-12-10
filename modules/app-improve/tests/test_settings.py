"""Tests for app_improve.settings: per-job Claude Code settings and spawn argv."""

import json
import os
import stat

import pytest

from app_improve import settings as S


def cfg(**over):
    base = {"allowWeb": False, "deny": ["supabase/migrations/**"], "packageManager": "npm"}
    base.update(over)
    return base


@pytest.fixture
def built(tmp_path):
    return S.build_settings(cfg(), worktree=str(tmp_path / "wt"), home="/home/someone")


def deny_list(settings):
    return settings[S.CC_PERMISSIONS][S.CC_DENY]


def test_no_credential_in_settings(built):
    blob = json.dumps(built)
    assert "apiKeyHelper" not in blob
    assert "ANTHROPIC_API_KEY" not in blob
    assert "sk-ant" not in blob


@pytest.mark.parametrize(
    "rule",
    [
        "Read(~/.ssh/**)", "Edit(~/.ssh/**)",
        "Read(~/.aws/**)", "Read(~/.config/gh/**)", "Read(~/.config/app-improve/**)",
        "Read(~/.claude/**)", "Edit(~/.claude/**)", "Read(~/.wrangler/**)",
        "Read(~/Library/Keychains/**)",
        "Read(**/.env*)", "Edit(**/.env*)",
        "Read(**/.app-improve.json)", "Edit(**/.app-improve.json)",
        "Bash(git push *)", "Bash(gh *)", "Bash(gh)", "Bash(security *)", "Bash(open *)",
        "Bash(osascript *)", "Bash(pkill *)", "Bash(killall *)", "Bash(curl *)", "Bash(wget *)",
        "Bash(wrangler *)", "Bash(supabase db push *)", "Bash(npm publish *)",
        "WebFetch", "WebSearch",
    ],
)
def test_fixed_deny_rule_present(built, rule):
    assert rule in deny_list(built)


def test_config_deny_is_added_for_read_and_edit(built):
    deny = deny_list(built)
    assert "Edit(supabase/migrations/**)" in deny
    assert "Read(supabase/migrations/**)" in deny


def test_allow_web_lifts_only_web_tools(tmp_path):
    s = S.build_settings(cfg(allowWeb=True), worktree=str(tmp_path), home="/h")
    deny = deny_list(s)
    assert "WebFetch" not in deny and "WebSearch" not in deny
    assert "Bash(curl *)" in deny


def test_sandbox_on_and_fail_closed(built, tmp_path):
    sb = built[S.CC_SANDBOX]
    assert sb[S.CC_SANDBOX_ENABLED] is True
    assert sb[S.CC_SANDBOX_ALLOW_UNSANDBOXED] is False
    assert sb[S.CC_SANDBOX_FAIL_IF_UNAVAILABLE] is True
    assert sb[S.CC_SANDBOX_FILESYSTEM][S.CC_SANDBOX_ALLOW_WRITE] == [str(tmp_path / "wt")]
    assert sb[S.CC_SANDBOX_NETWORK][S.CC_SANDBOX_ALLOWED_DOMAINS] == []


@pytest.mark.parametrize("pm", ["npm", "pnpm", "yarn", "bun"])
def test_agent_has_no_network_for_any_package_manager(tmp_path, pm):
    s = S.build_settings(cfg(packageManager=pm), worktree=str(tmp_path), home="/h")
    assert s[S.CC_SANDBOX][S.CC_SANDBOX_NETWORK][S.CC_SANDBOX_ALLOWED_DOMAINS] == []


def test_secret_paths_come_from_the_shared_list(built):
    from app_improve.paths import SECRET_PATHS

    deny = deny_list(built)
    deny_read = built[S.CC_SANDBOX][S.CC_SANDBOX_FILESYSTEM][S.CC_SANDBOX_DENY_READ]
    assert deny_read == [f"/home/someone/{p}" for p in SECRET_PATHS]
    for p in SECRET_PATHS:
        for rule in (f"Read(~/{p})", f"Read(~/{p}/**)", f"Edit(~/{p})", f"Edit(~/{p}/**)"):
            assert rule in deny, rule
    for p in (".npmrc", ".git-credentials", ".config/gcloud", ".pypirc", ".yarnrc.yml"):
        assert p in SECRET_PATHS


@pytest.mark.parametrize("cmd", ["git commit", "git add", "git reset", "git checkout",
                                 "git rebase", "git merge", "git config"])
def test_agent_cannot_write_git_state(built, cmd):
    deny = deny_list(built)
    assert f"Bash({cmd})" in deny and f"Bash({cmd} *)" in deny


@pytest.mark.parametrize("cmd", ["git status", "git diff", "git log"])
def test_read_only_git_stays_allowed(built, cmd):
    assert not any(r.startswith(f"Bash({cmd}") for r in deny_list(built))


def test_git_dir_edits_denied(built):
    deny = deny_list(built)
    assert "Edit(**/.git)" in deny and "Edit(**/.git/**)" in deny


def test_default_mode_is_auto(built):
    assert built[S.CC_PERMISSIONS][S.CC_DEFAULT_MODE] == "auto"


def test_write_settings_is_private_json(tmp_path, built):
    p = S.write_settings(tmp_path / "s.json", built)
    assert json.loads(p.read_text()) == built
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600


def test_spawn_argv_matches_d7a():
    argv = S.spawn_argv("/abs/claude", "/s/settings.json", "/s/brief.md", 2.5)
    assert argv == [
        "/abs/claude", "-p", "--restricted",
        "--tools", "Bash,Read,Edit,Write,Glob,Grep",
        "--settings", "/s/settings.json",
        "--setting-sources", "project",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--output-format", "stream-json", "--verbose",
        "--permission-mode", "auto",
        "--max-budget-usd", "2.50",
        "--append-system-prompt-file", "/s/brief.md",
    ]


def test_spawn_argv_never_uses_bare():
    # --bare never reads the Claude login the agent signs in with.
    assert "--bare" not in S.spawn_argv("/abs/claude", "/s", "/b", 1)


def test_spawn_argv_adds_read_dirs_at_the_end():
    argv = S.spawn_argv("/abs/claude", "/s", "/b", 1, read_dirs=["/state/jobs/j1/attachments"])
    assert argv[-2:] == ["--add-dir", "/state/jobs/j1/attachments"]
    assert "--add-dir" not in S.spawn_argv("/abs/claude", "/s", "/b", 1)


def test_spawn_argv_budget_rounds_down():
    argv = S.spawn_argv("/abs/claude", "/s", "/b", 0.019)
    assert argv[argv.index("--max-budget-usd") + 1] == "0.01"


@pytest.mark.parametrize("budget", [0, -1, 0.004])
def test_spawn_argv_refuses_empty_budget(budget):
    with pytest.raises(ValueError):
        S.spawn_argv("/abs/claude", "/s", "/b", budget)


def test_spawn_argv_requires_absolute_binary():
    with pytest.raises(ValueError):
        S.spawn_argv("claude", "/s", "/b", 1)
