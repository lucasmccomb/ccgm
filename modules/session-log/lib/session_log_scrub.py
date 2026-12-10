"""Redaction and transcript-line reading shared by the session log and the
dreaming miner.

Both index or mine the same transcripts, so they scrub the same PII shapes
and read lines the same way. This file sits in session-log because dreaming
already depends on it (through session-history); dreaming's
transcript_miner re-exports `redact_pii` and `_iter_jsonl` from here.
Secrets are redacted by hooks' `hook_utils.redact_secrets`.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

# ---------------------------------------------------------------------------
# PII redaction (companion to hook_utils.redact_secrets -- sec-6)
# ---------------------------------------------------------------------------

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

# US-style phone numbers: (555) 123-4567, 555-123-4567, 555.123.4567,
# +1 555 123 4567. Requires phone-shaped separators (not a bare 10-digit
# run, which collides with commit SHAs / ids) -- conservative-by-overfiring,
# same posture hook_utils.redact_secrets documents for its own patterns.
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}(?!\d)"
)

# Coarse US street-address pattern: a leading house number, 1-4
# capitalized words, and a recognized street-type suffix. Not exhaustive
# (no PO boxes, no international shapes) -- deliberately conservative-by-
# overfiring, matching the same posture as the phone/secret patterns.
_ADDRESS_RE = re.compile(
    r"\b\d{1,6}\s+(?:[A-Z][a-zA-Z']*\s+){1,4}"
    r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|"
    r"Court|Ct|Place|Pl|Way|Circle|Cir|Terrace|Ter|Highway|Hwy)\b\.?"
)


def redact_pii(text: str) -> str:
    """Redact email/phone/address-shaped PII from `text`.

    Companion to hook_utils.redact_secrets(), which covers 17 SECRET
    token shapes but zero generic PII (sec-6). Transcripts are prose that
    routinely carries the operator's own PII; unlike secrets this is not
    a single canonical token shape, so the patterns below match
    tests/test-no-personal-data.sh's own bar (its SECRET_PATTERN already
    treats any email shape as PII) and extend it to phone/address, per
    the Epic 2 spec.

    Cheap substring pre-checks guard each pattern against catastrophic
    backtracking on large text with no plausible match: _EMAIL_RE's
    greedy local-part class immediately followed by a literal "@" that
    may not exist anywhere in the text is the textbook O(n^2)
    backtracking shape, and this function runs on FULL, untruncated
    transcript text by design (make_excerpt() redacts before
    truncating). Skipping a pattern entirely when its cheap precondition
    ("@" present / a digit present) is absent keeps every pattern
    linear-time on the common case without weakening what any pattern
    matches -- the same substitutions still run, in the same order, for
    any text that could plausibly contain a match.
    """
    if not text:
        return text
    out = text
    if any(ch.isdigit() for ch in text):
        out = _ADDRESS_RE.sub("[REDACTED:address]", out)
        out = _PHONE_RE.sub("[REDACTED:phone]", out)
    if "@" in text:
        out = _EMAIL_RE.sub("[REDACTED:email]", out)
    return out


# ---------------------------------------------------------------------------
# JSONL line iteration
# ---------------------------------------------------------------------------


def iter_jsonl(path: str | Path, start_offset: int = 0):
    """Yield (line_number, parsed_dict_or_None, start_byte, end_byte) for
    every non-blank line at or after byte `start_offset`.

    None means the line was present but failed to parse as a JSON object
    (malformed JSON, or valid JSON that is not a dict). Callers count
    these and skip them -- never crash on a corrupt transcript.

    line_number is absolute (it counts the lines before `start_offset`), so
    evidence line references mean the same thing whether a file is mined
    whole or from a cursor. A final line with no trailing newline is
    yielded only if it parses; otherwise the writer is mid-append, and the
    line is left for the next read (end_byte never passes it).

    Lazy and linear: lines are read one at a time, so a caller that stops
    early (the miner's _head_metadata, _has_new_content) never reads the rest of the file.
    """
    with open(path, "rb") as fh:
        # Count the lines before the cursor in chunks (never held in memory).
        head_lines = 0
        remaining = start_offset
        while remaining > 0:
            chunk = fh.read(min(1 << 20, remaining))
            if not chunk:
                break
            head_lines += chunk.count(b"\n")
            remaining -= len(chunk)

        pos = start_offset
        lineno = head_lines
        while True:
            raw_line = fh.readline()
            if not raw_line:
                return
            terminated = raw_line.endswith(b"\n")
            lineno += 1
            line_start, pos = pos, pos + len(raw_line)
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                if not terminated:
                    return
                yield lineno, None, line_start, pos
                continue
            yield lineno, (obj if isinstance(obj, dict) else None), line_start, pos
