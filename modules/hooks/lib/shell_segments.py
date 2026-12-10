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
Fail closed on payloads: a quoted argument holding a shell metacharacter
(`;|&$`, a backtick, `<>()` or a newline) makes the command ambiguous unless
the command is an allowlisted reader, `echo` or `printf`, or the argument is
the message of `git [-C dir] commit` or the title or body of `gh pr|issue`. As a second
layer, a known payload runner (eval, trap, watch, xargs, ssh, su, a shell
with -c, find -exec, an interpreter's -c or -e, `git -c alias.x=!`) or a
wrapper option the lexer does not know is ambiguous too.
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


@functools.lru_cache(maxsize=256)
def _lex(command: str) -> tuple:
    """((start, end, text) per segment, ambiguous, capped, opaque ranges)."""
    if len(command) > MAX_LENGTH:
        return (), True, True, ()
    lexer = _Lexer(command)
    try:
        lexer.run(0, None)
    except _Capped:
        return (), True, True, ()
    found = sorted(dict.fromkeys(lexer.found), key=lambda item: item[0])
    return tuple(found), lexer.ambiguous, False, tuple(_merged(lexer.opaque))


def segment_command(command: str) -> tuple[list[str], bool]:
    items, ambiguous, _, _ = _lex(command or "")
    return [text for _, _, text in items], ambiguous


def split_segments(command: str) -> list[str]:
    return segment_command(command)[0]


def coarse_segments(command: str) -> list[str]:
    return [text for _, _, text in _coarse_spans(command or "")]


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
    pieces = _coarse_spans(command)
    if ambiguous:
        # The lexer's reading cannot be trusted: every coarse piece counts.
        return list(dict.fromkeys(segments + [t for _, _, t in pieces])), [], True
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


def _unquote(word: str) -> str:
    return word.replace("\\", "").replace("'", "").replace('"', "")


def _consumer(raw: str) -> str:
    """What the command in `raw` is: "shell", "unknown" or "other".

    Skips assignments and wrappers (`env`, `sudo -u x`, `xargs`, ...),
    unquotes the name and takes its basename. A name the lexer cannot know
    statically (`$SH`, a substitution) is "unknown".
    """
    words = _clean(raw).split()
    i, wrapped = 0, False
    while i < len(words):
        word = words[i]
        if _ASSIGNMENT_RE.match(word):
            i += 1
        elif _unquote(word).rsplit("/", 1)[-1] in _WRAPPERS:
            i, wrapped = i + 1, True
        elif wrapped and word.startswith("-"):
            i += 2 if word in _WRAPPER_VALUE_OPTS else 1
        elif wrapped and _DURATION_RE.match(word):
            i += 1
        else:
            break
    if i >= len(words):
        return "other"
    name = re.split(r"[<>|;&]", words[i], maxsplit=1)[0]
    if "$" in name or "`" in name:
        return "unknown"
    name = _unquote(name)
    if not name:
        return "unknown"
    return "shell" if name.rsplit("/", 1)[-1] in _SHELLS else "other"


# Commands that run one of their own arguments as shell code. This list is a
# second layer: the quoted-metacharacter rule (_quoted_meta_ok) is the first.
_PAYLOAD_RUNNERS = frozenset({"eval", "trap", "watch", "xargs", "parallel", "ssh", "su"})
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
_GIT_ALIAS_BANG = re.compile(r"alias\.[^=]*=\s*!")


def _code_family(name: str) -> str:
    m = _CODE_FAMILIES.fullmatch(name)
    return (m.group(1) or m.group(0)) if m else ""


def _runs_payload(raw: str) -> bool:
    """True if the command in `raw` runs one of its arguments as shell code,
    or its wrapper options cannot be read: eval, trap, watch, xargs,
    parallel, ssh, su, a shell with -c, find -exec, an interpreter's -c/-e
    (or --eval=, --print=, --command=), `git -c alias.x=!...`, sudo/doas with
    a shell or login option, also behind wrappers. A wrapper option outside
    _WRAPPER_OPTS and a command name the lexer cannot know both count."""
    words = [_unquote(w) for w in _clean(raw).split()]
    i, wrapper = 0, ""
    while i < len(words):
        word = words[i]
        if not wrapper and _ASSIGNMENT_RE.match(word):
            i += 1
            continue
        name = word.rsplit("/", 1)[-1]
        if "$" in word or "`" in word:
            return True
        if wrapper and word.startswith("-"):
            flags, values, attached = _WRAPPER_OPTS[wrapper]
            if word == "--":
                i += 1
            elif wrapper in ("sudo", "doas") and (word in ("--shell", "--login") or (
                    not word.startswith("--") and set(word[1:]) & set("si"))):
                return True  # sudo -s/-i in any cluster: run a shell
            elif wrapper == "env" and (word.startswith("-S") or word.startswith("--split-string")):
                return True
            elif word in flags or re.fullmatch(attached, word):
                i += 1
            elif word in values:
                i += 2
            elif wrapper in ("sudo", "doas") and not word.startswith("--") and len(word) > 2 and (
                    set(word[1:-1]) <= _SUDO_FLAG_LETTERS and (
                        word[-1] in _SUDO_FLAG_LETTERS or word[-1] in _SUDO_VALUE_LETTERS)):
                i += 2 if word[-1] in _SUDO_VALUE_LETTERS else 1
            else:
                return True  # an option the lexer does not know
            continue
        if wrapper and (_ASSIGNMENT_RE.match(word) or (wrapper == "timeout" and _DURATION_RE.match(word))):
            i += 1
            continue
        if name in _PAYLOAD_RUNNERS:
            return True
        if name in _WRAPPER_OPTS:
            if name == "command" and words[i + 1:i + 2] and words[i + 1] in ("-v", "-V"):
                return False  # a lookup, runs nothing
            i, wrapper = i + 1, name
            continue
        rest = words[i + 1:]
        if name in _SHELLS:
            return any(w.startswith("-") and not w.startswith("--") and "c" in w[1:] for w in rest)
        if name == "find":
            return any(w in _FIND_EXEC for w in rest)
        if name == "git":
            return any(
                (w == "-c" and _GIT_ALIAS_BANG.match(nxt)) or (w.startswith("-c") and _GIT_ALIAS_BANG.match(w[2:]))
                for w, nxt in zip(rest, rest[1:] + [""])
            )
        family = _code_family(name)
        if family:
            letters = set(_CODE_LETTERS[family])
            return any(
                w.startswith(_CODE_LONG)
                or (w.startswith("-") and not w.startswith("--") and set(w[1:]) & letters)
                for w in rest
            )
        return False
    return False


# Characters that make a quoted argument look like shell code.
_QUOTED_META = frozenset(";|&$`<>()\n")


def _quoted_words(text: str) -> list[tuple[str, bool]] | None:
    """(value, quoted part holds a metacharacter) per word of `text`, or None
    for an unterminated quote. Quotes are removed from the value."""
    words: list[tuple[str, bool]] = []
    value: list[str] = []
    meta = in_word = False
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\n":
            if in_word:
                words.append(("".join(value), meta))
                value, meta, in_word = [], False, False
            i += 1
            continue
        in_word = True
        if c == "\\":
            value.append(text[i + 1:i + 2])
            i += 2
        elif c == "'" or (c == "$" and text[i + 1:i + 2] == "'"):
            start = i + (2 if c == "$" else 1)
            end = text.find("'", start)
            while c == "$" and end != -1 and text[end - 1] == "\\":
                end = text.find("'", end + 1)
            if end == -1:
                return None
            body = text[start:end]
            meta = meta or bool(_QUOTED_META.intersection(body))
            value.append(body)
            i = end + 1
        elif c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            if j >= n:
                return None
            body = text[i + 1:j]
            meta = meta or bool(_QUOTED_META.intersection(body))
            value.append(body)
            i = j + 1
        else:
            value.append(c)
            i += 1
    if in_word:
        words.append(("".join(value), meta))
    return words


_MESSAGE_OPTS = {
    "git": (("-m", "--message"), ("--message=", "-m")),
    "gh": (("-t", "--title", "-b", "--body"), ("--title=", "--body=")),
}


def _quoted_meta_ok(raw: str) -> bool:
    """False when a quoted argument holds a shell metacharacter, unless the
    command is an allowlisted reader, prints its arguments (`echo`,
    `printf`), or the argument is the message of `git [-C dir] commit` or the
    title or body of `gh pr|issue ...`."""
    words = _quoted_words(_clean(raw))
    if words is None:
        return False
    if not any(meta for _, meta in words):
        return True
    if _safe_reader(raw):
        return True
    k = 0
    while k < len(words) and _ASSIGNMENT_RE.match(words[k][0]) and not words[k][1]:
        k += 1
    argv = [v for v, _ in words[k:]]
    metas = [m for _, m in words[k:]]
    if not argv:
        return False
    name = argv[0].rsplit("/", 1)[-1]
    if name in ("echo", "printf"):
        # Print-only: the protected allow table has `echo "a && b"`. Options
        # are limited so nothing assigns or runs (no printf -v).
        allowed = {"echo": re.compile(r"-[neE]+"), "printf": re.compile(r"--")}[name]
        return all(not v.startswith("-") or allowed.fullmatch(v) for v in argv[1:2])
    if name == "git":
        j = 1
        while argv[j:j + 1] == ["-C"] and not metas[j + 1:j + 2] == [True]:
            j += 2
        if argv[j:j + 1] != ["commit"]:
            return False
    elif name == "gh":
        if argv[1:2] not in (["pr"], ["issue"]):
            return False
    else:
        return False
    opts, prefixes = _MESSAGE_OPTS[name]
    for idx, meta in enumerate(metas):
        if meta and not (argv[idx - 1] in opts or argv[idx].startswith(prefixes)):
            return False
    return True


# A reader-segment word: safe characters, single-quoted text, or
# double-quoted text with no `$`, backtick, backslash or `!`.
_SAFE_WORD = re.compile(r"""(?:[A-Za-z0-9_./=:@%+,-]|'[^']*'|"[^"$`\\!]*")+""")
_READER_TOKEN = re.compile(r"""\s+|(?P<op>\d*(?:<<-?|>>|>\||<|>))|(?P<word>""" + _SAFE_WORD.pattern + ")")


def _reader_argv(raw: str) -> list[str] | None:
    """The argv of the command in `raw`, or None if anything about it is in
    doubt: a word outside _SAFE_WORD (`$`, globs, braces, `~`, substitutions),
    an operator, or a redirection to anything but a plain file. Heredoc
    operators and their delimiters are skipped."""
    text = _clean(raw)
    tokens: list[tuple[str, str]] = []
    i = 0
    while i < len(text):
        m = _READER_TOKEN.match(text, i)
        if not m:
            return None
        if m.group("op"):
            tokens.append(("op", m.group("op").lstrip("0123456789")))
        elif m.group("word"):
            tokens.append(("word", re.sub(r"""'([^']*)'|"([^"]*)\"""", lambda q: q.group(1) or q.group(2) or "", m.group("word"))))
        i = m.end()
    argv: list[str] = []
    k = 0
    while k < len(tokens):
        kind, tok = tokens[k]
        if kind == "op":
            if k + 1 >= len(tokens) or tokens[k + 1][0] != "word" or tok == "<":
                return None  # `<` would replace the heredoc or pipe as stdin
            k += 2
            continue
        argv.append(tok)
        k += 1
    while argv and _ASSIGNMENT_RE.match(argv[0]):
        argv.pop(0)
    return argv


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


def _safe_reader(raw: str) -> bool:
    """True if the command in `raw` reads stdin only as data.

    Strict allowlist on the whole argv: a reader in _READER_FLAGS with only
    its listed options; `git commit` (no global options) with `-F -` or
    `--file=-`; a _GH_BODY_COMMANDS subcommand with `--body-file -`. Every
    word must pass _SAFE_WORD. Anything else is not safe.
    """
    argv = _reader_argv(raw)
    if not argv:
        return False
    name, args = argv[0].rsplit("/", 1)[-1], argv[1:]
    if name == "git":
        return argv[1:2] == ["commit"] and (
            "--file=-" in args or any(a == "-F" and b == "-" for a, b in zip(args, args[1:]))
        )
    if name == "gh":
        return tuple(args[:2]) in _GH_BODY_COMMANDS and (
            "--body-file=-" in args or any(a == "--body-file" and b == "-" for a, b in zip(args, args[1:]))
        )
    return name in _READER_FLAGS and _reader_args_ok(name, args)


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

        def _resolve(raw: str) -> None:
            """Give this segment's heredocs their consumer."""
            pending = [doc for doc in heredocs if doc[3] is None]
            if pending:
                safe, shell = _safe_reader(raw), _consumer(raw) == "shell"
                for doc in pending:
                    doc[3], doc[4] = safe, shell

        def flush(at: int) -> None:
            nonlocal start, in_word, has_text, fed
            raw = "".join(cur)
            _resolve(raw)
            text = _clean(raw)
            if text:
                # cur is the source text from `start` on, after leading blanks.
                self.found.append((start, start + len(raw.strip()), text))
                if text.split(None, 1)[0] == "case":
                    self.ambiguous = True  # case bodies are not segmented
                line = "".join(piece for piece in cur if not isinstance(piece, _Body))
                if _runs_payload(line) or not _quoted_meta_ok(line):
                    self.ambiguous = True  # an argument may run as shell code
                if fed:
                    self.opaque.append(self.found[-1][:2])
                    if not _safe_reader(raw):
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
                    _resolve("".join(cur))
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
