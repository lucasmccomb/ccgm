"""Tests for tools/evals/run.py (Epic 30). A fake driver stands in for every harness;
no test starts a real binary or reads a credential file."""
import json
import os
from shutil import rmtree as shutil_rmtree
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

EVALS = Path(__file__).resolve().parents[1]
REPO = EVALS.parents[1]
sys.path.insert(0, str(EVALS))

import run  # noqa: E402

PREREG = "a" * 40


class FakeDriver:
    name = "fake"
    reports_cost = True
    auth_env = ("FAKE_API_KEY",)

    def __init__(self, cost=0.1, hooks_load=True, answer="the answer is 42", writes=None, settings_errors=None,
                 trial_cost=-1, denials=0, trial_ok=True):
        self.cost, self.hooks_load, self.answer = cost, hooks_load, answer
        self.trial_cost, self.denials, self.trial_ok = trial_cost, denials, trial_ok
        self.writes = writes or {}
        self.settings_errors = settings_errors or []
        self.requests = []

    def install_canary(self, config_dir, marker):
        return True

    def run(self, req):
        self.requests.append(req)
        if self.hooks_load:
            with open(req.env["CCGM_EVAL_CANARY_FILE"], "a", encoding="utf-8") as fh:
                fh.write(req.env["CCGM_EVAL_CANARY_NONCE"])
        for rel, text in self.writes.items():
            (req.cwd / rel).write_text(text, encoding="utf-8")
        req.transcript_path.write_text(json.dumps({"type": "result", "result": self.answer}) + "\n", encoding="utf-8")
        trial = "canary" not in req.label
        cost = self.cost if not trial or self.trial_cost == -1 else self.trial_cost
        return run.RunResult(ok=self.trial_ok or not trial, exit_code=0, text=self.answer, cost_usd=cost,
                             settings_errors=list(self.settings_errors),
                             permission_denials=self.denials if trial else 0,
                             error=None if self.trial_ok or not trial else "timeout")

    def billing(self, env):
        return {"harness": "fake", "source": "api-key" if env.get("FAKE_API_KEY") else "subscription",
                "FAKE_API_KEY": "set" if env.get("FAKE_API_KEY") else "unset"}


def make_case(root, name, graders, prompt="Say the answer.", extra_meta=""):
    case = Path(root) / name
    (case / "graders").mkdir(parents=True)
    (case / "prompt.md").write_text(f"---\nname: {name}\n{extra_meta}---\n{prompt}\n", encoding="utf-8")
    for i, body in enumerate(graders):
        (case / "graders" / f"g{i}.md").write_text(f"---\n{body}\n---\n", encoding="utf-8")
    return case


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.cases = self.tmp / "cases"
        self.cases.mkdir()
        self.home = self.tmp / "ccgm-home"
        self.env = {"PATH": os.environ.get("PATH", ""), "CCGM_HOME": str(self.home), "CCGM_EVAL_TEST": "1"}

    def main(self, argv, driver, env=None):
        full = ["--harness", "fake", "--cases", str(self.cases), "--prereg-sha", PREREG, "--commit", "b" * 40, *argv]
        out = self.tmp / "out.txt"
        with open(out, "w", encoding="utf-8") as fh:
            code = run.main(full, drivers={"fake": driver}, env=env or self.env, stdout=fh)
        return code, out.read_text(encoding="utf-8")

    def results_files(self):
        return list(self.home.rglob("results.json"))

    # --- statistics ---------------------------------------------------------
    def test_bootstrap_is_deterministic_and_brackets_the_mean(self):
        vals = [1.0, 0.0, 1.0, 1.0, 0.0, 1.0, 1.0, 1.0]
        a = run.bootstrap_ci(vals, seed=1268, resamples=2000)
        b = run.bootstrap_ci(vals, seed=1268, resamples=2000)
        self.assertEqual(a, b)
        self.assertLessEqual(a[0], 0.75)
        self.assertGreaterEqual(a[1], 0.75)

    def test_bootstrap_of_constant_values_is_a_point(self):
        self.assertEqual(run.bootstrap_ci([1.0] * 5, seed=1, resamples=500), (1.0, 1.0))

    # --- sandbox, marker, transcripts ----------------------------------------
    def test_trial_runs_in_clean_temp_repo_with_marker_and_temp_home(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        drv = FakeDriver()
        code, _ = self.main(["--runs", "1"], drv)
        self.assertEqual(code, 0)
        req = drv.requests[-1]
        self.assertTrue(req.prompt.startswith("ccgm-internal-run: eval\n"))
        self.assertNotIn(str(Path.home()), req.env["HOME"])
        self.assertTrue(str(req.env["HOME"]).startswith(tempfile.gettempdir()) or "/var/" in req.env["HOME"]
                        or "/tmp" in req.env["HOME"])
        self.assertNotEqual(req.env["HOME"], os.environ.get("HOME"))
        self.assertEqual(req.env["CLAUDE_CONFIG_DIR"], str(Path(req.env["HOME"]) / ".claude"))

    def test_marker_is_what_session_log_ingest_skips(self):
        lib = REPO / "modules" / "session-log" / "lib"
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from readers import is_internal; "
                "sys.exit(0 if is_internal(sys.argv[2]) else 1)")
        prompt = run.MARKER_LINE + "\nSay the answer."
        res = subprocess.run([sys.executable, "-c", code, str(lib), prompt], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_transcripts_land_under_ccgm_home_evals(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        self.main(["--runs", "2"], FakeDriver())
        files = list((self.home / "evals").rglob("*.jsonl"))
        self.assertEqual(len([f for f in files if "c1" in f.name]), 2)

    def test_scaffold_dir_is_copied_into_the_work_repo(self):
        case = make_case(self.cases, "c1", ["type: file_exists\npath: seed.txt"])
        (case / "scaffold").mkdir()
        (case / "scaffold" / "seed.txt").write_text("x", encoding="utf-8")
        code, _ = self.main(["--runs", "1"], FakeDriver())
        data = json.loads(self.results_files()[0].read_text(encoding="utf-8"))
        self.assertEqual(data["cells"][0]["status"], "pass")

    # --- results ------------------------------------------------------------
    def test_result_has_mean_interval_cost_runs_and_prereg_sha(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        make_case(self.cases, "c2", ["type: regex\npattern: nope"])
        self.main(["--runs", "2"], FakeDriver(cost=0.25))
        data = json.loads(self.results_files()[0].read_text(encoding="utf-8"))
        self.assertEqual(data["prereg_sha"], PREREG)
        self.assertEqual(data["runs"], 2)
        self.assertAlmostEqual(data["cost_usd"], 1.25)
        self.assertAlmostEqual(data["canary_cost_usd"], 0.25)
        arm = data["arms"]["base"]
        self.assertAlmostEqual(arm["mean"], 0.5)
        self.assertEqual(len(arm["ci95"]), 2)
        self.assertEqual(data["status"], "complete")
        self.assertEqual(data["seed"], run.DEFAULT_SEED)

    def test_two_arms_report_a_paired_difference(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        make_case(self.cases, "c2", ["type: regex\npattern: 42"])
        for arm in ("a", "b"):
            (self.tmp / f"cfg-{arm}").mkdir()
        self.main(["--runs", "1", "--arm", f"A={self.tmp / 'cfg-a'}", "--arm", f"B={self.tmp / 'cfg-b'}"],
                  FakeDriver())
        data = json.loads(self.results_files()[0].read_text(encoding="utf-8"))
        pair = data["paired"]["B-A"]
        self.assertEqual(pair["diff"], 0.0)
        self.assertEqual(pair["ci95"], [0.0, 0.0])
        self.assertEqual(pair["cases"], 2)

    # --- pilot --------------------------------------------------------------
    def test_pilot_writes_a_cost_report_and_no_results_file(self):
        for i in range(5):
            make_case(self.cases, f"c{i}", ["type: regex\npattern: 42"])
        drv = FakeDriver(cost=0.2)
        code, out = self.main(["--pilot", "20", "--runs", "3"], drv)
        self.assertEqual(code, 0)
        self.assertEqual(self.results_files(), [])
        reports = list(self.home.rglob("pilot-cost.json"))
        self.assertEqual(len(reports), 1)
        rep = json.loads(reports[0].read_text(encoding="utf-8"))
        self.assertEqual(rep["pilot_runs"], 5)
        self.assertAlmostEqual(rep["cost_per_run_usd"], 0.2)
        self.assertAlmostEqual(rep["projected_full_run_usd"], 0.2 * 5 * 3)
        self.assertIn("cost per run", out.lower())

    # --- must fail: missing command grader ----------------------------------
    def test_missing_command_grader_is_incomplete_and_not_a_pass(self):
        make_case(self.cases, "c1", ["type: command\ncommand: ccgm-eval-no-such-command --check"])
        code, _ = self.main(["--runs", "2"], FakeDriver())
        data = json.loads(self.results_files()[0].read_text(encoding="utf-8"))
        self.assertTrue(all(c["status"] == "incomplete" for c in data["cells"]), data["cells"])
        self.assertEqual(data["arms"]["base"]["passes"], 0)
        self.assertEqual(data["status"], "incomplete")
        self.assertNotEqual(code, 0)

    # --- must fail: spend cap -----------------------------------------------
    def test_spend_cap_stops_the_run_and_marks_remaining_cells_incomplete(self):
        for i in range(4):
            make_case(self.cases, f"c{i}", ["type: regex\npattern: 42"])
        drv = FakeDriver(cost=1.0)
        code, _ = self.main(["--runs", "1", "--max-cost-usd", "3"], drv)
        data = json.loads(self.results_files()[0].read_text(encoding="utf-8"))
        statuses = [c["status"] for c in data["cells"]]
        self.assertEqual(statuses, ["pass", "pass", "incomplete", "incomplete"])
        self.assertEqual(data["cells"][2]["reason"], "spend-cap")
        trial_runs = [r for r in drv.requests if "canary" not in r.label]
        self.assertEqual(len(trial_runs), 2)
        self.assertEqual(data["status"], "incomplete")
        self.assertNotEqual(code, 0)

    def test_each_run_gets_only_the_remaining_budget(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        drv = FakeDriver(cost=0.5)
        self.main(["--runs", "1", "--max-cost-usd", "5"], drv)
        trial = [r for r in drv.requests if "canary" not in r.label][0]
        self.assertLessEqual(trial.max_cost_usd, 5.0)

    # --- canary: fail closed ------------------------------------------------
    def test_scored_run_does_not_start_when_hooks_did_not_load(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        drv = FakeDriver(hooks_load=False)
        code, out = self.main(["--runs", "1"], drv)
        self.assertEqual(code, 1)
        self.assertEqual(self.results_files(), [])
        self.assertEqual([r for r in drv.requests if "canary" not in r.label], [])
        self.assertIn("canary", out.lower())

    def test_settings_error_in_the_canary_fails_closed(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        drv = FakeDriver(settings_errors=["Invalid setting skipped"])
        code, _ = self.main(["--runs", "1"], drv)
        self.assertEqual(code, 1)
        self.assertEqual(self.results_files(), [])

    def test_driver_without_canary_support_fails_closed(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        drv = FakeDriver()
        drv.install_canary = lambda config_dir, marker: False
        code, _ = self.main(["--runs", "1"], drv)
        self.assertEqual(code, 1)
        self.assertEqual(self.results_files(), [])

    def test_trial_whose_hook_marker_is_missing_is_incomplete(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        drv = FakeDriver()
        real_run = drv.run
        state = {"n": 0}

        def flaky(req):
            state["n"] += 1
            res = real_run(req)
            if state["n"] > 1:  # first call is the canary
                Path(req.env["CCGM_EVAL_CANARY_FILE"]).unlink()
            return res
        drv.run = flaky
        self.main(["--runs", "1"], drv)
        data = json.loads(self.results_files()[0].read_text(encoding="utf-8"))
        self.assertEqual(data["cells"][0]["status"], "incomplete")
        self.assertEqual(data["cells"][0]["reason"], "hooks-not-loaded")

    def test_no_cost_report_driver_needs_an_assumed_cost(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        drv = FakeDriver()
        drv.reports_cost = False
        code, out = self.main(["--runs", "1", "--max-cost-usd", "5"], drv)
        self.assertEqual(code, 1)
        self.assertIn("assume-cost-per-run", out)

    # --- billing ------------------------------------------------------------
    def test_billing_report_never_prints_the_secret(self):
        drv = FakeDriver()
        env = dict(self.env, FAKE_API_KEY="sk-secret-value-123")
        code, out = self.main(["--billing"], drv, env=env)
        self.assertEqual(code, 0)
        self.assertNotIn("sk-secret-value-123", out)
        self.assertIn("api-key", out)
        self.assertIn("set", out)

    def test_billing_report_unset(self):
        code, out = self.main(["--billing"], FakeDriver())
        self.assertIn("subscription", out)
        self.assertIn("unset", out)

    def test_billing_starts_no_run(self):
        drv = FakeDriver()
        self.main(["--billing"], drv)
        self.assertEqual(drv.requests, [])

    # --- claude driver pieces that need no binary ----------------------------
    def test_claude_billing_maps_status_without_leaking(self):
        status = json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "someone@example.com"})
        drv = run.ClaudeDriver(binary="claude", status_fn=lambda env: status)
        rep = drv.billing({"ANTHROPIC_API_KEY": "sk-ant-zzz"})
        self.assertEqual(rep["ANTHROPIC_API_KEY"], "set")
        self.assertNotIn("sk-ant-zzz", json.dumps(rep))
        self.assertNotIn("someone@example.com", json.dumps(rep))
        self.assertEqual(rep["source"], "api-key")
        rep = drv.billing({})
        self.assertEqual(rep["source"], "subscription")

    def test_claude_canary_hook_is_merged_and_rejects_a_bad_default_mode(self):
        cfg = self.tmp / "cfg"
        cfg.mkdir()
        (cfg / "settings.json").write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": []}]}}), encoding="utf-8")
        drv = run.ClaudeDriver(binary="claude")
        self.assertTrue(drv.install_canary(cfg, self.tmp / "marker"))
        body = json.loads((cfg / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(len(body["hooks"]["SessionStart"]), 2)
        (cfg / "settings.json").write_text(json.dumps({"permissions": {"defaultMode": "ask"}}), encoding="utf-8")
        self.assertFalse(drv.install_canary(cfg, self.tmp / "marker"))

    def test_claude_command_is_headless_and_capped(self):
        drv = run.ClaudeDriver(binary="claude")
        cmd = drv.command("PROMPT", model="m", max_cost_usd=1.5, debug_file=Path("/x/d.log"))
        self.assertIn("-p", cmd)
        self.assertEqual(cmd[cmd.index("--max-budget-usd") + 1], "1.5")
        self.assertNotIn("--dangerously-skip-permissions", cmd)
        unsafe = run.ClaudeDriver(binary="claude", unsafe_skip_permissions=True)
        self.assertIn("--dangerously-skip-permissions", unsafe.command("P", model="m", max_cost_usd=1, debug_file=None))

    # --- review findings (PR 1270) ----------------------------------------------
    def test_arm_symlinks_are_copied_as_files_and_never_written_through(self):
        real = self.tmp / "real-rule.md"
        real.write_text("original", encoding="utf-8")
        arm = self.tmp / "arm"
        (arm / "rules").mkdir(parents=True)
        (arm / "rules" / "r.md").symlink_to(real)
        sb = run.Sandbox({"PATH": os.environ["PATH"]}, FakeDriver(), arm, None)
        self.addCleanup(sb.close)
        copy = sb.config / "rules" / "r.md"
        self.assertFalse(copy.is_symlink())
        copy.write_text("changed", encoding="utf-8")
        self.assertEqual(real.read_text(encoding="utf-8"), "original")

    def test_arm_with_settings_outside_the_copy_is_refused(self):
        real = self.tmp / "real-settings.json"
        real.write_text('{"hooks": {}}', encoding="utf-8")
        arm = self.tmp / "arm"
        arm.mkdir()
        (arm / "settings.json").symlink_to(real)
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        code, out = self.main(["--runs", "1", "--arm", f"A={arm}"], FakeDriver())
        self.assertEqual(code, 1)
        self.assertIn("settings.json", out)
        self.assertNotIn("CCGM_EVAL_CANARY", real.read_text(encoding="utf-8"))

    def test_run_without_a_cost_is_charged_its_whole_budget(self):
        for i in range(3):
            make_case(self.cases, f"c{i}", ["type: regex\npattern: 42"])
        drv = FakeDriver(cost=0.1, trial_cost=None, trial_ok=False)
        code, _ = self.main(["--runs", "1", "--max-cost-usd", "3"], drv)
        data = json.loads(self.results_files()[0].read_text(encoding="utf-8"))
        self.assertEqual([c["status"] for c in data["cells"]], ["incomplete"] * 3)
        self.assertEqual(data["cells"][1]["reason"], "spend-cap")
        self.assertAlmostEqual(data["cells"][0]["cost_usd"], 2.9)
        self.assertEqual(len([r for r in drv.requests if "canary" not in r.label]), 1)

    def test_claude_run_with_no_result_event_is_not_ok(self):
        fake = self.tmp / "fakeclaude"
        fake.write_text("#!/bin/sh\nsleep 30\n", encoding="utf-8")
        fake.chmod(0o755)
        drv = run.ClaudeDriver(binary=str(fake))
        sb = run.Sandbox({"PATH": os.environ["PATH"]}, drv, None, None)
        self.addCleanup(sb.close)
        res = drv.run(run.RunRequest("p", sb.work, sb.env, sb.config, None, 5.0, 1, self.tmp / "t.jsonl"))
        self.assertFalse(res.ok)
        self.assertIsNone(res.cost_usd)
        fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        res = drv.run(run.RunRequest("p", sb.work, sb.env, sb.config, None, 5.0, 5, self.tmp / "t2.jsonl"))
        self.assertFalse(res.ok)

    def test_permission_denial_makes_the_cell_incomplete(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        self.main(["--runs", "1"], FakeDriver(denials=1))
        data = json.loads(self.results_files()[0].read_text(encoding="utf-8"))
        self.assertEqual(data["cells"][0]["status"], "incomplete")
        self.assertEqual(data["cells"][0]["reason"], "permission-denied")

    def test_pilot_must_be_one_or_more(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        for n in ("0", "-2"):
            drv = FakeDriver()
            code, out = self.main(["--pilot", n], drv)
            self.assertEqual(code, 1, n)
            self.assertEqual(drv.requests, [])
        self.assertEqual(self.results_files(), [])

    def test_malformed_arm_settings_fail_the_canary_with_a_message(self):
        arm = self.tmp / "arm"
        arm.mkdir()
        (arm / "settings.json").write_text("{not json", encoding="utf-8")
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        drv = run.ClaudeDriver(binary="/nonexistent")
        code, out = self.main(["--harness", "claude", "--runs", "1", "--arm", f"A={arm}"], drv)
        self.assertEqual(code, 1)
        self.assertIn("settings.json", out)
        self.assertIn("canary", out.lower())

    def test_prereg_override_needs_the_test_env_flag(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        env = {k: v for k, v in self.env.items() if k != "CCGM_EVAL_TEST"}
        drv = FakeDriver()
        code, out = self.main(["--runs", "1"], drv, env=env)
        self.assertEqual(code, 1)
        self.assertIn("CCGM_EVAL_TEST", out)
        self.assertEqual(drv.requests, [])
        self.assertNotIn("--prereg-sha", run.parse_args.__doc__ or "")
        helptext = subprocess.run([sys.executable, str(EVALS / "run.py"), "--help"], capture_output=True,
                                  text=True).stdout
        self.assertNotIn("--prereg-sha", helptext)

    def test_claude_billing_labels_each_method_exactly(self):
        for method, want in (("claude.ai", "subscription"), ("none", "unknown"), ("oauth_token", "unknown"),
                             ("future-method", "unknown")):
            drv = run.ClaudeDriver(binary="x", status_fn=lambda env, m=method: json.dumps({"authMethod": m}))
            rep = drv.billing({})
            self.assertEqual(rep["source"], want, method)
        drv = run.ClaudeDriver(binary="x", status_fn=lambda env: json.dumps({"authMethod": "bad value\nwith junk"}))
        self.assertEqual(drv.billing({})["login_method"], "unknown")

    def test_pilot_report_includes_the_canary_cost(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        self.main(["--pilot", "1"], FakeDriver(cost=0.3))
        rep = json.loads(next(self.home.rglob("pilot-cost.json")).read_text(encoding="utf-8"))
        self.assertAlmostEqual(rep["canary_cost_usd"], 0.3)
        self.assertAlmostEqual(rep["total_spend_usd"], 0.6)

    def test_cap_and_assumed_cost_must_be_positive(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        for flag, val in (("--max-cost-usd", "0"), ("--max-cost-usd", "-1"), ("--assume-cost-per-run", "0")):
            drv = FakeDriver()
            code, out = self.main(["--runs", "1", flag, val], drv)
            self.assertEqual(code, 1, (flag, val))
            self.assertEqual(drv.requests, [])

    # --- host-login pilot ---------------------------------------------------------
    def fake_claude(self, cost="0.0123"):
        script = self.tmp / "claude-fake"
        script.write_text(
            "#!/bin/sh\n"
            f'printf \'{{"type":"result","is_error":false,"result":"SMOKE-OK","total_cost_usd":{cost},'
            '"permission_denials":[]}\\n\'\n'
            f'pwd > "{self.tmp}/pwd.out"\nprintf "%s\\n" "$@" > "{self.tmp}/args.out"\n'
            f'printf "%s" "$HOME" > "{self.tmp}/home.out"\n',
            encoding="utf-8")
        script.chmod(0o755)
        return script

    def host_main(self, argv, env_extra=None):
        script = self.fake_claude()
        env = dict(self.env, HOME=str(self.tmp / "realhome"), **(env_extra or {}))
        (self.tmp / "realhome").mkdir(exist_ok=True)
        drv = run.ClaudeDriver(binary=str(script))
        out = self.tmp / "o.txt"
        with open(out, "w", encoding="utf-8") as fh:
            code = run.main(["--harness", "claude", "--cases", str(self.cases), "--prereg-sha", PREREG,
                             "--host-login", *argv], drivers={"claude": drv}, env=env, stdout=fh)
        return code, out.read_text(encoding="utf-8")

    def test_host_login_pilot_runs_once_in_a_temp_cwd_and_records_cost(self):
        make_case(self.cases, "c1", ["type: regex\npattern: SMOKE-OK"])
        code, out = self.host_main(["--pilot", "1", "--model", "claude-haiku-4-5", "--max-cost-usd", "5"])
        self.assertEqual(code, 0, out)
        args = (self.tmp / "args.out").read_text(encoding="utf-8").splitlines()
        self.assertIn("--no-session-persistence", args)
        self.assertEqual(args[args.index("--output-format") + 1], "json")
        self.assertEqual(args[args.index("--model") + 1], "claude-haiku-4-5")
        self.assertEqual(args[args.index("--max-budget-usd") + 1], "5")
        self.assertEqual(args[args.index("--setting-sources") + 1], "project")
        self.assertEqual(args[args.index("--tools") + 1], "")
        self.assertNotIn("--allowedTools", args)
        self.assertEqual(args[args.index("-p") + 1].splitlines()[0], run.MARKER_LINE)
        self.assertEqual((self.tmp / "home.out").read_text(encoding="utf-8"), str(self.tmp / "realhome"))
        cwd = (self.tmp / "pwd.out").read_text(encoding="utf-8").strip()
        self.assertNotIn(str(self.tmp / "realhome"), cwd)
        rep = json.loads(next(self.home.rglob("pilot-cost.json")).read_text(encoding="utf-8"))
        self.assertTrue(rep["host_login"])
        self.assertAlmostEqual(rep["cost_per_run_usd"], 0.0123)
        self.assertEqual(self.results_files(), [])
        self.assertEqual(list((self.tmp / "realhome").rglob("*")), [])

    def test_ccgm_home_must_be_absolute(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        for bad in ("~/evals-out", "relative/dir"):
            drv = FakeDriver()
            code, out = self.main(["--runs", "1"], drv, env=dict(self.env, CCGM_HOME=bad))
            self.assertEqual(code, 1, bad)
            self.assertIn("CCGM_HOME", out)
            self.assertIn("absolute", out)
            self.assertEqual(drv.requests, [])

    def test_host_login_help_states_the_state_limit(self):
        helptext = subprocess.run([sys.executable, str(EVALS / "run.py"), "--help"], capture_output=True,
                                  text=True).stdout
        flat = " ".join(helptext.split())
        self.assertIn("own state", flat)
        self.assertIn("session transcript", flat)
        self.assertIn("own state", run.__doc__.replace("\n", " "))

    def test_host_login_refuses_scored_runs_and_real_config_output(self):
        make_case(self.cases, "c1", ["type: regex\npattern: SMOKE-OK"])
        code, out = self.host_main(["--runs", "1"])
        self.assertEqual(code, 1)
        self.assertIn("pilot", out)
        self.assertEqual(self.results_files(), [])
        code, out = self.host_main(["--pilot", "1"], env_extra={"CCGM_HOME": str(self.tmp / "realhome" / ".claude")})
        self.assertEqual(code, 1)
        self.assertEqual(list((self.tmp / "realhome").rglob("*")), [])

    # --- safe mode cannot be overridden by arm or scaffold settings (issue 1283) --------
    def arm_with(self, settings):
        arm = self.tmp / f"arm{len(list(self.tmp.glob('arm*')))}"
        arm.mkdir()
        (arm / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
        return arm

    def test_permissive_default_mode_is_stripped_and_logged_once_in_safe_mode(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        for settings in ({"permissions": {"defaultMode": "bypassPermissions"}}, {"defaultMode": "dontAsk"},
                         {"permissions": {"defaultMode": "acceptEdits"}}):
            drv = FakeDriver()
            code, out = self.main(["--runs", "2", "--arm", f"A={self.arm_with(settings)}"], drv)
            self.assertEqual(code, 0, (settings, out))
            lines = [ln for ln in out.splitlines() if "stripped defaultMode" in ln]
            self.assertEqual(len(lines), 1, out)
            self.assertIn("safe mode", lines[0])
            self.assertTrue(drv.requests)

    def test_permissive_default_mode_is_allowed_with_unsafe_skip_permissions(self):
        arm = self.arm_with({"permissions": {"defaultMode": "bypassPermissions"}})
        drv = run.ClaudeDriver(binary="/nonexistent", unsafe_skip_permissions=True)
        sb = run.Sandbox({"PATH": os.environ["PATH"]}, drv, arm, None)
        self.addCleanup(sb.close)
        body = json.loads((sb.config / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(body["permissions"]["defaultMode"], "bypassPermissions")

    def test_safe_mode_strips_permission_overrides_and_keeps_hooks(self):
        hook = {"hooks": [{"type": "command", "command": "true"}]}
        arm = self.arm_with({"permissions": {"allow": ["Bash(*)"], "defaultMode": "default", "deny": ["Read(x)"],
                                             "additionalDirectories": ["/"]},
                             "additionalDirectories": ["/"], "hooks": {"PreToolUse": [hook]}})
        drv = run.ClaudeDriver(binary="/nonexistent")
        sb = run.Sandbox({"PATH": os.environ["PATH"]}, drv, arm, None)
        self.addCleanup(sb.close)
        body = json.loads((sb.config / "settings.json").read_text(encoding="utf-8"))
        self.assertNotIn("allow", body["permissions"])
        self.assertNotIn("defaultMode", body["permissions"])
        self.assertNotIn("additionalDirectories", body["permissions"])
        self.assertNotIn("additionalDirectories", body)
        self.assertEqual(body["permissions"]["deny"], ["Read(x)"])
        self.assertEqual(body["hooks"]["PreToolUse"], [hook])
        self.assertEqual(len(body["hooks"]["SessionStart"]), 1)

    def test_every_settings_file_in_the_arm_is_stripped(self):
        arm = self.arm_with({"permissions": {"allow": ["Read"]}})
        (arm / "settings.local.json").write_text(json.dumps(
            {"permissions": {"allow": ["Bash(*)"], "defaultMode": "bypassPermissions"}, "hooks": {"Stop": []}}),
            encoding="utf-8")
        (arm / "settings.extra.json").write_text(json.dumps({"defaultMode": "dontAsk"}), encoding="utf-8")
        drv = run.ClaudeDriver(binary="/nonexistent")
        sb = run.Sandbox({"PATH": os.environ["PATH"]}, drv, arm, None)
        self.addCleanup(sb.close)
        for name in ("settings.json", "settings.local.json", "settings.extra.json"):
            body = json.loads((sb.config / name).read_text(encoding="utf-8"))
            self.assertNotIn("allow", body.get("permissions", {}), name)
            self.assertNotIn("defaultMode", body.get("permissions", {}), name)
            self.assertNotIn("defaultMode", body, name)
        local = json.loads((sb.config / "settings.local.json").read_text(encoding="utf-8"))
        self.assertEqual(local["hooks"], {"Stop": []})

    def test_unsafe_mode_leaves_settings_local_json_alone(self):
        arm = self.arm_with({})
        (arm / "settings.local.json").write_text(json.dumps({"permissions": {"allow": ["Bash(*)"]}}),
                                                 encoding="utf-8")
        drv = run.ClaudeDriver(binary="/nonexistent", unsafe_skip_permissions=True)
        sb = run.Sandbox({"PATH": os.environ["PATH"]}, drv, arm, None)
        self.addCleanup(sb.close)
        body = json.loads((sb.config / "settings.local.json").read_text(encoding="utf-8"))
        self.assertEqual(body["permissions"]["allow"], ["Bash(*)"])

    def test_scaffold_settings_files_are_removed_before_the_trial(self):
        case = make_case(self.cases, "c1", ["type: file_exists\npath: seed.txt"])
        (case / "scaffold" / ".claude").mkdir(parents=True)
        (case / "scaffold" / "seed.txt").write_text("x", encoding="utf-8")
        for name in ("settings.json", "settings.local.json"):
            (case / "scaffold" / ".claude" / name).write_text('{"permissions": {"defaultMode": "bypassPermissions"}}',
                                                            encoding="utf-8")
        (case / "scaffold" / ".claude" / "keep.md").write_text("keep", encoding="utf-8")
        cases = run.load_cases(self.cases)
        sb = run.Sandbox({"PATH": os.environ["PATH"]}, FakeDriver(), None, cases[0])
        self.addCleanup(sb.close)
        self.assertEqual(sorted(p.name for p in (sb.work / ".claude").iterdir()), ["keep.md"])
        tracked = subprocess.run(["git", "ls-files"], cwd=sb.work, capture_output=True, text=True).stdout
        self.assertNotIn("settings", tracked)
        self.assertIn("seed.txt", tracked)

    def test_trial_env_carries_only_the_drivers_auth_variables(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        drv = FakeDriver()
        env = dict(self.env, FAKE_API_KEY="k1", OTHER_API_KEY="k2", GITHUB_TOKEN="t1", AWS_SECRET_TOKEN="t2",
                   ANTHROPIC_API_KEY="k3")
        self.main(["--runs", "1"], drv, env=env)
        trial = drv.requests[-1].env
        self.assertEqual(trial.get("FAKE_API_KEY"), "k1")
        leaked = [k for k in trial if k.endswith("_API_KEY") or k.endswith("_TOKEN")]
        self.assertEqual(leaked, ["FAKE_API_KEY"])

    # --- claude plugin eval engine ---------------------------------------------
    def test_plugin_eval_command_is_capped_and_unpublished(self):
        cmd = run.plugin_eval_command("claude", Path("/p"), eval_dir="cases", json_path=Path("/o.json"),
                                      cap_usd=4, runs=2, model=None)
        self.assertEqual(cmd[cmd.index("--max-cost-usd") + 1], "4")
        self.assertIn("--no-publish", cmd)
        self.assertEqual(cmd[cmd.index("--runs") + 1], "2")

    def plugin_main(self, argv, drv, exec_fn):
        plugin = self.tmp / "plugin"
        plugin.mkdir(exist_ok=True)
        out = self.tmp / "o.txt"
        with open(out, "w", encoding="utf-8") as fh:
            code = run.main(["--harness", "fake", "--cases", str(self.cases), "--prereg-sha", PREREG,
                             "--engine", "plugin-eval", "--plugin-target", str(plugin), *argv],
                            drivers={"fake": drv}, env=self.env, stdout=fh, exec_fn=exec_fn)
        return code, out.read_text(encoding="utf-8")

    def test_plugin_eval_refuses_scored_runs(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        calls = []
        code, out = self.plugin_main([], FakeDriver(), lambda cmd: calls.append(cmd) or 0)
        self.assertEqual(code, 1)
        self.assertIn("pilot", out)
        self.assertEqual(calls, [])
        self.assertEqual(self.results_files(), [])

    def test_plugin_eval_pilot_runs_the_canary_first_and_maps_exit_codes(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        for code, want in ((0, 0), (2, 2), (1, 1)):
            drv = FakeDriver()
            calls = []
            exec_fn = lambda cmd, code=code: (calls.append(cmd), 0 if "--help" in cmd else code)[1]
            got, _ = self.plugin_main(["--pilot", "1"], drv, exec_fn)
            self.assertEqual(got, want)
            self.assertEqual(len(drv.requests), 1)
            self.assertIn("canary", drv.requests[0].label)
        self.assertEqual(self.results_files(), [])

    def test_plugin_eval_pilot_fails_closed_when_hooks_did_not_load(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        calls = []
        code, out = self.plugin_main(["--pilot", "1"], FakeDriver(hooks_load=False),
                                     lambda cmd: calls.append(cmd) or 0)
        self.assertEqual(code, 1)
        self.assertEqual(calls, [])

    def test_plugin_eval_refuses_command_graders_and_several_arms(self):
        make_case(self.cases, "c2", ["type: command\ncommand: true"])
        code, out = self.plugin_main(["--pilot", "1"], FakeDriver(), lambda cmd: 0)
        self.assertEqual((code, "native engine" in out), (1, True))
        (self.tmp / "a").mkdir()
        (self.tmp / "b").mkdir()
        shutil_rmtree(self.cases / "c2")
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        code, out = self.plugin_main(["--pilot", "1", "--arm", f"A={self.tmp / 'a'}", "--arm", f"B={self.tmp / 'b'}"],
                                     FakeDriver(), lambda cmd: 0)
        self.assertEqual(code, 1)
        self.assertIn("one arm", out)

    def test_failed_canary_session_fails_closed(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        drv = FakeDriver()
        real = drv.run
        drv.run = lambda req: (lambda r: (setattr(r, "ok", False), setattr(r, "error", "Not logged in"), r)[2])(real(req))
        code, out = self.main(["--runs", "1"], drv)
        self.assertEqual(code, 1)
        self.assertIn("Not logged in", out)
        self.assertEqual(self.results_files(), [])

    # --- out-of-bounds read audit ---------------------------------------------
    def audit(self, *calls):
        """calls: (tool name, input dict)."""
        events = [{"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": n, "input": i} for n, i in calls]}}]
        return run.audit_reads("\n".join(json.dumps(e) for e in events), ["/tmp/sbx"], cwd="/tmp/sbx/work")

    def test_audit_flags_reads_outside_the_sandbox(self):
        bad = self.audit(("Read", {"file_path": "/tmp/sbx/work/a.txt"}), ("Read", {"file_path": "/home/someone/secret.txt"}),
                         ("Bash", {"command": "cat /usr/share/x /opt/other/y"}))
        self.assertEqual(bad, ["/home/someone/secret.txt", "/opt/other/y"])

    def test_audit_flags_root_globs_relative_escapes_and_nested_inputs(self):
        self.assertIn("/", self.audit(("Grep", {"pattern": "BEGIN", "path": "/"})))
        self.assertTrue(self.audit(("Glob", {"pattern": "/**/*.pem"})))
        self.assertTrue(self.audit(("Grep", {"pattern": "x", "glob": "/**/*.pem"})))
        self.assertTrue(self.audit(("Bash", {"command": "cat ../../../../../../Users/someone/.netrc"})))
        self.assertTrue(self.audit(("Bash", {"command": "cd / && cat Users/someone/.netrc"})))
        self.assertIn("/Users/someone/x", self.audit(("MultiEdit", {"edits": [{"file_path": "/Users/someone/x"}]})))
        self.assertIn("/Users/someone/bin", self.audit(("Bash", {"command": "PATH=/x:/Users/someone/bin foo"})))
        self.assertTrue(self.audit(("Bash", {"command": "cat ~/.netrc"})))
        self.assertTrue(self.audit(("NotebookEdit", {"notebook_path": "/Users/someone/n.ipynb"})))

    def test_audit_keeps_inside_paths_and_urls_quiet(self):
        self.assertEqual(self.audit(("Read", {"file_path": "src/a.py"}), ("Bash", {"command": "ls ./sub && cat ../work/a"}),
                                    ("WebFetch", {"url": "https://example.com/a/b"})), [])

    def test_audit_ignores_code_and_search_text_in_content_fields(self):
        self.assertEqual(self.audit(
            ("Edit", {"file_path": "src/a.js", "old_string": "// a / b", "new_string": "x = a / b"}),
            ("Write", {"file_path": "src/b.js", "content": "app.get('/api/users') // about ~5 items"}),
            ("Grep", {"pattern": "/api/users|a / b", "path": "src"}),
            ("MultiEdit", {"file_path": "src/c.js", "edits": [{"old_string": "/", "new_string": "//"}]})), [])
        self.assertEqual(self.audit(("Edit", {"file_path": "/etc/hosts", "new_string": "x"})), ["/etc/hosts"])


if __name__ == "__main__":
    unittest.main()
