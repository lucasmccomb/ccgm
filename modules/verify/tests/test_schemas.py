"""The three JSON schemas accept good examples and reject bad ones."""
import copy
import unittest

from helpers import SHA40, SHA64, load_schema, schema_accepts

GOOD_CRITERIA = {
    "unit": "U-14",
    "criteria": [
        {"id": "AC-1", "text": "POST returns 201",
         "verify": {"cmd": "pytest tests/acceptance -q", "expect_exit": 0}},
        {"id": "NC-1", "text": "foreign delete still fails", "kind": "negative",
         "verify": {"cmd": "pytest tests/acceptance -q -k foreign", "expect_exit": 0}},
        {"id": "J-1", "text": "settings look consistent", "kind": "judge",
         "rubric": "rubrics/settings.md"},
    ],
    "protected_paths": ["tests/acceptance/**", "specs/U-14.json"],
}

GOOD_RECEIPT = {
    "unit": "U-14", "base_sha": SHA40, "head_sha": "c" * 40, "spec_sha256": SHA64,
    "protected_paths_diff": [],
    "commands": [{"cmd": "npm test", "exit": 0, "started": "2026-12-05T10:01:02Z",
                  "stdout_sha256": SHA64, "runner": "local"}],
    "criteria": [{"id": "AC-1", "result": "pass"}, {"id": "AC-2", "result": "incomplete"},
                 {"id": "AC-3", "result": "fail"}],
    "judges": [], "rounds": 2, "cost_usd": 6.41,
}

GOOD_VERDICT = {
    "unit": "U-14",
    "criteria": [
        {"id": "AC-1", "verdict": "pass", "evidence": "receipt command 0 exit 0"},
        {"id": "AC-2", "verdict": "fail", "evidence": "exit 1: AssertionError in test_unauth"},
        {"id": "J-1", "verdict": "unknown", "evidence": "screenshot missing"},
    ],
    "findings": [
        {"id": "F-1", "text": "delete skips the ownership check",
         "repro_cmd": "pytest tests/acceptance -k foreign"},
        {"id": "F-2", "text": "copy tone reads off", "needs_human": True},
    ],
}


def mutated(base, fn):
    d = copy.deepcopy(base)
    fn(d)
    return d


def needs_human_false_no_repro(d):
    d["findings"][0].pop("repro_cmd")
    d["findings"][0]["needs_human"] = False


def drop(key):
    return lambda d: d.pop(key)


class SchemaFilesTests(unittest.TestCase):
    def test_schemas_are_valid_json_with_a_dollar_schema(self):
        for name in ("criteria", "receipt", "verdict"):
            s = load_schema(f"{name}.schema.json")
            self.assertEqual(s.get("type"), "object", name)
            self.assertIn("$schema", s, name)


class CriteriaSchemaTests(unittest.TestCase):
    N = "criteria.schema.json"

    def test_good(self):
        self.assertTrue(schema_accepts(self.N, GOOD_CRITERIA))

    def test_bad(self):
        bad = {
            "missing unit": drop("unit"),
            "missing criteria": drop("criteria"),
            "missing protected_paths": drop("protected_paths"),
            "empty criteria": lambda d: d.update(criteria=[]),
            "protected_paths not a list": lambda d: d.update(protected_paths="tests/**"),
            "protected_paths holds a number": lambda d: d.update(protected_paths=[1]),
            "criterion without id": lambda d: d["criteria"][0].pop("id"),
            "criterion without text": lambda d: d["criteria"][0].pop("text"),
            "verify without cmd": lambda d: d["criteria"][0]["verify"].pop("cmd"),
            "verify cmd not a string": lambda d: d["criteria"][0]["verify"].update(cmd=5),
            "empty verify cmd": lambda d: d["criteria"][0]["verify"].update(cmd=""),
            "expect_exit not an integer": lambda d: d["criteria"][0]["verify"].update(expect_exit="0"),
            "unknown kind": lambda d: d["criteria"][0].update(kind="bogus"),
        }
        for label, fn in bad.items():
            with self.subTest(label):
                self.assertFalse(schema_accepts(self.N, mutated(GOOD_CRITERIA, fn)))


class ReceiptSchemaTests(unittest.TestCase):
    N = "receipt.schema.json"

    def test_good(self):
        self.assertTrue(schema_accepts(self.N, GOOD_RECEIPT))

    def test_bad(self):
        bad = {
            "missing head_sha": drop("head_sha"),
            "missing base_sha": drop("base_sha"),
            "missing spec_sha256": drop("spec_sha256"),
            "missing protected_paths_diff": drop("protected_paths_diff"),
            "missing commands": drop("commands"),
            "missing criteria": drop("criteria"),
            "head_sha not hex": lambda d: d.update(head_sha="main"),
            "spec_sha256 too short": lambda d: d.update(spec_sha256="abc"),
            "result outside pass/fail/incomplete": lambda d: d["criteria"][0].update(result="maybe"),
            "criterion without id": lambda d: d["criteria"][0].pop("id"),
            "command exit as string": lambda d: d["commands"][0].update(exit="0"),
            "command without started": lambda d: d["commands"][0].pop("started"),
            "stdout_sha256 not hex": lambda d: d["commands"][0].update(stdout_sha256="zz"),
            "command without runner": lambda d: d["commands"][0].pop("runner"),
            "rounds as string": lambda d: d.update(rounds="2"),
            "cost_usd as string": lambda d: d.update(cost_usd="6.41"),
            "protected_paths_diff not a list": lambda d: d.update(protected_paths_diff="x"),
        }
        for label, fn in bad.items():
            with self.subTest(label):
                self.assertFalse(schema_accepts(self.N, mutated(GOOD_RECEIPT, fn)))


class VerdictSchemaTests(unittest.TestCase):
    N = "verdict.schema.json"

    def test_good(self):
        self.assertTrue(schema_accepts(self.N, GOOD_VERDICT))

    def test_good_without_findings(self):
        self.assertTrue(schema_accepts(self.N, mutated(GOOD_VERDICT, lambda d: d.update(findings=[]))))

    def test_each_verdict_value_is_accepted(self):
        for v in ("pass", "fail", "unknown"):
            with self.subTest(v):
                d = mutated(GOOD_VERDICT, lambda d, v=v: d["criteria"][0].update(verdict=v))
                self.assertTrue(schema_accepts(self.N, d))

    def test_bad(self):
        bad = {
            "missing unit": drop("unit"),
            "missing criteria": drop("criteria"),
            "verdict outside pass/fail/unknown": lambda d: d["criteria"][0].update(verdict="maybe"),
            "verdict incomplete": lambda d: d["criteria"][0].update(verdict="incomplete"),
            "criterion without verdict": lambda d: d["criteria"][0].pop("verdict"),
            "criterion without evidence": lambda d: d["criteria"][0].pop("evidence"),
            "empty evidence": lambda d: d["criteria"][0].update(evidence=""),
            "criterion without id": lambda d: d["criteria"][0].pop("id"),
            "finding with no repro and no needs_human": lambda d: d["findings"][0].pop("repro_cmd"),
            "finding with needs_human false and no repro": needs_human_false_no_repro,
            "finding with empty repro_cmd": lambda d: d["findings"][0].update(repro_cmd=""),
            "finding without text": lambda d: d["findings"][0].pop("text"),
        }
        for label, fn in bad.items():
            with self.subTest(label):
                self.assertFalse(schema_accepts(self.N, mutated(GOOD_VERDICT, fn)))


if __name__ == "__main__":
    unittest.main()
