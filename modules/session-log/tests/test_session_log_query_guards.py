"""`ccgm-log query` guardrails: read-only, authorizer, timeout, caps."""
import time
import unittest

import session_log_fixtures as F
from session_log_fixtures import IngestBase, S1


class QueryGuards(IngestBase):
    def setUp(self):
        super().setUp()
        self.standard_fixture()
        self.env.ingest()
        self.before = self.env.event_count()

    def assertUnchanged(self):
        self.assertEqual(self.env.event_count(), self.before)

    def test_select_over_view_works(self):
        doc = self.env.json("query", "SELECT count(*) AS n FROM v_events")
        self.assertEqual(doc["columns"], ["n"])
        self.assertGreater(doc["rows"][0][0], 0)
        self.assertIn("policy", doc)

    def test_delete_is_rejected_and_row_count_unchanged(self):
        p = self.env.run("query", "DELETE FROM events")
        self.assertNotEqual(p.returncode, 0)
        self.assertUnchanged()

    def test_other_write_statements_are_rejected(self):
        for sql in ("UPDATE events SET text='x'", "DROP TABLE events",
                    "INSERT INTO access(ts,caller,kind,target) VALUES ('t','c','k','x')",
                    "SELECT 1; DELETE FROM events"):
            with self.subTest(sql=sql):
                self.assertNotEqual(self.env.run("query", sql).returncode, 0)
        self.assertUnchanged()

    def test_attach_is_denied(self):
        target = self.env.tmp / "other.db"
        p = self.env.run("query", f"ATTACH DATABASE '{target}' AS x")
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(target.exists())

    def test_writable_schema_pragma_is_denied(self):
        self.assertNotEqual(self.env.run("query", "PRAGMA writable_schema=1").returncode, 0)

    def test_load_extension_is_denied(self):
        self.assertNotEqual(
            self.env.run("query", "SELECT load_extension('/nonexistent/ext')").returncode, 0)

    def test_runaway_recursive_query_is_interrupted_within_3_seconds(self):
        sql = ("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) "
               "SELECT count(*) FROM c")
        start = time.monotonic()
        p = self.env.run("query", sql, timeout=15)
        elapsed = time.monotonic() - start
        self.assertNotEqual(p.returncode, 0)
        self.assertLess(elapsed, 3.0, f"query ran {elapsed:.1f}s")

    def test_fts_match_is_allowed_through_the_authorizer(self):
        sql = ("SELECT count(*) FROM events_fts WHERE events_fts MATCH 'authoredmainmarker'")
        p = self.env.run("query", sql, "--json")
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_query_does_not_open_the_store_read_write(self):
        # the store is read-only to the query process: a held write lock
        # on the database must not block it (WAL reader unaffected)
        con = self.env.db(readonly=False)
        try:
            con.execute("BEGIN IMMEDIATE")
            p = self.env.run("query", "SELECT count(*) FROM v_events", timeout=10)
            self.assertEqual(p.returncode, 0, p.stderr)
        finally:
            con.rollback()
            con.close()


class QueryCaps(IngestBase):
    def test_row_cap_is_100_rows(self):
        e = self.env
        e.claude(S1, [F.user(S1, i, f"cap-u{i}", f"rowcapword {i}") for i in range(150)])
        e.ingest()
        self.assertEqual(e.event_count(), 150)
        doc = e.json("query", "SELECT seq FROM v_events")
        self.assertEqual(len(doc["rows"]), 100)
        self.assertTrue(doc["truncated"])

    def test_response_is_capped_at_40000_characters(self):
        e = self.env
        e.claude(S1, [F.user(S1, i, f"big-u{i}", f"big{i} " + F.filler(30000)) for i in range(20)])
        e.ingest()
        p = e.run("query", "SELECT text FROM v_events", "--json", check=True)
        self.assertLessEqual(len(p.stdout), 40000)
        doc = __import__("json").loads(p.stdout)
        self.assertTrue(doc["truncated"])
        self.assertGreaterEqual(len(doc["rows"]), 1)


if __name__ == "__main__":
    unittest.main()
