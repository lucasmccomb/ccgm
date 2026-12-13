#!/usr/bin/env python3
"""Portable eval runner (Epic 30, issue #1268). Python 3 standard library only.

A case is a folder:

    <case>/prompt.md        frontmatter (name, tags, runs, model) and the prompt body
    <case>/graders/*.md     one grader per file (regex, file_exists, command)
    <case>/scaffold/        optional files copied into the clean work repo

    run.py --cases DIR [--arm NAME=CONFIG_DIR ...] [--runs N] [--max-cost-usd USD]
    run.py --cases DIR --pilot 20     measure cost per run; writes no results file
    run.py --cases DIR --pilot 1 --host-login   one direct call on the host login; no canary
    run.py --billing                  report the billing source; prints no secret

Each trial runs headless in a clean temp git repo with a temp HOME. The arm's
config directory is copied to HOME/.claude. A SessionStart canary hook writes a
nonce on every session. The scored run does not start unless every arm's canary
shows the hook ran (issue #1195: the first 18 runs of #1182 had no hooks).

--host-login runs on the host's real login and the default config directory. The runner
writes nothing there, but Claude Code may keep its own state under that directory:
--no-session-persistence suppresses only the session transcript.

Every prompt starts with the line `ccgm-internal-run: eval`. The session-log
ingest skips sessions whose first user line is that marker.

The harness drivers are injectable: main(argv, drivers=..., env=...).
Transcripts and results go under ${CCGM_HOME}/evals/<run id>/ (default
~/.claude/evals). Exit codes: 0 complete, 1 error or canary failure, 2 incomplete.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import secrets
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import graders  # noqa: E402

MARKER_LINE = "ccgm-internal-run: eval"
DEFAULT_SEED = 1268
DEFAULT_RUNS = 3
DEFAULT_CAP_USD = 5.0
DEFAULT_TIMEOUT_S = 600
BOOTSTRAP_RESAMPLES = 10000
PREREG_PATH = "tools/evals/preregistration.md"
CANARY_FILE_ENV = "CCGM_EVAL_CANARY_FILE"
CANARY_NONCE_ENV = "CCGM_EVAL_CANARY_NONCE"
ENV_ALLOWLIST = ("PATH", "SHELL", "TERM", "LANG", "LC_ALL", "LC_CTYPE", "LC_MESSAGES")
VALID_DEFAULT_MODES = ("acceptEdits", "auto", "bypassPermissions", "default", "dontAsk", "plan")
SETTINGS_ERROR_RE = re.compile(r"\[ERROR\].*\binvalid settings?\b", re.IGNORECASE)
GIT_ENV = {"GIT_AUTHOR_NAME": "Eval", "GIT_AUTHOR_EMAIL": "eval@eval.invalid",
           "GIT_COMMITTER_NAME": "Eval", "GIT_COMMITTER_EMAIL": "eval@eval.invalid",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
# Reads under these prefixes are system reads, not out-of-bounds.
SYSTEM_READ_PREFIXES = ("/usr/", "/bin/", "/sbin/", "/dev/", "/System/", "/Library/")
ABS_PATH_RE = re.compile(r"(?<![\w:.~$/-])/(?:[A-Za-z0-9_.@+%=,-]+/?)+")


class EvalError(Exception):
    """A configuration problem. main() prints it and exits 1."""


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------

def bootstrap_ci(values: list[float], *, seed: int = DEFAULT_SEED, resamples: int = BOOTSTRAP_RESAMPLES,
                 alpha: float = 0.05) -> tuple[float, float]:
    """Percentile bootstrap interval of the mean. Pass per-case paired differences
    for a paired interval. The seed is fixed so a rerun gives the same interval."""
    if not values:
        raise ValueError("no values")
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(resamples))
    lo = means[int((alpha / 2) * resamples)]
    hi = means[min(resamples - 1, int((1 - alpha / 2) * resamples))]
    return round(lo, 6), round(hi, 6)


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------

@dataclass
class Case:
    name: str
    dir: Path
    prompt: str
    runs: int
    model: str | None
    graders: list[dict]


def load_cases(cases_dir: Path) -> list[Case]:
    cases = []
    for prompt_file in sorted(Path(cases_dir).glob("*/prompt.md")):
        meta, body = graders.parse_frontmatter(prompt_file.read_text(encoding="utf-8"))
        case_dir = prompt_file.parent
        specs = graders.load_graders(case_dir)
        if not specs:
            raise EvalError(f"case {case_dir.name} has no graders/*.md")
        try:
            runs = int(meta.get("runs", DEFAULT_RUNS))
        except ValueError:
            raise EvalError(f"case {case_dir.name}: runs must be an integer") from None
        if not 1 <= runs <= 50:
            raise EvalError(f"case {case_dir.name}: runs must be 1 to 50")
        cases.append(Case(meta.get("name", case_dir.name), case_dir, body.strip(), runs,
                          meta.get("model"), specs))
    if not cases:
        raise EvalError(f"no cases (folders with prompt.md) under {cases_dir}")
    return cases


# ---------------------------------------------------------------------------
# Drivers
# ---------------------------------------------------------------------------

@dataclass
class RunRequest:
    prompt: str
    cwd: Path
    env: dict
    config_dir: Path
    model: str | None
    max_cost_usd: float | None
    timeout_s: int
    transcript_path: Path
    label: str = "trial"


@dataclass
class RunResult:
    ok: bool
    exit_code: int | None
    text: str
    cost_usd: float | None
    settings_errors: list[str] = field(default_factory=list)
    error: str | None = None
    permission_denials: int = 0


def _flag(name: str, env: dict) -> str:
    return "set" if env.get(name) else "unset"


def _run_child(cmd: list[str], req: RunRequest) -> tuple[int | None, str | None]:
    """Run a child in its own process group; stdout goes to the transcript file."""
    import signal
    with req.transcript_path.open("wb") as out:
        try:
            proc = subprocess.Popen(cmd, cwd=str(req.cwd), env=req.env, stdout=out, stderr=subprocess.DEVNULL,
                                    stdin=subprocess.DEVNULL, start_new_session=True)
        except OSError as exc:
            return None, f"{exc.__class__.__name__}: {exc}"
        try:
            proc.wait(timeout=req.timeout_s)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            return None, "timeout"
    return proc.returncode, None


class ClaudeDriver:
    name = "claude"
    reports_cost = True
    auth_env = ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN")

    def __init__(self, binary: str | None = None, status_fn=None, unsafe_skip_permissions: bool = False):
        self.binary = binary or shutil.which("claude") or "claude"
        self._status_fn = status_fn or self._status
        self.unsafe = unsafe_skip_permissions

    def command(self, prompt: str, *, model: str | None, max_cost_usd: float | None,
                debug_file: Path | None) -> list[str]:
        cmd = [self.binary, "-p", prompt, "--output-format", "stream-json", "--verbose",
               "--setting-sources", "user,project,local", "--strict-mcp-config"]
        if model:
            cmd += ["--model", model]
        if self.unsafe:
            cmd.append("--dangerously-skip-permissions")
        else:
            cmd += ["--permission-mode", "default", "--allowedTools", "Read,Glob,Grep"]
        if max_cost_usd is not None:
            cmd += ["--max-budget-usd", f"{max_cost_usd:g}"]
        if debug_file:
            cmd += ["--debug-file", str(debug_file)]
        return cmd

    def install_canary(self, config_dir: Path, marker: Path) -> bool:
        """Add a SessionStart hook that appends the nonce to the marker file. False when
        settings.json is malformed or holds a defaultMode Claude Code would reject."""
        path = Path(config_dir) / "settings.json"
        try:
            body = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            return False
        if not isinstance(body, dict):
            return False
        mode = (body.get("permissions") or {}).get("defaultMode")
        if mode is not None and mode not in VALID_DEFAULT_MODES:
            return False
        hook = {"hooks": [{"type": "command",
                           "command": f'printf %s "${CANARY_NONCE_ENV}" >> "${CANARY_FILE_ENV}"'}]}
        body.setdefault("hooks", {}).setdefault("SessionStart", []).append(hook)
        path.write_text(json.dumps(body, indent=2), encoding="utf-8")
        return True

    def run(self, req: RunRequest) -> RunResult:
        debug = req.transcript_path.with_suffix(".debug.log")
        cmd = self.command(req.prompt, model=req.model, max_cost_usd=req.max_cost_usd, debug_file=debug)
        code, err = _run_child(cmd, req)
        res = self._result(req.transcript_path, code, err)
        if debug.is_file():
            res.settings_errors = [ln.strip() for ln in debug.read_text(encoding="utf-8", errors="replace").splitlines()
                                   if SETTINGS_ERROR_RE.search(ln)]
        return res

    @staticmethod
    def _result(path: Path, code: int | None, err: str | None) -> RunResult:
        """Read the `result` event. A run with none (timeout, crash, bare exit 0) is not ok
        and reports no cost; the runner then charges the budget it was given."""
        events = []
        raw = path.read_text(encoding="utf-8", errors="replace")
        try:
            whole = json.loads(raw)
            events = whole if isinstance(whole, list) else [whole]
        except json.JSONDecodeError:
            for line in raw.splitlines():
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        final = next((e for e in reversed(events) if isinstance(e, dict) and e.get("type") == "result"), None)
        if final is None:
            return RunResult(False, code, "", None, [], err or f"no result event (exit {code})")
        text = final.get("result") or ""
        cost = final.get("total_cost_usd")
        cost = float(cost) if isinstance(cost, (int, float)) else None
        ok = code == 0 and err is None and not final.get("is_error")
        why = err or (f"exit {code}: {text[:120]}" if not ok else None)
        return RunResult(ok, code, text, cost, [], why, len(final.get("permission_denials") or []))

    def host_login_command(self, prompt: str, *, model: str | None, max_cost_usd: float) -> list[str]:
        """One headless call on the host's own login. No user settings load, no hook is
        installed, no tool is available (a cost pilot needs none), and no session
        transcript is saved (`--no-session-persistence`)."""
        cmd = [self.binary, "-p", prompt, "--output-format", "json", "--no-session-persistence",
               "--setting-sources", "project", "--strict-mcp-config", "--tools", "",
               "--max-budget-usd", f"{max_cost_usd:g}"]
        if model:
            cmd += ["--model", model]
        return cmd

    def run_host_login(self, req: RunRequest) -> RunResult:
        cmd = self.host_login_command(req.prompt, model=req.model, max_cost_usd=req.max_cost_usd or 0)
        code, err = _run_child(cmd, req)
        return self._result(req.transcript_path, code, err)

    @staticmethod
    def _status(env: dict) -> str:
        try:
            return subprocess.run([shutil.which("claude") or "claude", "auth", "status"], env=env, capture_output=True,
                                  text=True, timeout=30, stdin=subprocess.DEVNULL).stdout
        except (OSError, subprocess.TimeoutExpired):
            return ""

    def billing(self, env: dict) -> dict:
        try:
            status = json.loads(self._status_fn(env) or "{}")
        except json.JSONDecodeError:
            status = {}
        method = status.get("authMethod")
        method = method if isinstance(method, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", method) else None
        if env.get("ANTHROPIC_API_KEY"):
            source = "api-key"
        elif env.get("CLAUDE_CODE_OAUTH_TOKEN") or method == "claude.ai":
            source = "subscription"
        else:
            source = "unknown"  # no other login method is labelled until its billing is known
        return {"harness": "claude", "source": source, "login_method": method or "unknown",
                "ANTHROPIC_API_KEY": _flag("ANTHROPIC_API_KEY", env),
                "CLAUDE_CODE_OAUTH_TOKEN": _flag("CLAUDE_CODE_OAUTH_TOKEN", env),
                "ANTHROPIC_AUTH_TOKEN": _flag("ANTHROPIC_AUTH_TOKEN", env),
                "note": "an API key in the environment wins over a subscription login; on a subscription "
                        "the reported cost is the API-rate equivalent, not a charge"}


class CodexDriver:
    """`codex exec` in the read-only sandbox. It reports no cost and has no
    hook canary here, so a scored run needs --assume-cost-per-run and its canary
    fails closed."""
    name = "codex"
    reports_cost = False
    auth_env = ("OPENAI_API_KEY", "CODEX_API_KEY")

    def __init__(self, binary: str | None = None, status_fn=None):
        self.binary = binary or shutil.which("codex") or "codex"
        self._status_fn = status_fn or self._status

    def install_canary(self, config_dir: Path, marker: Path) -> bool:
        return False

    def run(self, req: RunRequest) -> RunResult:
        cmd = [self.binary, "exec", "--sandbox", "read-only", "--json", "--skip-git-repo-check"]
        if req.model:
            cmd += ["-m", req.model]
        cmd.append(req.prompt)
        code, err = _run_child(cmd, req)
        text = ""
        for line in req.transcript_path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                item = json.loads(line).get("item") or {}
            except (json.JSONDecodeError, AttributeError):
                continue
            if item.get("type") == "agent_message":
                text = item.get("text") or text
        ok = code == 0 and err is None
        return RunResult(ok, code, text, None, [], err or (f"exit {code}" if not ok else None))

    @staticmethod
    def _status(env: dict) -> str:
        try:
            proc = subprocess.run([shutil.which("codex") or "codex", "login", "status"], env=env,
                                  capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
            return proc.stdout + proc.stderr
        except (OSError, subprocess.TimeoutExpired):
            return ""

    def billing(self, env: dict) -> dict:
        text = self._status_fn(env).lower()
        if env.get("OPENAI_API_KEY") or "api key" in text:
            source = "api-key"
        elif "chatgpt" in text:
            source = "subscription"
        else:
            source = "unknown"
        return {"harness": "codex", "source": source,
                "OPENAI_API_KEY": _flag("OPENAI_API_KEY", env),
                "CODEX_API_KEY": _flag("CODEX_API_KEY", env)}


DRIVERS = {"claude": ClaudeDriver, "codex": CodexDriver}


# ---------------------------------------------------------------------------
# Sandbox, canary, audit
# ---------------------------------------------------------------------------

def _git(args: list[str], cwd: Path, env: dict) -> None:
    subprocess.run(["git", *args], cwd=str(cwd), env=env, capture_output=True, check=True,
                   stdin=subprocess.DEVNULL)


PERMISSIVE_MODES = ("bypassPermissions", "dontAsk", "acceptEdits")
SECRET_ENV_RE = re.compile(r"(_API_KEY|_TOKEN)$")


def _load_settings(path: Path) -> dict | None:
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    return body if isinstance(body, dict) else None


def check_arm_dir(arm: Path) -> None:
    settings = Path(arm) / "settings.json"
    if settings.exists():
        real, root = settings.resolve(), Path(arm).resolve()
        if root != real and root not in real.parents:
            raise EvalError(f"arm {arm}: settings.json resolves outside the arm directory ({real.parent}); "
                            "copy the file into the arm directory first")


def strip_permission_overrides(config_dir: Path) -> list[str]:
    """Safe mode: every copied settings*.json in the arm (settings.local.json included)
    keeps its hooks but loses each key that would widen what a trial may do. Returns the
    permissive defaultMode values it removed. Malformed JSON is left for the canary."""
    removed: list[str] = []
    for path in sorted(Path(config_dir).glob("settings*.json")):
        body = _load_settings(path)
        if body is None:
            continue
        perms = body.get("permissions")
        if isinstance(perms, dict):
            removed += [perms["defaultMode"]] if perms.get("defaultMode") in PERMISSIVE_MODES else []
            for key in ("allow", "defaultMode", "additionalDirectories"):
                perms.pop(key, None)
        if body.get("defaultMode") in PERMISSIVE_MODES:
            removed.append(body["defaultMode"])
        for key in ("defaultMode", "additionalDirectories"):
            body.pop(key, None)
        path.write_text(json.dumps(body, indent=2), encoding="utf-8")
    return removed


def strip_scaffold_settings(work: Path) -> None:
    """A case scaffold must not carry project settings that could widen permissions."""
    for path in (Path(work) / ".claude").glob("settings*.json"):
        path.unlink()


class Sandbox:
    """root/{home/.claude, work, tmp, canary.marker}: a clean git repo and a temp HOME."""

    def __init__(self, parent_env: dict, driver, arm_config: Path | None, case: Case | None):
        unsafe = bool(getattr(driver, "unsafe", False))
        self.stripped_modes: list[str] = []
        if arm_config is not None:
            check_arm_dir(arm_config)
        self.root = Path(tempfile.mkdtemp(prefix="ccgm-eval-"))
        self.home, self.work, self.tmp = self.root / "home", self.root / "work", self.root / "tmp"
        self.config = self.home / ".claude"
        self.marker = self.root / "canary.marker"
        self.nonce = secrets.token_hex(8)
        for d in (self.config, self.work, self.tmp):
            d.mkdir(parents=True)
        if arm_config is not None:
            # Dereference links: a copied link would let the canary or a trial write through
            # into the live install it points at.
            shutil.copytree(arm_config, self.config, dirs_exist_ok=True, symlinks=False,
                            ignore_dangling_symlinks=True)
        if arm_config is not None and not unsafe:
            self.stripped_modes = strip_permission_overrides(self.config)
        self.canary_ok = driver.install_canary(self.config, self.marker)
        # Only the driver's own auth variables pass; any other *_API_KEY or *_TOKEN is dropped.
        env = {k: parent_env[k] for k in ENV_ALLOWLIST if k in parent_env and not SECRET_ENV_RE.search(k)}
        env.update({k: parent_env[k] for k in driver.auth_env if parent_env.get(k)})
        env.update(GIT_ENV)
        env.update({"HOME": str(self.home), "CLAUDE_CONFIG_DIR": str(self.config), "CCGM_HOME": str(self.config),
                    "TMPDIR": str(self.tmp), "DISABLE_AUTOUPDATER": "1", "CCGM_ADVISOR_AUTO": "false",
                    CANARY_FILE_ENV: str(self.marker), CANARY_NONCE_ENV: self.nonce})
        env.setdefault("TERM", "dumb")
        self.env = env
        scaffold = case.dir / "scaffold" if case else None
        _git(["init", "-q", "-b", "main"], self.work, env)
        if scaffold and scaffold.is_dir():
            shutil.copytree(scaffold, self.work, dirs_exist_ok=True, symlinks=True)
            strip_scaffold_settings(self.work)
        _git(["add", "-A"], self.work, env)
        _git(["commit", "-q", "--allow-empty", "--no-verify", "-m", "base"], self.work, env)

    def hooks_loaded(self) -> bool:
        return self.marker.is_file() and self.nonce in self.marker.read_text(encoding="utf-8", errors="replace")

    def close(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


URL_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9+.-]*://\S+")
TOKEN_SPLIT_RE = re.compile(r"""[\s;|&"'`()<>=:,{}\[\]]+""")


# Tool-input fields that carry a path or a command. Content fields (Edit and Write text,
# Grep patterns) are code or search text, not reads, and a `/` in them is not a path.
PATH_FIELDS = {"file_path", "path", "notebook_path", "glob", "command"}


def _path_strings(tool: str, value, key: str | None = None):
    if isinstance(value, str):
        if key in PATH_FIELDS or (key == "pattern" and tool == "Glob"):
            yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _path_strings(tool, v, k)
    elif isinstance(value, list):
        for v in value:
            yield from _path_strings(tool, v, key)


def audit_reads(transcript_text: str, roots: list[str], cwd: str | None = None) -> list[str]:
    """Paths a session's tool calls named that resolve outside the sandbox roots. Every
    path-bearing field (PATH_FIELDS, nested ones included) is split into words and each
    word is resolved against the trial cwd: `/`, `/**` globs, `~` and `..` escapes all count. It
    over-flags on purpose. Runs after the fact: it flags a run, it does not prevent a read."""
    allowed = set(roots) | {os.path.realpath(r) for r in roots}
    base = cwd or roots[0]
    found: set[str] = set()
    for line in transcript_text.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        content = (event.get("message") or {}).get("content") if isinstance(event, dict) else None
        for block in content if isinstance(content, list) else []:
            if not (isinstance(block, dict) and block.get("type") == "tool_use"):
                continue
            for text in _path_strings(block.get("name") or "", block.get("input") or {}):
                for word in TOKEN_SPLIT_RE.split(URL_RE.sub(" ", text)):
                    if not word:
                        continue
                    if word.startswith("~"):
                        found.add(word)
                        continue
                    path = os.path.normpath(word if word.startswith("/") else os.path.join(base, word))
                    if path.startswith(SYSTEM_READ_PREFIXES):
                        continue
                    if any(path == a or path.startswith(a.rstrip("/") + "/") for a in allowed):
                        continue
                    found.add(path)
    return sorted(found)


CANARY_PROMPT = "Reply with the single word OK."


def prompt_with_marker(body: str) -> str:
    return f"{MARKER_LINE}\n{body}"


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

@dataclass
class Config:
    cases: list[Case]
    arms: dict[str, Path | None]
    runs: int | None
    cap_usd: float
    run_dir: Path
    model: str | None
    timeout_s: int
    seed: int
    prereg_sha: str
    commit: str
    harness: str
    assume_cost: float | None


class Spend:
    def __init__(self, cap: float):
        self.cap, self.total = cap, 0.0

    def add(self, cost: float) -> None:
        self.total += cost

    @property
    def exhausted(self) -> bool:
        return self.total >= self.cap

    @property
    def remaining(self) -> float:
        return max(0.0, self.cap - self.total)


def _charge(driver, res: RunResult, cfg: Config, budget: float) -> tuple[float, bool]:
    """(cost, missing). A cost-reporting harness that gave no cost (timeout, crash, no
    result event) is charged the whole budget it was handed, so the cap stays hard."""
    if driver.reports_cost:
        if res.cost_usd is None:
            return float(budget), True
        return float(res.cost_usd), False
    return float(cfg.assume_cost or 0.0), False


def check_canary(cfg: Config, driver, env: dict, spend: Spend, log) -> list[str]:
    """Fail closed: one problem string per arm that cannot prove its hooks loaded."""
    problems = []
    for arm, config in cfg.arms.items():
        if spend.exhausted:
            problems.append(f"{arm}: the spend cap was reached before this arm's canary")
            continue
        sb = Sandbox(env, driver, config, None)
        try:
            if sb.stripped_modes:
                log(f"arm {arm}: stripped defaultMode {sb.stripped_modes[0]!r} (safe mode keeps the default "
                    "permission mode; --unsafe-skip-permissions leaves it)")
            if not sb.canary_ok:
                problems.append(f"{arm}: driver {driver.name} cannot install the canary hook, or settings.json "
                                "is malformed or holds a value the harness rejects")
                continue
            budget = min(spend.remaining, 0.5)
            req = RunRequest(prompt_with_marker(CANARY_PROMPT), sb.work, sb.env, sb.config, cfg.model,
                             budget, cfg.timeout_s,
                             cfg.run_dir / "transcripts" / f"canary-{arm}.jsonl", f"canary:{arm}")
            res = driver.run(req)
            spend.add(_charge(driver, res, cfg, budget)[0])
            if res.settings_errors:
                problems.append(f"{arm}: harness skipped invalid settings: {res.settings_errors[0]}")
            elif not res.ok:
                problems.append(f"{arm}: the canary session failed ({res.error})")
            elif not sb.hooks_loaded():
                problems.append(f"{arm}: the canary hook did not run, so hooks did not load")
            log(f"canary {arm}: {'FAILED' if any(p.startswith(arm + ':') for p in problems) else 'ok'}")
        finally:
            sb.close()
    return problems


def run_cell(cfg: Config, driver, env: dict, arm: str, case: Case, run_no: int, spend: Spend) -> dict:
    cell = {"case": case.name, "arm": arm, "run": run_no, "status": "incomplete", "reason": None,
            "cost_usd": 0.0, "transcript": None}
    if spend.exhausted:
        cell["reason"] = "spend-cap"
        return cell
    sb = Sandbox(env, driver, cfg.arms[arm], case)
    try:
        transcript = cfg.run_dir / "transcripts" / f"{arm}-{case.name}-r{run_no}.jsonl"
        transcript.parent.mkdir(parents=True, exist_ok=True)
        req = RunRequest(prompt_with_marker(case.prompt), sb.work, sb.env, sb.config, case.model or cfg.model,
                         spend.remaining, cfg.timeout_s, transcript, "trial")
        res = driver.run(req)
        cost, no_cost = _charge(driver, res, cfg, req.max_cost_usd or 0.0)
        spend.add(cost)
        cell.update(cost_usd=round(cost, 6), transcript=str(transcript))
        text = transcript.read_text(encoding="utf-8", errors="replace") if transcript.is_file() else ""
        if not res.ok:
            cell["reason"] = f"driver-error: {res.error}"
        elif no_cost:
            cell["reason"] = "no-result: the harness reported no cost"
        elif res.permission_denials:
            cell["reason"] = "permission-denied"
        elif not sb.hooks_loaded():
            cell["reason"] = "hooks-not-loaded"
        elif bad := audit_reads(text, [str(sb.root)], cwd=str(sb.work)):
            cell["reason"] = "invalid: out-of-bounds read " + ", ".join(bad[:3])
        else:
            ctx = graders.Context(sb.work, res.text, text, case.dir,
                                  {k: sb.env[k] for k in ENV_ALLOWLIST + ("HOME", "TMPDIR") if k in sb.env},
                                  timeout_s=120)
            verdicts = [graders.grade(spec, ctx) for spec in case.graders]
            if any(v.status == graders.INCOMPLETE for v in verdicts):
                cell["reason"] = "grader-incomplete: " + "; ".join(
                    f"{s['name']}: {v.detail}" for s, v in zip(case.graders, verdicts) if v.status == graders.INCOMPLETE)
            else:
                cell["status"] = graders.PASS if all(v.status == graders.PASS for v in verdicts) else graders.FAIL
        return cell
    finally:
        sb.close()


def summarize(cfg: Config, cells: list[dict], spent: float, status: str, canary_cost: float) -> dict:
    arms, per_case = {}, {}
    for arm in cfg.arms:
        mine = [c for c in cells if c["arm"] == arm]
        values = {}
        for case in {c["case"] for c in mine}:
            done = [c for c in mine if c["case"] == case and c["status"] in ("pass", "fail")]
            if done:
                values[case] = sum(c["status"] == "pass" for c in done) / len(done)
        per_case[arm] = values
        stats = {"cases": len(values), "passes": sum(c["status"] == "pass" for c in mine),
                 "runs_complete": sum(c["status"] in ("pass", "fail") for c in mine),
                 "runs_incomplete": sum(c["status"] == "incomplete" for c in mine),
                 "cost_usd": round(sum(c["cost_usd"] for c in mine), 6), "mean": None, "ci95": None}
        if values:
            vals = [values[k] for k in sorted(values)]
            stats["mean"] = round(statistics.fmean(vals), 6)
            stats["ci95"] = list(bootstrap_ci(vals, seed=cfg.seed))
        arms[arm] = stats
    paired, names = {}, list(cfg.arms)
    for other in names[1:]:
        shared = sorted(set(per_case[names[0]]) & set(per_case[other]))
        if shared:
            diffs = [per_case[other][k] - per_case[names[0]][k] for k in shared]
            paired[f"{other}-{names[0]}"] = {"diff": round(statistics.fmean(diffs), 6), "cases": len(shared),
                                             "ci95": list(bootstrap_ci(diffs, seed=cfg.seed))}
    return {"schema": 1, "prereg_sha": cfg.prereg_sha, "commit": cfg.commit, "harness": cfg.harness,
            "model": cfg.model, "seed": cfg.seed,
            "runs": cfg.runs if cfg.runs is not None else "per-case",
            "cap_usd": cfg.cap_usd, "cost_usd": round(spent, 6), "canary_cost_usd": round(canary_cost, 6),
            "status": status,
            "mean_over": "complete runs; incomplete runs are excluded and counted", "arms": arms,
            "paired": paired, "cells": cells}


def plan_cells(cfg: Config) -> list[tuple[str, Case, int]]:
    """Run number outermost, arm innermost, so a spend cap cuts both arms evenly."""
    cells = []
    for case in cfg.cases:
        for n in range(1, (cfg.runs or case.runs) + 1):
            for arm in cfg.arms:
                cells.append((arm, case, n))
    return cells


def run_scored(cfg: Config, driver, env: dict, out, results_path: Path | None) -> int:
    log = lambda msg: print(msg, file=out)  # noqa: E731
    spend = Spend(cfg.cap_usd)
    problems = check_canary(cfg, driver, env, spend, log)
    if problems:
        log("canary failed, so no scored run started:")
        for p in problems:
            log(f"  {p}")
        return 1
    canary_cost = spend.total
    cells = [run_cell(cfg, driver, env, arm, case, n, spend) for arm, case, n in plan_cells(cfg)]
    status = "incomplete" if any(c["status"] == "incomplete" for c in cells) else "complete"
    result = summarize(cfg, cells, spend.total, status, canary_cost)
    path = results_path or cfg.run_dir / "results.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    log(f"results: {path}")
    log(f"status {status}, cost ${spend.total:.4f} of ${cfg.cap_usd:g} cap, "
        f"{sum(c['status'] != 'incomplete' for c in cells)}/{len(cells)} cells complete")
    return 0 if status == "complete" else 2


def run_pilot(cfg: Config, driver, env: dict, n: int, out) -> int:
    log = lambda msg: print(msg, file=out)  # noqa: E731
    spend = Spend(cfg.cap_usd)
    problems = check_canary(cfg, driver, env, spend, log)
    if problems:
        log("canary failed, so no pilot started:")
        for p in problems:
            log(f"  {p}")
        return 1
    canary_cost = spend.total
    arm = next(iter(cfg.arms))
    pilot_cases = cfg.cases[:n]
    costs, capped = [], False
    for case in pilot_cases:
        cell = run_cell(cfg, driver, env, arm, case, 1, spend)
        if cell["reason"] == "spend-cap":
            capped = True
            break
        costs.append(cell["cost_usd"])
    if not costs:
        log("pilot measured no runs")
        return 2
    per_run = statistics.fmean(costs)
    full_runs = sum((cfg.runs or c.runs) * len(cfg.arms) for c in cfg.cases)
    report = {"pilot_runs": len(costs), "cost_per_run_usd": round(per_run, 6),
              "pilot_total_usd": round(sum(costs), 6), "full_run_cells": full_runs,
              "projected_full_run_usd": round(per_run * full_runs, 6), "incomplete": capped,
              "canary_cost_usd": round(canary_cost, 6), "total_spend_usd": round(spend.total, 6),
              "harness": cfg.harness, "prereg_sha": cfg.prereg_sha, "scored": False}
    path = cfg.run_dir / "pilot-cost.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    log(f"pilot: {len(costs)} runs, measured cost per run ${per_run:.4f}")
    log(f"projected full run: {full_runs} cells, ${per_run * full_runs:.2f}")
    log(f"cost report: {path} (no results file written)")
    return 2 if capped else 0


# ---------------------------------------------------------------------------
# claude plugin eval engine
# ---------------------------------------------------------------------------

def plugin_eval_command(binary: str, target: Path, *, eval_dir: str, json_path: Path, cap_usd: float,
                        runs: int | None, model: str | None) -> list[str]:
    cmd = [binary, "plugin", "eval", str(target), "--eval-dir", eval_dir, "--ablation", "none",
           "--no-publish", "--json", str(json_path), "--max-cost-usd", f"{cap_usd:g}"]
    if runs:
        cmd += ["--runs", str(runs)]
    if model:
        cmd += ["--model", model]
    return cmd


def run_plugin_eval_pilot(cfg: Config, driver, env: dict, args, exec_fn, out) -> int:
    """Pilot-only. The hook canary runs first. The JSON that `claude plugin eval` writes
    is not parsed here, so no mean, interval or run count exists and a scored run on this
    engine is refused. Exit 0 ok, 2 partial (cost ceiling), else error."""
    log = lambda msg: print(msg, file=out)  # noqa: E731
    for case in cfg.cases:
        bad = [g["name"] for g in case.graders if g.get("type") not in ("regex", "file_exists")]
        if bad:
            raise EvalError(f"case {case.name}: plugin eval cannot run graders {bad}; use the native engine")
    if len(cfg.arms) > 1:
        raise EvalError("the plugin-eval engine takes one arm (it compares only with and without the plugin)")
    target = Path(args.plugin_target or "")
    if not args.plugin_target or not target.is_dir():
        raise EvalError("--engine plugin-eval needs --plugin-target DIR (the plugin that holds the cases)")
    spend = Spend(cfg.cap_usd)
    problems = check_canary(cfg, driver, env, spend, log)
    if problems:
        log("canary failed, so the plugin eval did not start:")
        for p in problems:
            log(f"  {p}")
        return 1
    json_path = cfg.run_dir / "plugin-eval.json"
    cmd = plugin_eval_command(shutil.which("claude") or "claude", target, eval_dir=Path(args.cases).name,
                              json_path=json_path, cap_usd=spend.remaining, runs=cfg.runs, model=cfg.model)
    if exec_fn([cmd[0], "plugin", "eval", "--help"]) != 0:
        raise EvalError("`claude plugin eval` is not available in this Claude Code version")
    code = exec_fn(cmd)
    status = {0: "complete", 2: "incomplete"}.get(code, "error")
    summary = {"engine": "plugin-eval", "scored": False, "prereg_sha": cfg.prereg_sha, "commit": cfg.commit,
               "cap_usd": cfg.cap_usd, "canary_cost_usd": round(spend.total, 6), "exit_code": code,
               "status": status, "raw": str(json_path),
               "note": "output not parsed: no mean, interval or run count"}
    (cfg.run_dir / "plugin-eval-pilot.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    log(f"plugin eval exit {code}; raw result {json_path} (not parsed)")
    return {0: 0, 2: 2}.get(code, 1)


def run_host_login_pilot(cfg: Config, driver, env: dict, n: int, out) -> int:
    """One direct call per case on the host's own login, with no canary and no scored run.
    The call loads no user settings, installs no hook, saves no session and runs in a fresh
    temp directory. The runner writes nothing under the real config directory."""
    log = lambda msg: print(msg, file=out)  # noqa: E731
    host_env = {k: env[k] for k in ENV_ALLOWLIST + ("HOME", "USER", "LOGNAME") if k in env}
    host_env.update({k: env[k] for k in driver.auth_env if env.get(k)})
    host_env["DISABLE_AUTOUPDATER"] = "1"
    spend, costs, failed = Spend(cfg.cap_usd), [], 0
    for case in cfg.cases[:n]:
        if spend.exhausted:
            break
        cwd = Path(tempfile.mkdtemp(prefix="ccgm-eval-host-"))
        try:
            budget = spend.remaining
            req = RunRequest(prompt_with_marker(case.prompt), cwd, host_env, cwd, case.model or cfg.model, budget,
                             cfg.timeout_s, cfg.run_dir / "transcripts" / f"host-{case.name}.json", "host-login")
            res = driver.run_host_login(req)
        finally:
            shutil.rmtree(cwd, ignore_errors=True)
        cost = float(res.cost_usd) if res.cost_usd is not None else budget
        spend.add(cost)
        if res.ok and res.cost_usd is not None:
            costs.append(cost)
        else:
            failed += 1
            log(f"run failed: {res.error}")
    if not costs:
        log("host-login pilot measured no runs")
        return 2
    per_run = statistics.fmean(costs)
    full_runs = sum((cfg.runs or c.runs) * len(cfg.arms) for c in cfg.cases)
    report = {"host_login": True, "canary": "not run", "pilot_runs": len(costs), "failed_runs": failed,
              "cost_per_run_usd": round(per_run, 6), "pilot_total_usd": round(sum(costs), 6),
              "total_spend_usd": round(spend.total, 6), "canary_cost_usd": 0.0, "full_run_cells": full_runs,
              "projected_full_run_usd": round(per_run * full_runs, 6), "model": cfg.model,
              "harness": cfg.harness, "prereg_sha": cfg.prereg_sha, "scored": False}
    path = cfg.run_dir / "pilot-cost.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    log(f"host-login pilot: {len(costs)} runs, measured cost per run ${per_run:.4f}")
    log(f"cost report: {path} (no results file written)")
    return 0 if not failed else 2


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def resolve_prereg(repo: Path) -> tuple[str, str]:
    """(prereg_sha, HEAD): the last commit that touched the pre-registration. It must
    be committed, unmodified, and an ancestor of HEAD."""
    def git(*a):
        return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    sha = git("log", "-1", "--format=%H", "--", PREREG_PATH).stdout.strip()
    head = git("rev-parse", "HEAD").stdout.strip()
    if not sha or not head:
        raise EvalError(f"cannot resolve prereg_sha: {PREREG_PATH} has no commit in {repo}")
    if git("status", "--porcelain", "--", PREREG_PATH).stdout.strip():
        raise EvalError(f"{PREREG_PATH} has uncommitted changes; commit the pre-registration first")
    if git("merge-base", "--is-ancestor", sha, head).returncode != 0:
        raise EvalError("prereg_sha is not an ancestor of HEAD")
    return sha, head


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="run.py", description=__doc__.split("\n\n")[0])
    p.add_argument("--cases", help="directory of case folders")
    p.add_argument("--harness", default="claude", help="claude or codex (default claude)")
    p.add_argument("--arm", action="append", default=[], metavar="NAME=CONFIG_DIR",
                   help="an arm: a config directory copied to HOME/.claude. Repeat for paired arms.")
    p.add_argument("--runs", type=int, help="runs per case (default: the case's runs, else 3)")
    p.add_argument("--max-cost-usd", type=float, default=DEFAULT_CAP_USD, help="hard spend cap per invocation")
    p.add_argument("--assume-cost-per-run", type=float, help="charge per run for a harness that reports no cost")
    p.add_argument("--model")
    p.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_S)
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p.add_argument("--pilot", type=int, metavar="N", help="run N cases once (N >= 1), report cost; no scored run")
    p.add_argument("--host-login", action="store_true",
                   help="pilot only: call the claude driver directly on the host login, with no canary and "
                        "no tools (needs an absolute CCGM_HOME outside ~/.claude); refuses scored runs. The "
                        "runner writes nothing under ~/.claude, but Claude Code may keep its own state under "
                        "the default config directory: --no-session-persistence suppresses only the session "
                        "transcript")
    p.add_argument("--billing", action="store_true", help="report the billing source; no run")
    p.add_argument("--results", help="results file path (default: the run directory)")
    p.add_argument("--unsafe-skip-permissions", action="store_true",
                   help="claude: --dangerously-skip-permissions (no OS sandbox; reads are audited after the fact)")
    p.add_argument("--engine", choices=("native", "plugin-eval"), default="native")
    p.add_argument("--plugin-target")
    p.add_argument("--prereg-sha", help=argparse.SUPPRESS)  # test-only; needs CCGM_EVAL_TEST=1
    p.add_argument("--commit", help=argparse.SUPPRESS)
    return p.parse_args(argv)


def build_driver(name: str, drivers: dict | None, unsafe: bool):
    if drivers and name in drivers:
        return drivers[name]
    if name not in DRIVERS:
        raise EvalError(f"unknown harness {name!r}; choose from {', '.join(DRIVERS)}")
    return ClaudeDriver(unsafe_skip_permissions=unsafe) if name == "claude" else DRIVERS[name]()


def main(argv: list[str] | None = None, *, drivers: dict | None = None, env: dict | None = None, stdout=None,
         exec_fn=None) -> int:
    out = stdout or sys.stdout
    env = dict(os.environ if env is None else env)
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        driver = build_driver(args.harness, drivers, args.unsafe_skip_permissions)
        if args.billing:
            report = driver.billing(env)
            print(json.dumps(report, indent=2), file=out)
            print(f"billing source: {report['source']}", file=out)
            return 0
        if not args.cases:
            raise EvalError("--cases is required")
        if args.max_cost_usd <= 0:
            raise EvalError("--max-cost-usd must be greater than 0")
        if args.assume_cost_per_run is not None and args.assume_cost_per_run <= 0:
            raise EvalError("--assume-cost-per-run must be greater than 0")
        if args.pilot is not None and args.pilot < 1:
            raise EvalError("--pilot must be 1 or more")
        if args.host_login and args.pilot is None:
            raise EvalError("--host-login runs a pilot only and refuses scored runs: add --pilot N")
        if args.engine == "plugin-eval" and args.pilot is None:
            raise EvalError("scored runs on the plugin-eval engine are refused: its JSON output is not parsed, "
                            "so no mean, interval or run count can be reported. Use the native engine, or --pilot N")
        if env.get("CCGM_HOME") and not Path(env["CCGM_HOME"]).is_absolute():
            raise EvalError(f"CCGM_HOME must be an absolute path, got {env['CCGM_HOME']!r}")
        if args.prereg_sha and env.get("CCGM_EVAL_TEST") != "1":
            raise EvalError("--prereg-sha is a test-only override and needs CCGM_EVAL_TEST=1")
        cases = load_cases(Path(args.cases))
        arms: dict[str, Path | None] = {}
        for spec in args.arm:
            name, _, path = spec.partition("=")
            if not name or not path or not Path(path).is_dir():
                raise EvalError(f"--arm {spec!r}: expected NAME=EXISTING_DIR")
            arms[name] = Path(path)
        arms = arms or {"base": None}
        if args.prereg_sha:
            prereg, commit = args.prereg_sha, args.commit or "unknown"
        else:
            prereg, commit = resolve_prereg(Path(__file__).resolve().parents[2])
        if not driver.reports_cost and args.assume_cost_per_run is None:
            raise EvalError(f"harness {driver.name} reports no cost: pass --assume-cost-per-run USD so the "
                            "spend cap can hold")
        if args.host_login:
            if not hasattr(driver, "run_host_login"):
                raise EvalError(f"--host-login is not available for harness {driver.name}")
            if not env.get("CCGM_HOME"):
                raise EvalError("--host-login needs CCGM_HOME set to a directory outside ~/.claude")
            real = (Path(env.get("HOME") or Path.home()) / ".claude").resolve()
            chosen = Path(env["CCGM_HOME"]).expanduser().resolve()
            if chosen == real or real in chosen.parents:
                raise EvalError("--host-login must not write under ~/.claude: set CCGM_HOME elsewhere")
        home = Path(env.get("CCGM_HOME") or Path("~/.claude").expanduser())
        run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + f"-{os.getpid()}-{secrets.token_hex(2)}"
        run_dir = home / "evals" / run_id
        (run_dir / "transcripts").mkdir(parents=True)
        cfg = Config(cases, arms, args.runs, args.max_cost_usd, run_dir, args.model, args.timeout, args.seed,
                     prereg, commit, driver.name, args.assume_cost_per_run)
        if args.host_login:
            return run_host_login_pilot(cfg, driver, env, args.pilot, out)
        if args.engine == "plugin-eval":
            return run_plugin_eval_pilot(cfg, driver, env, args, exec_fn or (lambda cmd: subprocess.run(
                cmd, stdin=subprocess.DEVNULL).returncode), out)
        if args.pilot is not None:
            return run_pilot(cfg, driver, env, args.pilot, out)
        return run_scored(cfg, driver, env, out, Path(args.results) if args.results else None)
    except EvalError as exc:
        print(f"error: {exc}", file=out)
        return 1


if __name__ == "__main__":
    sys.exit(main())
