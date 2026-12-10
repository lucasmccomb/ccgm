"""Split a shell command into the simple commands it runs.

Every Bash policy check judges each segment of a command on its own, so a
chain cannot hide one command behind another (issue #1217). This is the one
splitter all of them share. It feeds security decisions, so doubt fails
closed: over-splitting is safe, under-splitting is a bypass.

    split_segments(command) -> list[str]

Segments come back stripped, non-empty, in source order (by start offset).
The split happens on unquoted `&&`, `||`, `;`, `|`, `|&`, `&` and newlines.
Subshell `( ... )` and brace-group `{ ...; }` bodies are split in place.
`$( ... )`, backtick and `<( ... )` / `>( ... )` bodies become segments of
their own, including those inside double quotes, inside `$(( ... ))` and
inside unquoted heredoc bodies. The command that holds a substitution keeps
its full text, so a commit message built from `$(cat <<'EOF' ... EOF)` still
carries the message. Quoted text (`'...'`, `"..."`, `$'...'`), escaped
operators and heredoc bodies stay inside their segment; a heredoc whose
delimiter is quoted in any part stays literal. A `#` that starts a new word begins a comment, which is
dropped; a `#` inside a word (after an escape pair, a quote or a
substitution) is plain text.
Leading shell keywords (`if`, `then`, `do`, `!`, ...) are dropped so
`if git commit ...` is seen as `git commit ...`.

    segment_command(command) -> (segments, ambiguous)

`ambiguous` is True when the lexer met input it cannot read with certainty:
an unterminated quote, substitution, group or heredoc, a heredoc with no
delimiter word, or a stray `)` (as in `case` patterns). A caller must not
auto-allow an ambiguous command.

    policy_segments(command) -> (segments, ambiguous)

The lexer's segments plus those of a coarse split that ignores quoting and
comments and cuts at every operator and bracket. Policy checks use this union
so a lexer bug can only add segments to inspect, never hide one. The coarse
split never strips comments: a commented-out command still counts.

    leading_assignments(segment) -> dict[str, str]

The `NAME=value` words before a segment's first command word. A bypass
variable counts only here, in the segment it governs: `ALLOW_X=1 git stash`
sets it for that command, `echo ALLOW_X=1 && git stash` does not.
"""
from __future__ import annotations

import re
import shlex

__all__ = [
    "split_segments",
    "segment_command",
    "policy_segments",
    "coarse_segments",
    "leading_assignments",
]

_ASSIGNMENT_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.DOTALL)
_KEYWORDS = frozenset({"if", "then", "else", "elif", "do", "while", "until", "!", "time"})
_CLOSERS = frozenset({"fi", "done", "esac"})
_WORD_BREAK = " \t\n;&|<>()"

# Coarse split: every operator and bracket; quotes and comments ignored.
COARSE_SPLIT = re.compile(r"&&|\|\||\$\(|[<>]\(|[;|&\n(){}`]")


def segment_command(command: str) -> tuple[list[str], bool]:
    lexer = _Lexer(command or "")
    lexer.run(0, None)
    found = sorted(lexer.found, key=lambda item: item[0])
    seen: set = set()
    out: list[str] = []
    for item in found:
        if item not in seen:
            seen.add(item)
            out.append(item[1])
    return out, lexer.ambiguous


def split_segments(command: str) -> list[str]:
    return segment_command(command)[0]


def coarse_segments(command: str) -> list[str]:
    return [p.strip() for p in COARSE_SPLIT.split(command or "") if p.strip()]


def policy_segments(command: str) -> tuple[list[str], bool]:
    segments, ambiguous = segment_command(command)
    have = set(segments)
    for seg in coarse_segments(command):
        if seg not in have:
            have.add(seg)
            segments.append(seg)
    return segments, ambiguous


def leading_assignments(segment: str) -> dict[str, str]:
    try:
        words = shlex.split(segment)
    except ValueError:
        words = segment.split()
    out: dict[str, str] = {}
    for word in words:
        m = _ASSIGNMENT_RE.match(word)
        if not m:
            break
        out[m.group(1)] = m.group(2)
    return out


def _clean(text: str) -> str:
    """Strip whitespace and leading keywords; drop bare closers."""
    text = text.strip()
    while True:
        head, _, rest = text.partition(" ")
        if head in _KEYWORDS and rest:
            text = rest.strip()
            continue
        break
    if text in _KEYWORDS or text in _CLOSERS:
        return ""
    return text


class _Lexer:
    def __init__(self, s: str):
        self.s = s
        self.n = len(s)
        self.found: list[tuple[int, str]] = []
        self.ambiguous = False

    # ── quoted words ────────────────────────────────────────────────
    def _single(self, i: int) -> int:
        """Past the `'...'` starting at i."""
        j = self.s.find("'", i + 1)
        if j == -1:
            self.ambiguous = True
            return self.n
        return j + 1

    def _ansi_c(self, i: int) -> int:
        """Past the `$'...'` starting at i (backslash escapes the quote)."""
        j = i + 2
        while j < self.n:
            if self.s[j] == "\\":
                j += 2
            elif self.s[j] == "'":
                return j + 1
            else:
                j += 1
        self.ambiguous = True
        return self.n

    def _double(self, i: int) -> int:
        """Past the `"..."` starting at i; lexes the substitutions inside."""
        s, n = self.s, self.n
        j = i + 1
        while j < n and s[j] != '"':
            if s[j] == "\\":
                j += 2
            else:
                k = self._substitution(j)
                j = k if k is not None else j + 1
        if j >= n:
            self.ambiguous = True
            return n
        return j + 1

    def _substitution(self, j: int) -> int | None:
        """If a substitution starts at j, lex it and return the index past it."""
        s = self.s
        if s.startswith("$((", j):
            return self._arith(j)
        if s.startswith(("$(", "<(", ">("), j):
            return self.run(j + 2, ")")
        if s[j] == "`":
            return self.run(j + 1, "`")
        return None

    def _arith(self, i: int) -> int:
        """Past the `$(( ... ))` at i, lexing substitutions inside it.

        With no matching `))` the text is `$(` followed by a subshell, and it
        is lexed that way.
        """
        s, n = self.s, self.n
        mark = len(self.found)
        ambiguous = self.ambiguous
        depth = 0
        j = i + 3
        while j < n:
            c = s[j]
            if c == "\\":
                j += 2
                continue
            if c == "'":
                j = self._single(j)
                continue
            if c == '"':
                j = self._double(j)
                continue
            k = self._substitution(j)
            if k is not None:
                j = k
                continue
            if c == "(":
                depth += 1
            elif c == ")":
                if depth:
                    depth -= 1
                elif s.startswith("))", j):
                    return j + 2
                else:
                    break
            j += 1
        del self.found[mark:]
        self.ambiguous = ambiguous
        return self.run(i + 2, ")")

    # ── heredocs ────────────────────────────────────────────────────
    def _heredoc_word(self, i: int) -> tuple[int, str, bool] | None:
        """Parse `<<WORD` / `<<-WORD` at i: (end, delimiter, quoted)."""
        s, n = self.s, self.n
        j = i + 2
        if j < n and s[j] == "-":
            j += 1
        while j < n and s[j] in " \t":
            j += 1
        parts: list[str] = []
        quoted = False
        while j < n and s[j] not in _WORD_BREAK:
            c = s[j]
            if c == "\\" and j + 1 < n:
                parts.append(s[j + 1])
                quoted = True
                j += 2
            elif c == "'":
                k = self._single(j)
                parts.append(s[j + 1:k - 1])
                quoted, j = True, k
            elif c == '"':
                k = s.find('"', j + 1)
                if k == -1:
                    self.ambiguous = True
                    k = n - 1
                parts.append(s[j + 1:k])
                quoted, j = True, k + 1
            elif s.startswith("$'", j):
                k = self._ansi_c(j)
                parts.append(s[j + 2:k - 1])
                quoted, j = True, k
            else:
                parts.append(c)
                j += 1
        delim = "".join(parts)
        if not delim:
            self.ambiguous = True
            return None
        return j, delim, quoted

    def _heredoc_bodies(self, i: int, heredocs: list, cur: list) -> int:
        """Append each pending heredoc body (through its delimiter) to cur.

        An unquoted delimiter's body is lexed for substitutions.
        """
        s, n = self.s, self.n
        for delim, strip_tabs, quoted in heredocs:
            body_start, closed = i, False
            while i < n:
                j = s.find("\n", i)
                end = n if j == -1 else j
                line = s[i:end]
                nxt = n if j == -1 else j + 1
                if (line.lstrip("\t") if strip_tabs else line) == delim:
                    body_end, closed = i, True
                    cur.append(s[body_start:nxt])
                    i = nxt
                    break
                i = nxt
            if not closed:
                body_end = n
                cur.append(s[body_start:n])
                self.ambiguous = True
            if not quoted:
                self._scan_body(body_start, body_end)
        return i

    def _scan_body(self, i: int, end: int) -> None:
        while i < end:
            if self.s[i] == "\\":
                i += 2
                continue
            k = self._substitution(i)
            i = k if k is not None else i + 1

    # ── main loop ───────────────────────────────────────────────────
    def run(self, i: int, closer: str | None) -> int:
        """Lex from i until `closer` (")", "}", "`") or the end.

        Returns the index just past the closer (or n). Segments go to
        self.found as (start offset, text).
        """
        s, n = self.s, self.n
        cur: list[str] = []
        start = i
        heredocs: list[tuple[str, bool, bool]] = []
        depth = 0  # plain-word parentheses, e.g. arr=(a b)
        # True while the lexer is inside a word: a `#` there is plain text.
        # Only unquoted blanks and operators end a word.
        in_word = False

        def flush(at: int) -> None:
            nonlocal start, in_word
            text = _clean("".join(cur))
            if text:
                self.found.append((start, text))
            cur.clear()
            start = at
            in_word = False

        def at_command_start() -> bool:
            return not "".join(cur).strip()

        while i < n:
            c = s[i]
            if at_command_start():
                start = i

            if closer == "`" and c == "`":
                flush(i + 1)
                return i + 1
            if closer == ")" and c == ")" and depth == 0:
                flush(i + 1)
                return i + 1
            if closer == "}" and c == "}" and at_command_start():
                flush(i + 1)
                return i + 1

            if c in " \t":
                in_word = False
                cur.append(c)
                i += 1
                continue
            if c == "#" and not in_word:
                j = s.find("\n", i)
                i = n if j == -1 else j
                continue
            if c == "\\" and i + 1 < n:
                if s[i + 1] == "\n":  # line continuation joins, not a word
                    cur.append(s[i:i + 2])
                    i += 2
                    continue
                in_word = True
                cur.append(s[i:i + 2])
                i += 2
                continue
            if s.startswith("$'", i):
                j = self._ansi_c(i)
            elif c == "'":
                j = self._single(i)
            elif c == '"':
                j = self._double(i)
            else:
                j = self._substitution(i)
            if j is not None:
                in_word = True
                cur.append(s[i:j])
                i = j
                continue
            if c == "(":
                if at_command_start():
                    flush(i)
                    i = self.run(i + 1, ")")
                    start = i
                    continue
                in_word = True
                depth += 1
                cur.append(c)
                i += 1
                continue
            if c == ")":
                if depth > 0:
                    depth -= 1
                else:
                    self.ambiguous = True  # stray `)`, e.g. a case pattern
                in_word = True
                cur.append(c)
                i += 1
                continue
            if c == "{" and at_command_start() and (i + 1 >= n or s[i + 1] in " \t\n"):
                flush(i)
                i = self.run(i + 1, "}")
                start = i
                continue
            if s.startswith("<<", i) and not s.startswith("<<<", i):
                word = self._heredoc_word(i)
                if word:
                    end, delim, quoted = word
                    heredocs.append((delim, s.startswith("<<-", i), quoted))
                    cur.append(s[i:end])
                    in_word = True
                    i = end
                    continue
            if c == "\n":
                if heredocs:
                    cur.append(c)
                    i = self._heredoc_bodies(i + 1, heredocs, cur)
                    heredocs = []
                else:
                    i += 1
                flush(i)
                continue
            if c in ";|&":
                prev = s[i - 1] if i > 0 else ""
                # Redirections, not separators: 2>&1, >&2, &>file, >|file.
                if (c == "&" and (prev in "<>" or s.startswith("&>", i))) or (
                    c == "|" and prev == ">"
                ):
                    in_word = True
                    cur.append(c)
                    i += 1
                    continue
                flush(i)
                i += 2 if s.startswith(("&&", "||", "|&", ";;"), i) else 1
                start = i
                continue
            in_word = True
            cur.append(c)
            i += 1
        if heredocs or closer is not None:
            self.ambiguous = True  # heredoc never started, or unclosed group
        flush(n)
        return n
