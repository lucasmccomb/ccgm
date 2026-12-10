"""Split a shell command into the simple commands it runs.

Every Bash policy check judges each segment of a command on its own, so a
chain cannot hide one command behind another (issue #1217). This is the one
splitter all of them share.

    split_segments(command) -> list[str]

Segments come back stripped, non-empty, in source order (by start offset).
The split happens on unquoted `&&`, `||`, `;`, `|`, `|&`, `&` and newlines.
Subshell `( ... )` and brace-group `{ ...; }` bodies are split in place.
`$( ... )`, backtick and `<( ... )` / `>( ... )` bodies become segments of
their own, and the command that holds them keeps its full text, so a commit
message built from `$(cat <<'EOF' ... EOF)` still carries the message.
Quoted text, backslash-escaped operators and heredoc bodies stay inside their
segment. Leading shell keywords (`if`, `then`, `do`, `!`, ...) are dropped so
`if git commit ...` is seen as `git commit ...`.

It is a lexer, not a shell parser: `case` patterns, arithmetic and function
definitions are treated as plain words. A misparse merges or splits segments;
it never drops command text.

    leading_assignments(segment) -> dict[str, str]

The `NAME=value` words before a segment's first command word. A bypass
variable counts only here, in the segment it governs: `ALLOW_X=1 git stash`
sets it for that command, `echo ALLOW_X=1 && git stash` does not.
"""
from __future__ import annotations

import re
import shlex

__all__ = ["split_segments", "leading_assignments"]

_HEREDOC_RE = re.compile(r"<<-?[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
_ASSIGNMENT_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.DOTALL)
_KEYWORDS = frozenset({"if", "then", "else", "elif", "do", "while", "until", "!", "time"})
_CLOSERS = frozenset({"fi", "done", "esac"})


def split_segments(command: str) -> list[str]:
    found: list[tuple[int, str]] = []
    _Lexer(command or "", found).run(0, None)
    found.sort(key=lambda item: item[0])
    return [text for _, text in found]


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
    def __init__(self, s: str, found: list):
        self.s = s
        self.n = len(s)
        self.found = found

    def run(self, i: int, closer: str | None) -> int:
        """Lex from i until `closer` (")", "}", "`") or the end.

        Returns the index just past the closer (or n). Segments go to
        self.found as (start offset, text).
        """
        s, n = self.s, self.n
        cur: list[str] = []
        start = i
        heredocs: list[tuple[str, bool]] = []
        depth = 0  # plain-word parentheses, e.g. arr=(a b)

        def flush(at: int) -> None:
            nonlocal start
            text = _clean("".join(cur))
            if text:
                self.found.append((start, text))
            cur.clear()
            start = at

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

            if c == "\\" and i + 1 < n:
                cur.append(s[i:i + 2])
                i += 2
                continue
            if c == "'":
                j = s.find("'", i + 1)
                j = n if j == -1 else j + 1
                cur.append(s[i:j])
                i = j
                continue
            if c == '"':
                i = self._double_quoted(i, cur)
                continue
            if s.startswith("$((", i):
                j = self._match_parens(i + 1)
                cur.append(s[i:j])
                i = j
                continue
            if s.startswith(("$(", "<(", ">("), i):
                j = self.run(i + 2, ")")
                cur.append(s[i:j])
                i = j
                continue
            if c == "`":
                j = self.run(i + 1, "`")
                cur.append(s[i:j])
                i = j
                continue
            if c == "(":
                if at_command_start():
                    flush(i)
                    i = self.run(i + 1, ")")
                    start = i
                    continue
                depth += 1
                cur.append(c)
                i += 1
                continue
            if c == ")" and depth > 0:
                depth -= 1
                cur.append(c)
                i += 1
                continue
            if c == "{" and at_command_start() and (i + 1 >= n or s[i + 1] in " \t\n"):
                flush(i)
                i = self.run(i + 1, "}")
                start = i
                continue
            if s.startswith("<<", i) and not s.startswith("<<<", i):
                m = _HEREDOC_RE.match(s, i)
                if m:
                    heredocs.append((m.group(2), m.group(0).startswith("<<-")))
                    cur.append(m.group(0))
                    i = m.end()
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
                    cur.append(c)
                    i += 1
                    continue
                flush(i)
                i += 2 if s.startswith(("&&", "||", "|&", ";;"), i) else 1
                start = i
                continue
            cur.append(c)
            i += 1
        flush(n)
        return n

    def _double_quoted(self, i: int, cur: list) -> int:
        """Copy a double-quoted word; lex the substitutions inside it."""
        s, n = self.s, self.n
        j = i + 1
        while j < n and s[j] != '"':
            if s[j] == "\\" and j + 1 < n:
                j += 2
            elif s.startswith("$((", j):
                j = self._match_parens(j + 1)
            elif s.startswith("$(", j):
                j = self.run(j + 2, ")")
            elif s[j] == "`":
                j = self.run(j + 1, "`")
            else:
                j += 1
        j = min(j + 1, n)
        cur.append(s[i:j])
        return j

    def _match_parens(self, i: int) -> int:
        """Index past the parenthesis that closes the one at s[i]."""
        depth = 0
        for j in range(i, self.n):
            if self.s[j] == "(":
                depth += 1
            elif self.s[j] == ")":
                depth -= 1
                if depth == 0:
                    return j + 1
        return self.n

    def _heredoc_bodies(self, i: int, heredocs: list, cur: list) -> int:
        """Append each pending heredoc body (through its delimiter) to cur."""
        s, n = self.s, self.n
        for delim, strip_tabs in heredocs:
            while i < n:
                j = s.find("\n", i)
                end = n if j == -1 else j
                line = s[i:end]
                cur.append(line + ("\n" if j != -1 else ""))
                i = n if j == -1 else j + 1
                if (line.lstrip("\t") if strip_tabs else line) == delim:
                    break
        return i
