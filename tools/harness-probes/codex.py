"""Codex CLI fact probes. Every probe runs in a fresh temp HOME, CODEX_HOME and cwd.

Most facts come from `codex debug prompt-input`, which renders the model-visible
input without a model call. No probe reads a credential file. The binary is called
by absolute path, so a shell alias with a bypass flag never applies.
"""
import json
import os
import re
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

# Model-free probes. --check --reprobe runs these again.
REPROBE = [
    "skills_user_path",
    "skill_extra_frontmatter_loads",
    "global_agents_md_counts_toward_cap",
    "exec_exit_codes_on_failure",
]

CAP_BYTES = 32 * 1024


def _bin(ctx):
    return ctx.resolve_binary("codex")


def version():
    path = os.environ.get("CCGM_PROBE_CODEX_BIN") or _which()
    out = subprocess.run([path, "--version"], capture_output=True, text=True).stdout
    m = re.search(r"\d+\.\d+\.\d+\S*", out)
    return m.group(0) if m else "unknown"


def _which():
    import shutil
    path = shutil.which("codex")
    if not path:
        return "codex"
    return os.path.abspath(path)


class _Scratch:
    """A fresh HOME, CODEX_HOME and git work dir."""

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
        env = dict(os.environ)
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
        out = _prompt_input(ctx, s)
    observed = {
        "home_agents_skills_loaded": "probe-agents" in out,
        "codex_home_skills_loaded": "probe-legacy" in out,
    }
    return observed, out


def skill_extra_frontmatter_loads(ctx):
    """Does a skill whose frontmatter has Claude-only keys still load?"""
    extra = (
        "when_to_use: probe\nallowed-tools: Bash\ndisable-model-invocation: true\n"
        "context: fork\nargument-hint: x\n"
    )
    with _Scratch() as s:
        s.write(os.path.join(s.codex_home, "skills", "probe-extra", "SKILL.md"), _skill("probe-extra", extra))
        out = _prompt_input(ctx, s)
    observed = {
        "loads": "probe-extra" in out,
        "extra_keys": ["when_to_use", "allowed-tools", "disable-model-invocation", "context", "argument-hint"],
    }
    return observed, out


def pretooluse_tool_names(ctx):
    """Tool names in PreToolUse hook input need a live model turn that calls a tool."""
    reason = (
        "unobservable: a PreToolUse payload exists only after an authenticated model turn; "
        "the only credentials sit in the user's Codex home, and the user-level hooks there "
        "run on every turn and cannot be switched off from the command line"
    )
    raise ctx.ProbeError(reason.replace("unobservable: ", "", 1))


def _agents_md_included(ctx, global_kib, project_kib):
    with _Scratch() as s:
        line = "x" * 99 + "\n"
        s.write(os.path.join(s.codex_home, "AGENTS.md"),
                "GLOBALSTART\n" + line * (global_kib * 10) + "GLOBALEND\n")
        s.write("AGENTS.md", "PROJSTART\n" + line * (project_kib * 10) + "PROJEND\n")
        out = _prompt_input(ctx, s)
    return {m: m in out for m in ("GLOBALSTART", "GLOBALEND", "PROJSTART", "PROJEND")}, out


def global_agents_md_counts_toward_cap(ctx):
    """Is the 32 KiB cap shared by the global and project AGENTS.md files?"""
    # Project file alone, 40 KiB: shows the cap exists and cuts the project file.
    alone, ev1 = _agents_md_included(ctx, 1, 40)
    # Global 25 KiB plus project 20 KiB: 45 KiB in all. Both whole means the cap is per file.
    both, ev2 = _agents_md_included(ctx, 25, 20)
    observed = {
        "cap_bytes": CAP_BYTES,
        "project_file_40kib_alone_truncated": alone["PROJSTART"] and not alone["PROJEND"],
        "global_25kib_plus_project_20kib_both_whole": all(both.values()),
    }
    observed["global_counts_toward_cap"] = (
        not observed["global_25kib_plus_project_20kib_both_whole"]
    )
    return observed, ev1 + ev2


def exec_exit_codes_on_failure(ctx):
    """Exit codes of `codex exec` for three failures, each in a read-only sandbox."""
    base = ["--sandbox", "read-only", "--ephemeral", "--skip-git-repo-check"]
    codes = {}
    evidence = ""
    with _Scratch() as s:
        # No credential in the empty CODEX_HOME: the request gets a 401.
        code, out = ctx.run([_bin(ctx), "exec", *base, "say hi"], s.work, env=s.env(), timeout=240)
        codes["no_credential"] = code
        evidence += f"no_credential {code}\n{out}\n"
        code, out = ctx.run([_bin(ctx), "exec", *base, "--no-such-flag", "x"], s.work, env=s.env(), timeout=60)
        codes["unknown_flag"] = code
        evidence += f"unknown_flag {code}\n{out}\n"
        s.write(os.path.join(s.codex_home, "config.toml"), "totally_unknown_key = 1\n")
        code, out = ctx.run([_bin(ctx), "exec", *base, "--strict-config", "say hi"], s.work, env=s.env(), timeout=240)
        codes["strict_config_unknown_key"] = code
        evidence += f"strict_config_unknown_key {code}\n{out}\n"
    return codes, evidence
