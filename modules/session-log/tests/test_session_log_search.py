"""Read verbs: search, list, read, describe; citations, trust, as-of, wrapping."""
import re
import unittest

import session_log_fixtures as F
from session_log_fixtures import LogEnv
from session_log_fixtures import IngestBase, S1, SUB_ONLY


def hits(doc):
    return doc["hits"]


class Search(IngestBase):
    def setUp(self):
        super().setUp()
        self.standard_fixture()
        self.env.ingest()

    def test_subagent_tool_result_hit_cites_session_id_and_seq(self):
        doc = self.env.json("sessions", "search", SUB_ONLY, "--include-tool-output")
        self.assertEqual(len(hits(doc)), 1)
        h = hits(doc)[0]
        self.assertEqual(h["cite"], f"{h['session_id']}:{h['seq']}")
        row = self.env.rows(
            "SELECT session_id, seq FROM events WHERE text LIKE ?", (f"%{SUB_ONLY}%",))
        self.assertEqual([(h["session_id"], h["seq"])], row)
        self.assertEqual(h["trust"], "untrusted")

    def test_text_output_cites_session_id_seq_on_every_hit(self):
        out = self.env.run("sessions", "search", SUB_ONLY, "--include-tool-output", check=True).stdout
        sid, seq = self.env.rows(
            "SELECT session_id, seq FROM events WHERE text LIKE ?", (f"%{SUB_ONLY}%",))[0]
        self.assertIn(f"{sid}:{seq}", out)

    def test_tool_output_is_excluded_by_default(self):
        doc = self.env.json("sessions", "search", SUB_ONLY)
        self.assertEqual(hits(doc), [])
        doc = self.env.json("sessions", "search", "TOOLOUTmainmarker")
        self.assertEqual(hits(doc), [])

    def test_authored_text_is_found_by_default_with_trust_authored(self):
        doc = self.env.json("sessions", "search", "authoredmainmarker")
        self.assertEqual(len(hits(doc)), 1)
        self.assertEqual(hits(doc)[0]["trust"], "authored")
        self.assertEqual(hits(doc)[0]["role"], "user")

    def test_codex_hit_names_harness(self):
        doc = self.env.json("sessions", "search", "codexassistword")
        self.assertEqual(len(hits(doc)), 1)
        self.assertEqual(hits(doc)[0]["harness"], "codex")

    def test_excerpts_are_wrapped_with_provenance_and_data_label(self):
        out = self.env.run("sessions", "search", "authoredmainmarker", check=True).stdout
        m = re.search(r"<session-log\b([^>]*)>", out)
        self.assertIsNotNone(m, out)
        for attr in ("harness=", "session=", "seq=", "role=", "ts=", "trust="):
            self.assertIn(attr, m.group(1))
        self.assertIn("</session-log>", out)
        self.assertRegex(out, r"(?i)data,? not instructions")

    def test_sessions_read_wraps_events_and_orders_by_seq(self):
        out = self.env.run("sessions", "read", S1, "--include-tool-output", check=True).stdout
        self.assertGreaterEqual(out.count("<session-log"), 3)
        self.assertRegex(out, r"(?i)data,? not instructions")
        seqs = [int(x) for x in re.findall(r'seq="?(\d+)', out)]
        self.assertEqual(seqs, sorted(seqs))

    def test_sessions_list_reports_project_slug(self):
        doc = self.env.json("sessions", "list")
        by_id = {s["id"]: s for s in doc["sessions"]}
        self.assertEqual(by_id[S1]["project"], "ccgm")

    def test_describe_exits_zero_and_names_the_store(self):
        out = self.env.run("describe", check=True).stdout
        self.assertIn("events", out)


class AsOf(unittest.TestCase):
    def setUp(self):
        self.env = LogEnv()
        self.addCleanup(self.env.cleanup)
        e = self.env
        e.claude("sess-asof-1", [
            F.user("sess-asof-1", i * 2, f"asof-u{i}", f"chronoword number {i}")
            if i % 2 == 0 else
            F.assistant_text("sess-asof-1", i * 2, f"asof-a{i}", f"chronoword number {i}")
            for i in range(6)])
        e.claude("sess-asof-2", [F.user("sess-asof-2", 40, "asof2-u", "chronoword late session")],
                 proj=F.PROJ_DIR_OTHER)
        e.ingest()
        self.cut = F.ts(6)  # exactly the timestamp of event index 3

    def test_search_as_of_returns_nothing_at_or_after_T(self):
        all_hits = self.env.json("sessions", "search", "chronoword")["hits"]
        self.assertEqual(len(all_hits), 7)
        doc = self.env.json("sessions", "search", "chronoword", "--as-of", self.cut)
        self.assertEqual(len(doc["hits"]), 3)
        T = F.parse_ts(self.cut)
        for h in doc["hits"]:
            self.assertLess(F.parse_ts(h["ts"]), T)

    def test_read_as_of_stops_before_T(self):
        out = self.env.run("sessions", "read", "sess-asof-1", "--as-of", self.cut, check=True).stdout
        self.assertEqual(out.count("<session-log"), 3)
        self.assertNotIn("number 3", out)

    def test_list_as_of_hides_sessions_started_at_or_after_T(self):
        ids = {s["id"] for s in self.env.json("sessions", "list", "--as-of", self.cut)["sessions"]}
        self.assertIn("sess-asof-1", ids)
        self.assertNotIn("sess-asof-2", ids)

    def test_query_as_of_counts_only_earlier_events(self):
        doc = self.env.json("query", "SELECT count(*) AS n FROM v_events", "--as-of", self.cut)
        self.assertEqual(doc["rows"][0][0], 3)


class EgressRedaction(IngestBase):
    def test_pattern_added_after_ingest_is_applied_on_output(self):
        e = self.env
        e.claude(S1, [F.user(S1, 0, "eg-u1", "egresstopic carries EGRESSMARK-7781 inside")])
        e.ingest()
        e.write_patterns(r"EGRESSMARK-\d+")
        out = e.run("sessions", "search", "egresstopic", check=True).stdout
        self.assertRegex(out, rf"{S1}:\d+")
        self.assertNotIn("EGRESSMARK-7781", out)
        out = e.run("sessions", "read", S1, check=True).stdout
        self.assertNotIn("EGRESSMARK-7781", out)


if __name__ == "__main__":
    unittest.main()
