"""Tests for the `app-improve` CLI (bin/app-improve).

The CLI runs as a subprocess from a temp copy of the module, with HOME,
APP_IMPROVE_STATE_DIR and APP_IMPROVE_CONFIG_DIR pointed at temp dirs, so a
test can remove a widget file without touching the module. launchctl and
claude are recording fakes; nothing touches launchd or the real Claude login.
"""

import http.server
import json
import os
import plistlib
import shutil
import socketserver
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from conftest import REAL_SANDBOX, git
from app_improve import config, queue

PY = sys.executable
MODULE = Path(__file__).resolve().parent.parent
WIDGET_FILES = ("app-improve.vite.js", "app-improve-widget.js", "app-improve.vite.d.ts")
# Account fields a real `claude auth status --json` prints; doctor must never echo them.
ACCOUNT_EMAIL = "owner@example.invalid"
TOKEN = "sk-ant-oat01-THIS-IS-THE-SECRET-TOKEN"

darwin_only = pytest.mark.skipif(sys.platform != "darwin", reason="LaunchAgents are macOS only")


@pytest.fixture
def mod(tmp_path):
    """A temp copy of the module (bin, lib, templates, widget)."""
    dest = tmp_path / "module"
    shutil.copytree(MODULE / "bin", dest / "bin")
    shutil.copytree(MODULE / "lib", dest / "lib", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(MODULE / "templates", dest / "templates")
    (dest / "widget").mkdir()
    for name in WIDGET_FILES:
        shutil.copy(MODULE / "widget" / name, dest / "widget" / name)
    return dest


@pytest.fixture
def env(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    e = {
        "HOME": str(home),
        "PATH": f"{fakebin}:/usr/bin:/bin",
        "APP_IMPROVE_STATE_DIR": os.environ["APP_IMPROVE_STATE_DIR"],
        "APP_IMPROVE_CONFIG_DIR": os.environ["APP_IMPROVE_CONFIG_DIR"],
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "LANG": "C.UTF-8",
    }
    return e


def run(mod, env, *args, cwd=None):
    proc = subprocess.run([PY, str(mod / "bin" / "app-improve"), *args], env=env, cwd=cwd,
                          capture_output=True, text=True, timeout=120)
    return proc


def write_files(root, files):
    for rel, content in files.items():
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content if isinstance(content, str) else json.dumps(content, indent=2))


def make_git_repo(path, files):
    path.mkdir(parents=True)
    write_files(path, files)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.name", "Test User")
    git(path, "config", "user.email", "test@example.com")
    git(path, "config", "commit.gpgsign", "false")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "initial")
    return path


VITE_CONFIG = """import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [
    react(),
  ],
  server: { port: 5280 },
})
"""

SCRIPTS = {"dev": "vite", "lint": "eslint .", "test": "vitest", "typecheck": "tsc --noEmit"}


def single_app(tmp_path, vite=VITE_CONFIG):
    return make_git_repo(tmp_path / "single-app", {
        "package.json": {"name": "single-app", "scripts": SCRIPTS},
        "package-lock.json": "{}",
        "vite.config.ts": vite,
        "index.html": "<!doctype html>\n",
        "src/main.ts": "console.log(1)\n",
    })


def tree(root):
    out = {}
    for p in sorted(Path(root).rglob("*")):
        if ".git" in p.relative_to(root).parts or not p.is_file():
            continue
        out[str(p.relative_to(root))] = p.read_bytes()
    return out


def registry_json():
    p = Path(os.environ["APP_IMPROVE_CONFIG_DIR"]) / "apps.json"
    return json.loads(p.read_text()) if p.exists() else None


# --- init ----------------------------------------------------------------------

def test_init_single_vite_app(tmp_path, mod, env):
    repo = single_app(tmp_path)
    proc = run(mod, env, "init", "--path", str(repo))
    assert proc.returncode == 0, proc.stderr + proc.stdout

    cfg = json.loads((repo / ".app-improve.json").read_text())
    assert config.validate(cfg)["land"] == "pr-review"
    assert cfg["id"] == "single-app"
    assert cfg["appDir"] == "."
    assert cfg["packageManager"] == "npm"
    assert cfg["worktreeSetup"] == [["npm", "ci"]]
    assert cfg["checks"] == [["npm", "run", "lint"], ["npm", "run", "typecheck"], ["npm", "run", "test"]]

    for name in WIDGET_FILES:
        assert (repo / "app-improve" / name).read_bytes() == (mod / "widget" / name).read_bytes()

    vite = (repo / "vite.config.ts").read_text()
    assert vite == (
        "import { defineConfig } from 'vite'\n"
        "import react from '@vitejs/plugin-react'\n"
        "import appImprove from './app-improve/app-improve.vite.js'\n"
        "\n"
        "export default defineConfig({\n"
        "  plugins: [\n"
        "    appImprove(),\n"
        "    react(),\n"
        "  ],\n"
        "  server: { port: 5280 },\n"
        "})\n"
    )
    reg = registry_json()
    assert reg["apps"]["single-app"] == {"repo": os.path.realpath(repo), "devOrigins": ["http://localhost:5280"]}
    assert "commit" in proc.stdout.lower()
    # init never commits
    assert git(repo, "status", "--porcelain")


def test_init_is_idempotent(tmp_path, mod, env):
    repo = single_app(tmp_path)
    assert run(mod, env, "init", "--path", str(repo)).returncode == 0
    before, reg_before = tree(repo), registry_json()
    proc = run(mod, env, "init", "--path", str(repo))
    assert proc.returncode == 0, proc.stderr
    assert "already initialized" in proc.stdout
    assert tree(repo) == before
    assert registry_json() == reg_before


def test_init_dry_run_writes_nothing(tmp_path, mod, env):
    repo = single_app(tmp_path)
    before = tree(repo)
    proc = run(mod, env, "init", "--path", str(repo), "--dry-run")
    assert proc.returncode == 0, proc.stderr
    assert "dry run" in proc.stdout.lower()
    assert ".app-improve.json" in proc.stdout
    assert tree(repo) == before
    assert registry_json() is None


def test_init_single_line_plugins_and_semicolons(tmp_path, mod, env):
    vite = 'import { defineConfig } from "vite";\nimport vue from "@vitejs/plugin-vue";\n\n' \
           'export default defineConfig({ plugins: [vue()] });\n'
    repo = single_app(tmp_path, vite=vite)
    assert run(mod, env, "init", "--path", str(repo)).returncode == 0
    text = (repo / "vite.config.ts").read_text()
    assert 'import vue from "@vitejs/plugin-vue";\nimport appImprove from "./app-improve/app-improve.vite.js";\n' in text
    assert "plugins: [appImprove(), vue()]" in text
    # no literal port: default 5173
    assert registry_json()["apps"]["single-app"]["devOrigins"] == ["http://localhost:5173"]


def test_init_npm_workspaces(tmp_path, mod, env):
    repo = make_git_repo(tmp_path / "mono", {
        "package.json": {"name": "mono", "private": True, "workspaces": ["apps/*", "packages/*"]},
        "package-lock.json": "{}",
        "apps/web/package.json": {"name": "web", "scripts": {"lint": "eslint .", "type-check": "tsc"}},
        "apps/web/vite.config.mts": VITE_CONFIG,
        "apps/web/index.html": "<!doctype html>\n",
        "packages/ui/package.json": {"name": "ui", "scripts": {"test": "vitest"}},
    })
    proc = run(mod, env, "init", "--path", str(repo))
    assert proc.returncode == 0, proc.stderr + proc.stdout
    cfg = json.loads((repo / ".app-improve.json").read_text())
    assert cfg["appDir"] == "apps/web"
    assert cfg["checks"] == [["npm", "run", "lint", "--workspace", "apps/web"],
                             ["npm", "run", "type-check", "--workspace", "apps/web"]]
    assert (repo / "apps/web/app-improve/app-improve.vite.js").exists()
    assert "import appImprove from './app-improve/app-improve.vite.js'" in (repo / "apps/web/vite.config.mts").read_text()
    config.validate(cfg)


def test_init_pnpm_workspace(tmp_path, mod, env):
    repo = make_git_repo(tmp_path / "pmono", {
        "package.json": {"name": "pmono", "private": True},
        "pnpm-workspace.yaml": "packages:\n  - 'apps/*'\n  # comment\n  - \"tools/*\"\n",
        "pnpm-lock.yaml": "lockfileVersion: 9\n",
        "apps/site/package.json": {"name": "site", "scripts": {"test": "vitest run"}},
        "apps/site/vite.config.js": "export default {\n  plugins: [],\n}\n",
        "apps/site/index.html": "<!doctype html>\n",
    })
    proc = run(mod, env, "init", "--path", str(repo))
    assert proc.returncode == 0, proc.stderr + proc.stdout
    cfg = json.loads((repo / ".app-improve.json").read_text())
    assert cfg["packageManager"] == "pnpm"
    assert cfg["appDir"] == "apps/site"
    assert cfg["worktreeSetup"] == [["pnpm", "install", "--frozen-lockfile"]]
    assert cfg["checks"] == [["pnpm", "--dir", "apps/site", "run", "test"]]
    text = (repo / "apps/site/vite.config.js").read_text()
    assert text.startswith("import appImprove from './app-improve/app-improve.vite.js'\n")
    assert "plugins: [appImprove()]" in text


def test_init_refuses_without_plugins_array(tmp_path, mod, env):
    repo = single_app(tmp_path, vite="import { defineConfig } from 'vite'\nexport default defineConfig({})\n")
    before = tree(repo)
    proc = run(mod, env, "init", "--path", str(repo))
    assert proc.returncode != 0
    out = proc.stdout + proc.stderr
    assert "import appImprove from './app-improve/app-improve.vite.js'" in out
    assert "appImprove()" in out
    assert tree(repo) == before
    assert registry_json() is None


def test_init_refuses_without_vite(tmp_path, mod, env):
    repo = make_git_repo(tmp_path / "novite", {"package.json": {"name": "x"}, "package-lock.json": "{}"})
    proc = run(mod, env, "init", "--path", str(repo))
    assert proc.returncode != 0
    assert "no vite" in (proc.stdout + proc.stderr).lower()
    assert not (repo / ".app-improve.json").exists()


def test_init_two_vite_apps_needs_app_dir(tmp_path, mod, env):
    repo = make_git_repo(tmp_path / "two", {
        "package.json": {"name": "two", "workspaces": {"packages": ["apps/*"]}},
        "package-lock.json": "{}",
        "apps/a/package.json": {"name": "a"},
        "apps/a/vite.config.ts": VITE_CONFIG,
        "apps/a/index.html": "<!doctype html>\n",
        "apps/b/package.json": {"name": "b"},
        "apps/b/vite.config.ts": VITE_CONFIG,
        "apps/b/index.html": "<!doctype html>\n",
    })
    proc = run(mod, env, "init", "--path", str(repo))
    assert proc.returncode != 0
    out = proc.stdout + proc.stderr
    assert "apps/a" in out and "apps/b" in out and "--app-dir" in out
    assert not (repo / ".app-improve.json").exists()

    proc = run(mod, env, "init", "--path", str(repo), "--app-dir", "apps/b")
    assert proc.returncode == 0, proc.stderr
    assert json.loads((repo / ".app-improve.json").read_text())["appDir"] == "apps/b"


# --- init: import placement, type declaration, served page ----------------------

def init_import_case(tmp_path, mod, env, imports):
    vite = imports + "\nexport default defineConfig({\n  plugins: [react()],\n})\n"
    repo = single_app(tmp_path, vite=vite)
    proc = run(mod, env, "init", "--path", str(repo))
    return repo, proc


def test_init_import_after_attribute_clause(tmp_path, mod, env):
    imports = ('import { defineConfig } from "vite";\n'
               'import manifest from "./manifest.json" with { type: "json" };\n')
    repo, proc = init_import_case(tmp_path, mod, env, imports)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    text = (repo / "vite.config.ts").read_text()
    assert ('import manifest from "./manifest.json" with { type: "json" };\n'
            'import appImprove from "./app-improve/app-improve.vite.js";\n') in text


def test_init_import_after_assert_clause_without_semicolon(tmp_path, mod, env):
    imports = ("import { defineConfig } from 'vite'\n"
               "import manifest from './manifest.json' assert { type: 'json' }\n")
    repo, proc = init_import_case(tmp_path, mod, env, imports)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    text = (repo / "vite.config.ts").read_text()
    assert ("import manifest from './manifest.json' assert { type: 'json' }\n"
            "import appImprove from './app-improve/app-improve.vite.js'\n") in text


def test_init_import_after_multiline_import(tmp_path, mod, env):
    imports = ('import { defineConfig } from "vite";\n'
               'import {\n  a,\n  b,\n} from "./lib.js";\n')
    repo, proc = init_import_case(tmp_path, mod, env, imports)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    text = (repo / "vite.config.ts").read_text()
    assert 'import {\n  a,\n  b,\n} from "./lib.js";\nimport appImprove from "./app-improve/app-improve.vite.js";\n' in text


def test_init_import_after_multiline_attribute_clause(tmp_path, mod, env):
    imports = ('import { defineConfig } from "vite";\n'
               'import data from "./data.json" with {\n  type: "json",\n};\n')
    repo, proc = init_import_case(tmp_path, mod, env, imports)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    text = (repo / "vite.config.ts").read_text()
    assert ('with {\n  type: "json",\n};\n'
            'import appImprove from "./app-improve/app-improve.vite.js";\n') in text


def test_init_import_after_multiline_import_without_semicolon(tmp_path, mod, env):
    imports = "import { defineConfig } from 'vite'\nimport {\n  a,\n  b\n} from './lib'\n"
    repo, proc = init_import_case(tmp_path, mod, env, imports)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    text = (repo / "vite.config.ts").read_text()
    assert "} from './lib'\nimport appImprove from './app-improve/app-improve.vite.js'\n" in text


def test_init_import_after_side_effect_import(tmp_path, mod, env):
    imports = 'import { defineConfig } from "vite";\nimport "./x.css";\n'
    repo, proc = init_import_case(tmp_path, mod, env, imports)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    text = (repo / "vite.config.ts").read_text()
    assert 'import "./x.css";\nimport appImprove from "./app-improve/app-improve.vite.js";\n' in text


def test_init_import_keeps_trailing_comment_on_its_line(tmp_path, mod, env):
    imports = 'import { defineConfig } from "vite"; // build tool\n'
    repo, proc = init_import_case(tmp_path, mod, env, imports)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    text = (repo / "vite.config.ts").read_text()
    assert ('import { defineConfig } from "vite"; // build tool\n'
            'import appImprove from "./app-improve/app-improve.vite.js";\n') in text


def test_init_ignores_dynamic_import_and_import_meta(tmp_path, mod, env):
    imports = 'import { defineConfig } from "vite";\nimport.meta.url;\nimport("./x.js");\n'
    repo, proc = init_import_case(tmp_path, mod, env, imports)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    text = (repo / "vite.config.ts").read_text()
    assert 'import { defineConfig } from "vite";\nimport appImprove from' in text


@pytest.mark.parametrize("imports", [
    'import { defineConfig } from "vite";\nimport a from "./a.json" with { type: "json";\n',
    'import { defineConfig } from "vite";\nimport a = require("./a");\n',
    'import { defineConfig } from "vite";\nimport a from "./a"; run();\n',
    'import { defineConfig } from "vite";\nimport {\n  a,\n',
])
def test_init_refuses_import_it_cannot_place(tmp_path, mod, env, imports):
    repo = single_app(tmp_path, vite=imports + "export default defineConfig({ plugins: [] })\n")
    before = tree(repo)
    proc = run(mod, env, "init", "--path", str(repo))
    assert proc.returncode != 0
    out = proc.stdout + proc.stderr
    assert "import appImprove from './app-improve/app-improve.vite.js'" in out
    assert "by hand" in out
    assert tree(repo) == before


def test_init_copies_type_declaration(tmp_path, mod, env):
    repo = single_app(tmp_path)
    assert run(mod, env, "init", "--path", str(repo)).returncode == 0
    dts = repo / "app-improve" / "app-improve.vite.d.ts"
    assert dts.read_bytes() == (MODULE / "widget" / "app-improve.vite.d.ts").read_bytes()
    # Static check: tsc is not guaranteed in CI. The plugin's default export is a function
    # that returns a Vite plugin; the declaration must say the same.
    text = dts.read_text()
    assert "import type { Plugin } from 'vite'" in text
    assert "export default function appImprove(options?: Record<string, unknown>): Plugin" in text


def test_init_dry_run_lists_type_declaration(tmp_path, mod, env):
    repo = single_app(tmp_path)
    proc = run(mod, env, "init", "--path", str(repo), "--dry-run")
    assert proc.returncode == 0, proc.stderr
    assert "app-improve/app-improve.vite.d.ts" in proc.stdout


def test_init_refuses_app_without_index_html(tmp_path, mod, env):
    repo = make_git_repo(tmp_path / "crx", {
        "package.json": {"name": "crx", "scripts": SCRIPTS},
        "package-lock.json": "{}",
        "vite.config.ts": VITE_CONFIG,
        "manifest.json": {"manifest_version": 3},
    })
    before = tree(repo)
    proc = run(mod, env, "init", "--path", str(repo))
    assert proc.returncode != 0
    out = proc.stdout + proc.stderr
    assert "index.html" in out
    assert "served by the Vite dev server" in out
    assert tree(repo) == before
    assert registry_json() is None


def test_init_refuses_workspace_app_without_index_html(tmp_path, mod, env):
    repo = make_git_repo(tmp_path / "monocrx", {
        "package.json": {"name": "m", "workspaces": ["apps/*"]},
        "package-lock.json": "{}",
        "apps/ext/package.json": {"name": "ext"},
        "apps/ext/vite.config.ts": VITE_CONFIG,
    })
    proc = run(mod, env, "init", "--path", str(repo))
    assert proc.returncode != 0
    assert "apps/ext/index.html" in proc.stdout + proc.stderr


@pytest.mark.parametrize("files,needle", [
    ({"yarn.lock": ""}, "yarn"),
    ({"yarn.lock": "", ".pnp.cjs": ""}, "pnp"),
    ({}, "lockfile"),
    ({"package-lock.json": "{}", "pnpm-lock.yaml": ""}, "lockfile"),
])
def test_init_refuses_unsupported_package_setups(tmp_path, mod, env, files, needle):
    repo = make_git_repo(tmp_path / "pm", {"package.json": {"name": "pm"}, "vite.config.ts": VITE_CONFIG, **files})
    proc = run(mod, env, "init", "--path", str(repo))
    assert proc.returncode != 0
    assert needle in (proc.stdout + proc.stderr).lower()
    assert not (repo / ".app-improve.json").exists()


def test_init_refuses_outside_git(tmp_path, mod, env):
    d = tmp_path / "plain"
    write_files(d, {"package.json": {"name": "p"}, "package-lock.json": "{}", "vite.config.ts": VITE_CONFIG})
    proc = run(mod, env, "init", "--path", str(d))
    assert proc.returncode != 0
    assert "git" in (proc.stdout + proc.stderr).lower()


def test_init_refuses_missing_widget_files(tmp_path, mod, env):
    (mod / "widget" / "app-improve-widget.js").unlink()
    repo = single_app(tmp_path)
    proc = run(mod, env, "init", "--path", str(repo))
    assert proc.returncode != 0
    assert "app-improve-widget.js" in proc.stdout + proc.stderr
    assert not (repo / ".app-improve.json").exists()


def test_init_refuses_id_taken_by_other_repo(tmp_path, mod, env):
    repo = single_app(tmp_path)
    other = make_git_repo(tmp_path / "other" / "single-app", {
        "package.json": {"name": "s"}, "package-lock.json": "{}", "vite.config.ts": VITE_CONFIG,
        "index.html": "<!doctype html>\n"})
    assert run(mod, env, "init", "--path", str(repo)).returncode == 0
    proc = run(mod, env, "init", "--path", str(other))
    assert proc.returncode != 0
    assert "--id" in proc.stdout + proc.stderr
    assert run(mod, env, "init", "--path", str(other), "--id", "single-app-2").returncode == 0


def test_init_refuses_symlinked_widget_dir(tmp_path, mod, env):
    repo = single_app(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (repo / "app-improve").symlink_to(outside, target_is_directory=True)
    before = tree(repo)
    proc = run(mod, env, "init", "--path", str(repo))
    assert proc.returncode != 0
    assert "symlink" in proc.stdout + proc.stderr
    assert list(outside.iterdir()) == []
    assert tree(repo) == before
    assert registry_json() is None


def test_init_refuses_symlinked_vite_config(tmp_path, mod, env):
    repo = single_app(tmp_path)
    real = tmp_path / "elsewhere.vite.config.ts"
    real.write_text(VITE_CONFIG)
    (repo / "vite.config.ts").unlink()
    (repo / "vite.config.ts").symlink_to(real)
    proc = run(mod, env, "init", "--path", str(repo))
    assert proc.returncode != 0
    assert "symlink" in proc.stdout + proc.stderr
    assert real.read_text() == VITE_CONFIG
    assert not (repo / ".app-improve.json").exists()


def test_status_strips_control_characters(mod, env):
    store = queue.JobStore()
    jid = store.create("app-a", {"text": "x"})
    store._db.execute("UPDATE jobs SET state='failed', error=?, pr_url=? WHERE id=?",
                      ("boom\x1b[2J\x9b31mred\x7f done", "https://github.com/o/a/pull/1\x1b]0;x\x07", jid))
    store.close()
    out = run(mod, env, "status").stdout
    assert not any(ord(c) < 32 and c != "\n" or 127 <= ord(c) < 160 for c in out)
    assert "boom[2J31mred done" in out
    assert "https://github.com/o/a/pull/1]0;x" in out


def test_undo_strips_control_characters(mod, env, short_state):
    srv, _ = start_fake_daemon(short_state / "daemon.sock", status=409)
    srv.RequestHandlerClass.error_text = "nope\x1b[2J\x9bX"
    try:
        out = run(mod, env, "undo", "d" * 32).stderr
        assert "nope[2JX" in out
        assert "\x1b" not in out and "\x9b" not in out
    finally:
        srv.shutdown()
        srv.server_close()


# --- status ----------------------------------------------------------------------

def seed_jobs():
    store = queue.JobStore()
    now = time.time()
    rows = [
        ("app-a", "landed", 100, 60, 0.5, "https://github.com/o/a/pull/1", None),
        ("app-a", "landed", 200, 120, 0.25, "https://github.com/o/a/pull/2", None),
        ("app-a", "failed", 300, 300, 0.1, None, "checks failed: lint"),
        ("app-a", "running", 50, None, 0.0, None, None),
        ("app-b", "landed", 400, 30, 1.0, "https://github.com/o/b/pull/3", None),
    ]
    ids = []
    for app, state, ago, dur, cost, pr, err in rows:
        jid = store.create(app, {"text": "x"}, now=now - ago)
        created = now - ago
        store._db.execute(
            "UPDATE jobs SET state=?, cost_usd=?, pr_url=?, error=?, finished_at=? WHERE id=?",
            (state, cost, pr, err, None if dur is None else created + dur, jid))
        ids.append(jid)
    store.close()
    return ids


def test_status_lists_jobs(mod, env):
    ids = seed_jobs()
    proc = run(mod, env, "status")
    assert proc.returncode == 0, proc.stderr
    for jid in ids:
        assert jid in proc.stdout
    assert "https://github.com/o/a/pull/2" in proc.stdout
    assert "checks failed: lint" in proc.stdout
    assert "$0.25" in proc.stdout

    only_b = run(mod, env, "status", "--app", "app-b").stdout
    assert ids[4] in only_b and ids[0] not in only_b


def test_status_stats(mod, env):
    seed_jobs()
    proc = run(mod, env, "status", "--stats")
    assert proc.returncode == 0, proc.stderr
    lines = {l.split()[0]: l for l in proc.stdout.splitlines() if l.startswith("app-")}
    # app-a: 4 jobs, 2 of 3 finished landed, durations 60, 120, 300
    assert "jobs 4" in lines["app-a"]
    assert "landed 2/3 (67%)" in lines["app-a"]
    assert "median 2m00s" in lines["app-a"]
    assert "p90 5m00s" in lines["app-a"]
    assert "landed 1/1 (100%)" in lines["app-b"]


def test_status_with_no_queue(mod, env):
    proc = run(mod, env, "status")
    assert proc.returncode == 0
    assert "no jobs" in proc.stdout


# --- undo over a fake daemon socket ---------------------------------------------

class _FakeDaemon(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


@pytest.fixture
def short_state(env):
    d = tempfile.mkdtemp(prefix="aicli-", dir="/tmp")
    os.chmod(d, 0o700)
    env["APP_IMPROVE_STATE_DIR"] = d
    yield Path(d)
    shutil.rmtree(d, ignore_errors=True)


def start_fake_daemon(sock_path, status=202):
    calls = []

    class H(http.server.BaseHTTPRequestHandler):
        error_text = "job is not landed"

        def log_message(self, *a):
            pass

        def _send(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            calls.append(("GET", self.path, None))
            self._send(200, {"ok": True, "version": 1})

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            calls.append(("POST", self.path, self.headers.get("Content-Type"), self.rfile.read(n)))
            if status == 202:
                self._send(202, {"id": self.path.split("/")[2]})
            else:
                self._send(status, {"error": self.error_text})

        def address_string(self):
            return "unix"

    srv = _FakeDaemon(str(sock_path), H)
    os.chmod(sock_path, 0o600)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, calls


def test_undo_posts_to_daemon(mod, env, short_state):
    srv, calls = start_fake_daemon(short_state / "daemon.sock")
    try:
        jid = "a" * 32
        proc = run(mod, env, "undo", jid)
        assert proc.returncode == 0, proc.stderr
        assert calls[0][:3] == ("POST", f"/requests/{jid}/undo", "application/json")
        assert "undo" in proc.stdout.lower()
    finally:
        srv.shutdown()
        srv.server_close()


def test_undo_reports_refusal(mod, env, short_state):
    srv, _ = start_fake_daemon(short_state / "daemon.sock", status=409)
    try:
        proc = run(mod, env, "undo", "b" * 32)
        assert proc.returncode != 0
        assert "job is not landed" in proc.stdout + proc.stderr
    finally:
        srv.shutdown()
        srv.server_close()


def test_undo_without_daemon_and_bad_id(mod, env, short_state):
    proc = run(mod, env, "undo", "c" * 32)
    assert proc.returncode != 0
    assert "not running" in proc.stdout + proc.stderr
    proc = run(mod, env, "undo", "../etc")
    assert proc.returncode != 0
    assert "job id" in proc.stdout + proc.stderr


# --- doctor -----------------------------------------------------------------------

HELP_FLAGS = ("-p, --print --restricted --tools --settings --setting-sources --strict-mcp-config "
              "--no-session-persistence --output-format --permission-mode --max-budget-usd "
              "--append-system-prompt --add-dir")

# Reads its behavior from claude-state.json next to itself: the agent's
# environment is scrubbed, so an env var would not reach it.
FAKE_CLAUDE = r'''#!{python}
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
st = json.load(open(os.path.join(here, "claude-state.json")))
args = sys.argv[1:]
with open(os.path.join(here, "claude-calls.jsonl"), "a") as fh:
    fh.write(json.dumps({{"argv": args, "env": sorted(os.environ)}}) + "\n")
if args[:2] == ["auth", "status"]:
    print(json.dumps({{"loggedIn": st["logged_in"], "authMethod": "claude.ai" if st["logged_in"] else "none",
                      "email": {email!r}, "orgName": "Example Org"}}))
    sys.exit(0 if st["logged_in"] else 1)
if args == ["--version"]:
    print(st["version"] + " (Claude Code)")
    sys.exit(0)
if args == ["--help"]:
    print(st["help"])
    sys.exit(0)
if "-p" in args:
    sys.stdin.read()
    print(json.dumps({{"type": "system", "subtype": "init", "apiKeySource": st.get("key_source", "none")}}))
    print(json.dumps(st["live_result"]))
    sys.exit(0)
sys.exit(0)
'''

LIVE_OK = {"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.0123, "result": "OK"}


def fake_tools(tmp_path, env, logged_in=True, tools=("claude", "gh"), version="2.1.325", help_text=HELP_FLAGS,
               live_result=LIVE_OK, key_source="none"):
    fakebin = Path(env["PATH"].split(":")[0])
    for name in tools:
        p = fakebin / name
        if name == "claude":
            p.write_text(FAKE_CLAUDE.format(python=PY, email=ACCOUNT_EMAIL))
        else:
            p.write_text("#!/bin/sh\nexit 0\n")
        p.chmod(0o755)
    (fakebin / "claude-state.json").write_text(json.dumps({
        "logged_in": logged_in, "version": version, "help": help_text,
        "live_result": live_result, "key_source": key_source}))
    home = Path(env["HOME"])
    (home / ".ssh").mkdir(exist_ok=True)
    (home / ".ssh" / "id_test").write_text("not a real key\n")
    log = fakebin / "claude-calls.jsonl"
    return lambda: [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def assert_no_account_data(out):
    assert ACCOUNT_EMAIL not in out and "Example Org" not in out and TOKEN not in out


def test_doctor_claude_check_passes_for_a_versioned_symlink(tmp_path, mod, env, short_state):
    """claude -> versions/2.1.325: the LaunchAgent PATH must hold the symlink's folder."""
    fake_tools(tmp_path, env, tools=("claude",))  # no gh: its folder would put fakebin on PATH anyway
    fakebin = Path(env["PATH"].split(":")[0])
    versions = tmp_path / "share" / "versions"
    versions.mkdir(parents=True)
    (fakebin / "claude").rename(versions / "2.1.325")
    (fakebin / "claude").symlink_to(versions / "2.1.325")
    proc = run(mod, env, "doctor")
    out = proc.stdout + proc.stderr
    assert f"ok claude: {fakebin}/claude" in out, out
    assert not [l for l in out.splitlines() if l.startswith("FAIL claude:")], out
    assert str(versions) not in out


@pytest.mark.real_sandbox
def test_doctor_passes(tmp_path, mod, env, short_state):
    calls = fake_tools(tmp_path, env)
    env["ANTHROPIC_API_KEY"] = TOKEN  # the agent's environment drops it
    proc = run(mod, env, "doctor")
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    lines = out.splitlines()
    assert not [l for l in lines if l.startswith("FAIL ")], out
    # The single-user check runs on macOS only; Linux skips it by design.
    allowed_skip = "skip single-user machine:" if sys.platform != "darwin" else None
    skips = [l for l in lines if l.startswith("skip ")]
    assert all(allowed_skip and l.startswith(allowed_skip) for l in skips), out
    assert "ok claude:" in out
    assert "ok claude login: logged in (claude.ai) under the agent's environment" in out
    assert "ok spawn line:" in out
    assert "ok claude version: 2.1.325" in out
    assert "ok agent timeout:" in out
    assert "ok agent env: agent gets only CCGM_ADVISOR_AUTO, HOME, LANG, PATH, USER" in out
    assert "keychain" not in out
    assert_no_account_data(out)
    argvs = [c["argv"] for c in calls()]
    assert ["auth", "status", "--json"] in argvs
    assert not any("-p" in a for a in argvs)  # no request and no spend without --live
    assert all("ANTHROPIC_API_KEY" not in c["env"] for c in calls())


def test_doctor_fails_without_claude(tmp_path, mod, env, short_state):
    fake_tools(tmp_path, env, tools=("gh",))
    proc = run(mod, env, "doctor")
    out = proc.stdout + proc.stderr
    assert proc.returncode != 0
    assert "FAIL claude:" in out
    assert "FAIL agent checks: login and spawn-line checks not run" in out


def test_doctor_fails_when_logged_out(tmp_path, mod, env, short_state):
    fake_tools(tmp_path, env, logged_in=False)
    proc = run(mod, env, "doctor")
    out = proc.stdout + proc.stderr
    assert proc.returncode != 0
    assert "FAIL claude login: not logged in under the agent's environment" in out
    assert_no_account_data(out)


def test_doctor_fails_when_claude_lacks_a_spawn_flag(tmp_path, mod, env, short_state):
    fake_tools(tmp_path, env, help_text=HELP_FLAGS.replace("--restricted ", ""))
    proc = run(mod, env, "doctor")
    assert proc.returncode != 0
    assert "FAIL spawn line: installed claude does not list --restricted" in proc.stdout


@pytest.mark.real_sandbox
def test_doctor_warns_on_another_claude_version(tmp_path, mod, env, short_state):
    fake_tools(tmp_path, env, version="9.9.9")
    fake_dscl(tmp_path, env, {"owner": (501, "/bin/zsh", "/Users/owner")})
    proc = run(mod, env, "doctor")
    assert proc.returncode == 0, proc.stdout  # warn does not fail doctor
    assert "warn claude version: 9.9.9 installed; the spawn line was confirmed on 2.1.325" in proc.stdout


def test_doctor_live_sends_one_request_on_the_spawn_line(tmp_path, mod, env, short_state):
    calls = fake_tools(tmp_path, env)
    out = run(mod, env, "doctor", "--live").stdout
    assert "ok live request: answered through the login (cost 0.0123 USD)" in out
    live = [c["argv"] for c in calls() if "-p" in c["argv"]]
    assert len(live) == 1
    argv = live[0]
    assert "--restricted" in argv and "--bare" not in argv
    assert argv[argv.index("--max-budget-usd") + 1] == "0.25"


@pytest.mark.parametrize("over, needle", [
    ({"live_result": {"type": "result", "subtype": "success", "is_error": True, "total_cost_usd": 0,
                      "result": "Not logged in · Please run /login"}}, "failed: Not logged in"),
    ({"key_source": "ANTHROPIC_API_KEY"}, "answered with an API key (ANTHROPIC_API_KEY) instead of the login"),
])
def test_doctor_live_fails_without_the_login(tmp_path, mod, env, short_state, over, needle):
    fake_tools(tmp_path, env, **over)
    proc = run(mod, env, "doctor", "--live")
    assert proc.returncode != 0
    assert f"FAIL live request: {needle}" in proc.stdout


def test_doctor_checks_registered_apps_and_perms(tmp_path, mod, env, short_state):
    fake_tools(tmp_path, env)
    repo = single_app(tmp_path)
    assert run(mod, env, "init", "--path", str(repo)).returncode == 0
    os.chmod(short_state, 0o755)
    out = run(mod, env, "doctor").stdout
    # not committed yet and no GitHub origin
    assert "FAIL app single-app config" in out
    assert "FAIL app single-app origin" in out
    assert "FAIL state dir" in out

    os.chmod(short_state, 0o700)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "app-improve")
    git(repo, "remote", "add", "origin", "https://github.com/example-owner/single-app.git")
    out = run(mod, env, "doctor").stdout
    assert "ok app single-app config" in out
    assert "ok app single-app origin" in out
    assert "ok state dir" in out


def test_doctor_reports_daemon_health(tmp_path, mod, env, short_state):
    fake_tools(tmp_path, env)
    srv, calls = start_fake_daemon(short_state / "daemon.sock")
    try:
        out = run(mod, env, "doctor").stdout
        assert "ok daemon:" in out
        assert "ok socket:" in out
        assert ("GET", "/health", None) in calls
    finally:
        srv.shutdown()
        srv.server_close()


FAKE_DSCL = r'''#!{python}
import sys
users = {users!r}
args = sys.argv[1:]
if args[1:] == ["-list", "/Users", "UniqueID"]:
    for name, (uid, shell, home) in users.items():
        print(f"{{name}} {{uid}}")
elif args[1] == "-read":
    uid, shell, home = users[args[2].split("/")[-1]]
    print(f"NFSHomeDirectory: {{home}}")
    print(f"UserShell: {{shell}}")
'''


def fake_dscl(tmp_path, env, users):
    p = tmp_path / "dscl-fake"
    p.write_text(FAKE_DSCL.format(python=PY, users=users))
    p.chmod(0o755)
    env["APP_IMPROVE_DSCL_BIN"] = str(p)


SYSTEM_USERS = {"_www": (70, "/usr/bin/false", "/Library/WebServer"),
                "daemon": (1, "/usr/bin/false", "/var/root"),
                "nobody": (-2, "/usr/bin/false", "/var/empty")}


def test_doctor_single_user_ok(tmp_path, mod, env, short_state):
    fake_tools(tmp_path, env)
    fake_dscl(tmp_path, env, {**SYSTEM_USERS, "owner": (501, "/bin/zsh", "/Users/owner"),
                              "svc": (502, "/usr/bin/false", "/Users/svc"),
                              "remote": (503, "/bin/bash", "/var/remote")})
    out = run(mod, env, "doctor").stdout
    assert "ok single-user machine: one login account" in out


def test_doctor_warns_on_other_accounts_without_failing(tmp_path, mod, env, short_state):
    fake_tools(tmp_path, env)
    fake_dscl(tmp_path, env, {**SYSTEM_USERS, "owner": (501, "/bin/zsh", "/Users/owner"),
                              "guest": (502, "/bin/zsh", "/Users/guest")})
    proc = run(mod, env, "doctor")
    line = next(l for l in proc.stdout.splitlines() if "single-user machine" in l)
    assert line.startswith("warn single-user machine:")
    assert "other local accounts can reach your dev server on localhost and submit requests" in line
    if REAL_SANDBOX:
        assert proc.returncode == 0, proc.stdout  # warn does not fail doctor


# --- enable-dev-tree ------------------------------------------------------------

def test_enable_dev_tree_refuses_when_doctor_fails(tmp_path, mod, env, short_state):
    fake_tools(tmp_path, env, logged_in=False)
    repo = single_app(tmp_path)
    assert run(mod, env, "init", "--path", str(repo)).returncode == 0
    before = tree(repo)
    proc = run(mod, env, "enable-dev-tree", "single-app")
    assert proc.returncode != 0
    assert "doctor" in proc.stdout + proc.stderr
    assert '"land": "dev-tree"' not in proc.stdout
    assert tree(repo) == before


def registered_app_on_github(tmp_path, mod, env):
    repo = single_app(tmp_path)
    assert run(mod, env, "init", "--path", str(repo)).returncode == 0
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "app-improve")
    git(repo, "remote", "add", "origin", "git@github.com:example-owner/single-app.git")
    return repo


@pytest.mark.real_sandbox
def test_enable_dev_tree_when_every_check_passes(tmp_path, mod, env, short_state):
    fake_tools(tmp_path, env)
    fake_dscl(tmp_path, env, {"owner": (501, "/bin/zsh", "/Users/owner")})
    repo = registered_app_on_github(tmp_path, mod, env)
    before = tree(repo)
    proc = run(mod, env, "enable-dev-tree", "single-app")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "doctor passes" in proc.stdout
    assert '"land": "pr-review"  ->  "land": "dev-tree"' in proc.stdout
    assert tree(repo) == before  # never writes the config itself


@pytest.mark.real_sandbox
@pytest.mark.skipif(sys.platform == "darwin", reason="the single-user check skips only off macOS")
def test_enable_dev_tree_stays_locked_while_a_check_skips(tmp_path, mod, env, short_state):
    fake_tools(tmp_path, env)
    repo = registered_app_on_github(tmp_path, mod, env)
    doctor = run(mod, env, "doctor")
    assert doctor.returncode == 0, doctor.stdout  # skip does not fail doctor
    assert "skip single-user machine" in doctor.stdout

    before = tree(repo)
    proc = run(mod, env, "enable-dev-tree", "single-app")
    out = proc.stdout + proc.stderr
    assert proc.returncode != 0
    assert "dev-tree stays locked while doctor skips checks: single-user machine" in out
    assert '"land": "dev-tree"' not in proc.stdout
    assert tree(repo) == before


def test_enable_dev_tree_unknown_app(mod, env, short_state):
    proc = run(mod, env, "enable-dev-tree", "nope")
    assert proc.returncode != 0
    assert "not registered" in proc.stdout + proc.stderr


# --- install-agent / uninstall-agent --------------------------------------------

def fake_launchctl(tmp_path, env):
    log = tmp_path / "launchctl-calls.jsonl"
    p = tmp_path / "launchctl-fake"
    p.write_text(f"#!{PY}\nimport json, sys\nopen({str(log)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n")
    p.chmod(0o755)
    env["APP_IMPROVE_LAUNCHCTL_BIN"] = str(p)
    return log


@darwin_only
def test_install_agent_writes_plist_and_bootstraps(tmp_path, mod, env, short_state):
    fake_tools(tmp_path, env)
    log = fake_launchctl(tmp_path, env)
    proc = run(mod, env, "install-agent")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    plist_path = Path(env["HOME"]) / "Library/LaunchAgents/com.ccgm.app-improve.plist"
    data = plistlib.loads(plist_path.read_bytes())
    assert data["Label"] == "com.ccgm.app-improve"
    assert data["RunAtLoad"] is True and data["KeepAlive"] is True
    prog = data["ProgramArguments"]
    assert prog[-1] == "serve"
    assert all(os.path.isabs(a) for a in prog[:-1])
    assert prog[1].endswith("bin/app-improve")
    assert data["StandardOutPath"].startswith(str(short_state))
    assert data["StandardErrorPath"].startswith(str(short_state))
    path_dirs = data["EnvironmentVariables"]["PATH"].split(":")
    assert all(os.path.isabs(d) for d in path_dirs)
    assert env["PATH"].split(":")[0] in path_dirs  # where the fake claude and gh live
    assert data["EnvironmentVariables"]["APP_IMPROVE_STATE_DIR"] == str(short_state)
    calls = [json.loads(l) for l in log.read_text().splitlines()]
    uid = os.getuid()
    assert ["bootstrap", f"gui/{uid}", str(plist_path)] in calls

    proc = run(mod, env, "uninstall-agent")
    assert proc.returncode == 0, proc.stderr
    assert not plist_path.exists()
    calls = [json.loads(l) for l in log.read_text().splitlines()]
    assert ["bootout", f"gui/{uid}/com.ccgm.app-improve"] in calls


@darwin_only
def test_install_agent_refuses_without_claude(tmp_path, mod, env, short_state):
    fake_tools(tmp_path, env, tools=("gh",))
    log = fake_launchctl(tmp_path, env)
    proc = run(mod, env, "install-agent")
    assert proc.returncode != 0
    assert "claude" in proc.stdout + proc.stderr
    assert not log.exists()


@pytest.mark.skipif(sys.platform == "darwin", reason="checks the non-macOS refusal")
def test_install_agent_refuses_off_macos(tmp_path, mod, env):
    log = fake_launchctl(tmp_path, env)
    proc = run(mod, env, "install-agent")
    assert proc.returncode != 0
    assert "macos" in (proc.stdout + proc.stderr).lower()
    assert not log.exists()
