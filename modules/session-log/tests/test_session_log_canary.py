"""Format canary on real ingest, and declared runtime dependencies."""
import importlib.util
import json
import os
import shutil
import subprocess
import unittest

import session_log_fixtures as F
from session_log_fixtures import IngestBase, LogEnv, S1

MODULES = F.REPO_ROOT / "modules"


def load_check():
    path = MODULES / "ccgm-doctor" / "checks" / "session_log.py"
    spec = importlib.util.spec_from_file_location("doctor_session_log_canary", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def manifest(name: str) -> dict:
    return json.loads((MODULES / name / "module.json").read_text())


def dep_closure(name: str) -> list[str]:
    seen, todo = [], [name]
    while todo:
        m = todo.pop()
        if m not in seen:
            seen.append(m)
            todo += manifest(m).get("dependencies", [])
    return seen


class UnknownFormats(IngestBase):
    def write(self, extra_claude, extra_codex):
        e = self.env
        self.path = e.claude(S1, F.standard_claude_session(S1) + extra_claude)
        e.codex("rollout-canary", [
            {"type": "session_meta", "timestamp": F.ts(0),
             "payload": {"id": "codex-canary", "cwd": "/Users/x/code/app"}},
            {"type": "response_item", "timestamp": F.ts(1),
             "payload": {"type": "message", "role": "user", "id": "cx-1",
                         "content": [{"type": "input_text", "text": "codex canary"}]}},
        ] + extra_codex)

    def odd_lines(self, n):
        claude = [{"type": "brand-new-type", "sessionId": S1, "uuid": f"odd-{n}-{i}",
                   "timestamp": F.ts(40 + i), "note": "UNKNOWNLINETEXT"} for i in range(2)]
        codex = [{"type": "new_event", "timestamp": F.ts(41), "payload": {"x": "UNKNOWNLINETEXT"}},
                 {"type": "response_item", "timestamp": F.ts(42),
                  "payload": {"type": "new_payload", "id": f"np-{n}", "x": "UNKNOWNLINETEXT"}}]
        return claude, codex

    def table(self):
        return {(h, t): c for h, t, c in self.env.rows(
            "SELECT harness, type, count FROM unknown_formats")}

    def test_known_types_record_nothing(self):
        self.write([], [])
        self.env.ingest()
        self.assertEqual(self.table(), {})

    def test_unknown_types_are_counted_without_text(self):
        claude, codex = self.odd_lines(0)
        self.write(claude, codex)
        self.env.ingest()
        self.assertEqual(self.table(), {("claude", "brand-new-type"): 2, ("codex", "new_event"): 1,
                                        ("codex-payload", "new_payload"): 1})
        cols = [r[1] for r in self.env.rows("PRAGMA table_info(unknown_formats)")]
        self.assertEqual(cols, ["harness", "type", "first_seen", "count"])
        self.assertTrue(all(self.env.rows("SELECT first_seen FROM unknown_formats")))
        dump = "\n".join(str(r) for r in self.env.rows("SELECT * FROM unknown_formats"))
        self.assertNotIn("UNKNOWNLINETEXT", dump)
        # An appended line counts once more; re-ingesting unchanged files adds nothing.
        with open(self.path, "a") as fh:
            fh.write(json.dumps(self.odd_lines(1)[0][0]) + "\n")
        self.env.ingest()
        self.env.ingest()
        self.assertEqual(self.table()[("claude", "brand-new-type")], 3)

    def test_doctor_fails_naming_the_type(self):
        claude, codex = self.odd_lines(0)
        self.write(claude, codex)
        self.env.ingest()
        claude_dir = self.env.home / ".claude"
        os.environ["CCGM_HOME"] = str(self.env.ccgm)
        self.addCleanup(os.environ.pop, "CCGM_HOME", None)
        (claude_dir / "bin").mkdir(parents=True, exist_ok=True)
        (claude_dir / "bin" / "ccgm-log").write_text("#!/bin/sh\n")
        findings = load_check().run(claude_dir)
        errors = [f for f in findings if f["severity"] == "error"]
        self.assertEqual(len(errors), 1, findings)
        for name in ("brand-new-type", "new_event", "new_payload"):
            self.assertIn(name, errors[0]["detail"])
        self.assertIn("formats.json", errors[0]["detail"])

    def test_ingest_clears_types_formats_json_now_lists(self):
        self.write([], [])
        self.env.ingest()
        con = self.env.db(readonly=False)
        con.execute("INSERT INTO unknown_formats VALUES ('claude', 'user', '2026-01-01', 4),"
                    " ('codex-payload', 'still_unknown', '2026-01-01', 1)")
        con.commit()
        con.close()
        self.env.ingest()
        self.assertEqual(self.table(), {("codex-payload", "still_unknown"): 1})


class Dependencies(unittest.TestCase):
    def test_graph_has_no_cycle_and_names_runtime_imports(self):
        self.assertIn("hooks", manifest("session-log")["dependencies"])
        self.assertNotIn("dreaming", dep_closure("session-log"))
        self.assertIn("session-log", manifest("dreaming")["dependencies"])
        for name in [p.parent.name for p in MODULES.glob("*/module.json")]:
            with self.subTest(module=name):
                for dep in manifest(name).get("dependencies", []):
                    self.assertNotIn(name, dep_closure(dep), f"cycle through {dep}")

    def test_copy_install_of_declared_closure_alone_ingests_and_redacts(self):
        env = LogEnv()
        self.addCleanup(env.cleanup)
        claude = env.home / ".claude"
        for mod in dep_closure("session-log"):
            for src, spec in manifest(mod).get("files", {}).items():
                if spec.get("type") in ("lib", "script"):
                    dst = claude / spec["target"]
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(MODULES / mod / src, dst)
        (claude / ".ccgm-manifest.json").write_text(json.dumps({"linkMode": False}))
        env.claude(S1, [F.user(S1, 0, "dep-u1", f"copyinstalltopic {F.FAKE_KEY}")])
        bin_ = str(claude / "bin" / "ccgm-log")
        p = subprocess.run([bin_, "ingest"], env=env.env(), capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        p = subprocess.run([bin_, "sessions", "search", "copyinstalltopic", "--json"],
                           env=env.env(), capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(json.loads(p.stdout)["hits"]), 1)
        self.assertNotIn(F.FAKE_KEY, p.stdout)
        self.assertFalse((claude / "lib" / "transcript_miner.py").exists())


if __name__ == "__main__":
    unittest.main()
