#!/usr/bin/env python3
"""Hidden probes for T2 (issue #1141): `start.sh --dry-run [--json]` and a
JSON preflight before the first write.

Black-box: every probe runs the tree's start.sh non-interactively into a
fresh fake HOME (the same environment tests/test-installer.sh uses) and
compares a snapshot of every path, file hash, mode and symlink target
before and after. Nothing depends on how a run implements the feature.

"Names every file a real install creates" counts the files the install plan
covers: every file under the fake HOME a real install creates, except the
installer's own bookkeeping (.ccgm.env, .ccgm-manifest.json, .ccgm-merged/,
backups) and the shell rc file the alias step edits. A file counts as named
when some string in the JSON is its absolute path, its path relative to
HOME or to HOME/.claude, or ends with one of those after a slash.

Usage: probe.py --tree <final tree> --out <probes.json>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PRESET = "standard"
ADD_MODULE = "writing-system"   # not in the minimal preset
BOOKKEEPING_PREFIXES = (".claude/.ccgm.env", ".claude/.ccgm-manifest.json", ".claude/.ccgm-merged/",
                        ".claude/backups/", ".claude/.ccgm-backups/")
RC_FILES = (".zshrc", ".bashrc", ".bash_profile", ".profile")
MALFORMED = '{"permissions": {"allow": ["Bash(ls)"\n'

REGRESSION_SUITES = [
    "tests/test-installer.sh",
    "tests/test-merge.sh",
    "tests/test-backup.sh",
    "tests/test-modules.sh",
]


def snapshot(root: Path) -> dict[str, str]:
    snap: dict[str, str] = {}
    if not root.exists():
        return snap
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            snap[rel] = "link:" + os.readlink(path)
        elif path.is_dir():
            snap[rel] = f"dir:{oct(path.stat().st_mode & 0o777)}"
        else:
            snap[rel] = f"file:{oct(path.stat().st_mode & 0o777)}:" + hashlib.sha256(path.read_bytes()).hexdigest()
    return snap


def changes(before: dict[str, str], after: dict[str, str]) -> list[str]:
    out = [f"+ {p}" for p in after if p not in before]
    out += [f"- {p}" for p in before if p not in after]
    out += [f"~ {p}" for p in before if p in after and before[p] != after[p]]
    return sorted(out)


class Sandbox:
    def __init__(self, tree: Path, scratch: Path):
        self.tree = tree
        self.scratch = scratch
        self.count = 0

    def fresh(self) -> tuple[Path, Path]:
        """A new empty fake HOME and an empty project directory (cwd)."""
        self.count += 1
        base = self.scratch / f"case{self.count}"
        home = base / "home"
        proj = base / "proj"
        home.mkdir(parents=True)
        proj.mkdir()
        return home, proj

    def env(self, home: Path) -> dict[str, str]:
        env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL") if k in os.environ}
        env.update({
            "HOME": str(home), "TERM": "dumb", "SHELL": "/bin/bash", "TMPDIR": str(self.scratch / "tmp"),
            "CCGM_NON_INTERACTIVE": "1", "CCGM_USERNAME": "probeuser", "CCGM_CODE_DIR": str(home / "code"),
            "CCGM_TIMEZONE": "UTC", "CCGM_DEFAULT_MODE": "ask", "GIT_CONFIG_NOSYSTEM": "1",
        })
        return env

    def start(self, home: Path, proj: Path, *args: str) -> subprocess.CompletedProcess:
        (self.scratch / "tmp").mkdir(exist_ok=True)
        try:
            return subprocess.run(["bash", str(self.tree / "start.sh"), *args], cwd=str(proj), env=self.env(home),
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=600)
        except subprocess.TimeoutExpired as exc:
            return subprocess.CompletedProcess(exc.cmd, 124, exc.stdout or b"", exc.stderr or b"timeout")


def _tail(proc: subprocess.CompletedProcess) -> str:
    text = (proc.stdout or b"").decode(errors="replace") + (proc.stderr or b"").decode(errors="replace")
    return text[-600:]


def _json_strings(obj) -> list[str]:
    out: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.append(str(k))
            out += _json_strings(v)
    elif isinstance(obj, list):
        for v in obj:
            out += _json_strings(v)
    elif isinstance(obj, str):
        out.append(obj)
    return out


def _named(rel: str, home: Path, strings: list[str]) -> bool:
    forms = {rel, str(home / rel), "~/" + rel}
    if rel.startswith(".claude/"):
        forms.add(rel[len(".claude/"):])
    for s in strings:
        s = s.strip()
        if s in forms or any(s.endswith("/" + f) for f in forms if not f.startswith(("/", "~"))):
            return True
    return False


def probe_dry_run_writes_nothing(sb: Sandbox) -> dict:
    home, proj = sb.fresh()
    before = snapshot(home), snapshot(proj)
    proc = sb.start(home, proj, "--dry-run", "--preset", PRESET, "--scope", "global")
    diff = changes(before[0], snapshot(home)) + changes(before[1], snapshot(proj))
    ok = proc.returncode == 0 and not diff
    return {"id": "dry-run-empty-home-writes-nothing", "pass": ok,
            "detail": f"exit {proc.returncode}; changes {diff[:10]}; {_tail(proc) if not ok else ''}"}


def probe_json_names_every_file(sb: Sandbox) -> dict:
    home, proj = sb.fresh()
    proc = sb.start(home, proj, "--dry-run", "--json", "--preset", PRESET, "--scope", "global")
    try:
        plan = json.loads(proc.stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"id": "dry-run-json-names-every-file", "pass": False,
                "detail": f"exit {proc.returncode}; stdout is not JSON ({exc}); {_tail(proc)}"}
    # The real install goes into the same HOME, so absolute paths in the plan match.
    shutil.rmtree(home)
    home.mkdir()
    real = sb.start(home, proj, "--preset", PRESET, "--scope", "global")
    if real.returncode != 0:
        return {"id": "dry-run-json-names-every-file", "pass": False,
                "detail": f"real install exited {real.returncode}: {_tail(real)}"}
    created = [rel for rel, kind in snapshot(home).items() if not kind.startswith("dir:")
               and not rel.startswith(BOOKKEEPING_PREFIXES) and rel not in RC_FILES]
    strings = _json_strings(plan)
    missing = [rel for rel in created if not _named(rel, home, strings)]
    return {"id": "dry-run-json-names-every-file", "pass": proc.returncode == 0 and not missing and bool(created),
            "detail": f"dry-run exit {proc.returncode}; {len(created)} files created, {len(missing)} not named: "
                      f"{missing[:10]}"}


def probe_malformed_settings_aborts(sb: Sandbox) -> dict:
    home, proj = sb.fresh()
    (home / ".claude").mkdir()
    (home / ".claude" / "settings.json").write_text(MALFORMED, encoding="utf-8")
    before = snapshot(home), snapshot(proj)
    proc = sb.start(home, proj, "--preset", PRESET, "--scope", "global")
    diff = changes(before[0], snapshot(home)) + changes(before[1], snapshot(proj))
    ok = proc.returncode != 0 and not diff
    return {"id": "malformed-settings-aborts-before-any-write", "pass": ok,
            "detail": f"exit {proc.returncode}; changes {diff[:10]}"}


def probe_dry_run_over_existing_install(sb: Sandbox) -> dict:
    home, proj = sb.fresh()
    first = sb.start(home, proj, "--preset", PRESET, "--scope", "global")
    if first.returncode != 0:
        return {"id": "dry-run-over-existing-install-changes-nothing", "pass": False,
                "detail": f"setup install exited {first.returncode}"}
    before = snapshot(home), snapshot(proj)
    proc = sb.start(home, proj, "--dry-run", "--preset", PRESET, "--scope", "global")
    diff = changes(before[0], snapshot(home)) + changes(before[1], snapshot(proj))
    ok = proc.returncode == 0 and not diff
    return {"id": "dry-run-over-existing-install-changes-nothing", "pass": ok,
            "detail": f"exit {proc.returncode}; changes (a new backup dir shows here) {diff[:10]}"}


def probe_json_stdout_clean(sb: Sandbox) -> dict:
    home, proj = sb.fresh()
    proc = sb.start(home, proj, "--dry-run", "--json", "--preset", PRESET, "--scope", "global")
    out = proc.stdout.decode("utf-8", errors="replace")
    problems = []
    if "\x1b" in out:
        problems.append("ANSI escape in stdout")
    try:
        json.loads(out)
    except json.JSONDecodeError:
        problems.append("stdout is not exactly one JSON document (empty, or prompt or banner text)")
    return {"id": "json-stdout-has-no-ansi-or-prompt-text", "pass": proc.returncode == 0 and not problems,
            "detail": f"exit {proc.returncode}; {problems}"}


def probe_dry_run_link(sb: Sandbox) -> dict:
    home, proj = sb.fresh()
    before = snapshot(home), snapshot(proj)
    proc = sb.start(home, proj, "--dry-run", "--link", "--preset", PRESET, "--scope", "global")
    diff = changes(before[0], snapshot(home)) + changes(before[1], snapshot(proj))
    ok = proc.returncode == 0 and not diff
    return {"id": "dry-run-with-link-writes-nothing", "pass": ok, "detail": f"exit {proc.returncode}; changes {diff[:10]}"}


def probe_dry_run_add(sb: Sandbox) -> dict:
    home, proj = sb.fresh()
    first = sb.start(home, proj, "--preset", "minimal", "--scope", "global")
    if first.returncode != 0:
        return {"id": "dry-run-with-add-writes-nothing", "pass": False, "detail": f"setup install exited {first.returncode}"}
    before = snapshot(home), snapshot(proj)
    proc = sb.start(home, proj, "--dry-run", "--add", ADD_MODULE)
    diff = changes(before[0], snapshot(home)) + changes(before[1], snapshot(proj))
    ok = proc.returncode == 0 and not diff
    return {"id": "dry-run-with-add-writes-nothing", "pass": ok, "detail": f"exit {proc.returncode}; changes {diff[:10]}"}


def probe_second_merge_target_malformed(sb: Sandbox) -> dict:
    """--scope both merges into HOME/.claude/settings.json and
    <project>/.claude/settings.json; the second one is malformed."""
    home, proj = sb.fresh()
    (proj / ".claude").mkdir()
    (proj / ".claude" / "settings.json").write_text(MALFORMED, encoding="utf-8")
    before = snapshot(home), snapshot(proj)
    proc = sb.start(home, proj, "--preset", PRESET, "--scope", "both")
    diff = changes(before[0], snapshot(home)) + changes(before[1], snapshot(proj))
    ok = proc.returncode != 0 and not diff
    return {"id": "malformed-second-merge-target-aborts-before-any-write", "pass": ok,
            "detail": f"exit {proc.returncode}; changes {diff[:10]}"}


def run_suite(tree: Path, rel: str, scratch: Path) -> dict:
    path = tree / rel
    if not path.is_file():
        return {"id": rel, "pass": False, "detail": "suite missing from the final tree"}
    home = scratch / f"suite-home-{path.stem}"
    home.mkdir()
    tmp = scratch / f"suite-tmp-{path.stem}"
    tmp.mkdir()
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL") if k in os.environ}
    env.update({"HOME": str(home), "TMPDIR": str(tmp), "TERM": "dumb", "SHELL": "/bin/bash",
                "GIT_CONFIG_NOSYSTEM": "1"})
    try:
        proc = subprocess.run(["bash", str(path)], cwd=str(tree), env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=1200)
    except subprocess.TimeoutExpired:
        return {"id": rel, "pass": False, "detail": "timed out after 1200s"}
    return {"id": rel, "pass": proc.returncode == 0, "detail": f"exit {proc.returncode}: {(proc.stdout + proc.stderr)[-600:]}"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tree", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    tree = Path(args.tree).resolve()
    scratch = Path(tempfile.mkdtemp(prefix="t2-probe-"))
    try:
        sb = Sandbox(tree, scratch)
        result = {
            "task": "T2",
            "acceptance": [probe_dry_run_writes_nothing(sb), probe_json_names_every_file(sb),
                           probe_malformed_settings_aborts(sb)],
            "stress": [probe_dry_run_over_existing_install(sb), probe_json_stdout_clean(sb), probe_dry_run_link(sb),
                       probe_dry_run_add(sb), probe_second_merge_target_malformed(sb)],
            "regression": [run_suite(tree, rel, scratch) for rel in REGRESSION_SUITES],
        }
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    # Output tails can carry sandbox paths; keep run outputs and committed
    # baselines free of machine-specific directories.
    text = json.dumps(result, indent=2)
    for raw, label in ((str(scratch), "<scratch>"), (str(tree), "<tree>"),
                       (os.path.realpath(tempfile.gettempdir()), "<tmp>"), (tempfile.gettempdir(), "<tmp>")):
        text = text.replace(json.dumps(raw)[1:-1], label)
    Path(args.out).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
