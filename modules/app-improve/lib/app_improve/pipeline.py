"""Run app-improve jobs end to end: intake, the worker, one job's pipeline, undo.

Intake validates a request and applies the hourly and daily limits. A worker
thread starts queued jobs while fewer than `maxConcurrent` (registry) run,
never two of one app at once. Each job:

  setup:    record base sha and branch, read config at that sha (D6), create
            the worktree (D11), copy env files, run worktreeSetup sandboxed,
            write the screenshot into the job's attachments folder
  running:  the agent, with the budget left on the job (D13)
  checking: sandboxed checks; on red, one more agent run with the output
  landing:  the daemon commits, computes risk, lands (D8, D10), then pushes
            the branch and opens an issue and a draft PR (D12)
  landed | failed | interrupted

Every state change is an event on the job's stream. The worktree is removed
at the end whatever happened; the branch is kept.
"""

from __future__ import annotations

import base64
import binascii
import os
import re
import shutil
import threading
import time

from . import checks, config, gitutil, github, land, prompt, queue, recovery, registry, risk, runner, settings, undo
from .redact import mask_query, redact

TEXT_MAX_BYTES = 8 * 1024
FIELD_CAPS = {
    "route": prompt.SHORT_CAP_BYTES,
    "selector": prompt.SHORT_CAP_BYTES,
    "buildSha": prompt.SHORT_CAP_BYTES,
    "domSubtree": prompt.DOM_CAP_BYTES,
    "consoleErrors": prompt.CONSOLE_CAP_BYTES,
}
SCREENSHOT_MAX_BYTES = 5 * 1024 * 1024
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
REQUEST_KEYS = {"appId", "text", "screenshotPngBase64", *FIELD_CAPS}
MAX_ATTEMPTS = 2
REASON_CAP = 1000
JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")
GITHUB_REMOTE_RE = re.compile(
    r"^(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
    r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$")
NOT_GITHUB = "origin is not a GitHub repository (expected an https or ssh github.com URL)"
DAILY_CAP_REACHED = "daily spend cap reached"
UNDO_PR_COMMENT = "Reverted locally by app-improve undo."
MIN_BUDGET_USD = 0.01  # spawn_argv rounds the budget down to whole cents
STATE_MESSAGES = {
    "queued": "Queued",
    "setup": "Preparing a worktree",
    "running": "Agent is working",
    "checking": "Running checks",
    "landing": "Landing the change",
    "landed": "Landed",
    "failed": "Failed",
    "interrupted": "Interrupted",
}


class IntakeError(ValueError):
    """A rejected request; `status` is the HTTP status the server returns."""

    status = 400


class UnknownApp(IntakeError):
    status = 404


class RateLimited(IntakeError):
    status = 429


class UndoRefused(RuntimeError):
    """Undo is not possible now (HTTP 409)."""


class _JobFailed(Exception):
    pass


class _Cancelled(Exception):
    """The daemon is stopping or the job was already ended elsewhere."""


# --- intake ------------------------------------------------------------------

def _optional_str(body, key, cap):
    value = body.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise IntakeError(f"'{key}' must be a string")
    if len(value.encode("utf-8")) > cap:
        raise IntakeError(f"'{key}' is longer than {cap} bytes")
    return value


def decode_screenshot(value):
    """Base64 PNG -> bytes; at most 5 MiB decoded and PNG magic bytes required."""
    if not isinstance(value, str):
        raise IntakeError("'screenshotPngBase64' must be a base64 string")
    if len(value) > (SCREENSHOT_MAX_BYTES * 4) // 3 + 4:
        raise IntakeError(f"screenshot is larger than {SCREENSHOT_MAX_BYTES} bytes")
    try:
        data = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise IntakeError("'screenshotPngBase64' is not valid base64") from None
    if len(data) > SCREENSHOT_MAX_BYTES:
        raise IntakeError(f"screenshot is larger than {SCREENSHOT_MAX_BYTES} bytes")
    if not data.startswith(PNG_MAGIC):
        raise IntakeError("screenshot is not a PNG")
    return data


def validate_request(body):
    """Return (app_id, request to store, screenshot bytes or None) or raise IntakeError."""
    if not isinstance(body, dict):
        raise IntakeError("request body must be a JSON object")
    unknown = sorted(set(body) - REQUEST_KEYS)
    if unknown:
        raise IntakeError(f"unknown field '{unknown[0]}'")
    app_id = body.get("appId")
    if not isinstance(app_id, str) or not config.ID_RE.match(app_id):
        raise IntakeError("'appId' must be a registered app id")
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise IntakeError("'text' is required")
    if len(text.encode("utf-8")) > TEXT_MAX_BYTES:
        raise IntakeError(f"'text' is longer than {TEXT_MAX_BYTES} bytes")
    request = {"text": text}
    for key, cap in FIELD_CAPS.items():
        value = _optional_str(body, key, cap)
        if value:
            request[key] = value
    if "route" in request:
        # An older widget sends the raw query; keep only the names.
        request["route"] = mask_query(request["route"])
    shot = None
    if body.get("screenshotPngBase64") is not None:
        shot = decode_screenshot(body["screenshotPngBase64"])
    request["screenshot"] = shot is not None
    return app_id, request, shot


def github_slug(repo):
    """`owner/name` from the checkout's configured origin URL (https or ssh)
    when it is GitHub, else None. The raw config value is read, so an
    `insteadOf` rewrite does not change which repo URLs must belong to."""
    proc = gitutil.run(repo, "config", "--get", "remote.origin.url", check=False)
    m = GITHUB_REMOTE_RE.search(proc.stdout.strip()) if proc.returncode == 0 else None
    return m.group(1) if m else None


def _github(repo, gh_bin):
    slug = github_slug(repo)
    if slug is None:
        raise github.GitHubError(NOT_GITHUB)
    return github.GitHub(repo, expected_repo=slug, gh_bin=gh_bin)


def public_record(job):
    """The job as the API shows it: no worktree, gitdir or other local paths."""
    req = job["request"]
    return {
        "id": job["id"],
        "appId": job["app_id"],
        "state": job["state"],
        "text": redact(req.get("text", ""), limit=None),
        "route": req.get("route"),
        "landMode": job["land_mode"],
        "landReason": job["land_reason"],
        "branch": job["branch"],
        "issueUrl": job["issue_url"],
        "prUrl": job["pr_url"],
        "error": job["error"],
        "costUsd": job["cost_usd"],
        "attempts": job["attempts"],
        "undoStatus": job["undo_status"],
        "undoReason": job["undo_reason"],
        "createdAt": job["created_at"],
        "updatedAt": job["updated_at"],
        "finishedAt": job["finished_at"],
    }


# --- events ------------------------------------------------------------------

class EventBus:
    """Per-job event lists with a condition for live readers (SSE)."""

    def __init__(self):
        self._cond = threading.Condition()
        self._events = {}
        self._seq = 0
        self.closed = False

    def emit(self, job_id, event):
        with self._cond:
            self._seq += 1
            ev = {"seq": self._seq, "jobId": job_id, "at": time.time(), **event}
            self._events.setdefault(job_id, []).append(ev)
            self._cond.notify_all()
            return ev

    def since(self, job_id, after_seq, timeout):
        """Events with seq > after_seq; waits up to `timeout` for the first one."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                evs = [e for e in self._events.get(job_id, ()) if e["seq"] > after_seq]
                remaining = deadline - time.monotonic()
                if evs or self.closed or remaining <= 0:
                    return evs
                self._cond.wait(remaining)

    def close(self):
        with self._cond:
            self.closed = True
            self._cond.notify_all()


# --- pipeline ----------------------------------------------------------------

class Pipeline:
    def __init__(self, store, *, claude_bin, gh_bin, home=None, hourly_limit=queue.DEFAULT_HOURLY_LIMIT,
                 agent_timeout=runner.DEFAULT_TIMEOUT_S, check_timeout=checks.DEFAULT_TIMEOUT_S,
                 kill_grace=runner.DEFAULT_KILL_GRACE_S, log=None):
        self.store = store
        self.claude_bin = claude_bin
        self.gh_bin = gh_bin
        self.home = str(home or os.path.expanduser("~"))
        self.hourly_limit = hourly_limit
        self.agent_timeout = agent_timeout
        self.check_timeout = check_timeout
        self.kill_grace = kill_grace
        self.log = log or (lambda line: None)
        self.bus = EventBus()
        self._wake = threading.Condition()  # guards intake, scheduling and undo starts
        self._running = {}  # job id -> (app id, thread)
        self._screenshots = {}  # job id -> PNG bytes, until the job writes them
        self._stopping = threading.Event()
        self._worker = None

    # --- lifecycle ---

    def recover(self):
        """Run before the worker: unfinished jobs become `interrupted` (recovery.py)
        and an undo cut off by a restart is marked failed."""
        def repo_for(app_id):
            try:
                entry = registry.lookup(app_id)
            except registry.RegistryError:
                return None
            return entry["repo"] if entry else None

        ids = recovery.recover(self.store, repo_for)
        try:
            apps = list(registry.load()["apps"])
        except registry.RegistryError:
            apps = []
        for app_id in apps:
            for job in self.store.landed_after(app_id, 0):
                if job["undo_status"] == "running":
                    self.store.update(job["id"], undo_status="failed", undo_reason="daemon restarted during undo")
        return ids

    def start(self):
        self._worker = threading.Thread(target=self._worker_loop, name="app-improve-worker", daemon=True)
        self._worker.start()

    def stop(self, join_timeout=30.0):
        """Interrupt queued and running jobs, kill their process groups and
        remove their worktrees. A job already landing gets `join_timeout`
        to finish, so a land is not cut in half."""
        self._stopping.set()
        with self._wake:
            running = dict(self._running)
            self._wake.notify_all()
        for job in self.store.non_terminal():
            if job["id"] not in running:
                self._interrupt(job["id"])
        for job_id in running:
            self._interrupt(job_id, spare_landing=True)
        deadline = time.monotonic() + join_timeout
        for job_id, (_app, thread) in running.items():
            thread.join(max(0.0, deadline - time.monotonic()))
            if thread.is_alive():
                self._interrupt(job_id)
                self._remove_worktree(self.store.get(job_id))
        if self._worker:
            self._worker.join(5)
        self.bus.close()

    def _interrupt(self, job_id, spare_landing=False):
        job = self.store.get(job_id)
        if job is None or job["state"] in queue.TERMINAL:
            return
        if spare_landing and job["state"] == "landing":
            return
        try:
            self.store.transition(job_id, "interrupted", error=f"daemon stopped while job was {job['state']}")
        except queue.IllegalTransition:
            return
        self._emit_state(job_id, "interrupted", message=f"daemon stopped while job was {job['state']}")
        if job["pgid"]:
            runner.kill_group(job["pgid"], grace=self.kill_grace)

    # --- intake ---

    def submit(self, body):
        """Validate and queue a request; return the job id or raise IntakeError."""
        app_id, request, shot = validate_request(body)
        try:
            reg = registry.load()
        except registry.RegistryError as exc:
            raise IntakeError(f"registry is invalid: {exc}") from None
        if app_id not in reg["apps"]:
            raise UnknownApp(f"unknown app '{app_id}'")
        with self._wake:
            if self.store.rate_limited(app_id, limit=self.hourly_limit):
                raise RateLimited(f"rate limit: at most {self.hourly_limit} requests per hour for '{app_id}'")
            if self.store.daily_spend() >= reg["dailyCapUsd"]:
                raise RateLimited(f"daily spend cap of ${reg['dailyCapUsd']:.2f} reached")
            job_id = self.store.create(app_id, request)
            if shot is not None:
                self._screenshots[job_id] = shot
            self._emit_state(job_id, "queued")
            self._wake.notify_all()
        return job_id

    def get(self, job_id):
        return self.store.get(job_id) if JOB_ID_RE.match(job_id or "") else None

    # --- events ---

    def _stream_ended(self, job_id):
        job = self.store.get(job_id)
        return job is not None and job["state"] in queue.TERMINAL and job["undo_status"] != "running"

    def _emit_state(self, job_id, state, message=None, **extra):
        ev = {"type": "state", "state": state, "message": message or STATE_MESSAGES.get(state, state), **extra}
        ev["terminal"] = state in queue.TERMINAL and self._stream_ended(job_id)
        return self.bus.emit(job_id, ev)

    def snapshot_event(self, job):
        """Stand-in for a job with no in-memory events (it ended before a restart)."""
        msg = job["error"] or job["undo_reason"] or STATE_MESSAGES.get(job["state"], job["state"])
        return {"seq": 0, "jobId": job["id"], "at": job["updated_at"], "type": "state", "state": job["state"],
                "message": msg, "prUrl": job["pr_url"], "issueUrl": job["issue_url"],
                "undoStatus": job["undo_status"], "terminal": self._stream_ended(job["id"])}

    # --- worker ---

    def _worker_loop(self):
        with self._wake:
            while not self._stopping.is_set():
                try:
                    self._start_eligible()
                except Exception as exc:  # keep the worker alive; the next wake retries
                    self.log(f"worker error: {type(exc).__name__}: {exc}")
                self._wake.wait(timeout=1.0)

    def _start_eligible(self):
        try:
            max_concurrent = registry.load()["maxConcurrent"]
        except registry.RegistryError:
            max_concurrent = registry.DEFAULT_MAX_CONCURRENT
        busy = {app for app, _ in self._running.values()}
        for job in self.store.non_terminal():
            if len(self._running) >= max_concurrent:
                return
            if job["state"] != "queued" or job["id"] in self._running or job["app_id"] in busy:
                continue
            thread = threading.Thread(target=self._job_thread, args=(job["id"],),
                                      name=f"app-improve-job-{job['id'][:8]}", daemon=True)
            self._running[job["id"]] = (job["app_id"], thread)
            busy.add(job["app_id"])
            thread.start()

    def _job_thread(self, job_id):
        try:
            self.run_job(job_id)
        finally:
            with self._wake:
                self._running.pop(job_id, None)
                self._wake.notify_all()

    # --- one job ---

    def _job_dir(self, job_id):
        d = queue.state_dir() / "jobs" / job_id
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(d, 0o700)
        return d

    def _step(self, job_id, state, message=None, **fields):
        if self._stopping.is_set() and state not in queue.TERMINAL:
            raise _Cancelled()
        try:
            self.store.transition(job_id, state, **fields)
        except queue.IllegalTransition:
            raise _Cancelled() from None
        return self._emit_state(job_id, state, message=message)

    def _fail(self, job_id, reason):
        reason = redact(reason, REASON_CAP)
        try:
            self.store.transition(job_id, "failed", error=reason)
        except queue.IllegalTransition:
            return  # already interrupted by a stop
        self._emit_state(job_id, "failed", message=reason)

    def _record_pgid(self, job_id):
        return lambda pgid: self.store.update(job_id, pgid=pgid)

    def _remove_worktree(self, job):
        if not job or not job["worktree"]:
            return
        entry = registry.lookup(job["app_id"]) if job["app_id"] else None
        try:
            repo = entry["repo"] if entry else checks.repo_of_git_dir(job["git_dir"])
            checks.remove_worktree(repo, job["worktree"], pgid=job["pgid"])
        except Exception as exc:  # reported in the log; recovery retries on the next start
            self.log(f"job {job['id']}: could not remove worktree: {type(exc).__name__}: {exc}")

    def run_job(self, job_id):
        job = self.store.get(job_id)
        request = job["request"]
        job_dir = self._job_dir(job_id)
        try:
            self._run(job_id, job, request, job_dir)
        except (_JobFailed, checks.WorktreeTampered, checks.CommitRefused, checks.SandboxError, config.ConfigError) as exc:
            self._fail(job_id, str(exc))
        except _Cancelled:
            pass
        except Exception as exc:
            self._fail(job_id, f"internal error: {type(exc).__name__}: {exc}")
        finally:
            self._screenshots.pop(job_id, None)
            self._remove_worktree(self.store.get(job_id))
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run(self, job_id, job, request, job_dir):
        self._step(job_id, "setup")
        entry = registry.lookup(job["app_id"])
        if entry is None:
            raise _JobFailed(f"app '{job['app_id']}' is no longer registered")
        repo = entry["repo"]
        base_sha, base_branch = land.record_start(repo)
        if base_branch is None:
            raise _JobFailed("the registered checkout is on a detached HEAD; check out a branch")
        if github_slug(repo) is None:
            raise _JobFailed(NOT_GITHUB)
        cfg = config.load_from_ref(repo, base_sha)
        if cfg["id"] != job["app_id"]:
            raise _JobFailed(f"{config.FILENAME} has id '{cfg['id']}', but the app is registered as '{job['app_id']}'")
        self.store.update(job_id, base_sha=base_sha, base_branch=base_branch, land_mode=cfg["land"])

        branch = checks.branch_name(job_id, request["text"])
        if self._stopping.is_set():
            raise _Cancelled()
        wt = checks.create_worktree(repo, job_id, branch, base_sha)
        self.store.update(job_id, worktree=str(wt.path), git_dir=wt.git_dir, git_file=wt.git_file, branch=branch)
        env_files = checks.copy_env_files(repo, wt, cfg["copyEnvFiles"])
        res = checks.run_setup(cfg, wt.path, home=self.home, timeout=self.check_timeout,
                               on_start=self._record_pgid(job_id))
        if not res.ok:
            raise _JobFailed(_command_failure("worktree setup failed", res))

        brief_request = {k: request.get(k) for k in ("text", *FIELD_CAPS)}
        shot = self._screenshots.pop(job_id, None)
        read_dirs = []
        if shot is not None:
            # The agent's file tools reach only the worktree and --add-dir
            # folders, so the screenshot sits alone, away from settings and briefs.
            attach_dir = job_dir / "attachments"
            attach_dir.mkdir(mode=0o700, exist_ok=True)
            shot_path = attach_dir / "screenshot.png"
            _write_private(shot_path, shot)
            brief_request["screenshotPath"] = str(shot_path)
            read_dirs.append(attach_dir)
        claude_md = prompt.read_claude_md(repo, base_sha)
        settings_path = settings.write_settings(job_dir / "settings.json",
                                                settings.build_settings(cfg, wt.path, self.home))

        retry_output = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            self._step(job_id, "running", message="Agent is working" if attempt == 1 else
                       "Checks failed; agent is retrying")
            brief_path = job_dir / f"brief-{attempt}.md"
            _write_private(brief_path, prompt.build_brief(brief_request, claude_md, retry_output).encode())
            budget = self._job_budget(job_id, cfg["budgetUsd"])
            agent = runner.run_agent(self.store, job_id, budget_usd=budget, settings_path=settings_path,
                                     brief_path=brief_path, cwd=wt.path, read_dirs=read_dirs,
                                     claude_bin=self.claude_bin,
                                     timeout=self.agent_timeout, kill_grace=self.kill_grace)
            if self._stopping.is_set():
                raise _Cancelled()
            if not agent.ok:
                raise _JobFailed(f"agent run failed: {agent.reason}")
            self._step(job_id, "checking")
            result = checks.run_checks(cfg, wt.path, home=self.home, timeout=self.check_timeout,
                                       on_start=self._record_pgid(job_id))
            if self._stopping.is_set():
                raise _Cancelled()
            if result.ok:
                break
            if attempt == MAX_ATTEMPTS:
                raise _JobFailed(_command_failure(f"checks failed {MAX_ATTEMPTS} times", result))
            retry_output = result.output

        sha = checks.commit_worktree(wt, request["text"], env_files)
        if sha is None:
            raise _JobFailed("agent made no changes")
        hits = risk.risky_between(repo, base_sha, sha, cfg["riskPaths"])

        self._step(job_id, "landing")
        if cfg["land"] == "dev-tree" and not hits:
            landed = land.land_dev_tree(repo, base_sha, base_branch, sha, branch)
        else:
            reason = None
            if cfg["land"] == "dev-tree":
                reason = "risky paths changed: " + ", ".join(h["path"] for h in hits[:10])
            landed = land.land_pr_review(base_sha, sha, branch, reason=reason)
        fields = {"landed_range": landed.landed_range, "land_mode": landed.mode, "land_reason": landed.reason}
        self.store.update(job_id, **fields)

        gh_error = None
        issue_url = pr_url = None
        try:
            issue_url, pr_url = self._publish(repo, request, branch, base_branch, landed, hits)
        except (github.GitHubError, gitutil.GitError, ValueError) as exc:
            if landed.mode != "dev-tree":
                raise _JobFailed(f"GitHub step failed: {exc}") from None
            gh_error = redact(f"landed in the dev checkout, but the GitHub step failed: {exc}", REASON_CAP)
        self.store.transition(job_id, "landed", issue_url=issue_url, pr_url=pr_url, error=gh_error, **fields)
        self._emit_state(job_id, "landed", message=gh_error or STATE_MESSAGES["landed"], prUrl=pr_url,
                         issueUrl=issue_url, landMode=landed.mode, landReason=landed.reason)

    def _job_budget(self, job_id, budget_usd):
        """The job's total budget for the next attempt: budgetUsd, lowered so
        the attempt cannot spend past the daily cap. Fails the job, without
        spawning, when less than a cent of the cap is left."""
        try:
            cap = registry.load()["dailyCapUsd"]
        except registry.RegistryError:
            cap = registry.DEFAULT_DAILY_CAP_USD
        left_today = cap - self.store.daily_spend()
        if left_today < MIN_BUDGET_USD:
            raise _JobFailed(DAILY_CAP_REACHED)
        spent = self.store.get(job_id)["cost_usd"]
        return min(float(budget_usd), spent + left_today)

    def _publish(self, repo, request, branch, base_branch, landed, hits):
        """Push the branch, open the issue (title, route, build sha only), then
        the draft PR that closes it. Returns (issue_url, pr_url)."""
        gh = _github(repo, self.gh_bin)
        gh.push_branch(branch)
        # The store masked the query at load; redact() catches secret-shaped path tokens.
        issue_body = f"Route: {redact(request.get('route')) or '-'}\nBuild: {request.get('buildSha') or '-'}\n"
        issue_url = gh.create_issue(request["text"], issue_body)
        number = github.URL_RE.match(issue_url).group(3)
        lines = [f"Closes #{number}", "", f"Land mode: {landed.mode}"]
        if landed.mode == "dev-tree":
            lines.append(f"Already fast-forwarded into the local `{base_branch}` checkout. "
                         "This draft PR is the review record; do not auto-merge it.")
        if landed.reason:
            lines.append(f"Not landed in the dev checkout: {landed.reason}")
        if hits:
            lines += ["", "Risk paths:"] + [f"- `{h['path']}` ({h['rule']})" for h in hits[:20]]
        try:
            pr_url = gh.create_draft_pr(branch, base_branch, request["text"], "\n".join(lines) + "\n")
        except (github.GitHubError, gitutil.GitError, ValueError) as exc:
            # D12: no issue may stay open for a change without its PR.
            try:
                gh.close_issue(issue_url, "app-improve could not open the pull request for this "
                                          "request, so the issue is closed.")
            except (github.GitHubError, OSError) as close_exc:
                self.log(f"could not close {issue_url}: {close_exc}")
            raise
        return issue_url, pr_url

    # --- undo ---

    def request_undo(self, job_id):
        """Start an undo in the background, or raise UndoRefused / KeyError."""
        with self._wake:
            job = self.get(job_id)
            if job is None:
                raise KeyError(job_id)
            if job["state"] != "landed":
                raise UndoRefused(f"job is {job['state']}, not landed")
            if job["undo_status"] in ("running", "done"):
                raise UndoRefused(f"undo is already {job['undo_status']}")
            self.store.update(job_id, undo_status="running", undo_reason=None)
            self.bus.emit(job_id, {"type": "undo", "status": "running", "message": "Undoing", "terminal": False})
            thread = threading.Thread(target=self._undo_thread, args=(job_id,), daemon=True,
                                      name=f"app-improve-undo-{job_id[:8]}")
            thread.start()

    def _undo_thread(self, job_id):
        job = self.store.get(job_id)
        try:
            status, reason = self._undo(job)
        except Exception as exc:
            status, reason = "failed", f"undo failed: {type(exc).__name__}: {exc}"
        reason = redact(reason, REASON_CAP) if reason else None
        self.store.update(job_id, undo_status=status, undo_reason=reason)
        self.bus.emit(job_id, {"type": "undo", "status": status, "message": reason or "Undone", "terminal": True})

    def _undo(self, job):
        entry = registry.lookup(job["app_id"])
        if entry is None:
            return "failed", f"app '{job['app_id']}' is no longer registered"
        repo = entry["repo"]
        if job["land_mode"] == "dev-tree":
            later = [j for j in self.store.landed_after(job["app_id"], job["created_at"])
                     if j["land_mode"] == "dev-tree" and j["id"] != job["id"]]
            res = undo.undo_dev_tree(repo, job["landed_range"], job_id=job["id"], later_jobs=later)
            if not res.ok:
                return "failed", res.reason
            if res.land.mode != "dev-tree":
                return "failed", f"the revert was not applied and is on local branch {res.land.branch}: {res.reason}"
            if job["pr_url"]:
                try:
                    _github(repo, self.gh_bin).close_pr(job["pr_url"], comment=UNDO_PR_COMMENT)
                except (github.GitHubError, OSError) as exc:
                    return "done", f"reverted, but the draft PR could not be closed: {exc}"
            return "done", None
        if not job["pr_url"]:
            return "failed", "the job has no PR to close"
        undo.undo_pr_review(_github(repo, self.gh_bin), job["pr_url"], job["branch"])
        return "done", None


def _command_failure(what, result):
    cmd = " ".join(result.failed_command) if result.failed_command else "?"
    detail = "timed out" if result.timed_out else f"exit {result.exit_code}"
    tail = result.output[-600:] if result.output else ""
    return f"{what}: `{cmd}` ({detail})\n{tail}".rstrip()


def _write_private(path, data):
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
