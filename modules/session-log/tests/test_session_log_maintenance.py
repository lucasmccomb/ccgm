"""Triggers, purge, reredact, gc: the only paths that remove stored text."""
import sqlite3
import unittest

import session_log_fixtures as F
from session_log_fixtures import IngestBase, S1, S2, SUB_ONLY


class Triggers(IngestBase):
    def setUp(self):
        super().setUp()
        self.standard_fixture()
        self.env.ingest()

    def test_update_on_events_is_rejected(self):
        con = self.env.db(readonly=False)
        self.addCleanup(con.close)
        with self.assertRaises(sqlite3.DatabaseError):
            con.execute("UPDATE events SET text = 'tampered'")
            con.commit()
        self.assertEqual(self.env.scalar("SELECT count(*) FROM events WHERE text='tampered'"), 0)

    def test_delete_on_events_is_rejected_on_a_read_write_connection(self):
        before = self.env.event_count()
        con = self.env.db(readonly=False)
        self.addCleanup(con.close)
        with self.assertRaises(sqlite3.DatabaseError):
            con.execute("DELETE FROM events")
            con.commit()
        self.assertEqual(self.env.event_count(), before)


class Purge(IngestBase):
    def setUp(self):
        super().setUp()
        self.standard_fixture()
        self.env.claude(S2, F.standard_claude_session(S2, tag="keep", n0=50),
                        proj=F.PROJ_DIR_OTHER)
        self.env.ingest()

    def session_ids_for(self, sid):
        return {r[0] for r in self.env.rows(
            "SELECT id FROM sessions WHERE id = ? OR parent_id = ?", (sid, sid))}

    def test_purge_session_removes_rows_and_archive_files(self):
        self.assertTrue(self.session_ids_for(S1))
        before_other = self.env.scalar("SELECT count(*) FROM events WHERE session_id = ?", (S2,))
        self.assertTrue(self.env.archives_containing(S1))
        self.env.run("purge", "--session", S1, check=True)
        self.assertEqual(self.session_ids_for(S1), set())
        self.assertEqual(self.env.scalar(
            "SELECT count(*) FROM events WHERE text LIKE ?", (f"%{SUB_ONLY}%",)), 0)
        self.assertEqual(self.env.scalar(
            "SELECT count(*) FROM events_fts WHERE events_fts MATCH 'SUBONLY_tool_marker_5521'"), 0)
        self.assertEqual(self.env.archives_containing(S1), [], "archive file of S1 remains")
        self.assertEqual(self.env.scalar(
            "SELECT count(*) FROM events WHERE session_id = ?", (S2,)), before_other)
        self.assertTrue(self.env.archives_containing(S2))
        self.assertTrue(self.env.archives_containing("codex-0001"))

    def test_delete_through_read_connection_after_purge_still_fails(self):
        self.env.run("purge", "--session", S1, check=True)
        remaining = self.env.event_count()
        self.assertGreater(remaining, 0)
        p = self.env.run("query", "DELETE FROM events")
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(self.env.event_count(), remaining)

    def test_purge_project_removes_only_that_project(self):
        self.env.run("purge", "--project", "ccgm", check=True)
        self.assertEqual(self.env.scalar("SELECT count(*) FROM sessions WHERE project='ccgm'"), 0)
        self.assertEqual(self.env.archives_containing(S1), [])
        self.assertTrue(self.env.archives_containing(S2))

    def test_purge_before_removes_older_sessions(self):
        cut = F.ts(30)  # after S1 and its subagent, before S2 (n0=50) and codex (n0=20 is earlier)
        self.env.run("purge", "--before", cut, check=True)
        self.assertEqual(self.session_ids_for(S1), set())
        self.assertEqual(self.env.scalar("SELECT count(*) FROM sessions WHERE harness='codex'"), 0)
        self.assertEqual(self.env.scalar("SELECT count(*) FROM sessions WHERE id=?", (S2,)), 1)

    def test_purge_requires_a_selector(self):
        before = self.env.event_count()
        self.assertNotEqual(self.env.run("purge").returncode, 0)
        self.assertEqual(self.env.event_count(), before)


class Reredact(IngestBase):
    MARK = "ZEPHYRCODE-4417"

    def test_added_pattern_removes_text_from_index_and_archive(self):
        e = self.env
        e.claude(S1, [F.user(S1, 0, "rr-u1", f"reredacttopic mentions {self.MARK} here")])
        e.ingest()
        self.assertEqual(e.scalar("SELECT count(*) FROM events WHERE text LIKE ?",
                                  (f"%{self.MARK}%",)), 1)
        self.assertTrue(e.archives_containing(self.MARK))
        e.write_patterns(r"ZEPHYRCODE-\d+")
        e.run("reredact", check=True)
        self.assertEqual(e.scalar("SELECT count(*) FROM events WHERE text LIKE ?",
                                  (f"%{self.MARK}%",)), 0)
        self.assertEqual(e.scalar(
            "SELECT count(*) FROM events_fts WHERE events_fts MATCH 'ZEPHYRCODE'"), 0)
        self.assertEqual(e.archives_containing(self.MARK), [])
        self.assertNotIn(self.MARK.encode(), e.store_bytes_outside_raw())
        # the event survives with its surroundings
        self.assertEqual(e.scalar(
            "SELECT count(*) FROM events WHERE text LIKE '%reredacttopic%'"), 1)

    def test_reredact_keeps_archive_gzip_and_mode_0600(self):
        import stat
        e = self.env
        e.claude(S1, [F.user(S1, 0, "rr-u1", f"topic {self.MARK}")])
        e.ingest()
        e.write_patterns(r"ZEPHYRCODE-\d+")
        e.run("reredact", check=True)
        files = e.archive_files()
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].read_bytes()[:2], b"\x1f\x8b")
        self.assertEqual(stat.S_IMODE(files[0].stat().st_mode), 0o600)

    def test_events_stay_immutable_after_reredact(self):
        e = self.env
        e.claude(S1, [F.user(S1, 0, "rr-u1", f"topic {self.MARK}")])
        e.ingest()
        e.write_patterns(r"ZEPHYRCODE-\d+")
        e.run("reredact", check=True)
        con = e.db(readonly=False)
        self.addCleanup(con.close)
        with self.assertRaises(sqlite3.DatabaseError):
            con.execute("UPDATE events SET text='x'")
            con.commit()

    def test_ingest_applies_extra_patterns_from_the_start(self):
        e = self.env
        e.write_patterns(r"ZEPHYRCODE-\d+")
        e.claude(S1, [F.user(S1, 0, "rr-u1", f"topic {self.MARK}")])
        e.ingest()
        self.assertEqual(e.scalar("SELECT count(*) FROM events WHERE text LIKE ?",
                                  (f"%{self.MARK}%",)), 0)


class Gc(IngestBase):
    def test_gc_drops_rows_and_archives_older_than_retention(self):
        e = self.env
        e.claude(S1, F.standard_claude_session(S1))
        e.ingest()
        e.run("gc", "--retention-days", "365", check=True)
        self.assertGreater(e.event_count(), 0)
        e.run("gc", "--retention-days", "30", check=True)
        self.assertEqual(e.event_count(), 0)
        self.assertEqual(e.archive_files(), [])


if __name__ == "__main__":
    unittest.main()
