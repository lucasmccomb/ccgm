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
Leading shell keywords (`if`, `then`, `do`, `!`, `time -p`, ...) are dropped,
whatever blank follows them, so `if git commit ...` is seen as
`git commit ...`. Bodies the shell runs are lexed as commands: function and
named-coproc `{ ...; }` bodies, heredocs fed to sh, bash, zsh, dash or ksh
(quoted delimiter or not), and nested backtick substitutions (\\`...\\`).

    segment_command(command) -> (segments, ambiguous)

`ambiguous` is True when the lexer met input it cannot read with certainty:
an unterminated quote, substitution, group or heredoc, a heredoc with no
delimiter word, an unmatched `$((`, or a stray `)` (as in `case` patterns).
A caller must not auto-allow an ambiguous command. Input longer than
MAX_LENGTH or nested deeper than MAX_DEPTH is not lexed at all: it comes
back as `([], True)` at once, so a hostile input can neither crash the hook
nor stall it. Lexing is linear in the input length, and results are cached,
so every check in one hook call shares one lexing pass.

    policy_segments(command) -> (segments, coarse_only, ambiguous)

Past a cap, the coarse pieces stand in for the lexer's segments (there is no
lexer reading to trust), so hard blocks still apply and the command never
auto-allows.

`segments` are the lexer's. `coarse_only` are the extra pieces a coarse split
finds that ignores quoting and comments and cuts at every operator and
bracket (but not inside redirections such as `2>&1`, `&>`, `>&2`, `<&` and
`>|`). A piece that begins a lexer segment is not extra: it is the same
command, cut short. The coarse split never strips comments: a commented-out command still
counts. A finding on a coarse-only piece raises the verdict to ask at most;
deny and hard blocks need the lexer's own segments, so quoted text that only
looks like a command never hard-blocks.

    leading_assignments(segment) -> dict[str, str]

The `NAME=value` words before a segment's first command word. A bypass
variable counts only here, in the segment it governs: `ALLOW_X=1 git stash`
sets it for that command, `echo ALLOW_X=1 && git stash` does not.
"""
from __future__ import annotations

import bisect
import functools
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
MAX_DEPTH = 64  # nested substitutions, groups and $(( )) forms
MAX_LENGTH = 16 * 1024
_CLOSERS = frozenset({"fi", "done", "esac"})
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
# What may precede a `{ ...; }` body: a function header or a named coproc.
_BODY_HEADER = re.compile(
    r"\s*(?:function\s+[^\s()]+(?:\s*\(\s*\))?|[^\s()]+\s*\(\s*\)|coproc\s+[^\s()]+)\s*"
)
_HEADER_CHUNKS = 256  # a header is short; longer text is never checked
_WORD_BREAK = " \t\n;&|<>()"

# Coarse split: every operator and bracket; quotes and comments ignored.
# `&` inside a redirection (2>&1, &>f, >&2, <&3) and the `|` of `>|` do not
# split.
COARSE_SPLIT = re.compile(r"&&|\|\||\$\(|[<>]\(|(?<![<>])&(?!>)|(?<!>)\||[;\n(){}`]")


class _Capped(Exception):
    """The input is nested deeper than MAX_DEPTH."""


@functools.lru_cache(maxsize=256)
def _lex(command: str) -> tuple[tuple[str, ...], bool, bool]:
    """(segments, ambiguous, capped)."""
    if len(command) > MAX_LENGTH:
        return (), True, True
    lexer = _Lexer(command)
    try:
        lexer.run(0, None)
    except _Capped:
        return (), True, True
    found = sorted(lexer.found, key=lambda item: item[0])
    seen: set = set()
    out: list[str] = []
    for item in found:
        if item not in seen:
            seen.add(item)
            out.append(item[1])
    return tuple(out), lexer.ambiguous, False


def segment_command(command: str) -> tuple[list[str], bool]:
    segments, ambiguous, _ = _lex(command or "")
    return list(segments), ambiguous


def split_segments(command: str) -> list[str]:
    return segment_command(command)[0]


def coarse_segments(command: str) -> list[str]:
    return [p.strip() for p in COARSE_SPLIT.split(command or "") if p.strip()]


def policy_segments(command: str) -> tuple[list[str], list[str], bool]:
    segments, ambiguous, capped = _lex(command or "")
    if capped:
        # Past a cap there is no lexer reading; the coarse pieces stand in
        # for it, so the hard blocks still run on them (fail closed).
        return list(dict.fromkeys(coarse_segments(command))), [], True
    segments = list(segments)
    # A coarse piece that begins a lexer segment is that same command, cut
    # short by a quoted operator; the lexer already judged it in full.
    ordered = sorted(segments)
    have = set(segments)
    coarse_only: list[str] = []
    for piece in coarse_segments(command):
        if piece in have:
            continue
        at = bisect.bisect_left(ordered, piece)
        if at < len(ordered) and ordered[at].startswith(piece):
            continue
        have.add(piece)
        coarse_only.append(piece)
    return segments, coarse_only, ambiguous


def leading_assignments(segment: str) -> dict[str, str]:
    # Words are read one at a time and reading stops at the first command
    # word, so a long segment costs only its leading words.
    lexer = shlex.shlex(segment, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    out: dict[str, str] = {}
    try:
        while True:
            word = lexer.get_token()
            m = _ASSIGNMENT_RE.match(word) if word is not None else None
            if not m:
                break
            out[m.group(1)] = m.group(2)
    except ValueError:
        out = {}
        for word in segment.split():
            m = _ASSIGNMENT_RE.match(word)
            if not m:
                break
            out[m.group(1)] = m.group(2)
    return out


def _clean(text: str) -> str:
    """Strip whitespace and leading keywords (`time -p` too); drop bare closers."""
    text = text.strip()
    while True:
        words = text.split(None, 1)
        if len(words) == 2 and words[0] in _KEYWORDS:
            text = words[1]
            if words[0] == "time":
                flag = text.split(None, 1)
                if len(flag) == 2 and flag[0] == "-p":
                    text = flag[1]
            continue
        break
    if text in _KEYWORDS or text in _CLOSERS:
        return ""
    return text


def _runs_shell(cur: list) -> bool:
    """True if the command in `cur` is a shell (its stdin heredoc runs)."""
    words = _clean("".join(cur)).split()
    while words and _ASSIGNMENT_RE.match(words[0]):
        words.pop(0)
    return bool(words) and words[0].rsplit("/", 1)[-1] in _SHELLS


class _Lexer:
    def __init__(self, s: str):
        self.s = s
        self.n = len(s)
        self.found: list[tuple[int, str]] = []
        self.ambiguous = False
        self.depth = 0

    def _enter(self) -> None:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise _Capped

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

        With no matching `))` the form is ambiguous (bash may read it as `$(`
        plus a subshell); the scan stops there without re-lexing, which keeps
        lexing linear.
        """
        self._enter()
        try:
            return self._arith_body(i)
        finally:
            self.depth -= 1

    def _arith_body(self, i: int) -> int:
        s, n = self.s, self.n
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
                    self.ambiguous = True
                    return j + 1
            j += 1
        self.ambiguous = True
        return n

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

    def _sublex(self, text: str, offset: int) -> None:
        """Lex `text` (found at `offset`) as commands, at the current depth."""
        sub = _Lexer(text)
        sub.depth = self.depth
        sub.run(0, None)
        self.found.extend((offset + at, seg) for at, seg in sub.found)
        if sub.ambiguous:
            self.ambiguous = True

    def _heredoc_bodies(self, i: int, heredocs: list, cur: list, shell: bool) -> int:
        """Append each pending heredoc body (through its delimiter) to cur.

        A body fed to a shell is lexed as commands; otherwise an unquoted
        delimiter's body is lexed for substitutions.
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
            if shell:
                self._sublex(s[body_start:body_end], body_start)
            elif not quoted:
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
        self._enter()
        try:
            return self._run(i, closer)
        finally:
            self.depth -= 1

    def _run(self, i: int, closer: str | None) -> int:
        s, n = self.s, self.n
        cur: list[str] = []
        start = i
        heredocs: list[tuple[str, bool, bool]] = []
        depth = 0  # plain-word parentheses, e.g. arr=(a b)
        # True while the lexer is inside a word: a `#` there is plain text.
        # Only unquoted blanks and operators end a word.
        in_word = False
        # True once cur holds more than blanks; keeps the start check O(1).
        has_text = False

        def flush(at: int) -> None:
            nonlocal start, in_word, has_text
            text = _clean("".join(cur))
            if text:
                self.found.append((start, text))
            cur.clear()
            start = at
            in_word = has_text = False

        def at_command_start() -> bool:
            return not has_text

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
            if closer == "`" and s.startswith("\\`", i):
                # A nested backtick substitution; its body is one level less
                # escaped.
                j = s.find("\\`", i + 2)
                if j == -1:
                    self.ambiguous = True
                    j = n
                body = s[i + 2:j].replace("\\\\", "\\").replace("\\`", "`")
                self._sublex(body, i + 2)
                in_word = True
                cur.append(s[i:j + 2])
                has_text = True
                i = min(j + 2, n)
                continue
            if c == "\\" and i + 1 < n:
                if s[i + 1] == "\n":  # line continuation joins, not a word
                    cur.append(s[i:i + 2])
                    has_text = True
                    i += 2
                    continue
                in_word = True
                cur.append(s[i:i + 2])
                has_text = True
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
                has_text = True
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
                has_text = True
                i += 1
                continue
            if c == ")":
                if depth > 0:
                    depth -= 1
                else:
                    self.ambiguous = True  # stray `)`, e.g. a case pattern
                in_word = True
                cur.append(c)
                has_text = True
                i += 1
                continue
            if c == "{" and (i + 1 >= n or s[i + 1] in " \t\n") and (
                at_command_start()
                or (len(cur) <= _HEADER_CHUNKS and _BODY_HEADER.fullmatch("".join(cur)))
            ):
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
                    has_text = True
                    in_word = True
                    i = end
                    continue
            if c == "\n":
                if heredocs:
                    cur.append(c)
                    i = self._heredoc_bodies(i + 1, heredocs, cur, _runs_shell(cur))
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
                    has_text = True
                    i += 1
                    continue
                flush(i)
                i += 2 if s.startswith(("&&", "||", "|&", ";;"), i) else 1
                start = i
                continue
            in_word = True
            cur.append(c)
            has_text = True
            i += 1
        if heredocs or closer is not None:
            self.ambiguous = True  # heredoc never started, or unclosed group
        flush(n)
        return n
