"""Builder-side tests for cases the protected suite does not pin."""
import json
import unittest

import session_log_fixtures as F
from session_log_fixtures import IngestBase, S1, AGENT
from test_session_log_ingest import load_ingest


class SlugShapes(unittest.TestCase):
    def setUp(self):
        self.slug = load_ingest().repo_slug

    def test_flat_clone_and_worktree_paths(self):
        self.assertEqual(self.slug("/Users/x/code/lem-app-repos/lem-app-2"), "lem-app")
        self.assertEqual(self.slug(F.CWD_CCGM + "/.claude/worktrees/e7"), "ccgm")
        self.assertEqual(self.slug("/Users/x/code/other-app"), "other-app")

    def test_encoded_clone_dirs(self):
        self.assertEqual(self.slug(F.PROJ_DIR_CCGM), "ccgm")
        self.assertEqual(self.slug("-Users-x-code-my-app-workspaces-my-app-w1-my-app-w1-c3"), "my-app")
        self.assertEqual(self.slug("-Users-x-code-my-app-repos-my-app-0"), "my-app")
        self.assertEqual(self.slug("-Users-x-code-other-app"), "other-app")


class Lifecycle(IngestBase):
    def test_purged_session_is_not_ingested_again(self):
        e = self.env
        e.claude(S1, F.standard_claude_session(S1))
        e.ingest()
        e.run("purge", "--session", S1, check=True)
        with open(e.sources[0], "a") as fh:
            fh.write(json.dumps(F.user(S1, 40, "late-u", "latecomer text")) + "\n")
        e.ingest()
        self.assertEqual(e.scalar("SELECT count(*) FROM sessions WHERE id = ?", (S1,)), 0)
        self.assertEqual(e.archives_containing(S1), [])

    def test_subagent_of_internal_run_is_skipped(self):
        e = self.env
        sid = "internal-parent"
        e.claude(sid, [F.user(sid, 0, "ip-u1", "ccgm-internal-run: review\nbody")])
        e.claude_subagent(sid, AGENT, [F.user(sid, 1, "ip-sa", "INTERNALSUB marker",
                                              sidechain=True, agent_id=AGENT)])
        e.ingest()
        self.assertEqual(e.scalar("SELECT count(*) FROM events WHERE text LIKE '%INTERNALSUB%'"), 0)
        self.assertEqual(e.archive_files(), [])

    def test_codex_append_keeps_the_session_id(self):
        e = self.env
        path = e.codex("codex-inc", F.codex_lines("codex-inc", F.CWD_OTHER))
        e.ingest()
        with open(path, "a") as fh:
            fh.write(json.dumps({"timestamp": F.ts(30), "type": "response_item", "payload": {
                "type": "message", "role": "assistant", "id": "codex-inc-m9",
                "content": [{"type": "output_text", "text": "codexlateword"}]}}) + "\n")
        e.ingest()
        self.assertEqual(e.rows("SELECT DISTINCT session_id FROM events"), [("codex-inc",)])

    def test_query_as_of_limits_v_sessions(self):
        e = self.env
        e.claude(S1, F.standard_claude_session(S1))
        e.claude("late", F.standard_claude_session("late", n0=60), proj=F.PROJ_DIR_OTHER)
        e.ingest()
        doc = e.json("query", "SELECT id FROM v_sessions", "--as-of", F.ts(30))
        self.assertEqual(doc["rows"], [[S1]])

    def test_search_code_mode_finds_identifiers(self):
        e = self.env
        e.claude(S1, [F.user(S1, 0, "c-u1", "it failed with ERR_NO_SPACE in my-file.py")])
        e.ingest()
        doc = e.json("sessions", "search", "my-file.py", "--mode", "code")
        self.assertEqual(len(doc["hits"]), 1)


if __name__ == "__main__":
    unittest.main()
