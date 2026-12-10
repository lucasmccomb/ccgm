"""Codex CLI fact probes. Every probe runs in a fresh temp HOME, CODEX_HOME and cwd,
with a scrubbed environment: no API keys, no OPENAI_* or CODEX_* variables other than
the temp CODEX_HOME.

Each fact has two functions. `<fact>(ctx)` runs the probe and returns the raw evidence
(JSON or text bytes). `derive_<fact>(evidence)` turns that evidence into the observed
value with no I/O, so --check can re-derive a stored value from its evidence file.

Most facts come from `codex debug prompt-input`, which renders the model-visible input
without a model call. No probe reads a credential file. The binary is called by absolute
path, so a shell alias with a bypass flag never applies.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile

NAME = "codex"

FACTS = [
    "skills_user_path",
    "skill_extra_frontmatter_loads",
    "pretooluse_tool_names",
    "global_agents_md_counts_toward_cap",
    "exec_exit_codes_on_failure",
]

# Model-free probes. --check --reprobe runs these live again.
REPROBE = [
    "skills_user_path",
    "skill_extra_frontmatter_loads",
    "global_agents_md_counts_toward_cap",
    "exec_exit_codes_on_failure",
]

LINE_BYTES = 100  # every AGENTS.md line in the cap probe is exactly this long
KEEP_ENV = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TERM")
MAX_OUT = 2000


def _bin(ctx):
    return ctx.resolve_binary("codex")


def version():
    try:
        path = os.environ.get("CCGM_PROBE_CODEX_BIN") or shutil.which("codex") or "codex"
        out = subprocess.run([os.path.abspath(path), "--version"], capture_output=True, text=True).stdout
    except OSError:
        return "unknown"
    m = re.search(r"\d+\.\d+\.\d+\S*", out)
    return m.group(0) if m else "unknown"


def _error(message):
    """probe.load_harness sets ProbeError on this module after loading it."""
    return ProbeError(message)  # noqa: F821


class _Scratch:
    """A fresh HOME, CODEX_HOME and git work dir, removed on exit."""

    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="ccgm-probe-codex-")
        root = self._tmp.name
        self.home = os.path.join(root, "home")
        self.codex_home = os.path.join(root, "codex-home")
        self.work = os.path.join(root, "work")
        for d in (self.home, self.codex_home, self.work):
            os.makedirs(d)
        subprocess.run(["git", "init", "-q", self.work], check=True)

    def env(self):
        """A small allowlist. Anything that could carry a credential is left out."""
        env = {k: os.environ[k] for k in KEEP_ENV if k in os.environ}
        env.update(HOME=self.home, CODEX_HOME=self.codex_home)
        return env

    def write(self, rel, text):
        path = rel if os.path.isabs(rel) else os.path.join(self.work, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._tmp.cleanup()


def _prompt_input(ctx, s):
    code, out = ctx.run([_bin(ctx), "debug", "prompt-input", "hi"], s.work, env=s.env(), timeout=60)
    if code != 0:
        raise ctx.ProbeError(f"codex debug prompt-input exited {code}")
    return out


def _skill(name, extra=""):
    return f"---\nname: {name}\ndescription: probe skill {name}\n{extra}---\nbody\n"


def skills_user_path(ctx):
    """Which user-level skill folders does Codex read?"""
    with _Scratch() as s:
        s.write(os.path.join(s.home, ".agents", "skills", "probe-agents", "SKILL.md"), _skill("probe-agents"))
        s.write(os.path.join(s.codex_home, "skills", "probe-legacy", "SKILL.md"), _skill("probe-legacy"))
        return _prompt_input(ctx, s)


def derive_skills_user_path(evidence):
    text = evidence.decode(errors="replace")
    return {
        "home_agents_skills_loaded": "probe-agents" in text,
        "codex_home_skills_loaded": "probe-legacy" in text,
    }


EXTRA_KEYS = ["when_to_use", "allowed-tools", "disable-model-invocation", "context", "argument-hint"]


def skill_extra_frontmatter_loads(ctx):
    """Does a skill whose frontmatter has Claude-only keys still load?"""
    extra = "when_to_use: probe\nallowed-tools: Bash\ndisable-model-invocation: true\ncontext: fork\nargument-hint: x\n"
    with _Scratch() as s:
        s.write(os.path.join(s.codex_home, "skills", "probe-extra", "SKILL.md"), _skill("probe-extra", extra))
        return _prompt_input(ctx, s)


def derive_skill_extra_frontmatter_loads(evidence):
    return {"loads": "probe-extra" in evidence.decode(errors="replace"), "extra_keys": EXTRA_KEYS}


def pretooluse_tool_names(ctx):
    """Tool names in PreToolUse hook input need a live model turn that calls a tool."""
    raise ctx.ProbeError(
        "a PreToolUse payload exists only after a model turn that calls a tool; that needs an "
        "authenticated provider or a local stub provider, and the probe has neither"
    )


def derive_pretooluse_tool_names(evidence):
    raise _error("pretooluse_tool_names is always unobservable")


def _numbered(tag, size_bytes):
    """Lines of exactly LINE_BYTES bytes: tag, 5-digit number, space, filler, newline."""
    count = size_bytes // LINE_BYTES
    filler = "x" * (LINE_BYTES - len(tag) - 5 - 1 - 1)
    return "".join(f"{tag}{i:05d} {filler}\n" for i in range(1, count + 1))


def global_agents_md_counts_toward_cap(ctx):
    """Where is the project AGENTS.md cap, and does the global file count toward it?"""
    with _Scratch() as s:
        s.write("AGENTS.md", _numbered("P", 40000))
        alone = _prompt_input(ctx, s)
    with _Scratch() as s:
        s.write(os.path.join(s.codex_home, "AGENTS.md"), _numbered("G", 25000))
        s.write("AGENTS.md", _numbered("P", 20000))
        both = _prompt_input(ctx, s)
    return json.dumps({"alone": alone, "both": both, "line_bytes": LINE_BYTES}).encode()


def _loaded_bytes(text, tag, line):
    """Bytes of the numbered file that reached the prompt, counting a cut line by its filler."""
    found = re.findall(rf"{tag}(\d{{5}}) (x*)", text)
    if not found:
        return 0
    number, run = int(found[-1][0]), len(found[-1][1])
    filler = line - len(tag) - 5 - 1 - 1
    head = len(tag) + 5 + 1
    tail = head + run + (1 if run >= filler else 0)  # the newline counts once the filler is whole
    return (number - 1) * line + tail


def derive_global_agents_md_counts_toward_cap(evidence):
    ev = json.loads(evidence)
    line = ev["line_bytes"]
    alone = _loaded_bytes(ev["alone"], "P", line)
    if alone == 0:
        raise _error("the project AGENTS.md did not load at all")
    if alone >= 40000:
        raise _error("a 40000-byte project AGENTS.md loaded whole, so the cap was not reached")
    if _loaded_bytes(ev["both"], "G", line) < 25000:
        raise _error("the global AGENTS.md did not load whole, so its share of the cap is unknown")
    both = _loaded_bytes(ev["both"], "P", line)
    return {
        "project_cap_bytes": alone,
        "global_counts_toward_cap": both < 20000,
        "project_bytes_loaded_with_25000_byte_global": both,
    }


def exec_exit_codes_on_failure(ctx):
    """Exit codes of `codex exec` for three failures, each in a read-only sandbox."""
    base = ["--sandbox", "read-only", "--ephemeral", "--skip-git-repo-check"]
    out = {}
    with _Scratch() as s:
        def attempt(name, argv, timeout):
            code, text = ctx.run([_bin(ctx), "exec", *base, *argv], s.work, env=s.env(), timeout=timeout)
            out[name] = {"code": code, "out": text[:MAX_OUT]}

        # No credential in the empty CODEX_HOME: the request gets a 401.
        attempt("no_credential", ["say hi"], 240)
        attempt("unknown_flag", ["--no-such-flag", "x"], 60)
        s.write(os.path.join(s.codex_home, "config.toml"), "totally_unknown_key = 1\n")
        attempt("strict_config_unknown_key", ["--strict-config", "say hi"], 240)
    return json.dumps(out, sort_keys=True).encode()


def derive_exec_exit_codes_on_failure(evidence):
    ev = json.loads(evidence)
    if "401" not in ev["no_credential"]["out"]:
        raise _error("the missing-credential run shows no 401, so its exit code is not attributed to auth")
    return {k: v["code"] for k, v in sorted(ev.items())}
