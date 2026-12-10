"""Tests for tools/evals/run.py (Epic 30). A fake driver stands in for every harness;
no test starts a real binary or reads a credential file."""
import json
import os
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

    def __init__(self, cost=0.1, hooks_load=True, answer="the answer is 42", writes=None, settings_errors=None):
        self.cost, self.hooks_load, self.answer = cost, hooks_load, answer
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
        return run.RunResult(ok=True, exit_code=0, text=self.answer, cost_usd=self.cost,
                             settings_errors=list(self.settings_errors))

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
        self.env = {"PATH": os.environ.get("PATH", ""), "CCGM_HOME": str(self.home)}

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

    # --- claude plugin eval engine ---------------------------------------------
    def test_plugin_eval_command_is_capped_and_unpublished(self):
        cmd = run.plugin_eval_command("claude", Path("/p"), eval_dir="cases", json_path=Path("/o.json"),
                                      cap_usd=4, runs=2, model=None)
        self.assertEqual(cmd[cmd.index("--max-cost-usd") + 1], "4")
        self.assertIn("--no-publish", cmd)
        self.assertEqual(cmd[cmd.index("--runs") + 1], "2")

    def test_plugin_eval_engine_maps_exit_codes_and_refuses_command_graders(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        plugin = self.tmp / "plugin"
        plugin.mkdir()
        calls = []
        for code, want in ((0, 0), (2, 2), (1, 1)):
            calls.clear()
            exec_fn = lambda cmd, code=code: (calls.append(cmd), 0 if "--help" in cmd else code)[1]
            out = self.tmp / "o.txt"
            with open(out, "w", encoding="utf-8") as fh:
                got = run.main(["--harness", "fake", "--cases", str(self.cases), "--prereg-sha", PREREG,
                                "--engine", "plugin-eval", "--plugin-target", str(plugin)],
                               drivers={"fake": FakeDriver()}, env=self.env, stdout=fh, exec_fn=exec_fn)
            self.assertEqual(got, want)
        make_case(self.cases, "c2", ["type: command\ncommand: true"])
        code, out = self.main(["--engine", "plugin-eval", "--plugin-target", str(plugin)], FakeDriver())
        self.assertEqual(code, 1)
        self.assertIn("native engine", out)

    def test_failed_canary_session_fails_closed(self):
        make_case(self.cases, "c1", ["type: regex\npattern: 42"])
        drv = FakeDriver()
        real = drv.run
        drv.run = lambda req: (lambda r: (setattr(r, "ok", False), setattr(r, "error", "Not logged in"), r)[2])(real(req))
        code, out = self.main(["--runs", "1"], drv)
        self.assertEqual(code, 1)
        self.assertIn("Not logged in", out)
        self.assertEqual(self.results_files(), [])

    # --- out-of-bounds read audit -------------------------------------------
    def test_audit_flags_reads_outside_the_sandbox(self):
        root = "/tmp/sbx"
        events = [
            {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "Read", "input": {"file_path": "/tmp/sbx/work/a.txt"}},
                {"type": "tool_use", "name": "Read", "input": {"file_path": "/home/someone/secret.txt"}},
                {"type": "tool_use", "name": "Bash", "input": {"command": "cat /usr/share/x /opt/other/y"}},
            ]}},
        ]
        text = "\n".join(json.dumps(e) for e in events)
        bad = run.audit_reads(text, [root])
        self.assertEqual(sorted(bad), ["/home/someone/secret.txt", "/opt/other/y"])


if __name__ == "__main__":
    unittest.main()
