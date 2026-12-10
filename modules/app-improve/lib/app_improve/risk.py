"""Risk check: which changed paths force a change to pr-review.

Paths come from `git diff --name-only --no-renames base..head`, so a rename
out of a risky directory still counts. Glob patterns match the whole
repo-relative path: `*` and `?` stay inside one segment, `**` spans segments
(`**/x` matches `x` at any depth, `d/**` matches everything under `d`),
`[...]` is a character class and `{a,b}` is alternation. Matching ignores
case, so this gate is the case-insensitive backstop for the agent's
case-sensitive Edit deny rules.
"""

from __future__ import annotations

import functools
import re

from . import gitutil

_TEST_DIRS = "{test,tests,__tests__,spec,specs,e2e}"
_CODE_EXT = "{ts,js,mjs,cjs,tsx,jsx,mts,cts}"

FIXED_RISK_PATHS = [
    "**/package.json",
    "**/package-lock.json",
    "**/pnpm-lock.yaml",
    "**/yarn.lock",
    "**/bun.lock*",
    "**/*.config.*",
    "**/tsconfig*",
    "**/.husky/**",
    "**/scripts/**",
    f"**/{_TEST_DIRS}/**/*[sS]etup*.{_CODE_EXT}",
    "**/setupTests.*",
    "**/vitest.setup.*",
    "**/jest.setup.*",
    "**/.app-improve.json",
    "**/CLAUDE.md",
    "**/.claude/**",
    "**/.github/**",
    "**/migrations/**",
    "**/.npmrc",
    "**/.yarnrc*",
    "**/.envrc",
    "**/.tool-versions",
    "**/.nvmrc",
    "**/.node-version",
    "**/.vscode/**",
    "**/.idea/**",
    "**/.gitattributes",
    "**/.gitmodules",
]

# Any path segment containing one of these words (case-insensitive) is risky.
# Over-matching ("author.ts") is accepted: a false hit only costs a PR review.
RISKY_WORDS = ("auth", "payment", "billing", "stripe")


def expand_braces(pattern):
    """Expand the first {a,b} group recursively; no nesting inside a group."""
    m = re.search(r"\{([^{}]*)\}", pattern)
    if not m:
        return [pattern]
    head, tail = pattern[: m.start()], pattern[m.end():]
    out = []
    for alt in m.group(1).split(","):
        out.extend(expand_braces(head + alt + tail))
    return out


def _translate(pattern):
    i, n, parts = 0, len(pattern), []
    while i < n:
        c = pattern[i]
        if pattern.startswith("**", i):
            at_seg_start = i == 0 or pattern[i - 1] == "/"
            after = i + 2
            if at_seg_start and after < n and pattern[after] == "/":
                parts.append("(?:.*/)?")
                i = after + 1
                continue
            if at_seg_start and after == n:
                parts.append(".*" if i == 0 else ".+")
                i = after
                continue
            parts.append(".*")
            i = after
        elif c == "*":
            parts.append("[^/]*")
            i += 1
        elif c == "?":
            parts.append("[^/]")
            i += 1
        elif c == "[":
            j = pattern.find("]", i + 2)
            if j == -1:
                parts.append(re.escape(c))
                i += 1
                continue
            body = pattern[i + 1 : j]
            neg = body.startswith("!")
            if neg:
                body = body[1:]
            body = body.replace("\\", "\\\\")
            parts.append(f"[{'^/' if neg else ''}{body}]")
            i = j + 1
        else:
            parts.append(re.escape(c))
            i += 1
    return "".join(parts)


@functools.lru_cache(maxsize=512)
def _compile(pattern):
    return [re.compile(rf"\A{_translate(p)}\Z") for p in expand_braces(pattern)]


def glob_match(pattern, path):
    """Case-insensitive: macOS filesystems are, so `Package.JSON` is package.json."""
    return any(rx.match(path.lower()) for rx in _compile(pattern.lower()))


def _normalize(path):
    while path.startswith("./"):
        path = path[2:]
    return path


def _risky_word(path):
    for segment in path.lower().split("/"):
        for word in RISKY_WORDS:
            if word in segment:
                return word
    return None


def risky(changed_paths, config_risk_paths):
    """Return [{"path", "rule"}] for each changed path that forces pr-review."""
    rules = FIXED_RISK_PATHS + list(config_risk_paths or [])
    hits = []
    for raw in changed_paths:
        path = _normalize(raw)
        rule = next((r for r in rules if glob_match(r, path)), None)
        if rule is None:
            word = _risky_word(path)
            if word:
                rule = f"path segment contains '{word}'"
        if rule is not None:
            hits.append({"path": path, "rule": rule})
    return hits


def risky_between(repo, base, head, config_risk_paths):
    return risky(gitutil.changed_paths(repo, base, head), config_risk_paths)
