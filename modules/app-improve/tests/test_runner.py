"""Tests for app_improve.runner with a fake `claude` written per test."""

import json
import os
import pwd
import signal
import stat
import sys
import time
from pathlib import Path

import pytest

from conftest import git
from app_improve import runner
from app_improve.queue import JobStore
from app_improve.runner import RunnerError

FAKE = r'''#!{python}
import json, os, subprocess, sys, time
here = os.path.dirname(os.path.abspath(__file__))
beh = json.load(open(os.path.join(here, "behavior.json")))
with open(os.path.join(here, "seen.json"), "w") as fh:
    json.dump({{"argv": sys.argv, "env": dict(os.environ), "stdin": sys.stdin.read(), "cwd": os.getcwd()}}, fh)
if beh.get("child_pidfile"):
    child = subprocess.Popen(["sleep", "60"])
    open(beh["child_pidfile"], "w").write(str(child.pid))
if beh.get("edit"):
    open("agent-change.txt", "w").write("changed by agent\n")
for line in beh.get("lines", []):
    print(line if isinstance(line, str) else json.dumps(line), flush=True)
if beh.get("marker"):
    open(beh["marker"], "w").write("emitted")
time.sleep(beh.get("sleep", 0))
sys.exit(beh.get("exit", 0))
'''

INIT = {"type": "system", "subtype": "init", "session_id": "s1"}
ASSISTANT = {"type": "assistant", "message": {"content": [{"type": "text", "text": "done"}]}}


def result(cost=0.3, **over):
    r = {"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": cost,
         "result": "Changed the button.", "permission_denials": []}
    r.update(over)
    return r


@pytest.fixture
def fake(tmp_path, monkeypatch):
    d = tmp_path / "fakebin"
    d.mkdir()
    script = d / "claude"
    script.write_text(FAKE.format(python=sys.executable))
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("APP_IMPROVE_CLAUDE_BIN", str(script))

    def configure(**beh):
        (d / "behavior.json").write_text(json.dumps(beh))
        return d

    configure(lines=[INIT, ASSISTANT, result()])
    configure.dir = d
    configure.seen = lambda: json.loads((d / "seen.json").read_text())
    return configure


@pytest.fixture
def job(tmp_path, make_repo):
    store = JobStore()
    repo = make_repo()
    job_id = store.create("example-app", {"text": "x"})
    yield store, job_id, repo, tmp_path
    store.close()


def run(store, job_id, repo, tmp_path, **kw):
    kw.setdefault("budget_usd", 3.0)
    return runner.run_agent(
        store, job_id,
        settings_path=tmp_path / "settings.json",
        brief_path=tmp_path / "brief.md",
        cwd=repo, **kw,
    )


def test_success_records_cost_pgid_attempt_and_leaves_edits_uncommitted(fake, job):
    store, job_id, repo, tmp = job
    head = git(repo, "rev-parse", "HEAD")
    fake(lines=[INIT, ASSISTANT, result(0.3)], edit=True)
    res = run(store, job_id, repo, tmp)
    assert res.ok, res.reason
    j = store.get(job_id)
    assert j["cost_usd"] == pytest.approx(0.3)
    assert j["attempts"] == 1
    assert j["pgid"] and j["pgid"] > 1
    assert (repo / "agent-change.txt").read_text() == "changed by agent\n"
    assert git(repo, "rev-parse", "HEAD") == head  # the daemon commits, not the agent
    assert fake.seen()["cwd"] == os.path.realpath(repo)


def test_spawn_line_and_stdin(fake, job):
    store, job_id, repo, tmp = job
    run(store, job_id, repo, tmp)
    seen = fake.seen()
    assert seen["argv"][1:3] == ["-p", "--restricted"]
    assert "--bare" not in seen["argv"]
    assert "--append-system-prompt-file" in seen["argv"]
    assert seen["stdin"] == runner.TASK_PROMPT


def test_env_is_an_allowlist(fake, job, monkeypatch):
    store, job_id, repo, tmp = job
    monkeypatch.setenv("ANTHROPIC_API_KEY", "should-not-leak")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "should-not-leak")
    monkeypatch.setenv("GH_TOKEN", "should-not-leak")
    monkeypatch.setenv("USER", "someone")
    run(store, job_id, repo, tmp)
    env = fake.seen()["env"]
    assert env["CCGM_ADVISOR_AUTO"] == "false"
    assert env["USER"] == "someone"  # Claude Code finds the login by it
    assert "ANTHROPIC_API_KEY" not in env and "GH_TOKEN" not in env
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env
    extra = set(env) - {"PATH", "HOME", "LANG", "TMPDIR", "USER", "CCGM_ADVISOR_AUTO"}
    # The OS may inject a few process variables; none of ours leak.
    assert not any(k.startswith(("APP_IMPROVE", "GIT_", "ANTHROPIC", "GH_")) for k in extra), extra


def test_env_fills_in_user_when_missing(monkeypatch):
    monkeypatch.delenv("USER", raising=False)
    assert runner.agent_env()["USER"] == pwd.getpwuid(os.getuid()).pw_name


def test_nonzero_exit_is_failure(fake, job):
    store, job_id, repo, tmp = job
    fake(lines=[INIT, result()], exit=3)
    res = run(store, job_id, repo, tmp)
    assert not res.ok and res.exit_code == 3


def test_error_result_is_failure(fake, job):
    store, job_id, repo, tmp = job
    fake(lines=[INIT, result(subtype="error_max_budget_usd", is_error=True)])
    res = run(store, job_id, repo, tmp)
    assert not res.ok and "error_max_budget_usd" in res.reason


def test_api_error_with_success_subtype_names_the_error(fake, job):
    # Claude Code 2.1.325 with a rejected key: after 10 retries it exits 1 with
    # subtype "success", is_error true and the API status on the event.
    store, job_id, repo, tmp = job
    fake(lines=[INIT, result(cost=0, is_error=True, api_error_status=401,
                             result="Invalid API key · Fix external API key")], exit=1)
    res = run(store, job_id, repo, tmp)
    assert not res.ok
    assert "success" not in res.reason
    assert "401" in res.reason and "Invalid API key" in res.reason


def test_permission_denial_is_failure(fake, job):
    store, job_id, repo, tmp = job
    fake(lines=[INIT, result(permission_denials=[{"tool_name": "Bash", "tool_input": {"command": "git push"}}])])
    res = run(store, job_id, repo, tmp)
    assert not res.ok and "blocked" in res.reason


def test_missing_result_event_is_failure(fake, job):
    store, job_id, repo, tmp = job
    fake(lines=[INIT, ASSISTANT, "not json at all"])
    res = run(store, job_id, repo, tmp)
    assert not res.ok and "no result" in res.reason


def test_timeout_kills_the_whole_process_group(fake, job):
    store, job_id, repo, tmp = job
    pidfile = tmp / "child.pid"
    fake(lines=[INIT], sleep=60, child_pidfile=str(pidfile))
    t0 = time.monotonic()
    res = run(store, job_id, repo, tmp, timeout=2, kill_grace=1)
    assert time.monotonic() - t0 < 15
    assert not res.ok and res.timed_out
    child = int(pidfile.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("child of the agent survived the timeout")


def test_cost_is_recorded_as_events_arrive(fake, job):
    store, job_id, repo, tmp = job
    marker = tmp / "emitted"
    fake(lines=[INIT, result(1.25)], marker=str(marker), sleep=60)
    res = run(store, job_id, repo, tmp, timeout=2, kill_grace=1)
    assert res.timed_out
    assert store.get(job_id)["cost_usd"] == pytest.approx(1.25)


def test_repeated_result_events_count_once(fake, job):
    store, job_id, repo, tmp = job
    fake(lines=[result(0.2), result(0.5)])
    run(store, job_id, repo, tmp)
    assert store.get(job_id)["cost_usd"] == pytest.approx(0.5)


def test_remaining_budget_passed_to_next_attempt(fake, job):
    store, job_id, repo, tmp = job
    store.add_cost(job_id, 2.9)
    run(store, job_id, repo, tmp, budget_usd=3.0)
    argv = fake.seen()["argv"]
    assert argv[argv.index("--max-budget-usd") + 1] == "0.10"


def test_exhausted_budget_does_not_spawn(fake, job):
    store, job_id, repo, tmp = job
    store.add_cost(job_id, 3.0)
    res = run(store, job_id, repo, tmp, budget_usd=3.0)
    assert not res.ok and "budget" in res.reason
    assert not (fake.dir / "seen.json").exists()
    assert store.get(job_id)["attempts"] == 0


def test_resolve_bin_from_env(fake):
    assert runner.resolve_claude_bin() == str(fake.dir / "claude")


def test_resolve_bin_refuses_relative_or_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_IMPROVE_CLAUDE_BIN", "claude")
    with pytest.raises(RunnerError):
        runner.resolve_claude_bin()
    monkeypatch.setenv("APP_IMPROVE_CLAUDE_BIN", str(tmp_path / "nope"))
    with pytest.raises(RunnerError):
        runner.resolve_claude_bin()


def test_resolve_bin_refuses_when_not_on_path(monkeypatch, tmp_path):
    monkeypatch.delenv("APP_IMPROVE_CLAUDE_BIN", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(RunnerError, match="claude"):
        runner.resolve_claude_bin()


def test_kill_group_handles_dead_group():
    runner.kill_group(2_000_000_000, grace=0.1)  # no such group: no error


def test_binary_that_cannot_start_is_a_failure(job, tmp_path, monkeypatch):
    store, job_id, repo, tmp = job
    broken = tmp_path / "broken-claude"
    broken.write_text("#!/nonexistent/interpreter\n")
    broken.chmod(0o755)
    monkeypatch.setenv("APP_IMPROVE_CLAUDE_BIN", str(broken))
    res = run(store, job_id, repo, tmp)
    assert not res.ok and "could not start" in res.reason


def test_resolve_bin_keeps_the_symlink_folder(monkeypatch, tmp_path):
    """A versioned install (bin/claude -> versions/2.1.325) must resolve to the stable symlink."""
    target = tmp_path / "share" / "versions" / "2.1.325"
    target.parent.mkdir(parents=True)
    target.write_text("#!/bin/sh\nexit 0\n")
    target.chmod(0o755)
    stable = tmp_path / "bin"
    stable.mkdir()
    (stable / "claude").symlink_to(target)
    monkeypatch.delenv("APP_IMPROVE_CLAUDE_BIN", raising=False)
    monkeypatch.setenv("PATH", str(stable))
    assert runner.resolve_claude_bin() == str(stable / "claude")
