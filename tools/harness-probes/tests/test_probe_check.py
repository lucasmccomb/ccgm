"""--check and --check --reprobe, against a fake harness. No real binary is called."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _load import PROBES_DIR  # noqa: E402

PROBE = str(PROBES_DIR / "probe.py")

FAKE = textwrap.dedent('''
    import os
    NAME = "fake"
    FACTS = ["alpha", "beta"]
    REPROBE = ["alpha"]

    def version():
        return "9.9.9"

    def alpha(ctx):
        return ("value=" + os.environ.get("FAKE_ALPHA", "one")).encode()

    def derive_alpha(evidence):
        return evidence.decode().split("=", 1)[1]

    def beta(ctx):
        raise ctx.ProbeError("needs a credential")
''')


def run(args, home, env_extra=None):
    env = dict(os.environ, CCGM_HOME=home)
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, PROBE] + args, capture_output=True, text=True, env=env
    )


class CheckModes(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.tmp = holder.name
        self.probes = os.path.join(self.tmp, "probes")
        self.facts = os.path.join(self.tmp, "facts")
        os.makedirs(self.probes)
        os.makedirs(self.facts)
        with open(os.path.join(self.probes, "fake.py"), "w") as fh:
            fh.write(FAKE)
        self.base = ["--harness", "fake", "--probes-dir", self.probes,
                     "--facts-dir", self.facts]
        self.home = os.path.join(self.tmp, "ccgm")

    @staticmethod
    def load(path):
        with open(path) as fh:
            return json.load(fh)

    @staticmethod
    def save(path, doc):
        with open(path, "w") as fh:
            json.dump(doc, fh)

    def generate(self):
        r = run(self.base, self.home)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_generate_then_check_passes(self):
        self.generate()
        self.assertEqual(run(self.base + ["--check"], self.home).returncode, 0)

    def test_evidence_lands_under_ccgm_home(self):
        self.generate()
        found = []
        for root, _, files in os.walk(os.path.join(self.home, "probes")):
            found += files
        self.assertTrue(found)

    def test_deleted_fact_fails_check(self):
        self.generate()
        path = os.path.join(self.facts, "fake.json")
        doc = self.load(path)
        doc["facts"].pop()
        self.save(path, doc)
        r = run(self.base + ["--check"], self.home)
        self.assertNotEqual(r.returncode, 0)

    def test_null_observed_fails_check(self):
        self.generate()
        path = os.path.join(self.facts, "fake.json")
        doc = self.load(path)
        doc["facts"][0]["observed"] = None
        self.save(path, doc)
        self.assertNotEqual(run(self.base + ["--check"], self.home).returncode, 0)

    def test_reprobe_passes_when_unchanged(self):
        self.generate()
        r = run(self.base + ["--check", "--reprobe"], self.home)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_typed_in_value_fails_reprobe(self):
        self.generate()
        path = os.path.join(self.facts, "fake.json")
        doc = self.load(path)
        for row in doc["facts"]:
            if row["fact"] == "alpha":
                row["observed"] = "typed by hand"
        self.save(path, doc)
        self.assertNotEqual(run(self.base + ["--check"], self.home).returncode, 0)
        r = run(self.base + ["--check", "--reprobe"], self.home)
        self.assertNotEqual(r.returncode, 0)

    def test_typed_in_value_fails_plain_check_on_unsampled_fact(self):
        self.generate()
        path = os.path.join(self.facts, "fake.json")
        doc = self.load(path)
        for row in doc["facts"]:
            if row["fact"] == "beta":
                row["observed"] = {"unobservable": "typed by hand"}
        self.save(path, doc)
        self.assertNotEqual(run(self.base + ["--check"], self.home).returncode, 0)

    def test_missing_evidence_is_a_note_unless_required(self):
        self.generate()
        shutil.rmtree(os.path.join(self.home, "probes"))
        self.assertEqual(run(self.base + ["--check"], self.home).returncode, 0)
        r = run(self.base + ["--check", "--require-evidence"], self.home)
        self.assertNotEqual(r.returncode, 0)

    def test_changed_world_fails_reprobe(self):
        self.generate()
        r = run(self.base + ["--check", "--reprobe"], self.home, {"FAKE_ALPHA": "two"})
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
