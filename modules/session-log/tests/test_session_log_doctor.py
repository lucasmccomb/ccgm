"""The ccgm-doctor check for the session log (modules/ccgm-doctor/checks)."""
import importlib.util
import os
import sqlite3
import unittest

import session_log_fixtures as F
from session_log_fixtures import IngestBase, S1

CHECK = F.REPO_ROOT / "modules" / "ccgm-doctor" / "checks" / "session_log.py"


def load_check():
    spec = importlib.util.spec_from_file_location("sl_doctor_check", CHECK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class DoctorCheck(IngestBase):
    def setUp(self):
        super().setUp()
        self.claude_dir = self.env.home / ".claude"
        self.claude_dir.mkdir(parents=True, exist_ok=True)
        os.environ["CCGM_HOME"] = str(self.env.ccgm)
        self.addCleanup(os.environ.pop, "CCGM_HOME", None)
        self.check = load_check()

    def install_bin(self):
        (self.claude_dir / "bin").mkdir(exist_ok=True)
        (self.claude_dir / "bin" / "ccgm-log").write_text("#!/bin/sh\n")

    def test_not_installed_reports_nothing(self):
        self.assertEqual(self.check.run(self.claude_dir), [])

    def test_installed_but_never_ingested_warns(self):
        self.install_bin()
        found = self.check.run(self.claude_dir)
        self.assertEqual([f["severity"] for f in found], ["warn"])
        self.assertIn("ingest", found[0]["detail"])

    def test_healthy_store_reports_nothing(self):
        self.install_bin()
        self.env.claude(S1, F.standard_claude_session(S1))
        self.env.ingest()
        self.assertEqual(self.check.run(self.claude_dir), [])

    def test_missing_trigger_is_an_error(self):
        self.install_bin()
        self.env.claude(S1, F.standard_claude_session(S1))
        self.env.ingest()
        con = sqlite3.connect(str(self.env.db_path))
        con.execute("DROP TRIGGER events_no_delete")
        con.commit()
        con.close()
        found = self.check.run(self.claude_dir)
        self.assertIn("error", [f["severity"] for f in found])
        for f in found:
            self.assertLessEqual({"check", "severity", "path", "detail"}, set(f))

    def test_loose_file_mode_warns(self):
        self.install_bin()
        self.env.claude(S1, F.standard_claude_session(S1))
        self.env.ingest()
        os.chmod(self.env.db_path, 0o644)
        found = self.check.run(self.claude_dir)
        self.assertTrue(any("0600" in f["detail"] for f in found))


if __name__ == "__main__":
    unittest.main()
