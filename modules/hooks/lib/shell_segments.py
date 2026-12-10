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
delimiter word, an unmatched `$((`, a stray `)`, a `case` statement, or a
`(` inside a word that is not an array, an extended glob or a function
header.
When in doubt the lexer reports ambiguity. A heredoc or pipe is certain only
when it feeds a known data reader, judged per heredoc on its whole argv
against a strict allowlist: `cat`, `grep`, `jq`, `head`, `tail`, `wc`, `sort`,
`uniq`, `tee`, `cut`, `tr` or `sed -n` with only their listed options
(_READER_FLAGS),
`git commit -F -` with no global options, or
`gh pr|issue create|edit|comment --body-file -`. Every word must be safe
characters or quoted text with no `$`, and any redirection must go to a plain
file. Anything else makes it ambiguous.
A `(` inside a word is certain only as `name=(` (an array) at command start.
Fail closed on payloads: any quoted argument makes the command ambiguous
unless the command is an allowlisted reader, `echo`, `printf`, grep or find
with a literal pattern, or the argument is the message of `git [-C dir] commit` or the title or body of
`gh pr|issue create|edit|comment`. The lexer is the one quote parser: it
marks every quoted piece and the checks read its words. As a second layer, a
known payload runner (eval, trap, watch, xargs, ssh, su, a shell with -c,
find -exec, an interpreter's -c or -e), any git config option (-c,
--config-env, --exec-path) or a wrapper option the lexer does not know is
ambiguous too.
A caller must not auto-allow an ambiguous command. Input longer than
MAX_LENGTH or nested deeper than MAX_DEPTH is not lexed at all: it comes
back as `([], True)` at once, so a hostile input can neither crash the hook
nor stall it. Lexing is linear in the input length, and results are cached,
so every check in one hook call shares one lexing pass.

    policy_segments(command) -> (segments, coarse_only, ambiguous)
    advisory_decision(bypass) -> "ask" | None

A coarse split ignores quoting and comments and cuts at every operator and
bracket, but not inside redirections (`2>&1`, `&>`, `>&2`, `<&`, `>|`). It
never strips comments. How its pieces count depends on the lexer:

- Ambiguous (including past a cap): the lexer's reading cannot be trusted,
  so every coarse piece joins `segments` and counts fully, hard blocks
  included, in every mode. `coarse_only` is empty.
- Clean: the lexer is authoritative. A piece inside the offset range of the
  lexer segment that covers it is dropped, unless it touches text read as
  data (a heredoc body not lexed as shell, a pipe-fed segment). The rest are `coarse_only`: a
  finding on one asks outside bypass mode and is ignored in bypass mode
  (`advisory_decision`). Every caller uses that one rule.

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
    "command_words",
    "git_subcommand",
    "hard_reset_mention",
    "segment_words",
    "git_command",
    "static_path",
    "capped_mentions_git",
]

_ASSIGNMENT_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.DOTALL)
_KEYWORDS = frozenset({"if", "then", "else", "elif", "do", "while", "until", "!", "time", "coproc"})
MAX_DEPTH = 64  # nested substitutions, groups and $(( )) forms
MAX_LENGTH = 16 * 1024
_CLOSERS = frozenset({"fi", "done", "esac"})
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
# Words that run the command after them, and their options that take a value.
_WRAPPERS = frozenset(
    {"env", "sudo", "doas", "command", "builtin", "exec", "nohup", "xargs", "time", "nice",
     "timeout", "stdbuf"}
)
_WRAPPER_VALUE_OPTS = frozenset({"-u", "-g", "-n", "-I", "-P", "-L", "-d", "-s", "-k"})
_DURATION_RE = re.compile(r"^\d+(?:\.\d+)?[smhd]?$")
# Commands known to read a heredoc or pipe as data. Anything else fed by one
# makes the command ambiguous (python3 and gh and git only in the forms below).
# Known stdin readers and the only options each may take (strict allowlist;
# no abbreviations). `sort` and `uniq` stay, option-limited, because the
# protected allow table pipes `grep | sort | uniq -c`.
_READER_FLAGS = {
    "cat": frozenset({"-n"}),
    "head": frozenset(),
    "tail": frozenset(),
    "wc": frozenset({"-l", "-w", "-c"}),
    "grep": frozenset({"-i", "-v", "-n", "-c", "-E", "-F", "-q"}),
    "jq": frozenset({"-r", "-c", "-e"}),
    "tee": frozenset(),
    "sort": frozenset({"-n", "-r", "-u"}),
    "cut": frozenset(),
    "sed": frozenset({"-n"}),
    "tr": frozenset({"-d", "-s", "-c"}),
    "uniq": frozenset({"-c", "-d", "-u", "-i"}),
}
_GH_BODY_COMMANDS = frozenset({
    ("pr", "create"), ("pr", "edit"), ("pr", "comment"),
    ("issue", "create"), ("issue", "edit"), ("issue", "comment"),
})
_ARRAY_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?=")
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


_CONTINUATION = "\\\n"  # backslash-newline


def _join_continuations(command: str) -> tuple[str, bool]:
    """(text, unsure): the command with every backslash-newline the shell
    removes taken out, as the shell does before it reads words, so
    `gi\\<newline>t add .` reads as `git add .`.

    The shell removes a continuation outside quotes and inside double
    quotes, and keeps it inside single quotes, `$'...'` and comments. This
    pass follows those quotes exactly; past a backtick, a heredoc or a
    substitution inside double quotes it cannot be sure of the context, so
    it joins the rest blindly and reports `unsure` if it joined anything
    there. A continuation left in the text (in quotes or a comment) also
    reports `unsure`: the caller treats the command as ambiguous.
    """
    if _CONTINUATION not in command:
        return command, False
    out: list[str] = []
    n, i = len(command), 0
    state = "plain"  # plain | single | ansi | double | comment
    blind = unsure = False
    while i < n:
        c = command[i]
        if c == "\\" and i + 1 < n and state not in ("single", "comment"):
            if command[i + 1] == "\n" and state != "ansi":
                unsure = unsure or blind
                i += 2
                continue
            out.append(command[i:i + 2])
            i += 2
            continue
        if state == "plain":
            if command.startswith("$'", i):
                out.append("$'")
                i, state = i + 2, "ansi"
                continue
            if c == "'":
                state = "single"
            elif c == '"':
                state = "double"
            elif c == "#" and (not out or out[-1][-1] in " \t\n;&|()<>"):
                state = "comment"
            elif c == "`" or command.startswith("<<", i):
                blind = True
        elif state in ("single", "ansi"):
            if c == "'":
                state = "plain"
        elif state == "double":
            if c == '"':
                state = "plain"
            elif c == "`" or command.startswith("$(", i):
                blind = True
        elif c == "\n":  # comment
            state = "plain"
        out.append(c)
        i += 1
    joined = "".join(out)
    return joined, unsure or _CONTINUATION in joined


@functools.lru_cache(maxsize=256)
def _lex(command: str) -> tuple:
    """((start, end, text) per segment, ambiguous, capped, opaque ranges),
    read from the command with its line continuations joined; offsets and
    texts refer to that joined text."""
    command, unsure = _join_continuations(command)
    if len(command) > MAX_LENGTH:
        return (), True, True, ()
    lexer = _Lexer(command)
    try:
        lexer.run(0, None)
    except _Capped:
        return (), True, True, ()
    found = sorted(dict.fromkeys(lexer.found), key=lambda item: item[0])
    return tuple(found), lexer.ambiguous or unsure, False, tuple(_merged(lexer.opaque))


def segment_command(command: str) -> tuple[list[str], bool]:
    items, ambiguous, _, _ = _lex(command or "")
    return [text for _, _, text in items], ambiguous


def split_segments(command: str) -> list[str]:
    return segment_command(command)[0]


def coarse_segments(command: str) -> list[str]:
    return [text for _, _, text in _coarse_spans(_join_continuations(command or "")[0])]


def _coarse_spans(command: str) -> list[tuple[int, int, str]]:
    """(start, end, text) for each stripped coarse piece."""
    out: list[tuple[int, int, str]] = []
    at = 0
    for m in [*COARSE_SPLIT.finditer(command), None]:
        stop = m.start() if m else len(command)
        piece = command[at:stop]
        text = piece.strip()
        if text:
            begin = at + len(piece) - len(piece.lstrip())
            out.append((begin, begin + len(text), text))
        if m:
            at = m.end()
    return out


def advisory_decision(bypass: bool) -> str | None:
    """How a finding on a coarse-only piece counts: ask, or nothing in bypass."""
    return None if bypass else "ask"


def policy_segments(command: str) -> tuple[list[str], list[str], bool]:
    command = command or ""
    items, ambiguous, _, opaque = _lex(command)
    segments = [text for _, _, text in items]
    joined = _join_continuations(command)[0]
    pieces = _coarse_spans(joined)  # same text, so offsets match the lexer's
    if ambiguous:
        # The lexer's reading cannot be trusted: every coarse piece counts,
        # of the text with every continuation joined and of the raw text.
        extra = [t for text in (command.replace(_CONTINUATION, ""), command)
                 if text != joined for _, _, t in _coarse_spans(text)]
        return list(dict.fromkeys(segments + [t for _, _, t in pieces] + extra)), [], True
    # Drop a piece that lies inside the lexer segment covering its offsets,
    # unless it touches text read as data (a heredoc body, a piped segment).
    opaque_starts = [a for a, _ in opaque]
    starts = [a for a, _, _ in items]  # items are sorted by start
    reach: list[int] = []  # furthest end among segments starting at or before
    for _, b, _ in items:
        reach.append(max(b, reach[-1]) if reach else b)
    have = set(segments)
    coarse_only: list[str] = []
    for begin, end, text in pieces:
        k = bisect.bisect_right(starts, begin) - 1
        o = bisect.bisect_left(opaque_starts, end) - 1
        in_data = o >= 0 and opaque[o][1] > begin
        if (k >= 0 and reach[k] >= end and not in_data) or text in have:
            continue
        have.add(text)
        coarse_only.append(text)
    return segments, coarse_only, False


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


class _Quoted(str):
    """A quoted piece of a word in the lexer's output: `'...'`, `"..."`,
    `$'...'` or a backslash escape. The lexer is the only quote parser; the
    word checks below read these pieces instead of re-parsing quotes."""


class _Word(tuple):
    """(value, quoted, text): value is the word with quotes removed, or None
    when a quoted piece expands at run time (`$`, a backtick or a backslash
    inside double quotes, any escape inside `$'...'`)."""

    value = property(lambda self: self[0])
    quoted = property(lambda self: self[1])
    text = property(lambda self: self[2])


def _piece_value(piece: str) -> str | None:
    if not isinstance(piece, _Quoted):
        return piece
    if piece.startswith("$'"):
        body = piece[2:-1]
        return None if "\\" in body else body
    if piece.startswith("'"):
        return piece[1:-1]
    if piece.startswith('"'):
        body = piece[1:-1]
        return None if set(body) & set("$`\\!") else body
    return piece[1:]  # a backslash escape


def _words(pieces: list) -> list:
    """The words of one segment from the lexer's pieces, leading keywords
    (`then`, `!`, `time -p`, ...) dropped. Heredoc bodies are skipped."""
    words: list = []
    value: list = []
    text: list = []
    quoted = False

    def end() -> None:
        nonlocal value, text, quoted
        if text:
            joined = None if any(v is None for v in value) else "".join(value)
            words.append(_Word((joined, quoted, "".join(text))))
        value, text, quoted = [], [], False

    for piece in pieces:
        if isinstance(piece, _Body):
            continue
        if not isinstance(piece, _Quoted) and (piece in (" ", "\t", "\n") or piece == "\\\n"):
            end()
            continue
        quoted = quoted or isinstance(piece, _Quoted)
        value.append(_piece_value(piece))
        text.append(piece)
    end()
    while len(words) > 1 and not words[0].quoted and words[0].value in _KEYWORDS:
        dropped = words.pop(0)
        if dropped.value == "time" and len(words) > 1 and words[0].text == "-p":
            words.pop(0)
    if len(words) == 1 and not words[0].quoted and words[0].value in (_KEYWORDS | _CLOSERS):
        return []
    return words


def _name(word) -> str | None:
    """The basename a word names, or None if it is not known statically."""
    if word.value is None or "$" in word.value or "`" in word.value:
        return None
    return word.value.rsplit("/", 1)[-1]


def _consumer(words: list) -> str:
    """What the command is: "shell", "unknown" or "other".

    Skips assignments and wrappers (`env`, `sudo -u x`, `xargs`, ...) and
    takes the basename. A name the lexer cannot know statically (`$SH`, a
    substitution) is "unknown".
    """
    i, wrapped = 0, False
    while i < len(words):
        word = words[i]
        redirection = None if word.quoted else _redirection(word.text)
        if redirection:
            i += 1 if redirection[1] else 2
        elif not word.quoted and _ASSIGNMENT_RE.match(word.text):
            i += 1
        elif _name(word) in _WRAPPERS:
            i, wrapped = i + 1, True
        elif wrapped and (word.value or "").startswith("-"):
            i += 2 if word.value in _WRAPPER_VALUE_OPTS else 1
        elif wrapped and _DURATION_RE.match(word.value or ""):
            i += 1
        else:
            break
    if i >= len(words):
        return "other"
    name = _name(words[i])
    if not name:
        return "unknown"
    name = re.split(r"[<>|;&]", name, maxsplit=1)[0]
    return "shell" if name in _SHELLS else "other"


# Commands that run one of their own arguments as shell code. This list is a
# second layer: the quoted-argument rule (_quoted_ok) is the first.
_PAYLOAD_RUNNERS = frozenset({"eval", "trap", "watch", "xargs", "parallel", "ssh", "su"})
_SOURCERS = frozenset({"source", "."})
_FD_DUP = re.compile(r"\d*>&(\d+|-)")
# Interpreter families (versioned names match too) and the short-option
# letters that take code as an argument.
_CODE_FAMILIES = re.compile(r"(python|perl|ruby)[0-9.]*|node|nodejs|osascript")
_CODE_LETTERS = {"python": "c", "perl": "eE", "ruby": "e", "node": "ep", "nodejs": "ep", "osascript": "e"}
_CODE_LONG = ("--eval", "--print", "--command")
_FIND_EXEC = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
# Wrapper options the lexer understands: (flags, options taking a value,
# regex for attached forms). Any other option makes the command ambiguous.
_WRAPPER_OPTS = {
    "env": ({"-i", "-0", "--ignore-environment", "--null", "-"}, {"-u", "--unset", "-C", "--chdir"},
            r"--(?:unset|chdir)=.*"),
    "sudo": ({"-E", "-H", "-n", "-k", "-K", "-b", "-P", "-A", "--preserve-env", "--non-interactive"},
             {"-u", "-g", "-U", "-h", "-p", "-C", "-D", "-r", "-t", "-T"},
             r"--(?:user|group|preserve-env|chdir|prompt)=.*"),
    "nohup": (set(), set(), r"(?!)"),
    "time": ({"-p"}, set(), r"(?!)"),
    "nice": (set(), {"-n", "--adjustment"}, r"-\d+|--adjustment=.*"),
    "timeout": ({"--preserve-status", "--foreground", "-v", "--verbose"}, {"-s", "-k", "--signal", "--kill-after"},
                r"--(?:signal|kill-after)=.*"),
    "stdbuf": (set(), set(), r"-[ioe].+|--(?:input|output|error)=.*"),
    "command": ({"-p"}, set(), r"(?!)"),
    "builtin": (set(), set(), r"(?!)"),
    "exec": ({"-c", "-l"}, {"-a"}, r"(?!)"),
    "setsid": ({"-w", "-f", "-c", "--wait", "--fork", "--ctty"}, set(), r"(?!)"),
}
_WRAPPER_OPTS["doas"] = _WRAPPER_OPTS["sudo"]
_SUDO_FLAG_LETTERS = set("EHnkKbPA")
_SUDO_VALUE_LETTERS = set("ugUhpCDrtT")
# git global options that take a value as the next word.
_GIT_VALUE_OPTS = frozenset({"-C", "--git-dir", "--work-tree", "--namespace", "--super-prefix"})


def _code_family(name: str) -> str:
    m = _CODE_FAMILIES.fullmatch(name)
    return (m.group(1) or m.group(0)) if m else ""


def _git_config_option(args: list) -> bool:
    """True if git's global options (before the subcommand) set config or the
    exec path: -c, -c<attached>, --config-env, --exec-path."""
    j = 0
    while j < len(args) and (args[j] or "").startswith("-"):
        arg = args[j]
        if arg.startswith("-c") or arg.startswith(("--config-env", "--exec-path")):
            return True
        j += 2 if arg in _GIT_VALUE_OPTS else 1
    return False


def _redirection(text: str) -> tuple[str, str] | None:
    """(operator, target) if `text` is a redirection word (`>x`, `2>&1`,
    `<<EOF`, `<<<x`; `>` alone has an empty target). A process
    substitution (`<(...)`, `>(...)`) is an argument, not a redirection."""
    if text.startswith(("<(", ">(")):
        return None
    m = _REDIRECTION.fullmatch(text)
    return (m.group(2), m.group(3)) if m else None


def command_words(tokens: list[str]) -> tuple[list[str], list[str]] | None:
    """(assignments, argv) for one segment's unquoted words: redirections,
    NAME=value assignments and wrappers (env, sudo, doas, nohup, timeout,
    time, nice, stdbuf, command, builtin, exec, setsid) with their options
    are removed from the front, so argv[0] is the command that runs. None
    when a redirection has no target, a wrapper option is not one the lexer
    knows or the wrapper runs a shell (sudo -s/-i, env -S). `command -v` (a
    lookup) gives an empty argv."""
    assignments: list[str] = []
    i, wrapper = 0, ""
    while i < len(tokens):
        word = tokens[i]
        redirection = _redirection(word)
        if redirection:
            i += 1 if redirection[1] else 2
            if i > len(tokens):
                return None  # `>` with nothing after it
            continue
        if _ASSIGNMENT_RE.match(word) and (not wrapper or wrapper in ("env", "sudo", "doas")):
            assignments.append(word)
            i += 1
            continue
        if wrapper and word.startswith("-"):
            flags, opts, attached = _WRAPPER_OPTS[wrapper]
            if word == "--":
                i += 1
            elif wrapper in ("sudo", "doas") and (word in ("--shell", "--login") or (
                    not word.startswith("--") and set(word[1:]) & set("si"))):
                return None  # sudo -s/-i in any cluster: run a shell
            elif wrapper == "env" and (word.startswith("-S") or word.startswith("--split-string")):
                return None
            elif word in flags or re.fullmatch(attached, word):
                i += 1
            elif word in opts:
                i += 2
            elif wrapper in ("sudo", "doas") and not word.startswith("--") and len(word) > 2 and (
                    set(word[1:-1]) <= _SUDO_FLAG_LETTERS and (
                        word[-1] in _SUDO_FLAG_LETTERS or word[-1] in _SUDO_VALUE_LETTERS)):
                i += 2 if word[-1] in _SUDO_VALUE_LETTERS else 1
            else:
                return None  # an option the lexer does not know
            continue
        if wrapper == "timeout" and _DURATION_RE.match(word):
            i += 1
            continue
        name = word.rsplit("/", 1)[-1]
        if name in _WRAPPER_OPTS:
            if name == "command" and tokens[i + 1:i + 2] and tokens[i + 1] in ("-v", "-V"):
                return assignments, []  # a lookup, runs nothing
            i, wrapper = i + 1, name
            continue
        return assignments, tokens[i:]
    return assignments, []


def git_subcommand(argv: list[str]) -> tuple[int, list[str | None]] | None:
    """For an argv whose command is git (any path), (index of the subcommand,
    the `-C` directories in order); None if argv is not git or has no
    subcommand. Global options and their values are skipped. `-C <dir>` and
    `-C<dir>` add their directory; `--git-dir` and `--work-tree` (either
    form) add None, a repository not known from the words: static_path
    rejects it, so callers fail closed."""
    if not argv or argv[0].rsplit("/", 1)[-1] != "git":
        return None
    dirs: list[str | None] = []
    j = 1
    while j < len(argv) and argv[j].startswith("-"):
        arg = argv[j]
        if arg == "-C":
            dirs.append(argv[j + 1] if j + 1 < len(argv) else None)
            j += 2
        elif arg.startswith("-C"):
            dirs.append(arg[2:])
            j += 1
        elif arg in ("--git-dir", "--work-tree"):
            dirs.append(None)
            j += 2
        elif arg.startswith(("--git-dir=", "--work-tree=")):
            dirs.append(None)
            j += 1
        else:
            j += 2 if arg in _GIT_VALUE_OPTS or arg in ("-c", "--config-env") else 1
    if j >= len(argv):
        return None
    return j, dirs


_HARD_RESET_TEXT = re.compile(r"\bgit\b.*?\breset\b(?P<rest>[^;&|\n]*)", re.DOTALL)


def hard_reset_mention(text: str) -> bool:
    """Whole-text fallback for segments the lexer cannot read with certainty:
    True if `text` holds `git ... reset ... --hard`, whatever the target (a
    comment or quoted text can fake an `origin/` target)."""
    return any("--hard" in m.group("rest") for m in _HARD_RESET_TEXT.finditer(text))


# Commands that print, read or look up their arguments and never run them;
# a `git` among their arguments is text (git_command).
_MENTIONERS = frozenset(_READER_FLAGS) | frozenset({
    "echo", "printf", "true", "false", ":", "test", "[", "man", "which",
    "type", "whatis", "apropos", "help",
})


@functools.lru_cache(maxsize=512)
def segment_words(segment: str) -> tuple | None:
    """The lexer's words for one segment: each has `.value` (quotes removed;
    None when it expands at run time), `.quoted` and `.text`. None when the
    segment is past the length or depth cap and cannot be lexed."""
    text = _join_continuations(segment or "")[0]
    if len(text) > MAX_LENGTH:
        return None
    lexer = _Lexer(text)
    try:
        lexer.run(0, None)
    except _Capped:
        return None
    return tuple(lexer.words[min(lexer.words)]) if lexer.words else ()


# git subcommands a policy hook acts on; a capped segment that mentions git
# without a word naming it is read from the first of these (git_command).
_GIT_POLICY_SUBCOMMANDS = frozenset({
    "add", "am", "apply", "branch", "checkout", "cherry-pick", "clean",
    "commit", "filter-branch", "gc", "merge", "mv", "notes", "prune", "pull",
    "push", "rebase", "reflog", "replace", "reset", "restore", "revert", "rm",
    "stage", "stash", "switch", "symbolic-ref", "tag", "update-index",
    "update-ref", "worktree",
})
_UNKNOWN_PATH = re.compile(r"[$`*?\[{]|^~[^/]")


def static_path(value: str | None) -> bool:
    """True if a path argument (`git -C <path>`) is known before the command
    runs: no expansion, substitution, glob, brace or `~user`."""
    return value is not None and not _UNKNOWN_PATH.search(value)


def _coarse_tokens(segment: str) -> list[str]:
    """Whitespace words of a capped segment, continuations joined first,
    quotes and backslashes removed."""
    text = _join_continuations(segment)[0]
    return [re.sub(r"[\"'\\]", "", t) for t in re.findall(r"\S+", text)]


def _coarse_git_command(segment: str) -> tuple[list[str], list[str]] | None:
    """git_command for a segment past a lexer cap, for the hard-block
    checks that read argv (force branch-delete): `git`, then everything from
    the first word that is a subcommand the hooks act on, since padding can
    sit anywhere. None when the text does not mention git. The branch and
    workflow rules do not use it: capped_mentions_git makes them fail
    closed."""
    tokens = _coarse_tokens(segment)
    if not any("git" in t for t in tokens):
        return None
    at = next((k for k, t in enumerate(tokens) if t in _GIT_POLICY_SUBCOMMANDS), len(tokens))
    return [], ["git", *tokens[at:]]


def capped_mentions_git(segment: str) -> bool:
    """True for a segment past the lexer's cap whose text mentions git. Its
    subcommand and repository cannot be read, so callers treat it as an
    unknown mutation in an unknown repository: ask, or block in bypass."""
    return segment_words(segment) is None and any("git" in t for t in _coarse_tokens(segment))


def git_command(segment: str) -> tuple[list[str], list[str]] | None:
    """(assignments, argv) of the git command a segment runs, argv[0] naming
    git, from the lexer's words: quoting (`'git'`, `"g"it`) and redirections
    never hide it. When command_words cannot read the front of the segment,
    or finds a command other than git while a later word names git, argv
    starts at the first word naming git, unless that command only prints or
    reads its arguments (`echo git stash` names git, it does not run it).
    None if no word names git."""
    words = segment_words(segment)
    if words is None:  # past a cap: fail closed on a coarse reading
        return _coarse_git_command(segment)
    values = ["$" if w.value is None else w.value for w in words]
    normal = command_words(values)
    if normal and normal[1]:
        name = normal[1][0].rsplit("/", 1)[-1]
        if name == "git":
            return normal
        if name in _MENTIONERS:
            return None
    for k, value in enumerate(values):
        if value.rsplit("/", 1)[-1] == "git":
            return (normal[0] if normal else []), values[k:]
    return None


def _runs_payload(words: list) -> bool:
    """True if the command runs one of its arguments as shell code, or its
    wrapper options cannot be read: eval, trap, watch, xargs, parallel, ssh,
    su, a shell with -c, find -exec, an interpreter's -c/-e (or --eval=,
    --print=, --command=), any git config option, sudo/doas with a shell or
    login option, also behind wrappers (command_words). A wrapper option the
    lexer does not know and a command name it cannot know both count."""
    # A value fixed only at run time is marked so the name check sees it.
    values = ["$" if w.value is None else w.value for w in words]
    normal = command_words(values)
    if normal is None:
        return True
    argv = normal[1]
    if not argv:
        return False
    word = argv[0]
    if "$" in word or "`" in word:
        return True
    name = word.rsplit("/", 1)[-1]
    rest = argv[1:]
    if name in _PAYLOAD_RUNNERS:
        return True
    if name in _SHELLS and any(w.startswith("-") and not w.startswith("--") and "c" in w[1:] for w in rest):
        return True
    if name in _SHELLS or name in _SOURCERS:
        # A heredoc or here-string feeds the shell its code: a payload.
        if any(not w.quoted and (_redirection(w.text) or ("",))[0].startswith("<<") for w in words):
            return True
        # The script a shell or `source` runs must be a plain word: a
        # process or command substitution, a quoted string or an expansion
        # can make it any code. `>&N` and redirections to a plain file pass.
        args = [w for w in words[len(words) - len(rest):]
                if w.quoted or not _FD_DUP.fullmatch(w.text)]
        kept = _argv(args)
        return kept is None or any(
            w.quoted or w.value is None or not _PLAIN_WORD.fullmatch(w.value) for w in kept)
    if name == "find":
        return any(w in _FIND_EXEC for w in rest)
    if name == "git":
        return _git_config_option(rest)
    family = _code_family(name)
    if family:
        letters = set(_CODE_LETTERS[family])
        return any(
            w.startswith(_CODE_LONG)
            or (w.startswith("-") and not w.startswith("--") and set(w[1:]) & letters)
            for w in rest
        )
    return False


_PLAIN_WORD = re.compile(r"[A-Za-z0-9_./=:@%+,-]+")
_REDIRECTION = re.compile(r"(\d*)(<<-?|>>|>\||<|>)(.*)", re.DOTALL)


def _argv(words: list) -> list | None:
    """The command's words without leading assignments and redirections, or
    None if a redirection goes anywhere but a plain file (`<` included: it
    would replace the heredoc or pipe as stdin). Heredoc operators are
    skipped."""
    out: list = []
    k = 0
    while k < len(words) and not words[k].quoted and _ASSIGNMENT_RE.match(words[k].text):
        k += 1
    while k < len(words):
        word = words[k]
        m = None if word.quoted and not word.text.startswith("<<") else _REDIRECTION.fullmatch(word.text)
        if not m:
            out.append(word)
            k += 1
            continue
        op, target = m.group(2), m.group(3)
        if op.startswith("<<"):
            k += 1 if target else 2
            continue
        if not target:
            nxt = words[k + 1] if k + 1 < len(words) else None
            if nxt is None or nxt.quoted:
                return None
            target, k = nxt.text, k + 1
        if op == "<" or not _PLAIN_WORD.fullmatch(target):
            return None
        k += 1
    return out


def _reader_args_ok(name: str, args: list[str]) -> bool:
    """Each reader's allowed options; anything else, abbreviations included,
    fails. Positional arguments may not start with `-`."""
    flags = _READER_FLAGS[name]
    positional = 0
    k = 0
    while k < len(args):
        arg = args[k]
        if arg in flags:
            k += 1
        elif name in ("head", "tail") and (re.fullmatch(r"-n\d+|-\d+", arg) or (
                arg == "-n" and k + 1 < len(args) and args[k + 1].isdigit())):
            k += 2 if arg == "-n" else 1
        elif name == "grep" and arg == "-e" and k + 1 < len(args):
            k += 2
        elif name == "grep" and re.fullmatch(r"-[ivncEFq]+", arg):
            k += 1  # combined flags, allowed letters only
        elif name == "cut" and re.fullmatch(r"-[dfc]", arg) and k + 1 < len(args):
            k += 2
        elif name == "cut" and re.fullmatch(r"-[dfc].+", arg):
            k += 1
        elif arg.startswith("-") and arg != "-":
            return False
        else:
            positional += 1
            k += 1
    if name == "jq":
        return positional == 1  # one filter, no files
    if name == "tee":
        return positional <= 1
    if name in ("sort", "cut"):
        return positional == 0
    if name == "uniq":
        return positional <= 1
    if name == "tr":
        return 1 <= positional <= 2
    if name == "sed":
        # Only `sed -n SCRIPT`; a script with a w, W, e or r anywhere (write,
        # execute, read) is rejected rather than parsed.
        scripts = [a for a in args if a != "-n"]
        return "-n" in args and len(scripts) == 1 and not set(scripts[0]) & set("wWer")
    return True


def _safe_reader(words: list) -> bool:
    """True if the command reads stdin only as data.

    Strict allowlist on the whole argv: a reader in _READER_FLAGS with only
    its listed options; `git commit` (no global options) with `-F -` or
    `--file=-`; a _GH_BODY_COMMANDS subcommand with `--body-file -`. Every
    word is a plain word or quoted text whose value is fixed (no `$`,
    backtick or escape). Anything else is not safe.
    """
    argv = _argv(words)
    if not argv:
        return False
    for word in argv:
        if word.value is None or (not word.quoted and not _PLAIN_WORD.fullmatch(word.text)):
            return False
    values = [w.value for w in argv]
    name, args = values[0].rsplit("/", 1)[-1], values[1:]
    if argv[0].quoted:
        return False
    if name == "git":
        return args[:1] == ["commit"] and (
            "--file=-" in args or any(a == "-F" and b == "-" for a, b in zip(args, args[1:]))
        )
    if name == "gh":
        return tuple(args[:2]) in _GH_BODY_COMMANDS and (
            "--body-file=-" in args or any(a == "--body-file" and b == "-" for a, b in zip(args, args[1:]))
        )
    return name in _READER_FLAGS and _reader_args_ok(name, args)


# Commands that read files and never run an argument, with the options they
# may take when a quoted argument is a literal pattern (the protected allow
# table has `grep -rn "foo" modules` and `find . -name "*.py" -not -path ...`).
_GREP_LETTERS = set("ivncEFqrRlhHowx")
_FIND_PREDICATES = frozenset({
    "-name", "-iname", "-path", "-ipath", "-not", "!", "-type", "-maxdepth", "-mindepth", "-print",
    "-o", "-a", "-or", "-and", "-prune", "-size", "-mtime", "-newer", "-empty",
})
_FIND_VALUE_PREDICATES = frozenset({
    "-name", "-iname", "-path", "-ipath", "-type", "-maxdepth", "-mindepth", "-size", "-mtime", "-newer",
})


def _literal_args_ok(argv: list) -> bool:
    """True for grep with read-only flags and find with predicates only (no
    actions such as -exec, -delete or -fprint), quoted words as patterns."""
    name = argv[0].value.rsplit("/", 1)[-1]
    values = [w.value or "" for w in argv[1:]]
    quoted = [w.quoted for w in argv[1:]]
    k = 0
    if name == "grep":
        while k < len(values):
            v = values[k]
            if not quoted[k] and v.startswith("-") and v != "-":
                if v in ("-e", "-A", "-B", "-C") and k + 1 < len(values):
                    k += 2
                    continue
                if not (re.fullmatch(r"-[A-Za-z]+", v) and set(v[1:]) <= _GREP_LETTERS):
                    return False
            k += 1
        return True
    if name == "find":
        while k < len(values):
            v = values[k]
            if not quoted[k] and v.startswith("-"):
                if v not in _FIND_PREDICATES:
                    return False
                k += 2 if v in _FIND_VALUE_PREDICATES else 1
                continue
            k += 1
        return True
    return False


_MESSAGE_OPTS = {
    "git": (("-m", "--message", "--trailer"), ("--message=", "-m", "--trailer=")),
    "gh": (("-t", "--title", "-b", "--body"), ("--title=", "--body=", "-t", "-b")),
}


def _quoted_ok(words: list) -> bool:
    """False when the segment has a quoted argument, unless the command is on
    the allowlist: a data reader under its option rules, `echo`/`printf`
    with no redirection but to a plain file, grep or find taking a quoted
    literal pattern (_literal_args_ok), the message or trailer of
    `git [-C dir] commit`, or the title or body of `gh pr|issue
    create|edit|comment`."""
    if not any(word.quoted for word in words):
        return True
    if _safe_reader(words):
        return True
    argv = _argv(words)
    if not argv or argv[0].quoted or argv[0].value is None:
        return False
    name = argv[0].value.rsplit("/", 1)[-1]
    if name in ("echo", "printf"):
        # Print-only. The protected allow table has `echo "a && b"`. Leading
        # options are read from the unquoted value, quoted or not: echo takes
        # only -n and -e; printf takes only `--` (never -v, which assigns).
        # A word whose value is not fixed is unsafe.
        for word in argv[1:]:
            if word.value is None:
                return False
            if not word.value.startswith("-") or word.value == "-":
                return True
            if name == "printf":
                return word.value == "--"
            if word.value not in ("-n", "-e"):
                return False
        return True
    if name in ("grep", "find") and all(w.value is not None for w in argv):
        return _literal_args_ok(argv)
    values = [w.value for w in argv]
    if name == "git":
        j = 1
        while values[j:j + 1] == ["-C"] and len(argv) > j + 1 and not argv[j + 1].quoted:
            j += 2
        if values[j:j + 1] != ["commit"]:
            return False
    elif name == "gh":
        if tuple(values[1:3]) not in _GH_BODY_COMMANDS:
            return False
    else:
        return False
    opts, prefixes = _MESSAGE_OPTS[name]
    for idx, word in enumerate(argv):
        if not word.quoted:
            continue
        prev = argv[idx - 1]
        if not ((not prev.quoted and prev.value in opts) or word.text.startswith(prefixes)):
            return False
    return True


class _Body(str):
    """Heredoc body text inside a segment; not part of the command line."""


def _merged(ranges: list) -> list:
    out: list = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


class _Lexer:
    def __init__(self, s: str):
        self.s = s
        self.n = len(s)
        self.found: list[tuple[int, int, str]] = []  # (start, end, text)
        # Source ranges read as data (heredoc bodies not lexed as shell,
        # pipe-fed segments); coarse pieces there are never dropped.
        self.opaque: list[tuple[int, int]] = []
        self.ambiguous = False
        self.depth = 0
        self.words: dict[int, list] = {}  # segment start -> its words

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
        self.found.extend((offset + a, offset + b, seg) for a, b, seg in sub.found)
        self.opaque.extend((offset + a, offset + b) for a, b in sub.opaque)
        if sub.ambiguous:
            self.ambiguous = True

    def _heredoc_bodies(self, i: int, heredocs: list, cur: list) -> int:
        """Append each pending heredoc body (through its delimiter) to cur.

        A body fed to a shell is lexed as commands; otherwise an unquoted
        delimiter's body is lexed for substitutions.
        """
        s, n = self.s, self.n
        for delim, strip_tabs, quoted, safe, shell in heredocs:
            if not safe:
                self.ambiguous = True  # this heredoc feeds an unknown reader
            body_start, closed = i, False
            while i < n:
                j = s.find("\n", i)
                end = n if j == -1 else j
                line = s[i:end]
                nxt = n if j == -1 else j + 1
                if (line.lstrip("\t") if strip_tabs else line) == delim:
                    body_end, closed = i, True
                    cur.append(_Body(s[body_start:nxt]))
                    i = nxt
                    break
                i = nxt
            if not closed:
                body_end = n
                cur.append(_Body(s[body_start:n]))
                self.ambiguous = True
            if shell:
                self._sublex(s[body_start:body_end], body_start)
            else:
                self.opaque.append((body_start, body_end))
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
        self._enter()
        try:
            return self._run(i, closer)
        finally:
            self.depth -= 1

    def _run(self, i: int, closer: str | None) -> int:
        s, n = self.s, self.n
        cur: list[str] = []
        start = i
        # [delimiter, strip tabs, quoted, safe reader, shell] per pending
        # heredoc; the last two are set from the segment that owns it.
        heredocs: list[list] = []
        depth = 0  # plain-word parentheses, e.g. arr=(a b)
        # True while the lexer is inside a word: a `#` there is plain text.
        # Only unquoted blanks and operators end a word.
        in_word = False
        # True once cur holds more than blanks; keeps the start check O(1).
        has_text = False
        # True when a pipe feeds the segment being read.
        fed = False

        def _resolve() -> None:
            """Give this segment's heredocs their consumer."""
            pending = [doc for doc in heredocs if doc[3] is None]
            if pending:
                words = _words(cur)
                safe, shell = _safe_reader(words), _consumer(words) == "shell"
                for doc in pending:
                    doc[3], doc[4] = safe, shell

        def flush(at: int) -> None:
            nonlocal start, in_word, has_text, fed
            raw = "".join(cur)
            _resolve()
            text = _clean(raw)
            if text:
                # cur is the source text from `start` on, after leading blanks.
                self.found.append((start, start + len(raw.strip()), text))
                if text.split(None, 1)[0] == "case":
                    self.ambiguous = True  # case bodies are not segmented
                words = _words(cur)
                self.words.setdefault(start, words)
                if _runs_payload(words) or not _quoted_ok(words):
                    self.ambiguous = True  # an argument may run as shell code
                if fed:
                    self.opaque.append(self.found[-1][:2])
                    if not _safe_reader(words):
                        self.ambiguous = True  # a pipe feeds an unknown reader
            cur.clear()
            start = at
            in_word = has_text = fed = False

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
                cur.append(_Quoted(s[i:i + 2]))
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
                quoted = c in "'\"" or s.startswith("$'", i)
                cur.append(_Quoted(s[i:j]) if quoted else s[i:j])
                has_text = True
                i = j
                continue
            if c == "(":
                header = (
                    not at_command_start()
                    and len(cur) <= _HEADER_CHUNKS
                    and _BODY_HEADER.fullmatch("".join(cur))
                )
                if at_command_start() or header:
                    # A subshell, or a function's `( ... )` body.
                    flush(i)
                    i = self.run(i + 1, ")")
                    start = i
                    continue
                if not (len(cur) <= _HEADER_CHUNKS and _ARRAY_ASSIGNMENT.fullmatch("".join(cur).strip())):
                    # Only `name=(` at command start (an array) is certain;
                    # globs, qualifiers and other words are ambiguous.
                    self.ambiguous = True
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
                    heredocs.append([delim, s.startswith("<<-", i), quoted, None, None])
                    cur.append(s[i:end])
                    has_text = True
                    in_word = True
                    i = end
                    continue
            if c == "\n":
                if heredocs:
                    cur.append(c)
                    _resolve()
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
                    has_text = True
                    i += 1
                    continue
                flush(i)
                fed = c == "|" and not s.startswith("||", i)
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
