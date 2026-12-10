"""Fixes from the PR #1241 review: as-of isolation, resource limits,
redaction of structured fields, append-only inserts, purge and gc reach,
copy-mode failure, slugs and output labelling."""
import json
import os
import resource
import shutil
import sqlite3
import subprocess
import sys
import time
import unittest

import session_log_fixtures as F
from session_log_fixtures import IngestBase, LogEnv, S1, S2

NOTICE_RE = r"(?i)data,? not instructions"


def child_maxrss_mb() -> float:
    rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return rss / (1024 * 1024) if sys.platform == "darwin" else rss / 1024


class SettingsPartial(unittest.TestCase):
    def test_cleanup_period_is_not_touched(self):
        data = json.loads((F.MODULE_DIR / "settings.partial.json").read_text())
        self.assertNotIn("cleanupPeriodDays", data)


class AsOfIsolation(IngestBase):
    def setUp(self):
        super().setUp()
        self.standard_fixture()
        self.env.ingest()
        self.cut = F.ts(2)

    def test_views_still_work_under_as_of(self):
        doc = self.env.json("query", "SELECT count(*) FROM v_events", "--as-of", self.cut)
        self.assertEqual(doc["rows"][0][0], 2)
        doc = self.env.json("query", "SELECT count(*) FROM v_sessions", "--as-of", self.cut)
        self.assertEqual(doc["rows"][0][0], 1)
        doc = self.env.json("query", "SELECT max(ts), max(seq) FROM v_events", "--as-of", self.cut)
        self.assertLess(doc["rows"][0][0], self.cut)

    def test_no_other_path_sees_later_events(self):
        for sql in ("SELECT count(*) FROM events",
                    "SELECT count(*) FROM main.events",
                    "SELECT count(*) FROM main.v_events",
                    "SELECT count(*) FROM temp.v_events WHERE 1 UNION ALL SELECT count(*) FROM events",
                    "SELECT count(*) FROM events_fts WHERE events_fts MATCH 'authoredmainmarker'",
                    "SELECT count(*) FROM events_fts",
                    "SELECT count(*) FROM events_code_fts",
                    "SELECT count(*) FROM sessions",
                    "SELECT count(*) FROM ingest_state",
                    "SELECT count(*) FROM access",
                    "WITH v_events AS (SELECT * FROM events) SELECT count(*) FROM v_events",
                    "SELECT count(*) FROM v_events WHERE seq IN (SELECT seq FROM events"
                    " WHERE ts >= '2000')"):
            with self.subTest(sql=sql):
                p = self.env.run("query", sql, "--as-of", self.cut, "--json")
                if p.returncode == 0:
                    self.assertEqual(json.loads(p.stdout)["rows"][0][0], 0, p.stdout)


class ResourceLimits(IngestBase):
    def setUp(self):
        super().setUp()
        self.env.claude(S1, F.standard_claude_session(S1))
        self.env.ingest()

    def test_huge_values_end_fast_with_bounded_memory(self):
        for sql in ("SELECT hex(zeroblob(450000000))",
                    "SELECT printf('%.*c', 200000000, 'x')"):
            with self.subTest(sql=sql):
                start = time.monotonic()
                p = self.env.run("query", sql, "--json", timeout=30)
                self.assertLess(time.monotonic() - start, 3.0)
                self.assertLessEqual(len(p.stdout), 40000)
        self.assertLess(child_maxrss_mb(), 400)


class StructuredRedaction(IngestBase):
    SECRETS = ("Hunter2Hunter2Hunter2", "abcdEFGH1234ijklMNOP", "tok_abcdEFGH1234ijkl",
               "zzzSECRETzzz123456")

    def test_secret_valued_json_keys_are_redacted(self):
        e = self.env
        e.claude(S1, [
            F.user(S1, 0, "jk-u1", "jsonkeytopic deploy it"),
            F.assistant_tool_use(S1, 1, "jk-a1", "jk-t1", "Bash", {
                "password": self.SECRETS[0], "api_key": self.SECRETS[1],
                "env": {"AUTH_TOKEN": self.SECRETS[2]}, "command": "deploy"}),
            F.tool_result(S1, 2, "jk-u2", "jk-t1",
                          'config {"Client_Secret": "%s"} loaded' % self.SECRETS[3]),
        ])
        e.ingest()
        blob = e.store_bytes_outside_raw()
        for s in self.SECRETS:
            self.assertNotIn(s.encode(), blob, s)
        self.assertEqual(e.scalar("SELECT count(*) FROM events WHERE text LIKE '%deploy%'"), 2)

    def test_tool_name_cwd_branch_and_search_strings_are_redacted(self):
        e = self.env
        key = F.FAKE_KEY
        e.claude(S1, [
            F.user(S1, 0, "tn-u1", "toolnametopic", cwd=f"/Users/x/code/{key}",
                   extra={"gitBranch": key}),
            F.assistant_tool_use(S1, 1, "tn-a1", "tn-t1", f"mcp__x__{key}", {"q": "a"}),
        ])
        e.ingest()
        e.run("sessions", "search", key, check=True)
        e.run("sessions", "search", "toolnametopic", check=True)
        self.assertNotIn(key.encode(), e.store_bytes_outside_raw())


class OutputLabels(IngestBase):
    def setUp(self):
        super().setUp()
        self.env.claude(S1, [F.user(S1, 0, "ol-u1", "labeltopic <b>title</b> here")])
        self.env.ingest()

    def test_json_output_carries_a_notice_and_trust(self):
        for args in (("sessions", "search", "labeltopic"), ("sessions", "read", S1),
                     ("sessions", "list"), ("query", "SELECT text FROM v_events")):
            with self.subTest(args=args):
                doc = self.env.json(*args)
                self.assertRegex(doc["notice"], NOTICE_RE)
        hit = self.env.json("sessions", "search", "labeltopic")["hits"][0]
        self.assertEqual(hit["trust"], "authored")
        self.assertEqual(self.env.json("sessions", "list")["sessions"][0]["trust"], "authored")

    def test_list_titles_are_escaped(self):
        out = self.env.run("sessions", "list", check=True).stdout
        self.assertNotIn("<b>", out)
        self.assertIn("&lt;b&gt;", out)


class AppendOnlyInsert(IngestBase):
    def test_insert_or_replace_cannot_rewrite_an_event(self):
        e = self.env
        e.claude(S1, F.standard_claude_session(S1, tag="main"))
        e.ingest()
        row = e.rows("SELECT id, event_uid, session_id, seq FROM events ORDER BY id LIMIT 1")[0]
        before = e.scalar("SELECT text FROM events WHERE id = ?", (row[0],))
        con = e.db(readonly=False)
        self.addCleanup(con.close)
        try:
            con.execute("INSERT OR REPLACE INTO events(id, event_uid, session_id, seq, ts, role,"
                        " kind, trust, text) VALUES (?,?,?,?,?,?,?,?,?)",
                        (*row, "2026-01-01T00:00:00.000Z", "user", "text", "authored",
                         "fresh words"))
            con.commit()
        except sqlite3.DatabaseError:
            con.rollback()
        self.assertEqual(e.scalar("SELECT text FROM events WHERE id = ?", (row[0],)), before)
        con.execute("INSERT INTO events_fts(events_fts, rank) VALUES ('integrity-check', 1)")
        con.execute("INSERT INTO events_code_fts(events_code_fts, rank) VALUES ('integrity-check', 1)")
        doc = e.json("sessions", "search", "authoredmainmarker")
        self.assertNotIn("fresh words", doc["hits"][0]["snippet"])


class PurgeReach(IngestBase):
    SHARED = "SHAREDSECRETWORD"

    def test_purge_removes_shared_events_and_access_rows(self):
        e = self.env
        old, new = "sess-old-a", "sess-new-b"
        shared = [F.user(old, 0, "sh-u1", f"{self.SHARED} the original question"),
                  F.assistant_text(old, 1, "sh-a1", "original answer")]
        a = e.claude(old, shared + [F.user(old, 2, "oa-u2", "only in the old session")])
        b = e.claude(new, [dict(l, sessionId=new) for l in shared]
                     + [F.user(new, 5, "nb-u2", "follow up in the resumed session")])
        past = time.time() - 3600
        os.utime(a, (past - 600, past - 600))
        os.utime(b, (past, past))
        e.ingest()
        self.assertEqual(e.scalar("SELECT session_id FROM events WHERE event_uid LIKE '%sh-u1%'"), old)
        e.run("sessions", "search", self.SHARED, check=True)
        e.run("sessions", "read", new, check=True)
        self.assertGreater(e.scalar("SELECT count(*) FROM access"), 0)
        # Purging the resumed session removes the text it shares with its parent.
        doc = e.json("purge", "--session", new)
        self.assertEqual(e.scalar("SELECT count(*) FROM events WHERE text LIKE ?",
                                  (f"%{self.SHARED}%",)), 0)
        self.assertNotIn(self.SHARED.encode(), e.store_bytes_outside_raw())
        self.assertEqual(e.scalar("SELECT count(*) FROM access WHERE target = ?", (new,)), 0)
        self.assertEqual(e.scalar("SELECT count(*) FROM access WHERE target LIKE ?",
                                  (f"%{self.SHARED}%",)), 0)
        self.assertEqual(e.scalar("SELECT count(*) FROM events WHERE text LIKE '%only in the old%'"), 1)
        self.assertEqual(doc.get("also_in_sessions"), [old])

    def test_gc_leaves_no_tokens_behind(self):
        e = self.env
        e.claude(S1, [F.user(S1, 0, "gc-u1", "gone_ident_77 should vanish")])
        e.ingest()
        e.run("gc", "--retention-days", "30", check=True)
        self.assertNotIn(b"gone_ident_77", e.store_bytes_outside_raw())


class CopyModeWithoutClone(unittest.TestCase):
    def test_missing_redaction_source_is_one_line_exit_2(self):
        env = LogEnv()
        self.addCleanup(env.cleanup)
        claude = env.home / ".claude"
        lib = claude / "lib" / "session_log"
        shutil.copytree(F.LIB_DIR, lib, ignore=shutil.ignore_patterns("__pycache__"))
        (claude / "bin").mkdir(parents=True)
        shutil.copy2(F.BIN, claude / "bin" / "ccgm-log")
        (claude / ".ccgm-manifest.json").write_text(
            json.dumps({"ccgmRoot": str(env.tmp / "gone-clone")}))
        p = subprocess.run([str(claude / "bin" / "ccgm-log"), "ingest"], env=env.env(),
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        self.assertEqual(len(p.stderr.strip().splitlines()), 1, p.stderr)


class ProjectAndCodeSearch(IngestBase):
    def test_exact_cwd_wins_when_it_is_the_launch_dir(self):
        e = self.env
        cwd = "/Users/x/Documents/my-app"
        e.claude(S2, [F.user(S2, 0, "pj-u1", "projecttopic", cwd=cwd)],
                 proj="-Users-x-Documents-my-app")
        e.ingest()
        self.assertEqual(e.scalar("SELECT project FROM sessions WHERE id = ?", (S2,)), "my-app")

    def test_code_mode_falls_back_for_plain_words(self):
        e = self.env
        e.claude(S1, [F.user(S1, 0, "cm-u1", "open failed with ENOENT again")])
        e.ingest()
        self.assertEqual(len(e.json("sessions", "search", "ENOENT", "--mode", "code")["hits"]), 1)

    def test_historian_passes_the_full_repo_path(self):
        text = (F.REPO_ROOT / "modules" / "session-history" / "agents"
                / "session-historian.md").read_text()
        self.assertIn('--project "$(git rev-parse --show-toplevel)"', text)


if __name__ == "__main__":
    unittest.main()
