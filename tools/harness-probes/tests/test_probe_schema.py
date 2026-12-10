"""Every stored fact row must match fact.schema.json. No real binary is called."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _load import FACTS_DIR, PROBES_DIR, load_probe  # noqa: E402

probe = load_probe()
SCHEMA = json.loads((PROBES_DIR / "fact.schema.json").read_text())

GOOD = {
    "fact": "some_fact",
    "harness": "claude",
    "version": "1.2.3",
    "observed": True,
    "evidence_sha256": "a" * 64,
    "probed_at": "2026-12-10T12:00:00Z",
}


class SchemaRules(unittest.TestCase):
    def test_good_row_passes(self):
        self.assertEqual(probe.validate(GOOD, SCHEMA), [])

    def test_null_observed_fails(self):
        row = dict(GOOD, observed=None)
        self.assertNotEqual(probe.validate(row, SCHEMA), [])

    def test_missing_key_fails(self):
        row = dict(GOOD)
        del row["evidence_sha256"]
        self.assertNotEqual(probe.validate(row, SCHEMA), [])

    def test_extra_key_fails(self):
        self.assertNotEqual(probe.validate(dict(GOOD, session_text="x"), SCHEMA), [])

    def test_bad_hash_fails(self):
        self.assertNotEqual(probe.validate(dict(GOOD, evidence_sha256="xyz"), SCHEMA), [])

    def test_structured_unobservable_passes(self):
        row = dict(GOOD, observed={"unobservable": "needs a credential"})
        self.assertEqual(probe.validate(row, SCHEMA), [])
        self.assertEqual(probe.semantic_problems(row), [])

    def test_unstructured_unobservable_fails(self):
        row = dict(GOOD, observed={"unobservable": ""})
        self.assertNotEqual(probe.semantic_problems(row), [])

    def test_user_name_in_any_string_fails(self):
        import getpass
        name = getpass.getuser()
        if len(name) < 3:
            self.skipTest("user name too short to match safely")
        row = dict(GOOD, observed={"note": f"ran as {name} today"})
        self.assertNotEqual(probe.semantic_problems(row), [])

    def test_host_name_in_any_string_fails(self):
        import socket
        host = socket.gethostname().split(".")[0]
        if len(host) < 3:
            self.skipTest("host name too short to match safely")
        row = dict(GOOD, observed={"note": f"ran on {host}"})
        self.assertNotEqual(probe.semantic_problems(row), [])

    def test_home_path_in_version_fails(self):
        row = dict(GOOD, version="/Users/someone/bin/claude 2.1")
        self.assertNotEqual(probe.validate(row, SCHEMA) + probe.semantic_problems(row), [])

    def test_home_path_fails(self):
        row = dict(GOOD, observed={"path": "/Users/someone/x"})
        self.assertNotEqual(probe.semantic_problems(row), [])


class StoredFacts(unittest.TestCase):
    def test_every_stored_row_matches_schema(self):
        files = sorted(FACTS_DIR.glob("*.json"))
        self.assertTrue(files, "no docs/harness-facts/*.json found")
        for f in files:
            doc = json.loads(f.read_text())
            for row in doc["facts"]:
                with self.subTest(file=f.name, fact=row.get("fact")):
                    self.assertEqual(probe.validate(row, SCHEMA), [])
                    self.assertEqual(probe.semantic_problems(row), [])

    def test_each_harness_file_holds_every_declared_fact(self):
        for name in ("claude", "codex"):
            mod = probe.load_harness(name)
            doc = json.loads((FACTS_DIR / f"{name}.json").read_text())
            self.assertEqual(
                sorted(r["fact"] for r in doc["facts"]), sorted(mod.FACTS), name
            )


if __name__ == "__main__":
    unittest.main()
