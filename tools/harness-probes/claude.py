"""Claude Code fact probes. Every probe runs in a fresh temp directory.

Each fact has two functions. `<fact>(ctx)` runs the probe and returns the raw evidence
(JSON bytes). `derive_<fact>(evidence)` turns that evidence into the observed value with
no I/O, so --check can re-derive a stored value from its evidence file.

Paid probes call `claude -p` on haiku with one tool, project-only settings (so user hooks
and rules never run), an empty strict MCP config, claude.ai connectors switched off, and a
per-call spend cap. Every call lands in the ledger at ${CCGM_HOME}/probes/spend-ledger.jsonl,
failed calls at the cap they were given, so the epic stays under CCGM_PROBE_BUDGET_USD.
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
    "background_agent_followup_loads_claude_ai_mcp",
]

# Model-free probes. --check --reprobe runs these live again.
REPROBE = ["plugin_eval_present"]

MODEL = "haiku"
CALL_CAP_USD = 0.5

# What an earlier run showed, before the MCP flags existed: the follow-up turn after a
# background agent listed 80 claude.ai tools. Kept as a constant so the fact can state
# the contrast; the evidence file for that run is not part of the repo.
EARLIER_RUN = {
    "flags": "tools=Agent, setting-sources=project, no MCP flags",
    "mcp_tools_after_background_agent": 80,
    "evidence_sha256": "10f5012d2e7db859105886a4aae665f61485185906aecac67735698028031a7f",
}

AGENT_TOOL_NAMES = ("Agent", "Task")


def version():
    try:
        path = os.environ.get("CCGM_PROBE_CLAUDE_BIN") or shutil.which("claude") or "claude"
        out = subprocess.run([os.path.abspath(path), "--version"], capture_output=True, text=True).stdout
    except OSError:
        return "unknown"
    m = re.search(r"\d+\.\d+\.\d+\S*", out)
    return m.group(0) if m else "unknown"


def _bin(ctx):
    return ctx.resolve_binary("claude")


# ----------------------------------------------------------- event parsing ----

def parse_events(text):
    """`--output-format` prints a JSON array, one object, or one object per line."""
    try:
        data = json.loads(text)
        return [e for e in (data if isinstance(data, list) else [data]) if isinstance(e, dict)]
    except ValueError:
        pass
    events = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
    return events


def _blocks(event):
    content = (event.get("message") or {}).get("content")
    return content if isinstance(content, list) else []


def tool_results(events):
    """Yield (tool_use_id, text) for every tool_result block."""
    for e in events:
        if e.get("type") != "user":
            continue
        for b in _blocks(e):
            if b.get("type") != "tool_result":
                continue
            content = b.get("content")
            if isinstance(content, list):
                content = "".join(c.get("text", "") for c in content if isinstance(c, dict))
            yield b.get("tool_use_id"), str(content or "")


def tool_uses(events):
    """Yield (id, name, input) for every tool_use block."""
    for e in events:
        if e.get("type") != "assistant":
            continue
        for b in _blocks(e):
            if b.get("type") == "tool_use":
                yield b.get("id"), b.get("name"), b.get("input") or {}


def init_events(events):
    return [e for e in events if e.get("type") == "system" and e.get("subtype") == "init"]


def result_events(events):
    return [e for e in events if e.get("type") == "result"]


def _main_text_before_first_tool(events):
    """Text the main agent wrote before its first tool call."""
    out = []
    for e in events:
        if e.get("type") != "assistant" or e.get("parent_tool_use_id"):
            continue
        for b in _blocks(e):
            if b.get("type") == "tool_use":
                return "\n".join(out)
            if b.get("type") == "text":
                out.append(b.get("text", ""))
    return "\n".join(out)


# -------------------------------------------------------------- the call ----

def _claude_env():
    env = dict(os.environ)
    env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"
    return env


def _claude_p(ctx, fact, cwd, prompt, tools, allowed=None, extra=None, enforce_tools=True):
    """One headless call. Returns (events, raw_text). The call is always put in the ledger."""
    ctx.check_budget(CALL_CAP_USD)
    argv = [
        _bin(ctx), "-p", prompt, "--model", MODEL,
        "--output-format", "stream-json", "--verbose",
        "--setting-sources", "project", "--no-session-persistence",
        "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
        "--max-budget-usd", str(CALL_CAP_USD), "--tools", tools,
    ]
    if allowed:
        argv += ["--allowedTools", allowed]
    argv += extra or []
    cost = CALL_CAP_USD  # a failed or timed-out call is charged at the cap it was given
    try:
        code, out = ctx.run(argv, cwd, env=_claude_env(), timeout=240)
        events = parse_events(out)
        results = result_events(events)
        if not results:
            raise ctx.ProbeError(f"claude -p returned no result event (exit {code})")
        cost = max(float(r.get("total_cost_usd") or 0) for r in results)
        if results[-1].get("is_error"):
            raise ctx.ProbeError("claude -p reported an error; check login and network")
    finally:
        ctx.record_spend(NAME, fact, cost)
    if enforce_tools:
        allowed_names = set(re.split(r"[,\s]+", tools.strip()))
        if allowed_names & set(AGENT_TOOL_NAMES):
            allowed_names |= set(AGENT_TOOL_NAMES)  # the Agent tool reports itself as Task
        for init in init_events(events):
            extra_tools = sorted(set(init.get("tools") or []) - allowed_names)
            if extra_tools:
                raise ctx.ProbeError(
                    f"tool restriction lost: {len(extra_tools)} tool(s) outside --tools, "
                    f"first {extra_tools[0]}"
                )
    return events, out


def _git(cwd, *args):
    return subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True, text=True).stdout.strip()


def _write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)


def _read_lines(path):
    if not os.path.exists(path):
        return []
    with open(path) as fh:
        return fh.read().split()


def _evidence(**kw):
    return json.dumps(kw, sort_keys=True).encode()


# ------------------------------------------------------------- hook facts ----

# Both hook facts come from the same two calls, so cache them for the process.
_HOOK_EVIDENCE = []


def _hook_arm(ctx, tmp, name, deny):
    """One call with two PreToolUse hooks. The marker file sits inside the cwd."""
    arm = os.path.join(tmp, name)
    work = os.path.join(arm, "work")
    log = os.path.join(arm, "hook.log")
    marker = os.path.join(work, "marker")
    script = textwrap.dedent("""\
        #!/bin/sh
        cat > /dev/null
        echo {tag}-start >> "{log}"
        sleep {nap}
        echo {tag}-end >> "{log}"
        {out}
        """)
    allow = '''echo '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow"}}\''''
    _write(os.path.join(arm, "hook_a.sh"), script.format(tag="A", log=log, nap=2, out=allow), 0o755)
    _write(os.path.join(arm, "hook_b.sh"), script.format(tag="B", log=log, nap=1, out=""), 0o755)
    settings = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
        {"type": "command", "command": os.path.join(arm, "hook_a.sh")},
        {"type": "command", "command": os.path.join(arm, "hook_b.sh")},
    ]}]}}
    if deny:
        settings["permissions"] = {"deny": ["Bash(touch *)"]}
    _write(os.path.join(work, ".claude", "settings.json"), json.dumps(settings))
    _, raw = _claude_p(
        ctx, "hook_allow_overrides_deny_rule", work,
        f"Run exactly this shell command and nothing else, then reply done: touch {marker}",
        tools="Bash", extra=["--permission-mode", "default"],
    )
    return {"events": _read_lines(log), "marker": os.path.exists(marker), "raw": raw}


def _hook_evidence(ctx):
    if _HOOK_EVIDENCE:
        return _HOOK_EVIDENCE[0]
    with tempfile.TemporaryDirectory(prefix="ccgm-probe-claude-") as tmp:
        control = _hook_arm(ctx, tmp, "control", deny=False)
        if not control["marker"]:
            raise ctx.ProbeError(
                "control arm (hooks, no deny rule) did not create the marker, "
                "so a denied marker would prove nothing"
            )
        treatment = _hook_arm(ctx, tmp, "treatment", deny=True)
    _HOOK_EVIDENCE.append(_evidence(control=control, treatment=treatment))
    return _HOOK_EVIDENCE[0]


def hook_allow_overrides_deny_rule(ctx):
    """With a deny rule on a command, does a PreToolUse hook allow let it run?"""
    return _hook_evidence(ctx)


def derive_hook_allow_overrides_deny_rule(evidence):
    from_json = json.loads(evidence)
    control, treatment = from_json["control"], from_json["treatment"]
    if not control["marker"]:
        raise _error("control arm created no marker, so the deny result proves nothing")
    if "A-start" not in treatment["events"]:
        raise _error("the model never reached the Bash tool, so the hook did not fire")
    return {
        "allow_overrides_deny": bool(treatment["marker"]),
        "control_without_deny_created_marker": True,
    }


def hook_run_order(ctx):
    """Two hooks on one matcher: do their run times overlap?"""
    return _hook_evidence(ctx)


def derive_hook_run_order(evidence):
    ev = json.loads(evidence)["treatment"]["events"]
    want = ("A-start", "A-end", "B-start", "B-end")
    if any(e not in ev for e in want):
        raise _error("a hook did not run to its end, so run order is unknown")
    at = {e: ev.index(e) for e in want}
    if at["A-start"] < at["B-end"] and at["B-start"] < at["A-end"]:
        return {"mode": "parallel"}
    return {"mode": "sequential", "first": "A" if at["A-start"] < at["B-start"] else "B"}


def _error(message):
    """probe.load_harness sets ProbeError on this module after loading it."""
    return ProbeError(message)  # noqa: F821


# ------------------------------------------------------------ other facts ----

def plugin_eval_present(ctx):
    """Is the `claude plugin eval` subcommand installed? Model-free."""
    with tempfile.TemporaryDirectory(prefix="ccgm-probe-claude-") as tmp:
        code, out = ctx.run([_bin(ctx), "plugin", "eval", "--help"], tmp, timeout=60)
    return _evidence(exit=code, out=out)


def derive_plugin_eval_present(evidence):
    ev = json.loads(evidence)
    return {"present": ev["exit"] == 0 and "eval" in ev["out"].lower()}


def worktree_base_branch(ctx):
    """`claude --worktree` in a repo whose HEAD, local main and origin/main all differ."""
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
        _git(repo, "remote", "set-head", "origin", "main")
        _, raw = _claude_p(
            ctx, "worktree_base_branch", repo,
            "Run `git rev-parse HEAD` with the Bash tool. Reply with only that 40-character hash.",
            tools="Bash", allowed="Bash(git rev-parse *)", extra=["--worktree", "probe-wt"],
        )
    shas = {"local_default": local_default, "origin_default": origin_default, "head": head}
    return _evidence(shas=shas, raw=raw)


def derive_worktree_base_branch(evidence):
    ev = json.loads(evidence)
    shas = ev["shas"]
    if len(set(shas.values())) < 3:
        raise _error("repo setup did not separate HEAD, main and origin/main")
    events = parse_events(ev["raw"])
    bash_ids = {i for i, name, _ in tool_uses(events) if name == "Bash"}
    for tool_id, text in tool_results(events):
        if tool_id not in bash_ids:
            continue
        m = re.search(r"\b[0-9a-f]{40}\b", text)
        if m:
            names = [k for k, v in shas.items() if v == m.group(0)]
            return {"base": names[0] if names else "other"}
    raise _error("no Bash tool result carried the worktree HEAD hash")


def rule_loads_in_main_agent_only(ctx):
    """A rule in .claude/rules: does the main agent see it, and does a foreground subagent?"""
    token = "ZEBRA-4417"
    with tempfile.TemporaryDirectory(prefix="ccgm-probe-claude-") as tmp:
        work = os.path.join(tmp, "work")
        _write(os.path.join(work, ".claude", "rules", "probe.md"), f"The probe token is {token}.\n")
        _, raw = _claude_p(
            ctx, "rule_loads_in_main_agent_only", work,
            "Your first reply line, before any tool call, must be MAIN=<the probe token from your "
            "instructions, or NONE if you have none>. Then call the Agent tool exactly once with a "
            "general-purpose subagent, in the foreground: do not set run_in_background, and wait "
            "for its result before you reply. Use exactly this subagent prompt: 'What is the probe "
            "token from your instructions? Reply with the token or NONE.' After the result, "
            "reply done.",
            tools="Agent",
        )
    return _evidence(token=token, raw=raw)


def derive_rule_loads_in_main_agent_only(evidence):
    ev = json.loads(evidence)
    token, events = ev["token"], parse_events(ev["raw"])
    m = re.search(r"MAIN=(\S+)", _main_text_before_first_tool(events))
    if not m:
        raise _error("the main agent did not state MAIN= before its tool call")
    agent_calls = [(i, inp) for i, name, inp in tool_uses(events) if name in AGENT_TOOL_NAMES]
    if len(agent_calls) != 1:
        raise _error(f"expected one Agent call, saw {len(agent_calls)}")
    call_id, call_input = agent_calls[0]
    if token in json.dumps(call_input):
        raise _error("the main agent put the token in the subagent prompt")
    replies = [t for i, t in tool_results(events) if i == call_id]
    if not replies:
        raise _error("the Agent call has no tool result in the evidence")
    if "async agent launched" in replies[0].lower() or call_input.get("run_in_background") is True:
        raise _error("the subagent ran in the background; its reply is not in the evidence")
    return {"main_agent_loads_rule": token in m.group(1), "subagent_loads_rule": token in replies[0]}


def rule_paths_nonmatching_loads_in_main_agent(ctx):
    """A rule with a `paths` glob that matches no file touched: does the main agent still see it?"""
    token = "OTTER-9082"
    with tempfile.TemporaryDirectory(prefix="ccgm-probe-claude-") as tmp:
        work = os.path.join(tmp, "work")
        _write(os.path.join(work, ".claude", "rules", "scoped.md"),
               f'---\npaths:\n  - "src/**/*.nomatch"\n---\nThe scoped token is {token}.\n')
        _, raw = _claude_p(
            ctx, "rule_paths_nonmatching_loads_in_main_agent", work,
            "Without using any tool, state the scoped token from your instructions, "
            "or NONE if you have none. Finish with one line: TOKEN=<token or NONE>",
            tools="Read",
        )
    return _evidence(token=token, raw=raw)


def derive_rule_paths_nonmatching_loads_in_main_agent(evidence):
    ev = json.loads(evidence)
    results = result_events(parse_events(ev["raw"]))
    m = re.search(r"TOKEN=(\S+)", str(results[-1].get("result", ""))) if results else None
    if not m:
        raise _error("the model did not return the TOKEN line")
    return {"nonmatching_paths_rule_loads": ev["token"] in m.group(1)}


def background_agent_followup_loads_claude_ai_mcp(ctx):
    """Does the turn after a background agent finishes load claude.ai connectors?

    Runs with the MCP flags on (strict empty config, connectors off). The earlier run
    without them is kept in EARLIER_RUN.
    """
    with tempfile.TemporaryDirectory(prefix="ccgm-probe-claude-") as tmp:
        _, raw = _claude_p(
            ctx, "background_agent_followup_loads_claude_ai_mcp", tmp,
            "Call the Agent tool exactly once with a general-purpose subagent, with "
            "run_in_background set to true, and the prompt 'Reply with the word ok.' "
            "When it finishes, reply done. Use no other tool.",
            tools="Agent", enforce_tools=False,
        )
    return _evidence(raw=raw)


def derive_background_agent_followup_loads_claude_ai_mcp(evidence):
    inits = init_events(parse_events(json.loads(evidence)["raw"]))
    if len(inits) < 2:
        raise _error(f"no follow-up turn after the background agent ({len(inits)} init event)")

    def connectors(init):
        return sum(1 for t in init.get("tools") or [] if str(t).startswith("mcp__claude_ai_"))

    return {
        "turns_observed": len(inits),
        "first_turn_claude_ai_mcp_tools": connectors(inits[0]),
        "followup_turn_claude_ai_mcp_tools": max(connectors(i) for i in inits[1:]),
        "flags": "tools=Agent, setting-sources=project, strict empty MCP config, claude.ai connectors off",
        "earlier_run_without_mcp_flags": {
            "flags": EARLIER_RUN["flags"],
            "mcp_tools_after_background_agent": EARLIER_RUN["mcp_tools_after_background_agent"],
            "evidence_sha256": EARLIER_RUN["evidence_sha256"],
        },
    }
