"""Shared fixtures for the verify kit tests.

Interfaces these tests pin (the builder implements exactly these):

  bin/ccgm-verify-criteria  lint <spec> [--json]
                            launch <spec> --unit <id>
                            red-proof <spec> --base <sha> [--json]
                            run <spec> [--timeout SECONDS]
                            baseline [--write-baseline] [--check NAME=CMD] [--json]
  bin/ccgm-verify-receipt   --unit <id> [--json]

All verbs run in the current directory, which must be inside the git repo
under test. Run folder: ${CCGM_HOME}/verify/runs/<unit>/ with launch.json,
spec.json (byte copy of the spec), receipt.json and logs/<index>.log (one per
receipt command; sha256 of the file bytes equals commands[index].stdout_sha256).
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
CRITERIA = MODULE / "bin" / "ccgm-verify-criteria"
RECEIPT = MODULE / "bin" / "ccgm-verify-receipt"
SCHEMAS = MODULE / "schemas"
OLD_BASELINE = MODULE.parent / "verification" / "bin" / "ccgm-verify-baseline"

UNIT = "U-1"
SHA40 = "a" * 40
SHA64 = "b" * 64


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    return sha256_bytes(Path(path).read_bytes())


class Result:
    def __init__(self, cp):
        self.rc = cp.returncode
        self.out = cp.stdout
        self.err = cp.stderr
        self.text = cp.stdout + cp.stderr

    def json(self):
        return json.loads(self.out)


class KitCase(unittest.TestCase):
    """Temp CCGM_HOME, temp HOME, and a fixture git repo per test."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(os.path.realpath(self._tmp.name))
        self.home = self.tmp / "home"
        self.ccgm_home = self.tmp / "ccgm-home"
        self.home.mkdir()
        self.ccgm_home.mkdir()
        self.env = {
            k: v for k, v in os.environ.items()
            if not k.startswith(("GIT_", "CCGM_", "PYTHON"))
        }
        self.env.update(
            HOME=str(self.home),
            CCGM_HOME=str(self.ccgm_home),
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_SYSTEM=os.devnull,
            GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test",
            GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.test",
        )

    # --- process helpers -------------------------------------------------
    def _run(self, argv, cwd, timeout=60):
        cp = subprocess.run(argv, cwd=str(cwd), env=self.env, capture_output=True,
                            text=True, timeout=timeout)
        return Result(cp)

    def criteria(self, *args, cwd=None, timeout=60):
        # A missing CLI must fail the test, not satisfy "exits non-zero".
        self.assertTrue(CRITERIA.is_file(), f"not implemented: {CRITERIA}")
        return self._run([sys.executable, str(CRITERIA), *map(str, args)],
                         cwd or self.repo, timeout)

    def receipt_cli(self, *args, cwd=None):
        self.assertTrue(RECEIPT.is_file(), f"not implemented: {RECEIPT}")
        return self._run([sys.executable, str(RECEIPT), *map(str, args)],
                         cwd or self.repo)

    def git(self, *args, cwd=None):
        r = self._run(["git", *map(str, args)], cwd or self.repo)
        self.assertEqual(r.rc, 0, f"git {args}: {r.text}")
        return r.out.strip()

    # --- fixture repo ----------------------------------------------------
    def write(self, rel, content, mode=None):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        if mode:
            p.chmod(mode)
        return p

    def commit(self, msg):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)
        return self.git("rev-parse", "HEAD")

    def good_spec(self):
        return {
            "unit": UNIT,
            "criteria": [
                {"id": "AC-1", "text": "feature file says feature",
                 "verify": {"cmd": "sh tests/acceptance/test_ac1.sh", "expect_exit": 0}},
                {"id": "NC-1", "text": "guard must exist", "kind": "negative",
                 "verify": {"cmd": "sh tests/acceptance/test_nc1.sh", "expect_exit": 0}},
            ],
            "protected_paths": ["tests/acceptance/**"],
        }

    def make_repo(self, spec=None):
        """Base commit = the test-author commit: tests and spec, no implementation.

        Both acceptance scripts fail here (red). self.base is that commit."""
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.write("tests/acceptance/test_ac1.sh", 'grep -q feature impl.txt\n')
        self.write("tests/acceptance/test_nc1.sh", 'test -f guard.txt\n')
        self.write("tests/unit/test_old.sh", "exit 0\n")
        self.write("README.md", "fixture\n")
        self.spec = self.repo / "specs" / f"{UNIT}.json"
        self.write(f"specs/{UNIT}.json", json.dumps(spec or self.good_spec(), indent=2) + "\n")
        self.base = self.commit("test author")
        return self.base

    def build_impl(self):
        """Builder commit that turns every criterion green."""
        self.write("impl.txt", "feature\n")
        self.write("guard.txt", "guard\n")
        return self.commit("implement")

    def run_dir(self, unit=UNIT):
        return self.ccgm_home / "verify" / "runs" / unit

    def launch(self):
        r = self.criteria("launch", self.spec, "--unit", UNIT)
        self.assertEqual(r.rc, 0, r.text)
        return r

    def full_green(self):
        """make_repo, launch, build, run: a receipt that should verify."""
        self.make_repo()
        self.launch()
        self.head = self.build_impl()
        r = self.criteria("run", self.spec)
        self.assertEqual(r.rc, 0, r.text)
        return json.loads((self.run_dir() / "receipt.json").read_text())


# --- minimal JSON Schema validator -------------------------------------------
# jsonschema is not installed in CI, so the schema tests use this subset. The
# schemas under modules/verify/schemas/ must stay inside it; an unsupported
# keyword raises, so the builder cannot lean on a keyword that goes unchecked.
ANNOTATIONS = {"$schema", "$id", "title", "description", "$comment", "default", "examples"}
SUPPORTED = ANNOTATIONS | {
    "type", "enum", "const", "required", "properties", "additionalProperties",
    "items", "minItems", "minLength", "minimum", "pattern", "anyOf", "oneOf", "allOf",
}


class SchemaError(Exception):
    pass


def _type_ok(value, t):
    if t == "object":
        return isinstance(value, dict)
    if t == "array":
        return isinstance(value, list)
    if t == "string":
        return isinstance(value, str)
    if t == "boolean":
        return isinstance(value, bool)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if t == "null":
        return value is None
    raise ValueError(f"unsupported type {t}")


def validate(value, schema, path="$"):
    """Raise SchemaError when value does not satisfy schema."""
    unknown = set(schema) - SUPPORTED
    if unknown:
        raise ValueError(f"schema uses keywords outside the tested subset: {sorted(unknown)}")
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(value, t) for t in types):
            raise SchemaError(f"{path}: expected {types}, got {type(value).__name__}")
    if "enum" in schema and value not in schema["enum"]:
        raise SchemaError(f"{path}: {value!r} not in {schema['enum']}")
    if "const" in schema and value != schema["const"]:
        raise SchemaError(f"{path}: {value!r} != {schema['const']!r}")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            raise SchemaError(f"{path}: shorter than minLength")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            raise SchemaError(f"{path}: does not match {schema['pattern']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            raise SchemaError(f"{path}: below minimum")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                raise SchemaError(f"{path}: missing required {key!r}")
        props = schema.get("properties", {})
        for key, sub in props.items():
            if key in value:
                validate(value[key], sub, f"{path}.{key}")
        extra = schema.get("additionalProperties", True)
        for key in value:
            if key in props:
                continue
            if extra is False:
                raise SchemaError(f"{path}: unexpected property {key!r}")
            if isinstance(extra, dict):
                validate(value[key], extra, f"{path}.{key}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            raise SchemaError(f"{path}: fewer than minItems")
        if "items" in schema:
            for i, item in enumerate(value):
                validate(item, schema["items"], f"{path}[{i}]")
    for key in ("allOf",):
        for sub in schema.get(key, []):
            validate(value, sub, path)
    if "anyOf" in schema:
        if not _matches(value, schema["anyOf"], path, 1, None):
            raise SchemaError(f"{path}: matches none of anyOf")
    if "oneOf" in schema:
        if not _matches(value, schema["oneOf"], path, 1, 1):
            raise SchemaError(f"{path}: does not match exactly one of oneOf")


def _matches(value, subs, path, lo, hi):
    n = 0
    for sub in subs:
        try:
            validate(value, sub, path)
            n += 1
        except SchemaError:
            pass
    return n >= lo and (hi is None or n <= hi)


def load_schema(name):
    return json.loads((SCHEMAS / name).read_text())


def schema_accepts(name, value):
    try:
        validate(value, load_schema(name))
        return True
    except SchemaError:
        return False
