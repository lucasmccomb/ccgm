#!/usr/bin/env python3
"""Harness fact probes.

Each fact is one function in tools/harness-probes/<harness>.py. A probe returns
(observed, evidence_bytes). This file stores the row
{fact, harness, version, observed, evidence_sha256, probed_at} in
docs/harness-facts/<harness>.json and keeps the raw evidence under
${CCGM_HOME:-$HOME/.ccgm}/probes/<harness>/. Only the evidence hash enters the repo.

  probe.py --harness claude                run every probe, write the facts file
  probe.py --harness claude --fact NAME    run one probe, update that row
  probe.py --harness claude --check        validate the facts file, no binary call
  probe.py --harness claude --check --reprobe
                                           also run the harness's REPROBE sample
                                           and fail when a stored value differs

A harness is added by adding tools/harness-probes/<name>.py with NAME, FACTS,
REPROBE, version(), and for each fact two functions:
  <fact>(ctx)            runs the probe and returns the raw evidence (bytes)
  derive_<fact>(bytes)   turns that evidence into the observed value, with no I/O
--check re-derives every stored value from its evidence file (matched by sha256),
so a hand-edited value fails. Evidence lives on the probing machine only; where it is
absent --check prints a note, and --require-evidence turns the note into a failure.
"""
import argparse
import datetime
import getpass
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import types

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent
SCHEMA_PATH = HERE / "fact.schema.json"
DEFAULT_FACTS_DIR = REPO / "docs" / "harness-facts"
DEFAULT_BUDGET_USD = 5.0

# A path under a home directory, a temp dir, or a tilde path never belongs in a facts file.
PRIVATE_SHAPES = re.compile(r"(/Users/|/home/|/var/folders|/private/|/tmp/|~/)")
MAX_OBSERVED_CHARS = 600
UNOBSERVABLE_PREFIX = b"UNOBSERVABLE: "


class ProbeError(Exception):
    """The fact could not be observed on this machine. The message is the reason."""


# ---------------------------------------------------------------- schema ----

_TYPES = {
    "string": str, "boolean": bool, "object": dict, "array": list,
    "integer": int, "number": (int, float), "null": type(None),
}


def _is_type(value, name):
    if name in ("integer", "number") and isinstance(value, bool):
        return False
    return isinstance(value, _TYPES[name])


def validate(value, schema, where="row"):
    """Check a value against the subset of JSON Schema that fact.schema.json uses."""
    errs = []
    if "type" in schema and not _is_type(value, schema["type"]):
        return [f"{where}: expected {schema['type']}"]
    if "not" in schema and not validate(value, schema["not"], where):
        errs.append(f"{where}: matches a forbidden shape")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errs.append(f"{where}: too short")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errs.append(f"{where}: does not match {schema['pattern']}")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errs.append(f"{where}: missing {key}")
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    errs.append(f"{where}: unexpected key {key}")
        for key, sub in props.items():
            if key in value:
                errs += validate(value[key], sub, f"{where}.{key}")
    return errs


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)


def _identity_words():
    """The current user name and host name. Short names would match too much."""
    names = set()
    try:
        names.add(getpass.getuser())
    except Exception:
        pass
    host = socket.gethostname()
    names.update({host, host.split(".")[0]})
    return sorted(n for n in names if len(n) >= 3)


def semantic_problems(row):
    """Rules the schema cannot say, applied to every string in the row."""
    problems = []
    observed = row.get("observed")
    if isinstance(observed, dict) and "unobservable" in observed:
        reason = observed["unobservable"]
        if not isinstance(reason, str) or not reason.strip():
            problems.append("unobservable needs a non-empty reason string")
    dumped = json.dumps(observed, sort_keys=True)
    if len(dumped) > MAX_OBSERVED_CHARS:
        problems.append("observed is too long to be a fact; keep session text out")
    words = _identity_words()
    for s in _strings(row):
        if PRIVATE_SHAPES.search(s):
            problems.append("a field holds a home, temp or tilde path")
            break
    for s in _strings(row):
        hit = next((w for w in words
                    if re.search(rf"(?<![A-Za-z0-9]){re.escape(w)}(?![A-Za-z0-9])", s, re.I)), None)
        if hit:
            problems.append("a field holds the current user name or host name")
            break
    return problems


def load_schema():
    return json.loads(SCHEMA_PATH.read_text())


# --------------------------------------------------------------- helpers ----

def ccgm_home():
    return pathlib.Path(os.environ.get("CCGM_HOME") or pathlib.Path.home() / ".ccgm")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_binary(name):
    """Absolute path of a harness binary. Never goes through a shell alias."""
    override = os.environ.get(f"CCGM_PROBE_{name.upper()}_BIN")
    path = override or shutil.which(name)
    if not path:
        raise ProbeError(f"{name} binary not found on PATH")
    return str(pathlib.Path(path).absolute())


def run(argv, cwd, env=None, timeout=300, stdin=""):
    """Run a command with stdin closed. Returns (exit_code, combined_output)."""
    try:
        done = subprocess.run(
            argv, cwd=cwd, env=env, input=stdin, capture_output=True, text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise ProbeError(f"{os.path.basename(argv[0])} timed out after {timeout}s") from exc
    return done.returncode, (done.stdout or "") + (done.stderr or "")


def _ledger():
    return ccgm_home() / "probes" / "spend-ledger.jsonl"


def spent_usd():
    path = _ledger()
    if not path.exists():
        return 0.0
    return sum(json.loads(l)["usd"] for l in path.read_text().splitlines() if l.strip())


def budget_usd():
    return float(os.environ.get("CCGM_PROBE_BUDGET_USD", DEFAULT_BUDGET_USD))


def check_budget(next_cap):
    """Refuse a paid call when the ledger plus the call's own cap would pass the budget."""
    if spent_usd() + next_cap > budget_usd():
        raise ProbeError(
            f"spend budget ${budget_usd():.2f} reached (spent ${spent_usd():.2f})"
        )


def record_spend(harness, fact, usd):
    path = _ledger()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        fh.write(json.dumps({"harness": harness, "fact": fact, "usd": usd, "at": now()}) + "\n")


def save_evidence(harness, fact, data):
    folder = ccgm_home() / "probes" / harness
    folder.mkdir(parents=True, exist_ok=True)
    stamp = now().replace(":", "")
    (folder / f"{fact}-{stamp}.txt").write_bytes(data)


def load_harness(name, probes_dir=None):
    """Load <probes_dir>/<name>.py. Only plain names are accepted."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise SystemExit(f"bad harness name: {name}")
    path = pathlib.Path(probes_dir or HERE) / f"{name}.py"
    if not path.exists():
        raise SystemExit(f"no probe file for harness {name}: {path.name}")
    spec = importlib.util.spec_from_file_location(f"harness_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    mod.ProbeError = ProbeError  # harness derive functions raise it without importing probe.py
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------ core ----

def scrub(text):
    return re.sub(PRIVATE_SHAPES.pattern + r"\S*", "<path>", text)


def safe_version(mod):
    try:
        return mod.version() or "unknown"
    except Exception:
        return "unknown"


def derive_fact(mod, fact, evidence):
    """Evidence bytes to observed value. A ProbeError means the fact is unobservable."""
    if evidence.startswith(UNOBSERVABLE_PREFIX):
        return {"unobservable": scrub(evidence[len(UNOBSERVABLE_PREFIX):].decode(errors="replace"))}
    try:
        return getattr(mod, f"derive_{fact}")(evidence)
    except ProbeError as exc:
        return {"unobservable": scrub(str(exc))}


def run_fact(mod, fact):
    """Run one probe. Returns (row, evidence_bytes)."""
    try:
        evidence = getattr(mod, fact)(types.SimpleNamespace(**globals()))
    except ProbeError as exc:
        evidence = UNOBSERVABLE_PREFIX + scrub(str(exc)).encode()
    if isinstance(evidence, str):
        evidence = evidence.encode()
    row = {
        "fact": fact,
        "harness": mod.NAME,
        "version": safe_version(mod),
        "observed": derive_fact(mod, fact, evidence),
        "evidence_sha256": sha256(evidence),
        "probed_at": now(),
    }
    return row, evidence


def find_evidence(harness, row):
    """The evidence file on this machine whose sha256 matches the row, or None."""
    folder = ccgm_home() / "probes" / harness
    for path in sorted(folder.glob(f"{row['fact']}-*.txt")):
        data = path.read_bytes()
        if sha256(data) == row.get("evidence_sha256"):
            return data
    return None


def facts_path(facts_dir, name):
    return pathlib.Path(facts_dir) / f"{name}.json"


def read_doc(facts_dir, name):
    path = facts_path(facts_dir, name)
    if not path.exists():
        raise SystemExit(f"missing {path.name}; run probe.py --harness {name}")
    return json.loads(path.read_text())


def write_doc(facts_dir, name, rows):
    path = facts_path(facts_dir, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = {"harness": name, "facts": sorted(rows, key=lambda r: r["fact"])}
    path.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")


def generate(mod, facts_dir, only=None):
    names = [only] if only else list(mod.FACTS)
    if only and only not in mod.FACTS:
        raise SystemExit(f"{only} is not a declared fact of {mod.NAME}")
    existing = {}
    if only and facts_path(facts_dir, mod.NAME).exists():
        existing = {r["fact"]: r for r in read_doc(facts_dir, mod.NAME)["facts"]}
    for fact in names:
        row, evidence = run_fact(mod, fact)
        save_evidence(mod.NAME, fact, evidence)
        existing[fact] = row
        print(f"{fact}: {json.dumps(row['observed'], sort_keys=True)}")
    write_doc(facts_dir, mod.NAME, list(existing.values()))
    return 0


def check(mod, facts_dir, reprobe, require_evidence=False):
    schema = load_schema()
    problems = []
    doc = read_doc(facts_dir, mod.NAME)
    rows = doc.get("facts", [])
    seen = [r.get("fact") for r in rows]
    for fact in mod.FACTS:
        if fact not in seen:
            problems.append(f"missing fact: {fact}")
    for fact in seen:
        if fact not in mod.FACTS:
            problems.append(f"unknown fact: {fact}")
    if len(seen) != len(set(seen)):
        problems.append("duplicate fact rows")
    for row in rows:
        label = row.get("fact", "?")
        problems += [f"{label}: {e}" for e in validate(row, schema)]
        problems += [f"{label}: {e}" for e in semantic_problems(row)]
        if row.get("harness") != mod.NAME:
            problems.append(f"{label}: harness is not {mod.NAME}")
    if not problems:
        missing = []
        for row in rows:
            evidence = find_evidence(mod.NAME, row)
            if evidence is None:
                missing.append(row["fact"])
            elif derive_fact(mod, row["fact"], evidence) != row["observed"]:
                problems.append(f"{row['fact']}: stored value does not match its evidence file")
        for fact in missing:
            if require_evidence:
                problems.append(f"{fact}: no evidence file with the stored hash on this machine")
        if missing and not require_evidence:
            print(f"note: no local evidence for {len(missing)} fact(s), values not re-derived: "
                  + ", ".join(missing), file=sys.stderr)
    if reprobe and not problems:
        by_name = {r["fact"]: r for r in rows}
        current = safe_version(mod)
        for fact in mod.REPROBE:
            fresh, _ = run_fact(mod, fact)
            stored = by_name[fact]
            if fresh["observed"] != stored["observed"]:
                problems.append(
                    f"{fact}: stored {json.dumps(stored['observed'], sort_keys=True)} "
                    f"but reprobe saw {json.dumps(fresh['observed'], sort_keys=True)}"
                )
            if stored["version"] != current:
                print(f"note: {fact} was probed on {stored['version']}, now {current}",
                      file=sys.stderr)
    for p in problems:
        print(f"FAIL {p}", file=sys.stderr)
    if problems:
        return 1
    print(f"ok: {mod.NAME} {len(rows)} facts" + (", reprobe matched" if reprobe else ""))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--harness", required=True)
    ap.add_argument("--fact", help="run one fact only")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--reprobe", action="store_true", help="with --check: run the REPROBE sample")
    ap.add_argument("--require-evidence", action="store_true",
                    help="with --check: fail when a row's evidence file is not on this machine")
    ap.add_argument("--probes-dir", help="folder holding <harness>.py (tests only)")
    ap.add_argument("--facts-dir", default=str(DEFAULT_FACTS_DIR))
    args = ap.parse_args(argv)
    if args.reprobe and not args.check:
        ap.error("--reprobe needs --check")
    mod = load_harness(args.harness, args.probes_dir)
    if args.check:
        return check(mod, args.facts_dir, args.reprobe, args.require_evidence)
    return generate(mod, args.facts_dir, args.fact)


if __name__ == "__main__":
    sys.exit(main())
