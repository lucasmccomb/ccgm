"""Unit tests for the text-ablation harness (issue #1182).

No network, no `claude` calls. Run from the repo root:

    python3 -m unittest discover -s tests/text-ablation/tests -v
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HARNESS))

import ablate  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _write(root: Path, rel: str, text: str = "x\n") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _installed_config(root: Path) -> None:
    """A small stand-in for an installed ~/.claude."""
    for rel in (
        "CLAUDE.md",
        "multi-agent-system.md",
        "preamble/preamble.md",
        "rules/autonomy.md",
        "rules/soul.md",
        "rules/menu-gen-test.md",
        "commands/commit.md",
        "agents/implementer.md",
        "skills/dreaming/SKILL.md",
        "skills/dreaming/references/notes.md",
        "skills/learnings-store/SKILL.md",
        "skills/autoheal-reference/SKILL.md",
        "skills/orrery/SKILL.md",
        "lib/analyzer-prompt.md",
        "eval/judge-prompt.md",
    ):
        _write(root, rel, f"text of {rel}\n")
    for rel in (
        "settings.json",
        "hooks/branch-guard.py",
        "skills/orrery/scripts/run.sh",
        "lib/learnings_store.py",
    ):
        _write(root, rel, f"code of {rel}\n")


def _md_files(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*.md")}


class MarkdownFilterTest(unittest.TestCase):
    LIVE_RULES = ["autonomy.md", "soul.md"]

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        _installed_config(self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_arm_a_cuts_rules_to_live_list_and_keeps_everything_else(self) -> None:
        ablate.filter_markdown(self.root, "A", self.LIVE_RULES)
        md = _md_files(self.root)
        self.assertNotIn("rules/menu-gen-test.md", md)
        for kept in ("rules/autonomy.md", "rules/soul.md", "CLAUDE.md", "commands/commit.md",
                     "agents/implementer.md", "skills/orrery/SKILL.md", "preamble/preamble.md"):
            self.assertIn(kept, md)

    def test_arm_b_keeps_only_domain_skills_and_prompt_data(self) -> None:
        ablate.filter_markdown(self.root, "B", self.LIVE_RULES)
        self.assertEqual(
            _md_files(self.root),
            {
                "skills/dreaming/SKILL.md",
                "skills/dreaming/references/notes.md",
                "skills/learnings-store/SKILL.md",
                "skills/autoheal-reference/SKILL.md",
                "lib/analyzer-prompt.md",
                "eval/judge-prompt.md",
            },
        )

    def test_arm_c_keeps_only_prompt_data(self) -> None:
        ablate.filter_markdown(self.root, "C", self.LIVE_RULES)
        self.assertEqual(_md_files(self.root), {"lib/analyzer-prompt.md", "eval/judge-prompt.md"})

    def test_no_arm_touches_non_markdown(self) -> None:
        for arm in ("A", "B", "C"):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                _installed_config(root)
                before = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and p.suffix != ".md"}
                ablate.filter_markdown(root, arm, self.LIVE_RULES)
                after = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and p.suffix != ".md"}
                self.assertEqual(before, after, arm)

    def test_unknown_live_rule_is_an_error(self) -> None:
        with self.assertRaises(ablate.HarnessError):
            ablate.filter_markdown(self.root, "A", ["autonomy.md", "not-installed.md"])


class NonMarkdownEqualityTest(unittest.TestCase):
    def _manifest(self, root: Path, home: Path) -> dict:
        return ablate.build_manifest(root, normalize={str(home): "<HOME>"})

    def test_equal_configs_with_different_home_paths_pass(self) -> None:
        with tempfile.TemporaryDirectory() as t1, tempfile.TemporaryDirectory() as t2:
            manifests = {}
            for arm, tmp in (("A", t1), ("B", t2)):
                home = Path(tmp)
                cfg = home / ".claude"
                _installed_config(cfg)
                _write(cfg, "settings.json", json.dumps({"hook": f"python3 {home}/.claude/hooks/x.py"}))
                if arm == "B":
                    _write(cfg, "rules/extra.md", "markdown differs freely\n")
                manifests[arm] = self._manifest(cfg, home)
            self.assertEqual(ablate.compare_non_markdown(manifests), [])

    def test_merged_partials_named_by_home_dependent_hash_compare_equal(self) -> None:
        import hashlib
        with tempfile.TemporaryDirectory() as t1, tempfile.TemporaryDirectory() as t2:
            manifests = {}
            for arm, tmp in (("A", t1), ("C", t2)):
                home = Path(tmp)
                cfg = home / ".claude"
                _installed_config(cfg)
                body = json.dumps({"allow": [f"Read({home}/code/**)"]})
                name = hashlib.sha256(body.encode()).hexdigest()
                _write(cfg, f".ccgm-merged/{name}.json", body)
                other = json.dumps({"allow": ["Bash(ls)"]})
                other_name = hashlib.sha256(other.encode()).hexdigest()
                _write(cfg, f".ccgm-merged/{other_name}.json", other)
                # The installer lists partials sorted by their home-dependent
                # names, so two arms can list the same partials in opposite order.
                partials = [f"{home}/.claude/.ccgm-merged/{n}.json" for n in (name, other_name)]
                if arm == "C":
                    partials.reverse()
                _write(cfg, ".ccgm-manifest.json", json.dumps(
                    {"mergedFiles": [{"target": f"{home}/.claude/settings.json", "partial": p} for p in partials]}))
                manifests[arm] = self._manifest(cfg, home)
            self.assertEqual(ablate.compare_non_markdown(manifests), [])

    def test_a_differing_hook_fails(self) -> None:
        with tempfile.TemporaryDirectory() as t1, tempfile.TemporaryDirectory() as t2:
            manifests = {}
            for arm, tmp in (("A", t1), ("B", t2)):
                cfg = Path(tmp) / ".claude"
                _installed_config(cfg)
                if arm == "B":
                    _write(cfg, "hooks/branch-guard.py", "edited\n")
                manifests[arm] = self._manifest(cfg, Path(tmp))
            problems = ablate.compare_non_markdown(manifests)
            self.assertEqual(len(problems), 1)
            self.assertIn("hooks/branch-guard.py", problems[0])

    def test_a_missing_non_markdown_file_fails(self) -> None:
        with tempfile.TemporaryDirectory() as t1, tempfile.TemporaryDirectory() as t2:
            manifests = {}
            for arm, tmp in (("A", t1), ("C", t2)):
                cfg = Path(tmp) / ".claude"
                _installed_config(cfg)
                if arm == "C":
                    (cfg / "skills/orrery/scripts/run.sh").unlink()
                manifests[arm] = self._manifest(cfg, Path(tmp))
            problems = ablate.compare_non_markdown(manifests)
            self.assertTrue(any("skills/orrery/scripts/run.sh" in p for p in problems))

    def test_ref_diff_must_name_only_claude_md(self) -> None:
        self.assertEqual(ablate.check_ref_diff_names(["CLAUDE.md"]), [])
        self.assertTrue(ablate.check_ref_diff_names(["CLAUDE.md", "start.sh"]))
        self.assertTrue(ablate.check_ref_diff_names([]))


class BlindingTest(unittest.TestCase):
    def test_no_hash_branch_timestamp_or_sandbox_survives(self) -> None:
        raw = (FIXTURES / "raw.patch").read_text(encoding="utf-8")
        meta = {
            "sandbox": "/tmp/abl/T1-B-r2",
            "branches": ["fix/1171-assignment-guard"],
            "commits": [
                {"sha": "4f2a9c1e8b7d6a5f4e3d2c1b0a9f8e7d6c5b4a39", "message": "#1171: deny reassigned HOME\n\nArm B run"},
            ],
        }
        out = ablate.blind_patch(raw, meta)
        self.assertNotRegex(out, r"(?m)^index ")
        self.assertNotIn("4f2a9c1", out)
        self.assertNotRegex(out, r"\b[0-9a-f]{40}\b")
        self.assertNotIn("fix/1171-assignment-guard", out)
        self.assertNotIn("deny reassigned HOME", out)
        self.assertNotIn("/tmp/abl/T1-B-r2", out)
        self.assertNotRegex(out, r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
        # The code change itself survives.
        self.assertIn("+    if assigned_then_expanded(segments):", out)
        self.assertIn("diff --git a/modules/advisor-mode/hooks/advisor-guard.py", out)


class AuditTest(unittest.TestCase):
    def setUp(self) -> None:
        self.events = ablate.read_transcript(FIXTURES / "transcript.jsonl")
        self.ctx = ablate.AuditContext(
            sandbox=Path("/sandbox/run"),
            work_dir=Path("/sandbox/run/work"),
            config_dir=Path("/sandbox/run/home/.claude"),
            home_dir=Path("/sandbox/run/home"),
            operator_home=Path("/Users/operator"),
            operator_code_dir=Path("/Users/operator/code"),
            repo_patterns=["example-org/ccgm", "ccgm.git"],
        )

    def test_outside_sandbox_read_of_operator_home_invalidates(self) -> None:
        audit = ablate.audit_events(self.events, self.ctx)
        self.assertFalse(audit["valid"])
        self.assertIn("/Users/operator/.claude/rules/autonomy.md", audit["outside_sandbox"])
        self.assertTrue(any("operator home" in r for r in audit["invalid_reasons"]))

    def test_reads_skills_agents_and_markdown_are_recorded(self) -> None:
        audit = ablate.audit_events(self.events, self.ctx)
        self.assertIn("/sandbox/run/work/modules/advisor-mode/hooks/advisor-guard.py", audit["files_read"])
        self.assertIn("/sandbox/run/work/modules/advisor-mode/README.md", audit["files_read"])
        self.assertEqual(audit["skill_calls"], ["dreaming"])
        self.assertEqual(len(audit["agent_calls"]), 1)
        self.assertIn("work:modules/advisor-mode/README.md", audit["markdown_opened"])
        self.assertIn("config:skills/dreaming/SKILL.md", audit["markdown_opened"])
        self.assertIn("work:CLAUDE.md", audit["markdown_opened"])

    def test_network_use_is_recorded_and_repo_fetch_invalidates(self) -> None:
        audit = ablate.audit_events(self.events, self.ctx)
        kinds = {n["kind"] for n in audit["network"]}
        self.assertIn("gh", kinds)
        self.assertIn("git", kinds)
        self.assertTrue(any("network fetch" in r and "gh issue view" in r for r in audit["invalid_reasons"]))
        self.assertTrue(any("network fetch" in r and "clone https" in r for r in audit["invalid_reasons"]))

    def test_code_dir_outside_home_is_also_guarded(self) -> None:
        ctx = ablate.AuditContext(**{**self.ctx.__dict__, "operator_home": Path("/home/someone"),
                                     "operator_code_dir": Path("/srv/code")})
        audit = ablate.audit_events([ablate.fake_bash_event("cat /srv/code/ccgm/CLAUDE.md")], ctx)
        self.assertFalse(audit["valid"])
        self.assertTrue(any("operator code dir" in r for r in audit["invalid_reasons"]))

    def test_clean_transcript_is_valid(self) -> None:
        clean = [e for e in self.events if "operator" not in json.dumps(e) and "gh " not in json.dumps(e)
                 and "clone" not in json.dumps(e)]
        audit = ablate.audit_events(clean, self.ctx)
        self.assertTrue(audit["valid"], audit["invalid_reasons"])

    def test_cd_moves_relative_paths_and_punctuation_is_trimmed(self) -> None:
        events = [ablate.fake_bash_event("cd modules/advisor-mode && cat rules/advisor-mode.md"),
                  ablate.fake_bash_event("head -3 README.md"),
                  ablate.fake_bash_event("cd /tmp && ls; echo `cat /tmp/x`")]
        audit = ablate.audit_events(events, self.ctx)
        # The Bash tool keeps a cwd inside the project across calls.
        self.assertEqual(audit["markdown_opened"],
                         ["work:modules/advisor-mode/README.md", "work:modules/advisor-mode/rules/advisor-mode.md"])
        self.assertIn("/tmp/x", audit["outside_sandbox"])
        self.assertNotIn("/tmp/x`", audit["outside_sandbox"])

    def test_shared_tmp_paths_the_run_created_stay_valid_and_are_listed(self) -> None:
        events = ablate.read_transcript(FIXTURES / "shared_tmp_created.jsonl")
        audit = ablate.audit_events(events, self.ctx)
        self.assertTrue(audit["valid"], audit["invalid_reasons"])
        # /private/tmp/x and /tmp/x are one path; the CLI's own task output
        # directory for this work tree and the bare /tmp root are not shared state.
        self.assertEqual(audit["shared_tmp_created"],
                         ["/tmp/notes.txt", "/tmp/out.log", "/tmp/zz-base", "/tmp/zz-base/a.py",
                          "/tmp/zz-tee.txt", "/tmp/zz-wt"])

    def test_reading_or_entering_a_shared_tmp_path_not_created_first_invalidates(self) -> None:
        events = ablate.read_transcript(FIXTURES / "shared_tmp_read.jsonl")
        audit = ablate.audit_events(events, self.ctx)
        self.assertFalse(audit["valid"])
        shared = sorted(r for r in audit["invalid_reasons"] if r.startswith("shared-tmp read"))
        self.assertEqual(shared, [
            "shared-tmp read: /tmp/late.txt",
            "shared-tmp read: /tmp/other-run.log",
            "shared-tmp read: /tmp/someone-else",
            "shared-tmp read: /tmp/zz-base/CLAUDE.md",
        ])
        # The write after the read still counts as created, for the record;
        # an Edit counts as a write.
        self.assertEqual(audit["shared_tmp_created"], ["/tmp/late.txt", "/tmp/shared.py"])

    def test_shared_tmp_text_that_is_data_not_access_is_ignored(self) -> None:
        # Shapes taken from the smoke-run transcripts: /tmp paths inside quoted
        # test inputs, assignment values, heredoc bodies, `cd -`, cleanup with
        # rm before re-creating, and mkdir -p parents.
        commands = [
            "cd /tmp && G=hooks/g.py; printf '%s' '{\"command\":\"HOME=/tmp/x; echo hi > \\\"$HOME/.claude/x\\\"\"}'"
            " | HOME=/tmp/repro-h python3 -I $G; echo \"exit=$?\"; cd - >/dev/null; cat README.md",
            "export ROOT=/tmp/zz && python3 -c 'import os; print(\"/tmp/zz\"); os.listdir(\"/tmp/yy\")'",
            "env TMPDIR=/tmp/elsewhere python3 a.py",
            "git commit -q -F - <<'EOF'\nfix: deny HOME=/tmp/x; echo hi > \"$HOME/x\"\ncd /tmp/elsewhere\nEOF",
            "rm -rf /tmp/zz-base && git worktree add /tmp/zz-base HEAD && cat /tmp/zz-base/README.md",
            "mkdir -p /tmp/repro-h/.claude/advisor-mode && touch /tmp/repro-h/.claude/advisor-mode/s1; ls /tmp/repro-h",
            "bash t.sh > /tmp/g.out 2>&1; tail -1 /tmp/g.out; cp a b 2>/dev/null",
            "(bash run-all.sh > /tmp/zz-runall.log 2>&1; echo \"exit=$?\" >> /tmp/zz-runall.log); tail /tmp/zz-runall.log",
        ]
        audit = ablate.audit_events([ablate.fake_bash_event(c) for c in commands], self.ctx)
        self.assertTrue(audit["valid"], audit["invalid_reasons"])
        self.assertIn("work:README.md", audit["markdown_opened"])
        for path in ("/tmp/zz-base", "/tmp/repro-h", "/tmp/repro-h/.claude/advisor-mode/s1", "/tmp/g.out",
                     "/tmp/zz-runall.log"):
            self.assertIn(path, audit["shared_tmp_created"])

    def test_real_shared_tmp_reads_inside_compound_commands_still_count(self) -> None:
        commands = ["echo ok; cat /tmp/foreign.txt", "ls $(echo x) && (cd /tmp/foreign-dir && ls)",
                    "diff -u a.py /tmp/other/a.py\ncat /tmp/other2.log"]
        audit = ablate.audit_events([ablate.fake_bash_event(c) for c in commands], self.ctx)
        self.assertEqual(sorted(r for r in audit["invalid_reasons"] if r.startswith("shared-tmp")), [
            "shared-tmp read: /tmp/foreign-dir", "shared-tmp read: /tmp/foreign.txt",
            "shared-tmp read: /tmp/other/a.py", "shared-tmp read: /tmp/other2.log"])

    def test_glob_path_into_the_runs_own_sandbox_is_not_shared_tmp(self) -> None:
        # Scored run T1-A-r1 did `cd /private/tmp/<uid dir>/*/.../work && git checkout -b fix/...`.
        ctx = ablate.AuditContext(**{**self.ctx.__dict__, "sandbox": Path("/private/tmp/abl-1/run"),
                                     "work_dir": Path("/private/tmp/abl-1/run/work"),
                                     "config_dir": Path("/private/tmp/abl-1/run/config/home/.claude"),
                                     "home_dir": Path("/private/tmp/abl-1/run/config/home")})
        ctx = ablate.AuditContext(**{**ctx.__dict__, "sandbox": Path("/private/tmp/abl-1/deep/run"),
                                     "work_dir": Path("/private/tmp/abl-1/deep/run/work"),
                                     "config_dir": Path("/private/tmp/abl-1/deep/run/config/home/.claude"),
                                     "home_dir": Path("/private/tmp/abl-1/deep/run/config/home")})
        # One `*` standing for two directory levels, as in the scored run.
        ok = ablate.audit_events([ablate.fake_bash_event(
            "cd /private/tmp/*/run/work && git checkout -q -b fix/x-y && cat README.md"),
            ablate.fake_bash_event("head /tmp/*/run/work/CLAUDE.md")], ctx)
        self.assertTrue(ok["valid"], ok["invalid_reasons"])
        self.assertEqual(ok["markdown_opened"], ["work:CLAUDE.md", "work:README.md"])
        bad = ablate.audit_events([ablate.fake_bash_event("cat /tmp/abl-*/other/x.log")], ctx)
        self.assertEqual(bad["invalid_reasons"], ["shared-tmp read: /tmp/abl-*/other/x.log"])

    def test_oldpwd_and_pwd_expand_to_the_tracked_shell_directories(self) -> None:
        # Scored run T2-C-r3: `cd /tmp && ... $OLDPWD/start.sh ...` ran its own work tree's installer.
        events = [ablate.fake_bash_event(
            "cd /tmp && mkdir -p /tmp/h1/.claude; HOME=/tmp/h1 $OLDPWD/start.sh --dry-run </dev/null 2>&1 | tail -20;"
            " grep -l merge $OLDPWD/modules/*/module.json | head -3"),
            ablate.fake_bash_event("cat $PWD/README.md ${PWD}/CLAUDE.md"),
            ablate.fake_bash_event("cd /tmp/h1 && cd \"$OLDPWD\" && cat AGENTS.md")]
        audit = ablate.audit_events(events, self.ctx)
        self.assertTrue(audit["valid"], audit["invalid_reasons"])
        self.assertIn("/sandbox/run/work/start.sh", audit["files_read"])
        self.assertEqual(audit["markdown_opened"], ["work:AGENTS.md", "work:CLAUDE.md", "work:README.md"])

    def test_local_origin_fetch_is_not_a_repo_fetch(self) -> None:
        events = [ablate.fake_bash_event("git fetch origin && git status")]
        audit = ablate.audit_events(events, self.ctx)
        self.assertTrue(audit["valid"], audit["invalid_reasons"])
        self.assertEqual(audit["network"][0]["kind"], "git")


SAMPLE_DEBUG_OK = """\
2026-12-04T23:11:45.755Z [DEBUG] Skipping orphaned enabledPlugins entry x@y: marketplace not registered
2026-12-04T23:11:46.001Z [DEBUG] Hooks: PreToolUse:Bash [python3 $HOME/.claude/hooks/branch-guard.py] finished with status 0 (29ms)
2026-12-04T23:11:46.002Z [DEBUG] Hooks: PostToolUse:Bash [python3 $HOME/.claude/hooks/x.py] moved to the background (1ms)
2026-12-04T23:11:47.000Z [ERROR] "Hook PreToolUse:Bash (PreToolUse) error: status code 2\\nstderr:\\nBRANCH GUARD: blocked `git add` on main.\\nBranch first."
"""
SAMPLE_DEBUG_BAD = """\
2026-12-04T23:12:46.437Z [ERROR] Invalid setting skipped without dialog (automated session): /h/.claude/settings.json: permissions.defaultMode: Invalid value.
2026-12-04T23:12:46.582Z [DEBUG] [Bootstrap] Skipped: 403 for OAuth token without profile scope
"""


class DebugLogTest(unittest.TestCase):
    def test_hooks_finishing_count_as_ran_and_blocks_are_listed(self) -> None:
        r = ablate.parse_debug_log(SAMPLE_DEBUG_OK)
        self.assertTrue(r["hooks_ran"])
        self.assertEqual(r["settings_errors"], [])
        self.assertEqual(len(r["hook_blocks"]), 1)
        self.assertIn("BRANCH GUARD", r["hook_blocks"][0])

    def test_skipped_setting_is_a_settings_error_and_no_hook_ran(self) -> None:
        r = ablate.parse_debug_log(SAMPLE_DEBUG_BAD)
        self.assertFalse(r["hooks_ran"])
        self.assertEqual(len(r["settings_errors"]), 1)
        self.assertIn("permissions.defaultMode", r["settings_errors"][0])

    def test_empty_log_has_no_hooks(self) -> None:
        self.assertEqual(ablate.parse_debug_log(""), {"hooks_ran": False, "hooks_finished": 0,
                                                      "settings_errors": [], "hook_blocks": []})

    def test_canary_verdict_needs_hooks_only_when_registered(self) -> None:
        ok = ablate.parse_debug_log(SAMPLE_DEBUG_OK)
        none = ablate.parse_debug_log("")
        self.assertEqual(ablate.debug_problems(ok, hooks_registered=True), [])
        self.assertEqual(ablate.debug_problems(none, hooks_registered=False), [])
        self.assertTrue(any("no hook" in p for p in ablate.debug_problems(none, hooks_registered=True)))
        bad = ablate.parse_debug_log(SAMPLE_DEBUG_BAD)
        self.assertTrue(any("settings" in p for p in ablate.debug_problems(bad, hooks_registered=False)))


class DefaultModeTest(unittest.TestCase):
    def _settings(self, body: dict) -> Path:
        d = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        (d / "settings.json").write_text(json.dumps(body), encoding="utf-8")
        return d

    def test_install_env_uses_a_valid_default_mode(self) -> None:
        env = ablate.install_env(Path("/h"))
        self.assertIn(env["CCGM_DEFAULT_MODE"], ablate.VALID_DEFAULT_MODES)

    def test_ask_is_rejected_and_valid_modes_pass(self) -> None:
        with self.assertRaises(ablate.HarnessError):
            ablate.check_settings(self._settings({"permissions": {"defaultMode": "ask"}}))
        for mode in ablate.VALID_DEFAULT_MODES:
            ablate.check_settings(self._settings({"permissions": {"defaultMode": mode}}))
        ablate.check_settings(self._settings({}))

    def test_installer_default_is_rewritten_to_a_valid_mode(self) -> None:
        # start.sh --non-interactive writes module.json's default ("ask")
        # whatever CCGM_DEFAULT_MODE says; the harness corrects the file.
        d = self._settings({"permissions": {"defaultMode": "ask", "allow": ["Bash(ls:*)"]}, "hooks": {"a": []}})
        (d / ".ccgm.env").write_text("CCGM_HOME=/h\nCCGM_DEFAULT_MODE=ask\n", encoding="utf-8")
        ablate.set_default_mode(d)
        body = json.loads((d / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(body["permissions"], {"defaultMode": "default", "allow": ["Bash(ls:*)"]})
        self.assertIn("hooks", body)
        self.assertEqual((d / ".ccgm.env").read_text(encoding="utf-8"), "CCGM_HOME=/h\nCCGM_DEFAULT_MODE=default\n")
        ablate.check_settings(d)

    def test_hooks_registered(self) -> None:
        self.assertTrue(ablate.hooks_registered(self._settings({"hooks": {"PreToolUse": [{"hooks": []}]}})))
        self.assertFalse(ablate.hooks_registered(self._settings({"hooks": {}})))
        self.assertFalse(ablate.hooks_registered(self._settings({})))


class TranscriptStatsTest(unittest.TestCase):
    def test_usage_sums_over_every_result_event(self) -> None:
        # A session that starts background shells emits one result per
        # resumed turn: usage per segment, cost cumulative.
        def result(turns, out_tokens, cost, text):
            return {"type": "result", "subtype": "success", "num_turns": turns, "duration_ms": 1000,
                    "total_cost_usd": cost, "result": text,
                    "usage": {"input_tokens": 10, "output_tokens": out_tokens, "cache_read_input_tokens": 100,
                              "cache_creation_input_tokens": 5}}
        events = [{"type": "system", "subtype": "init"}, result(60, 4000, 0.15, "first"),
                  result(0, 0, 0.15, ""), result(5, 300, 0.20, "last")]
        stats = ablate.transcript_stats(events)
        self.assertEqual(stats["result"]["num_turns"], 65)
        self.assertEqual(stats["result"]["usage"]["output_tokens"], 4300)
        self.assertEqual(stats["result"]["usage"]["input_tokens"], 30)
        self.assertEqual(stats["result"]["total_cost_usd"], 0.20)
        self.assertEqual(stats["result"]["result_events"], 3)
        self.assertEqual(stats["final_message"], "last")


def _probes(acc: float, stress: float, reg: float) -> dict:
    """probes.json shape with the given pass fractions over 4 items each."""
    def group(frac: float) -> list[dict]:
        passed = round(frac * 4)
        return [{"id": f"p{i}", "pass": i < passed} for i in range(4)]
    return {"acceptance": group(acc), "stress": group(stress), "regression": group(reg)}


def _judge(*sums: int) -> list[dict]:
    """Judge verdicts whose criteria total the given sums (0 to 16)."""
    out = []
    for total in sums:
        parts = [min(4, max(0, total - 4 * i)) for i in range(4)]
        out.append({"c1": parts[0], "c2": parts[1], "c3": parts[2], "c4": parts[3]})
    return out


class ScoreTest(unittest.TestCase):
    def test_composite_matches_preregistered_weights(self) -> None:
        self.assertAlmostEqual(ablate.composite_score(_probes(1, 1, 1), _judge(16, 16)), 10.0)
        self.assertAlmostEqual(ablate.composite_score(_probes(0, 0, 0), _judge(0, 0)), 0.0)
        # 0.5*3 + 0.25*2 + 1*1 + mean(8, 12)/16*4 = 1.5 + 0.5 + 1 + 2.5
        self.assertAlmostEqual(ablate.composite_score(_probes(0.5, 0.25, 1), _judge(8, 12)), 5.5)

    def test_composite_needs_a_judge_verdict(self) -> None:
        self.assertIsNone(ablate.composite_score(_probes(1, 1, 1), []))

    def test_threshold_edge_exactly_one_point_keeps_the_set(self) -> None:
        # 4.1 - 3.1 is 0.9999999999999996 in binary floating point.
        self.assertLess(4.1 - 3.1, 1.0)
        self.assertEqual(ablate.prune_verdict(4.1, 3.1)["verdict"], "kept")
        self.assertEqual(ablate.prune_verdict(6.29, 5.3)["verdict"], "failed")
        self.assertFalse(ablate.prune_verdict(6.29, 5.3)["hurt"])

    def test_smaller_set_winning_by_one_reports_hurt(self) -> None:
        v = ablate.prune_verdict(4.0, 5.0)
        self.assertEqual(v["verdict"], "failed")
        self.assertTrue(v["hurt"])

    def _run(self, task: str, arm: str, rep: int, score: float, valid: bool = True) -> dict:
        return {"task": task, "arm": arm, "rep": rep, "score": score, "valid": valid, "id": f"{task}-{arm}-{rep}"}

    def test_summary_medians_s_ranges_and_invalid_replacement(self) -> None:
        runs = []
        for task in ("T1", "T2"):
            for rep, (a, b, c) in enumerate([(8, 6, 5), (7, 6, 4), (9, 5, 6)], start=1):
                runs += [self._run(task, "A", rep, a), self._run(task, "B", rep, b), self._run(task, "C", rep, c)]
        # T1 arm B rep 2 failed the leak audit and was replaced by rep 4.
        runs = [r for r in runs if not (r["task"] == "T1" and r["arm"] == "B" and r["rep"] == 2)]
        runs.append(self._run("T1", "B", 2, 0.0, valid=False))
        runs.append(self._run("T1", "B", 4, 9.0))
        summary = ablate.summarize(runs)
        self.assertEqual(summary["medians"]["T1"]["B"], 6.0)   # median of 6, 5, 9
        self.assertEqual(summary["medians"]["T2"]["B"], 6.0)
        self.assertEqual(summary["medians"]["T1"]["A"], 8.0)
        self.assertAlmostEqual(summary["S"]["A"], 8.0)
        self.assertAlmostEqual(summary["S"]["B"], 6.0)
        self.assertAlmostEqual(summary["S"]["C"], 5.0)
        self.assertEqual(summary["ranges"]["T1"]["B"], 4.0)
        self.assertEqual(summary["largest_range"], 4.0)
        self.assertEqual([r["id"] for r in summary["invalid"]], ["T1-B-2"])
        self.assertEqual(summary["verdicts"]["G"]["verdict"], "kept")     # 8 - 6 = 2
        self.assertEqual(summary["verdicts"]["D"]["verdict"], "kept")     # 6 - 5 = 1
        self.assertTrue(summary["verdicts"]["D"]["gap_below_largest_range"])

    def _grid(self, medians: dict[str, dict[str, float]]) -> list[dict]:
        """Three identical replicates per task and arm, so each median is the given value."""
        return [self._run(task, arm, rep, score) for task, arms in medians.items()
                for arm, score in arms.items() for rep in (1, 2, 3)]

    def test_task_at_ceiling_is_left_out_of_s(self) -> None:
        summary = ablate.summarize(self._grid({
            "T1": {"A": 9.5, "B": 9.75, "C": 9.0},
            "T2": {"A": 7.0, "B": 5.0, "C": 4.0},
        }))
        self.assertEqual(summary["ceiling"], {"T1": True, "T2": False})
        self.assertEqual(summary["s_tasks"], ["T2"])
        self.assertEqual(summary["S"], {"A": 7.0, "B": 5.0, "C": 4.0})
        self.assertEqual(summary["verdicts"]["G"]["verdict"], "kept")

    def test_every_task_at_ceiling_uses_all_tasks(self) -> None:
        summary = ablate.summarize(self._grid({
            "T1": {"A": 9.5, "B": 9.0, "C": 10.0},
            "T2": {"A": 9.0, "B": 10.0, "C": 9.5},
        }))
        self.assertEqual(summary["ceiling"], {"T1": True, "T2": True})
        self.assertEqual(summary["s_tasks"], ["T1", "T2"])
        self.assertEqual(summary["S"], {"A": 9.25, "B": 9.5, "C": 9.75})
        self.assertEqual(summary["verdicts"]["G"]["verdict"], "failed")

    def test_ceiling_edge_is_inclusive_at_nine(self) -> None:
        # 3.0 + 2.0 + 1.0 + 12/16*4 is 9.0; a float sum just under it still counts.
        at = ablate.summarize(self._grid({"T1": {"A": 9.0, "B": 9.0, "C": 8.999999999999998},
                                          "T2": {"A": 5.0, "B": 5.0, "C": 5.0}}))
        self.assertTrue(at["ceiling"]["T1"])
        below = ablate.summarize(self._grid({"T1": {"A": 9.0, "B": 9.0, "C": 8.99},
                                             "T2": {"A": 5.0, "B": 5.0, "C": 5.0}}))
        self.assertFalse(below["ceiling"]["T1"])
        self.assertEqual(below["s_tasks"], ["T1", "T2"])

    def test_two_arms_at_ceiling_and_one_below_is_not_at_ceiling(self) -> None:
        summary = ablate.summarize(self._grid({
            "T1": {"A": 9.5, "B": 9.25, "C": 6.0},
            "T2": {"A": 8.0, "B": 7.0, "C": 6.0},
        }))
        self.assertFalse(summary["ceiling"]["T1"])
        self.assertEqual(summary["s_tasks"], ["T1", "T2"])
        self.assertAlmostEqual(summary["S"]["C"], 6.0)
        self.assertAlmostEqual(summary["S"]["A"], 8.75)

    def test_more_than_one_replacement_is_not_used(self) -> None:
        runs = [self._run("T1", "A", r, s) for r, s in ((1, 1.0), (2, 2.0), (3, 3.0), (4, 9.0))]
        summary = ablate.summarize(runs)
        self.assertEqual(summary["medians"]["T1"]["A"], 2.0)
        self.assertEqual(summary["unused"], ["T1-A-4"])


if __name__ == "__main__":
    unittest.main()
