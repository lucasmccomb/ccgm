"""The SessionEnd / daily hook that keeps the index current."""
import json
import os
import subprocess
import sys
import time
import unittest

import session_log_fixtures as F
from session_log_fixtures import IngestBase, S1

HOOK = F.MODULE_DIR / "hooks" / "session-log-ingest.py"


class Hook(IngestBase):
    def fire(self, event):
        start = time.monotonic()
        p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(
            {"hook_event_name": event, "session_id": "x"}), env=self.env.env(),
            capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertLess(time.monotonic() - start, 3.0, "hook must not wait for ingest")
        return p

    def wait_for_events(self, n=1, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.env.db_path.exists():
                try:
                    if self.env.event_count() >= n:
                        return
                except Exception:
                    pass
            time.sleep(0.2)
        self.fail("ingest did not run")

    def test_session_end_runs_ingest_in_the_background(self):
        self.env.claude(S1, F.standard_claude_session(S1))
        self.fire("SessionEnd")
        self.wait_for_events()

    def test_session_start_runs_the_daily_job_once_a_day(self):
        self.env.claude(S1, F.standard_claude_session(S1))
        self.fire("SessionStart")
        self.wait_for_events()
        stamp = self.env.store / "daily.stamp"
        self.assertTrue(stamp.exists())
        first = stamp.stat().st_mtime
        self.fire("SessionStart")
        self.assertEqual(stamp.stat().st_mtime, first)

    def test_stale_stamp_reruns_the_daily_job(self):
        self.env.store.mkdir(parents=True)
        stamp = self.env.store / "daily.stamp"
        stamp.write_text("")
        old = time.time() - 2 * 86400
        os.utime(stamp, (old, old))
        self.env.claude(S1, F.standard_claude_session(S1))
        self.fire("SessionStart")
        self.wait_for_events()
        self.assertGreater(stamp.stat().st_mtime, old + 86400)

    def test_other_events_and_bad_input_do_nothing(self):
        self.fire("PreToolUse")
        p = subprocess.run([sys.executable, str(HOOK)], input="not json", env=self.env.env(),
                           capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 0)
        time.sleep(0.5)
        self.assertFalse(self.env.db_path.exists())


if __name__ == "__main__":
    unittest.main()
