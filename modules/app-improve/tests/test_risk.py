"""Tests for app_improve.risk: glob matching and the fixed riskPaths."""

import pytest

from conftest import commit_file, git
from app_improve import risk


@pytest.mark.parametrize(
    "pattern,path,expected",
    [
        ("*.md", "README.md", True),
        ("*.md", "docs/a.md", False),  # with a slash-free path only
        ("docs/*.md", "docs/a.md", True),
        ("docs/*.md", "docs/sub/a.md", False),
        ("docs/**", "docs/sub/a.md", True),
        ("docs/**", "docs", False),
        ("docs/**", "docsx/a.md", False),
        ("**/a.md", "a.md", True),
        ("**/a.md", "x/y/a.md", True),
        ("**/a.md", "x/ya.md", False),
        ("a/**/b.txt", "a/b.txt", True),
        ("a/**/b.txt", "a/x/y/b.txt", True),
        ("a/**/b.txt", "ab.txt", False),
        ("?.txt", "a.txt", True),
        ("?.txt", "/.txt", False),
        ("[ab].txt", "b.txt", True),
        ("[!ab].txt", "b.txt", False),
        ("*.{ts,js}", "x.ts", True),
        ("*.{ts,js}", "x.py", False),
        ("**", "any/thing/at/all", True),
        ("a.b", "aXb", False),  # dots are literal
        ("a+(b)", "a+(b)", True),  # regex metacharacters are literal
    ],
)
def test_glob_semantics(pattern, path, expected):
    assert risk.glob_match(pattern, path) is expected


RISKY = [
    "package.json",
    "apps/web/package.json",
    "package-lock.json",
    "apps/web/pnpm-lock.yaml",
    "yarn.lock",
    "bun.lock",
    "bun.lockb",
    "vite.config.ts",
    "apps/web/vitest.config.mts",
    "eslint.config.js",
    "tsconfig.json",
    "apps/web/tsconfig.app.json",
    ".husky/pre-commit",
    "scripts/release.sh",
    "apps/web/scripts/gen.js",
    "vitest.setup.ts",
    "apps/web/src/test/setup.ts",
    "tests/globalSetup.js",
    "src/__tests__/test-setup.tsx",
    "src/setupTests.ts",
    ".app-improve.json",
    "CLAUDE.md",
    "apps/web/CLAUDE.md",
    ".claude/settings.json",
    ".github/workflows/ci.yml",
    "supabase/migrations/001_init.sql",
    "db/migrations/2024/x.sql",
    "src/auth/session.ts",
    "src/lib/OAuthButton.tsx",
    "src/payments/checkout.ts",
    "src/billing.ts",
    "src/StripeWebhook.ts",
    ".npmrc",
    "apps/web/.npmrc",
    ".yarnrc",
    ".yarnrc.yml",
    ".envrc",
    ".tool-versions",
    ".nvmrc",
    ".node-version",
    ".vscode/settings.json",
    ".idea/workspace.xml",
    ".gitattributes",
    ".gitmodules",
    # macOS filesystems are case-insensitive; so is the risk gate.
    "Package.JSON",
    ".GitHub/workflows/x.yml",
    ".Claude/settings.json",
    "Scripts/Build.sh",
    "TSCONFIG.json",
]

SAFE = [
    "src/App.tsx",
    "src/components/Button.tsx",
    "src/components/Button.test.tsx",
    "README.md",
    "public/logo.svg",
    "src/styles/theme.css",
    "src/setupLayout.tsx",  # a setup-named file outside a test dir
]


@pytest.mark.parametrize("path", RISKY)
def test_fixed_risk_paths_hit(path):
    hits = risk.risky(["src/App.tsx", path], [])
    assert [h["path"] for h in hits] == [path]
    assert hits[0]["rule"]


@pytest.mark.parametrize("path", SAFE)
def test_ordinary_paths_are_safe(path):
    assert risk.risky([path], []) == []


def test_config_risk_paths_apply():
    hits = risk.risky(["src/legal/terms.tsx", "src/App.tsx"], ["src/legal/**"])
    assert hits == [{"path": "src/legal/terms.tsx", "rule": "src/legal/**"}]


def test_config_risk_paths_match_case_insensitively():
    hits = risk.risky(["SRC/Legal/Terms.tsx"], ["src/legal/**"])
    assert hits == [{"path": "SRC/Legal/Terms.tsx", "rule": "src/legal/**"}]


def test_glob_match_is_case_insensitive():
    assert risk.glob_match("**/Package.json", "apps/PACKAGE.JSON")


def test_each_path_reported_once():
    hits = risk.risky(["apps/web/package.json"], ["**/package.json"])
    assert len(hits) == 1


def test_leading_dot_slash_is_normalized():
    assert risk.risky(["./package.json"], [])[0]["path"] == "package.json"


def test_risky_between_refs_sees_both_sides_of_a_rename(make_repo):
    repo = make_repo(files={"scripts/build.sh": "echo hi\n", "src/a.ts": "a\n"})
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "mv", "scripts/build.sh", "src/build.sh")
    git(repo, "commit", "-q", "-m", "move")
    hits = risk.risky_between(repo, base, "HEAD", [])
    assert "scripts/build.sh" in [h["path"] for h in hits]


def test_risky_between_clean_change(make_repo):
    repo = make_repo(files={"src/a.ts": "a\n"})
    base = git(repo, "rev-parse", "HEAD")
    commit_file(repo, "src/a.ts", "b\n")
    assert risk.risky_between(repo, base, "HEAD", []) == []
