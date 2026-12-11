"""Redact secrets from any text that leaves the Mac, then cap its length.

Redaction runs before the cut, so a secret straddling the limit never leaves
a usable prefix behind.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, quote

DEFAULT_LIMIT = 4096

# One <input> tag (quoted values may hold `>`), or a tag cut off by a length cap.
_INPUT_TAG = re.compile(r"""<input\b(?:[^>"']|"[^"]*"|'[^']*')*(?:>|"[^"]*\Z|'[^']*\Z|\Z)""", re.I)
_SECRET_TYPE = re.compile(r"""(?<![\w-])type\s*=\s*["']?\s*(?:password|hidden)\b""", re.I)
_VALUE_ATTR = re.compile(r"""(?<![\w-])value(\s*=\s*)(?:"[^"]*"?|'[^']*'?|[^\s>"']*)""", re.I)


def _mask_input_value(match):
    tag = match.group(0)
    if not _SECRET_TYPE.search(tag):
        return tag
    return _VALUE_ATTR.sub(lambda m: 'value="[REDACTED]"', tag)


_PATTERNS = [
    # Values of password and hidden inputs, whatever they look like.
    (_INPUT_TAG, _mask_input_value),
    # PEM private keys, terminated or cut off.
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----(?:.*?-----END [A-Z0-9 ]*PRIVATE KEY-----|.*\Z)", re.S),
     "[REDACTED_PRIVATE_KEY]"),
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"), "[REDACTED_ANTHROPIC_KEY]"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{20,}"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}"), "[REDACTED_JWT]"),
    (re.compile(r"(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{10,}"), "[REDACTED_STRIPE_KEY]"),
    (re.compile(r"xox[abposr]-[A-Za-z0-9-]{10,}"), "[REDACTED_SLACK_TOKEN]"),
    (re.compile(r"sk-[A-Za-z0-9_\-]{20,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=\-]{4,}"), r"\1 [REDACTED]"),
    (re.compile(
        r"(?i)\b([\w-]*(?:password|passwd|secret|token|api[_-]?key|access[_-]?key)[\w-]*)"
        r"(\s*[:=]\s*)([\"']?)([^\s\"'&,;]+)"),
     r"\1\2\3[REDACTED]"),
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}"), "[REDACTED_EMAIL]"),
]


# A query key kept as-is; any other key may itself be a token (`?eyJhbGciOi…`).
SAFE_QUERY_KEY = re.compile(r"[A-Za-z0-9_.\-\[\]]{1,32}")


_UUID = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
_HEX = re.compile(r"[0-9A-Fa-f]{20,}")
_LETTER = re.compile(r"[A-Za-z]")
_DIGIT = re.compile(r"[0-9]")


def _mask_segment(seg):
    """`…` for a path segment of 20+ characters that looks random: a UUID, a
    hex string, or letters mixed with digits. Words and short ids stay.
    Ceiling: a long slug with a digit in it is masked too, and a random token
    of letters only is not. Same rule as the widget's maskSegment()."""
    if len(seg) < 20:
        return seg
    if _UUID.fullmatch(seg) or _HEX.fullmatch(seg) or (_LETTER.search(seg) and _DIGIT.search(seg)):
        return "…"
    return seg


def mask_query(route):
    """Keep a route's path and safe query names; replace every value, and
    every key outside SAFE_QUERY_KEY, with `…`, and drop the fragment. Random
    looking path segments become `…` too. Query strings carry OAuth codes,
    magic-link tokens and session ids, share links carry ids in the path, and
    the route goes into the brief and the GitHub issue. Same output as the
    widget's safeRoute()."""
    if route is None:
        return None
    path, _, query = str(route).partition("#")[0].partition("?")
    path = "/".join(_mask_segment(s) for s in path.split("/"))
    names = [quote(k, safe="!*'()") if SAFE_QUERY_KEY.fullmatch(k) else "…"
             for k, _ in parse_qsl(query, keep_blank_values=True)]
    return path + ("?" + "&".join(f"{k}=…" for k in names) if names else "")


def redact(text,limit=DEFAULT_LIMIT, keep="head"):
    """Mask secrets in `text`, then cap it at `limit` characters.

    keep="head" keeps the start (request text); keep="tail" keeps the end
    (command output, where the error usually sits).
    """
    if text is None:
        return ""
    text = str(text)
    for rx, repl in _PATTERNS:
        text = rx.sub(repl, text)
    if limit is not None and len(text) > limit:
        cut = len(text) - limit
        if keep == "tail":
            text = f"[truncated {cut} chars]\n" + text[-limit:]
        else:
            text = text[:limit] + f"\n[truncated {cut} chars]"
    return text
