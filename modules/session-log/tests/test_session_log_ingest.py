"""Ingest: readers, subagents, dedup, idempotence, redaction, archive, schema."""
import importlib.util
import os
import stat
import sys
import unittest

import session_log_fixtures as F
from session_log_fixtures import LogEnv, IngestBase, S1, S2, AGENT, SUB_ONLY

def load_ingest():
    path = F.LIB_DIR / "ingest.py"
    spec = importlib.util.spec_from_file_location("sl_ingest", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sl_ingest"] = mod
    spec.loader.exec_module(mod)
    return mod


class FixtureIngest(IngestBase):
    def test_ingest_exits_zero_and_creates_store(self):
        self.standard_fixture()
        self.env.ingest()
        self.assertTrue(self.env.db_path.exists())

    def test_default_store_is_under_home_claude_when_ccgm_home_unset(self):
        self.standard_fixture()
        env = self.env.env()
        env.pop("CCGM_HOME")
        import subprocess
        p = subprocess.run([str(F.BIN), "ingest"], env=env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue((self.env.home / ".claude" / "session-log" / "log.db").exists())

    def test_schema_matches_plan_section_3_3(self):
        self.standard_fixture()
        self.env.ingest()
        names = {r[0] for r in self.env.rows("SELECT name FROM sqlite_master")}
        for t in ("sessions", "events", "events_fts", "events_code_fts", "ingest_state", "access"):
            self.assertIn(t, names)
        cols = lambda t: {r[1] for r in self.env.rows(f"PRAGMA table_info({t})")}
        self.assertLessEqual(
            {"id", "harness", "project", "cwd", "branch", "model", "started_at", "ended_at",
             "source_path", "source_sha256", "parent_id"}, cols("sessions"))
        self.assertLessEqual(
            {"id", "event_uid", "session_id", "seq", "ts", "role", "kind", "tool_name",
             "trust", "text", "raw_offset"}, cols("events"))
        self.assertLessEqual({"source_path", "size", "mtime", "offset"}, cols("ingest_state"))
        self.assertLessEqual({"ts", "caller", "kind", "target"}, cols("access"))
        fts_sql = self.env.scalar("SELECT sql FROM sqlite_master WHERE name='events_fts'")
        self.assertIn("fts5", fts_sql.lower())
        self.assertIn("porter", fts_sql.lower())

    def test_both_harnesses_and_subagent_parent_recorded(self):
        self.standard_fixture()
        self.env.ingest()
        harnesses = {r[0] for r in self.env.rows("SELECT DISTINCT harness FROM sessions")}
        self.assertEqual(harnesses, {"claude", "codex"})
        parent = self.env.rows(
            "SELECT s.parent_id FROM events e JOIN sessions s ON s.id = e.session_id "
            "WHERE e.text LIKE ?", (f"%{SUB_ONLY}%",))
        self.assertEqual(len(parent), 1)
        self.assertEqual(parent[0][0], S1, "subagent session must point at its parent")

    def test_tool_calls_and_results_indexed_with_trust(self):
        self.standard_fixture()
        self.env.ingest()
        tool_trust = {r[0] for r in self.env.rows(
            "SELECT DISTINCT trust FROM events WHERE text LIKE '%TOOLOUTmainmarker%'")}
        self.assertEqual(tool_trust, {"untrusted"})
        authored = {r[0] for r in self.env.rows(
            "SELECT DISTINCT trust FROM events WHERE text LIKE '%authoredmainmarker%' "
            "OR text LIKE '%assistantmainmarker%'")}
        self.assertEqual(authored, {"authored"})
        self.assertGreaterEqual(self.env.scalar(
            "SELECT count(*) FROM events WHERE tool_name = 'Bash'"), 1)

    def test_codex_rollout_events_indexed(self):
        self.standard_fixture()
        self.env.ingest()
        for word in ("codexuserword", "codexassistword", "CODEXTOOLOUT_zz9"):
            n = self.env.scalar(
                "SELECT count(*) FROM events e JOIN sessions s ON s.id=e.session_id "
                "WHERE s.harness='codex' AND e.text LIKE ?", (f"%{word}%",))
            self.assertEqual(n, 1, word)
        project = self.env.scalar("SELECT project FROM sessions WHERE harness='codex'")
        self.assertEqual(project, "other-app")

    def test_api_request_blob_and_other_noise_skipped(self):
        self.standard_fixture()
        self.env.ingest()
        self.assertEqual(self.env.scalar(
            "SELECT count(*) FROM events WHERE text LIKE '%BLOBMARK_%'"), 0)
        self.assertEqual(self.env.scalar(
            "SELECT count(*) FROM events_fts WHERE events_fts MATCH 'BLOBMARK_QQQQ*'"), 0)
        self.assertNotIn(b"BLOBMARK_", self.env.store_bytes_outside_raw())

    def test_second_ingest_adds_zero_rows(self):
        self.standard_fixture()
        self.env.ingest()
        n_events = self.env.event_count()
        n_sessions = self.env.scalar("SELECT count(*) FROM sessions")
        n_archive = len(self.env.archive_files())
        self.assertGreater(n_events, 0)
        self.env.ingest()
        self.assertEqual(self.env.event_count(), n_events)
        self.assertEqual(self.env.scalar("SELECT count(*) FROM sessions"), n_sessions)
        self.assertEqual(len(self.env.archive_files()), n_archive)

    def test_appended_lines_are_ingested_incrementally(self):
        self.standard_fixture()
        main = self.env.sources[0]
        self.env.ingest()
        before = self.env.event_count()
        import json
        with open(main, "a") as fh:
            fh.write(json.dumps(F.assistant_text(S1, 30, f"{S1}-a9", "appendedword later")) + "\n")
        self.env.ingest()
        self.assertEqual(self.env.event_count(), before + 1)
        self.env.ingest()
        self.assertEqual(self.env.event_count(), before + 1)
        # the archive follows the source byte for byte
        match = [p for p in self.env.archive_files()
                 if self.env.archive_text(p) == main.read_bytes()]
        self.assertEqual(len(match), 1)

    def test_event_in_two_files_is_stored_once(self):
        e = self.env
        shared = F.user(S1, 0, "shared-uuid-77", "dupmarker the shared event")
        e.claude(S1, [shared, F.assistant_text(S1, 1, "only-in-a", "firstfileonly")])
        e.claude(S2, [dict(shared, sessionId=S2),
                      F.assistant_text(S2, 2, "only-in-b", "secondfileonly")])
        e.ingest()
        self.assertEqual(e.scalar(
            "SELECT count(*) FROM events WHERE text LIKE '%dupmarker%'"), 1)
        self.assertEqual(e.scalar(
            "SELECT count(*) FROM events WHERE event_uid LIKE '%shared-uuid-77%'"), 1)
        e.ingest()
        self.assertEqual(e.scalar(
            "SELECT count(*) FROM events WHERE text LIKE '%dupmarker%'"), 1)
        self.assertEqual(e.scalar(
            "SELECT count(*) FROM events WHERE text LIKE '%firstfileonly%' "
            "OR text LIKE '%secondfileonly%'"), 2)

    def test_fake_api_key_absent_from_indexed_text(self):
        self.standard_fixture()
        self.env.ingest()
        self.assertEqual(self.env.scalar(
            "SELECT count(*) FROM events WHERE text LIKE ?", (f"%{F.FAKE_KEY}%",)), 0)
        self.assertEqual(self.env.scalar(
            "SELECT count(*) FROM events WHERE text LIKE '%leak check%'"), 1)
        self.assertNotIn(F.FAKE_KEY.encode(), self.env.store_bytes_outside_raw())
        fragment = F.FAKE_KEY[4:24]
        self.assertEqual(self.env.scalar(
            "SELECT count(*) FROM events WHERE text LIKE ?", (f"%{fragment}%",)), 0)

    def test_raw_archive_is_gzip_byte_exact_mode_0600(self):
        self.standard_fixture()
        self.env.ingest()
        archives = self.env.archive_files()
        self.assertEqual(len(archives), len(self.env.sources))
        for src in self.env.sources:
            matches = [p for p in archives if self.env.archive_text(p) == src.read_bytes()]
            self.assertEqual(len(matches), 1, f"no byte-exact archive for {src.name}")
            p = matches[0]
            self.assertEqual(p.read_bytes()[:2], b"\x1f\x8b", "archive is not gzip")
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
            self.assertIn(p.relative_to(self.env.raw).parts[0], {"claude", "codex"})
        # the raw archive stays byte-exact, so the key is still there
        self.assertTrue(self.env.archives_containing(F.FAKE_KEY))

    def test_ccgm_internal_runs_are_not_ingested(self):
        e = self.env
        for kind in ("eval", "review", "dreaming"):
            sid = f"internal-{kind}"
            e.claude(sid, [F.user(sid, 0, f"{sid}-u1",
                                  f"ccgm-internal-run: {kind}\nINTERNALMARK_{kind} body"),
                           F.assistant_text(sid, 1, f"{sid}-a1", f"INTERNALMARK_{kind} reply")])
        e.claude(S1, F.standard_claude_session(S1, tag="norm"))
        e.ingest()
        self.assertEqual(e.scalar("SELECT count(*) FROM events WHERE text LIKE '%INTERNALMARK_%'"), 0)
        self.assertEqual(e.scalar("SELECT count(*) FROM sessions WHERE id LIKE 'internal-%'"), 0)
        self.assertGreater(e.scalar("SELECT count(*) FROM events WHERE text LIKE '%authorednormmarker%'"), 0)

    def test_malformed_and_unknown_lines_do_not_abort_ingest(self):
        e = self.env
        e.claude(S1, F.standard_claude_session(S1, tag="ok") + [
            "{not json", '{"type":"brand-new-type","uuid":"x"}'])
        e.ingest()
        self.assertGreater(e.scalar("SELECT count(*) FROM events WHERE text LIKE '%authoredokmarker%'"), 0)


class RepoSlug(unittest.TestCase):
    def test_encoded_workspace_dir_maps_to_ccgm(self):
        mod = load_ingest()
        self.assertEqual(mod.repo_slug("-Users-x-code-ccgm-workspaces"), "ccgm")

    def test_full_workspace_clone_cwd_maps_to_ccgm(self):
        mod = load_ingest()
        self.assertEqual(mod.repo_slug(F.CWD_CCGM), "ccgm")

    def test_sessions_carry_the_slug_as_project(self):
        env = LogEnv()
        self.addCleanup(env.cleanup)
        env.claude(S1, F.standard_claude_session(S1))
        env.ingest()
        self.assertEqual(env.scalar("SELECT project FROM sessions WHERE id = ?", (S1,)), "ccgm")


if __name__ == "__main__":
    unittest.main()
