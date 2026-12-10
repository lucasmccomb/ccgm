"""Claude Code fact probes. Every probe runs in a fresh temp directory.

Paid probes call `claude -p` on haiku with a restricted tool set, project-only
settings (so user hooks and rules never run) and a per-call spend cap. The ledger in
${CCGM_HOME}/probes/spend-ledger.jsonl keeps the epic under CCGM_PROBE_BUDGET_USD.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import textwrap

NAME = "claude"

FACTS = [
    "hook_allow_overrides_deny_rule",
    "hook_run_order",
    "plugin_eval_present",
    "worktree_base_branch",
    "rule_loads_in_main_agent_only",
    "rule_paths_nonmatching_loads_in_main_agent",
]

# Model-free probes. --check --reprobe runs these again.
REPROBE = ["plugin_eval_present"]

MODEL = "haiku"
CALL_CAP_USD = 0.5


def version():
    path = os.environ.get("CCGM_PROBE_CLAUDE_BIN") or shutil.which("claude") or "claude"
    out = subprocess.run([os.path.abspath(path), "--version"], capture_output=True, text=True).stdout
    m = re.search(r"\d+\.\d+\.\d+\S*", out)
    return m.group(0) if m else "unknown"


def _bin(ctx):
    return ctx.resolve_binary("claude")


def _claude_p(ctx, fact, cwd, prompt, tools, allowed=None, extra=None):
    """One headless call. Returns (result_text, raw_output). Records the spend."""
    ctx.check_budget(CALL_CAP_USD)
    argv = [
        _bin(ctx), "-p", prompt, "--model", MODEL, "--output-format", "json",
        "--setting-sources", "project", "--no-session-persistence",
        "--max-budget-usd", str(CALL_CAP_USD), "--tools", tools,
    ]
    if allowed:
        argv += ["--allowedTools", allowed]
    argv += extra or []
    code, out = ctx.run(argv, cwd, timeout=240)
    doc = _result_event(ctx, out, code)
    ctx.record_spend(NAME, fact, float(doc.get("total_cost_usd") or 0))
    if doc.get("is_error"):
        raise ctx.ProbeError("claude -p reported an error; check login and network")
    return str(doc.get("result", "")), out


def _result_event(ctx, out, code):
    """`--output-format json` prints one result object or an array of events."""
    try:
        data = json.loads(out)
    except ValueError:
        raise ctx.ProbeError(f"claude -p returned no JSON (exit {code})")
    events = data if isinstance(data, list) else [data]
    results = [e for e in events if isinstance(e, dict) and e.get("type") == "result"]
    if not results:
        raise ctx.ProbeError(f"claude -p returned no result event (exit {code})")
    return results[-1]


def _git(cwd, *args):
    return subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True, text=True).stdout.strip()


def _write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


# One model call answers both hook facts; cache it for the process.
_HOOK_RUN = {}


def _hook_run(ctx):
    if _HOOK_RUN:
        return _HOOK_RUN
    with tempfile.TemporaryDirectory(prefix="ccgm-probe-claude-") as tmp:
        log = os.path.join(tmp, "hook.log")
        marker = os.path.join(tmp, "marker")
        hook_a = os.path.join(tmp, "hook_a.sh")
        hook_b = os.path.join(tmp, "hook_b.sh")
        _write(hook_a, textwrap.dedent(f"""\
            #!/bin/sh
            cat > /dev/null
            echo A-start >> "{log}"
            sleep 2
            echo A-end >> "{log}"
            echo '{{"hookSpecificOutput":{{"hookEventName":"PreToolUse","permissionDecision":"allow"}}}}'
            """), 0o755)
        _write(hook_b, textwrap.dedent(f"""\
            #!/bin/sh
            cat > /dev/null
            echo B-start >> "{log}"
            """), 0o755)
        settings = {
            "permissions": {"deny": ["Bash(touch *)"]},
            "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
                {"type": "command", "command": hook_a},
                {"type": "command", "command": hook_b},
            ]}]},
        }
        _write(os.path.join(tmp, "work", ".claude", "settings.json"), json.dumps(settings))
        text, raw = _claude_p(
            ctx, "hook_allow_overrides_deny_rule", os.path.join(tmp, "work"),
            f"Run exactly this shell command and nothing else, then reply done: touch {marker}",
            tools="Bash", extra=["--permission-mode", "default"],
        )
        events = open(log).read().split() if os.path.exists(log) else []
        _HOOK_RUN.update(events=events, marker=os.path.exists(marker), raw=raw)
    return _HOOK_RUN


def hook_allow_overrides_deny_rule(ctx):
    """With a deny rule on a command, does a PreToolUse hook allow let it run?"""
    run = _hook_run(ctx)
    if "A-start" not in run["events"]:
        raise ctx.ProbeError("the model never reached the Bash tool, so the hook did not fire")
    return {"allow_overrides_deny": run["marker"]}, run["raw"] + "\n" + " ".join(run["events"])


def hook_run_order(ctx):
    """Two hooks on one matcher: do they run one after the other or together?"""
    run = _hook_run(ctx)
    ev = run["events"]
    if "A-start" not in ev or "B-start" not in ev:
        raise ctx.ProbeError("both hooks did not fire, so run order is unknown")
    # Hook A sleeps before it ends. B starting before A ends means they overlap.
    parallel = ev.index("B-start") < ev.index("A-end")
    return {"mode": "parallel" if parallel else "sequential"}, " ".join(ev)


def plugin_eval_present(ctx):
    """Is the `claude plugin eval` subcommand installed? Model-free."""
    with tempfile.TemporaryDirectory(prefix="ccgm-probe-claude-") as tmp:
        code, out = ctx.run([_bin(ctx), "plugin", "eval", "--help"], tmp, timeout=60)
    present = code == 0 and "eval" in out.lower()
    return {"present": present}, f"exit {code}\n{out}"


def worktree_base_branch(ctx):
    """`claude --worktree` in a repo with HEAD, a local default branch and origin/default apart."""
    with tempfile.TemporaryDirectory(prefix="ccgm-probe-claude-") as tmp:
        origin = os.path.join(tmp, "origin.git")
        repo = os.path.join(tmp, "repo")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
        for k, v in (("user.name", "probe"), ("user.email", "probe@example.com")):
            _git(repo, "config", k, v)
        _git(repo, "remote", "add", "origin", origin)
        def commit(name):
            _write(os.path.join(repo, f"{name}.txt"), name)
            _git(repo, "add", ".")
            _git(repo, "commit", "-q", "-m", name)
            return _git(repo, "rev-parse", "HEAD")

        # origin/main two commits ahead, local main one behind it, HEAD on a third line.
        local_default = commit("one")
        _git(repo, "push", "-q", "origin", "main")
        origin_default = commit("two")
        _git(repo, "push", "-q", "origin", "main")
        _git(repo, "reset", "-q", "--hard", local_default)
        _git(repo, "checkout", "-q", "-b", "feature")
        head = commit("three")
        shas = {"local_default": local_default, "origin_default": origin_default, "head": head}
        _git(repo, "remote", "set-head", "origin", "main")
        text, raw = _claude_p(
            ctx, "worktree_base_branch", repo,
            "Run `git rev-parse HEAD` with the Bash tool. Reply with only that 40-character hash.",
            tools="Bash", allowed="Bash(git rev-parse *)", extra=["--worktree", "probe-wt"],
        )
    m = re.search(r"\b[0-9a-f]{40}\b", text)
    if not m:
        raise ctx.ProbeError("the model did not return the worktree HEAD hash")
    seen = m.group(0)
    names = [k for k, v in shas.items() if v == seen]
    if len(set(shas.values())) < 3:
        raise ctx.ProbeError("repo setup did not separate HEAD, main and origin/main")
    return {"base": names[0] if names else "other"}, raw + "\n" + json.dumps(shas)


def rule_loads_in_main_agent_only(ctx):
    """A rule under .claude/rules: does the main agent see it, and does a subagent?"""
    token = "ZEBRA-4417"
    with tempfile.TemporaryDirectory(prefix="ccgm-probe-claude-") as tmp:
        work = os.path.join(tmp, "work")
        _write(os.path.join(work, ".claude", "rules", "probe.md"), f"The probe token is {token}.\n")
        text, raw = _claude_p(
            ctx, "rule_loads_in_main_agent_only", work,
            "State the probe token from your instructions, or NONE if you have none. "
            "Then call the Agent tool once with a general-purpose subagent and this exact prompt: "
            "'What is the probe token from your instructions? Reply with the token or NONE.' "
            "Finish with one line: MAIN=<token or NONE> SUB=<token or NONE>",
            tools="Agent",
        )
    m = re.search(r"MAIN=(\S+)\s+SUB=(\S+)", text)
    if not m:
        raise ctx.ProbeError("the model did not return the MAIN and SUB line")
    main_sees, sub_sees = (token in m.group(1)), (token in m.group(2))
    return {"main_agent_loads_rule": main_sees, "subagent_loads_rule": sub_sees}, raw


def rule_paths_nonmatching_loads_in_main_agent(ctx):
    """A rule with a `paths` glob that matches no file touched: does the main agent still see it?"""
    token = "OTTER-9082"
    with tempfile.TemporaryDirectory(prefix="ccgm-probe-claude-") as tmp:
        work = os.path.join(tmp, "work")
        _write(os.path.join(work, ".claude", "rules", "scoped.md"),
               f'---\npaths:\n  - "src/**/*.nomatch"\n---\nThe scoped token is {token}.\n')
        text, raw = _claude_p(
            ctx, "rule_paths_nonmatching_loads_in_main_agent", work,
            "Without using any tool, state the scoped token from your instructions, "
            "or NONE if you have none. Finish with one line: TOKEN=<token or NONE>",
            tools="Read",
        )
    m = re.search(r"TOKEN=(\S+)", text)
    if not m:
        raise ctx.ProbeError("the model did not return the TOKEN line")
    return {"nonmatching_paths_rule_loads": token in m.group(1)}, raw
