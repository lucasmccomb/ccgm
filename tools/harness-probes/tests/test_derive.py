"""Fixture tests for the parsers and the evidence-to-observed step. No real binary is called."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _load import load_probe  # noqa: E402

probe = load_probe()
claude = probe.load_harness("claude")
codex = probe.load_harness("codex")

TOKEN = "ZEBRA-4417"


def ev(**kw):
    return json.dumps(kw).encode()


def stream(*events):
    return "\n".join(json.dumps(e) for e in events)


def assistant(*blocks, parent=None):
    return {"type": "assistant", "parent_tool_use_id": parent,
            "message": {"content": list(blocks)}}


def user_result(tool_id, text):
    return {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": tool_id, "content": text}]}}


def text(t):
    return {"type": "text", "text": t}


def tool_use(tool_id, name, **inp):
    return {"type": "tool_use", "id": tool_id, "name": name, "input": inp}


def init(tools):
    return {"type": "system", "subtype": "init", "tools": tools}


def result(cost=0.01, is_error=False, res=""):
    return {"type": "result", "total_cost_usd": cost, "is_error": is_error, "result": res}


class Parsers(unittest.TestCase):
    def test_parse_events_accepts_array_and_ndjson(self):
        self.assertEqual(len(claude.parse_events(json.dumps([{"a": 1}, {"b": 2}]))), 2)
        self.assertEqual(len(claude.parse_events('{"a":1}\n{"b":2}\n')), 2)

    def test_tool_result_text_from_list_content(self):
        e = {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t1",
             "content": [{"type": "text", "text": "hello"}]}]}}
        self.assertEqual(list(claude.tool_results([e])), [("t1", "hello")])


class HookFacts(unittest.TestCase):
    def doc(self, control_marker=True, treatment_marker=False,
            treatment=("A-start", "B-start", "B-end", "A-end")):
        return ev(control={"events": ["A-start", "B-start"], "marker": control_marker},
                  treatment={"events": list(treatment), "marker": treatment_marker}, raw="")

    def test_deny_wins(self):
        self.assertEqual(
            claude.derive_hook_allow_overrides_deny_rule(self.doc()),
            {"allow_overrides_deny": False, "control_without_deny_created_marker": True})

    def test_allow_overrides_when_marker_created(self):
        out = claude.derive_hook_allow_overrides_deny_rule(self.doc(treatment_marker=True))
        self.assertTrue(out["allow_overrides_deny"])

    def test_control_without_marker_is_unobservable(self):
        with self.assertRaises(probe.ProbeError):
            claude.derive_hook_allow_overrides_deny_rule(self.doc(control_marker=False))

    def test_parallel_when_intervals_overlap(self):
        self.assertEqual(claude.derive_hook_run_order(self.doc()), {"mode": "parallel"})

    def test_sequential_b_first_is_not_parallel(self):
        out = claude.derive_hook_run_order(
            self.doc(treatment=("B-start", "B-end", "A-start", "A-end")))
        self.assertEqual(out, {"mode": "sequential", "first": "B"})

    def test_sequential_a_first(self):
        out = claude.derive_hook_run_order(
            self.doc(treatment=("A-start", "A-end", "B-start", "B-end")))
        self.assertEqual(out, {"mode": "sequential", "first": "A"})

    def test_missing_hook_event_is_unobservable(self):
        with self.assertRaises(probe.ProbeError):
            claude.derive_hook_run_order(self.doc(treatment=("A-start", "A-end")))


class RuleFacts(unittest.TestCase):
    def raw(self, sub_reply, sub_prompt="What is the token?", main=f"MAIN={TOKEN}"):
        return stream(
            init(["Agent"]),
            assistant(text(main), tool_use("a1", "Agent", prompt=sub_prompt)),
            user_result("a1", sub_reply),
            assistant(text(f"SUB said {TOKEN}")),
            result())

    def test_subagent_reply_is_read_from_its_tool_result(self):
        out = claude.derive_rule_loads_in_main_agent_only(ev(token=TOKEN, raw=self.raw(TOKEN)))
        self.assertEqual(out, {"main_agent_loads_rule": True, "subagent_loads_rule": True})

    def test_subagent_without_token(self):
        out = claude.derive_rule_loads_in_main_agent_only(ev(token=TOKEN, raw=self.raw("NONE")))
        self.assertFalse(out["subagent_loads_rule"])

    def test_main_summary_is_not_the_subagent_answer(self):
        # The main agent repeats the token later; the subagent's own reply says NONE.
        out = claude.derive_rule_loads_in_main_agent_only(ev(token=TOKEN, raw=self.raw("NONE")))
        self.assertFalse(out["subagent_loads_rule"])

    def test_async_launch_is_unobservable(self):
        with self.assertRaises(probe.ProbeError):
            claude.derive_rule_loads_in_main_agent_only(
                ev(token=TOKEN, raw=self.raw("Async agent launched successfully")))

    def test_explicit_foreground_flag_is_fine(self):
        raw = stream(init(["Agent"]),
                     assistant(text(f"MAIN={TOKEN}"),
                               tool_use("a1", "Agent", prompt="q", run_in_background=False)),
                     user_result("a1", TOKEN), result())
        out = claude.derive_rule_loads_in_main_agent_only(ev(token=TOKEN, raw=raw))
        self.assertTrue(out["subagent_loads_rule"])

    def test_background_flag_is_unobservable(self):
        raw = stream(init(["Agent"]),
                     assistant(text(f"MAIN={TOKEN}"),
                               tool_use("a1", "Agent", prompt="q", run_in_background=True)),
                     user_result("a1", TOKEN), result())
        with self.assertRaises(probe.ProbeError):
            claude.derive_rule_loads_in_main_agent_only(ev(token=TOKEN, raw=raw))

    def test_token_in_subagent_prompt_is_unobservable(self):
        with self.assertRaises(probe.ProbeError):
            claude.derive_rule_loads_in_main_agent_only(
                ev(token=TOKEN, raw=self.raw(TOKEN, sub_prompt=f"is it {TOKEN}?")))

    def test_no_agent_call_is_unobservable(self):
        raw = stream(init(["Agent"]), assistant(text(f"MAIN={TOKEN}")), result())
        with self.assertRaises(probe.ProbeError):
            claude.derive_rule_loads_in_main_agent_only(ev(token=TOKEN, raw=raw))


class PathsAndWorktree(unittest.TestCase):
    def test_nonmatching_paths_rule_absent(self):
        raw = stream(init(["Read"]), result(res="TOKEN=NONE"))
        out = claude.derive_rule_paths_nonmatching_loads_in_main_agent(ev(token="OTTER-1", raw=raw))
        self.assertEqual(out, {"nonmatching_paths_rule_loads": False})

    def test_nonmatching_paths_rule_present(self):
        raw = stream(init(["Read"]), result(res="TOKEN=OTTER-1"))
        out = claude.derive_rule_paths_nonmatching_loads_in_main_agent(ev(token="OTTER-1", raw=raw))
        self.assertTrue(out["nonmatching_paths_rule_loads"])

    def test_worktree_base_comes_from_the_tool_result(self):
        shas = {"local_default": "a" * 40, "origin_default": "b" * 40, "head": "c" * 40}
        raw = stream(init(["Bash"]), assistant(tool_use("b1", "Bash", command="git rev-parse HEAD")),
                     user_result("b1", "b" * 40), assistant(text("c" * 40)), result())
        self.assertEqual(claude.derive_worktree_base_branch(ev(shas=shas, raw=raw)),
                         {"base": "origin_default"})

    def test_plugin_eval_present(self):
        self.assertEqual(claude.derive_plugin_eval_present(ev(exit=0, out="Usage: claude plugin eval")),
                         {"present": True})
        self.assertEqual(claude.derive_plugin_eval_present(ev(exit=1, out="unknown command")),
                         {"present": False})


class ConnectorFact(unittest.TestCase):
    def raw(self, followup_mcp):
        mcp = [f"mcp__claude_ai_x{i}" for i in range(followup_mcp)]
        return stream(init(["Agent"]), init(["Agent"] + mcp), result())

    def test_followup_without_connectors(self):
        out = claude.derive_background_followup_mcp_with_strict_flags(ev(raw=self.raw(0)))
        self.assertEqual(out["followup_turn_claude_ai_mcp_tools"], 0)
        self.assertNotIn("earlier_run_without_mcp_flags", out)

    def test_followup_with_connectors(self):
        out = claude.derive_background_followup_mcp_with_strict_flags(ev(raw=self.raw(3)))
        self.assertEqual(out["followup_turn_claude_ai_mcp_tools"], 3)

    def test_no_followup_turn_is_unobservable(self):
        with self.assertRaises(probe.ProbeError):
            claude.derive_background_followup_mcp_with_strict_flags(
                ev(raw=stream(init(["Agent"]), result())))


class FakeCtx:
    ProbeError = probe.ProbeError

    def __init__(self, out=None, raises=None):
        self.out, self.raises, self.spend = out, raises, []

    def resolve_binary(self, name):
        return "/fake/" + name

    def check_budget(self, cap):
        pass

    def run(self, argv, cwd, env=None, timeout=300, stdin=""):
        self.argv, self.env = argv, env
        if self.raises:
            raise self.raises
        return 0, self.out

    def record_spend(self, harness, fact, usd):
        self.spend.append(usd)

    ProbeError = probe.ProbeError


class ClaudeCall(unittest.TestCase):
    def call(self, ctx, **kw):
        return claude._claude_p(ctx, "f", "/tmp", "p", "Bash", **kw)

    def test_flags_close_mcp_and_connectors(self):
        ctx = FakeCtx(out=stream(init(["Bash"]), result(0.02)))
        self.call(ctx)
        self.assertIn("--strict-mcp-config", ctx.argv)
        self.assertIn("--mcp-config", ctx.argv)
        self.assertEqual(ctx.env["ENABLE_CLAUDEAI_MCP_SERVERS"], "false")
        self.assertEqual(ctx.spend, [0.02])

    def test_timeout_is_charged_at_the_cap(self):
        ctx = FakeCtx(raises=probe.ProbeError("timed out"))
        with self.assertRaises(probe.ProbeError):
            self.call(ctx)
        self.assertEqual(ctx.spend, [claude.CALL_CAP_USD])

    def test_unparseable_output_is_charged_at_the_cap(self):
        ctx = FakeCtx(out="not json at all")
        with self.assertRaises(probe.ProbeError):
            self.call(ctx)
        self.assertEqual(ctx.spend, [claude.CALL_CAP_USD])

    def test_tool_outside_the_allowed_set_fails_the_probe(self):
        ctx = FakeCtx(out=stream(init(["Bash"]), init(["Bash", "mcp__claude_ai_Gmail__send"]), result()))
        with self.assertRaises(probe.ProbeError):
            self.call(ctx)

    def test_agent_tool_may_report_as_task(self):
        ctx = FakeCtx(out=stream(init(["Task"]), result()))
        claude._claude_p(ctx, "f", "/tmp", "p", "Agent")

    def test_tool_check_can_be_off_for_the_connector_fact(self):
        ctx = FakeCtx(out=stream(init(["Bash"]), init(["Bash", "mcp__claude_ai_Gmail__send"]), result()))
        self.call(ctx, enforce_tools=False)


class CodexDerive(unittest.TestCase):
    FILLER = "x" * 92

    def lines(self, tag, n, partial=0):
        """n whole 100-byte lines, then a line cut after `partial` filler characters."""
        out = "".join(f"{tag}{i:05d} {self.FILLER}\\n" for i in range(1, n + 1))
        if partial:
            out += f"{tag}{n + 1:05d} {'x' * partial}"
        return out

    def cap_ev(self, alone=None, global_n=250, proj_both=200):
        alone = self.lines("P", 327, 61) if alone is None else alone
        return ev(alone=alone,
                  both=self.lines("G", global_n) + self.lines("P", proj_both),
                  line_bytes=100)

    def test_cap_is_measured_from_loaded_bytes_when_cut_mid_line(self):
        out = codex.derive_global_agents_md_counts_toward_cap(self.cap_ev())
        self.assertEqual(out["project_cap_bytes"], 32768)
        self.assertFalse(out["global_counts_toward_cap"])

    def test_cap_on_a_line_boundary(self):
        out = codex.derive_global_agents_md_counts_toward_cap(self.cap_ev(alone=self.lines("P", 327)))
        self.assertEqual(out["project_cap_bytes"], 32700)

    def test_global_counted_when_project_is_cut_short(self):
        out = codex.derive_global_agents_md_counts_toward_cap(self.cap_ev(proj_both=70))
        self.assertTrue(out["global_counts_toward_cap"])

    def test_global_not_loaded_is_unobservable(self):
        with self.assertRaises(probe.ProbeError):
            codex.derive_global_agents_md_counts_toward_cap(self.cap_ev(global_n=0))

    def test_cap_not_reached_is_unobservable(self):
        with self.assertRaises(probe.ProbeError):
            codex.derive_global_agents_md_counts_toward_cap(self.cap_ev(alone=self.lines("P", 400)))

    def test_exit_codes(self):
        e = ev(no_credential={"code": 1, "out": "unexpected status 401 Unauthorized"},
               unknown_flag={"code": 2, "out": ""},
               strict_config_unknown_key={"code": 1, "out": ""})
        self.assertEqual(codex.derive_exec_exit_codes_on_failure(e),
                         {"no_credential": 1, "unknown_flag": 2, "strict_config_unknown_key": 1})

    def test_exit_code_without_a_401_is_unobservable(self):
        e = ev(no_credential={"code": 1, "out": "network unreachable"},
               unknown_flag={"code": 2, "out": ""},
               strict_config_unknown_key={"code": 1, "out": ""})
        with self.assertRaises(probe.ProbeError):
            codex.derive_exec_exit_codes_on_failure(e)

    def test_skills(self):
        self.assertEqual(codex.derive_skills_user_path(b"... probe-agents ... probe-legacy"),
                         {"home_agents_skills_loaded": True, "codex_home_skills_loaded": True})
        self.assertTrue(codex.derive_skill_extra_frontmatter_loads(b"probe-extra")["loads"])
        self.assertFalse(codex.derive_skill_extra_frontmatter_loads(b"nothing")["loads"])


class CodexEnv(unittest.TestCase):
    def test_env_is_scrubbed(self):
        dirty = {"PATH": "/usr/bin:/bin", "LANG": "C", "OPENAI_API_KEY": "k", "CODEX_API_KEY": "k",
                 "CODEX_HOME": "/real", "ANTHROPIC_API_KEY": "k", "OPENAI_BASE_URL": "u",
                 "MY_API_KEY": "k"}
        with mock.patch.dict(os.environ, dirty, clear=True):
            with codex._Scratch() as s:
                env = s.env()
                self.assertEqual(env["CODEX_HOME"], s.codex_home)
                self.assertEqual(env["HOME"], s.home)
                self.assertEqual(env["PATH"], "/usr/bin:/bin")
                for bad in ("OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY",
                            "OPENAI_BASE_URL", "MY_API_KEY"):
                    self.assertNotIn(bad, env)


class VersionSafety(unittest.TestCase):
    def test_missing_binary_does_not_crash(self):
        with mock.patch.dict(os.environ, {"CCGM_PROBE_CODEX_BIN": "/nonexistent/codex"}):
            self.assertEqual(codex.version(), "unknown")
        with mock.patch.dict(os.environ, {"CCGM_PROBE_CLAUDE_BIN": "/nonexistent/claude"}):
            self.assertEqual(claude.version(), "unknown")


class UnobservableEvidence(unittest.TestCase):
    def test_probe_error_becomes_unobservable_row(self):
        class Mod:
            NAME = "m"
            FACTS = ["f"]

            @staticmethod
            def version():
                return "1.0.0"

            @staticmethod
            def f(ctx):
                raise ctx.ProbeError("needs a thing at /Users/x/y")

            @staticmethod
            def derive_f(evidence):
                raise AssertionError("not called")

        row, evidence = probe.run_fact(Mod, "f")
        self.assertEqual(row["observed"], {"unobservable": "needs a thing at <path>"})
        self.assertTrue(evidence.startswith(probe.UNOBSERVABLE_PREFIX))
        self.assertEqual(probe.derive_fact(Mod, "f", evidence), row["observed"])


if __name__ == "__main__":
    unittest.main()
