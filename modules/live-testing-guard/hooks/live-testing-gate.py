#!/usr/bin/env python3
"""PreToolUse:Bash hook: live testing runs only on the runner machine.

Denies (exit 2, which survives bypass mode) a command on the deny table unless
this machine's UUID equals `runner_uuid` in ~/.claude/live-testing.json.

Deny table:
  open -a | -b, open of a .app bundle
  xcrun simctl launch | boot | io | openurl
  osascript with keystroke, click or activate
  cliclick
  killall or pkill of a GUI app

States of the config file:
  missing            the gate is off (ccgm-doctor warns)
  unreadable/invalid every deny-table command is denied (fail closed)
  valid              deny unless the machine UUID equals runner_uuid

Every segment of a chained command is judged (shared splitter, hooks module).
Wrappers (env, command, exec, nohup, sudo, timeout) and absolute paths count
as the bare program name. When the lexer cannot read the command, or a
segment, and the raw text mentions a deny-table program, the command is
denied. The machine UUID comes from `ccgm-machine-id`; the provider is a
parameter of decide() so tests never read the real machine.

osascript is denied off the runner unless every argument is `-e SCRIPT` and
each script fully matches OSASCRIPT_ALLOWED (`return` with a literal, or
`display notification` with literal strings). A script from a file or stdin,
and any `-l`, `-s` or `-i`, is denied.

Config self-protection narrows what an agent does by accident; it is not a
sandbox. A segment is denied when any argument resolves to live-testing.json
(symlinks, `..`, `~`, `$HOME` and matching globs included) or to a directory
above it, up to the home directory, unless the program is in READ_ONLY and the
command has no pipe. A redirection to the config is always denied. A segment
that mentions `.claude` and has an unresolvable argument (`$`, a backtick, an
unquoted glob) is denied. A `cd` or `pushd` whose target cannot be resolved
makes the directory unknown, and every later segment that is not read-only is
denied. An interpreter, shell, `xargs`, `parallel`, `eval` or `source` that is
fed by a pipe or a redirection, in a command that mentions `.claude` or
`live-testing`, is denied. When an earlier segment sets a variable or makes a
link, a later path-changing program with an unresolvable argument is denied.
`ccgm-machine-id --write-runner` is denied. An unreadable segment that
mentions live-testing.json is denied. The bring-up runs `--write-runner`
outside a Claude Bash call.

Ceiling: this gate stops accidental live testing. It is not a sandbox.
Bash parsing cannot fully stop an agent from deleting its own config (a file
name built at run time, a program that reads a script from elsewhere), and
writes through the Edit and Write tools are not covered. A GUI app whose
process name starts with a lowercase letter and is not in GUI_LOWER passes the
deny table. Widen the tables when a real case slips through.
"""
from __future__ import annotations

import fnmatch
import glob
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.expanduser("~/.claude/lib"))
sys.path.append(str(Path(__file__).resolve().parents[2] / "hooks" / "lib"))
try:
    from shell_segments import command_words, policy_segments, segment_words

    LEXER = True
except ImportError:  # plugin install without the hooks module
    LEXER = False

CONFIG = Path("~/.claude/live-testing.json")
SIMCTL = frozenset({"launch", "boot", "io", "openurl"})
GUI_LOWER = frozenset({
    "chrome", "firefox", "safari", "slack", "finder", "dock", "simulator", "xcode",
    "arc", "discord", "zoom", "spotify", "electron",
})
KILL_VALUE_OPTS = frozenset({"-s", "-u", "-U", "-g", "-G", "-P", "-t", "-F"})
_LIT = r'(?:-?\d+(?:\.\d+)?|"[^"\\$`\n]*")'
_STR = r'"[^"\\$`\n]*"'
OSASCRIPT_ALLOWED = re.compile(
    rf"return\s+{_LIT}|display notification {_STR}(?: with title {_STR})?(?: subtitle {_STR})?")
CONFIG_NAME = "live-testing.json"
CONFIG_MENTION = re.compile(r"live-testing\.json")
MUT_ALL = frozenset({
    "rm", "rmdir", "unlink", "mv", "tee", "truncate", "chmod", "chown", "chgrp", "chflags", "ln",
    "touch", "shred", "sponge", "patch", "ed", "ex", "vi", "vim", "nano", "emacs", "xattr",
})
MUT_DEST = frozenset({"cp", "install", "rsync", "ditto"})
READ_ONLY = frozenset({"cat", "head", "tail", "wc", "stat", "ls", "file", "test", "["})
# Programs that run what they are given. Fed by a pipe or a redirection, or by
# nature for the last five, they can act on the config out of the hook's sight.
RUNNERS = re.compile(r"(python|perl|ruby|php|node|nodejs|awk|gawk|sh|bash|zsh|dash|ksh|env)[0-9.]*")
PAYLOAD_RUNNERS = frozenset({"xargs", "parallel", "eval", "source", "."})
AREA = re.compile(r"\.claude|live-testing")
PIPE = re.compile(r"(?<!\|)\|(?!\|)")
SETTERS = frozenset({"export", "declare", "typeset", "readonly", "local", "for", "select", "read",
                     "mapfile", "readarray", "alias"})
REDIRECT = re.compile(r"^(?:\d*|&)(?:>>|>\||>)(.*)$", re.S)
OPEN_FLAG = re.compile(r"-[A-Za-z]*[ab][A-Za-z]*")

# Raw-text reading, used only where the lexer cannot read the command.
MENTIONS = (
    re.compile(r"\bopen\b[^\n;&|]*?(?:\s-[A-Za-z]*[ab](?!\w)|\.app\b)"),
    re.compile(r"\bsimctl\b[^\n;&|]*\b(?:launch|boot|io|openurl)\b"),
    re.compile(r"\bcliclick\b"),
    re.compile(r"\bosascript\b"),
)


def _gui_target(arg: str) -> bool:
    if "$" in arg or ".app" in arg:
        return True
    name = arg.rsplit("/", 1)[-1]
    return name[:1].isupper() or name.lower() in GUI_LOWER


def _kill_targets(args: list[str]) -> list[str]:
    out, skip = [], False
    for arg in args:
        if skip:
            skip = False
        elif arg in KILL_VALUE_OPTS:
            skip = True
        elif not arg.startswith("-"):
            out.append(arg)
    return out


OSASCRIPT_INLINE = re.compile(r"\bosascript((?:\s+(?:-[ls]\s+\S+|-e\s+(?:'[^']*'|\"(?:[^\"\\]|\\.)*\")))+)")


def _plain_inline_osascript(command: str) -> str:
    """The command with each `osascript -e '...'` run replaced by `osascript X`.
    The lexer calls every -e script a payload and reports ambiguity;
    this tells that case from a command it truly cannot read."""
    return OSASCRIPT_INLINE.sub("osascript X", command)


def _mentions(text: str, osascript: bool = True) -> bool:
    if any(rx.search(text) for rx in MENTIONS if osascript or "osascript" not in rx.pattern):
        return True
    for found in re.finditer(r"\b(?:killall|pkill)\b", text):
        if any(_gui_target(t) for t in _kill_targets(re.findall(r"[^\s'\"]+", text[found.end():]))):
            return True
    return False


def _argv_hit(argv: list[str], segment: str) -> bool:
    name, args = argv[0].rsplit("/", 1)[-1], argv[1:]
    if name == "open":
        return any(OPEN_FLAG.fullmatch(a) or a.rstrip("/").endswith(".app") for a in args)
    if name == "simctl":
        return bool(SIMCTL & set(args))
    if name == "xcrun":  # also `xcrun -r simctl` and `xcrun --run simctl`
        return "simctl" in args and bool(SIMCTL & set(args[args.index("simctl") + 1:]))
    if name == "osascript":
        return _osascript_hit(args)
    if name == "cliclick":
        return True
    if name in ("killall", "pkill"):
        return any(_gui_target(t) for t in _kill_targets(args))
    return "$" in name and _mentions(segment)  # program name only known at run time


def _osascript_hit(args: list[str]) -> bool:
    """True unless every argument is `-e SCRIPT` and each script fully matches
    OSASCRIPT_ALLOWED (a literal `return`, or `display notification`)."""
    if not args or len(args) % 2 or any(a != "-e" for a in args[::2]):
        return True  # a file, stdin, -l, -s, -i or any option the allowlist does not cover
    return not all(OSASCRIPT_ALLOWED.fullmatch(script) for script in args[1::2])


def _segment_hit(segment: str) -> bool:
    words = segment_words(segment)
    if words is None:  # past a lexer cap
        return _mentions(segment)
    values = ["$" if w.value is None else w.value for w in words]
    normal = command_words(values)
    if normal is None:  # the front of the segment cannot be read
        return _mentions(segment)
    return bool(normal[1]) and _argv_hit(normal[1], segment)


def table_hit(command: str) -> bool:
    if not LEXER:
        return _mentions(command)
    segments, coarse_only, ambiguous = policy_segments(command)
    if ambiguous:
        # Quoted `osascript -e` scripts alone make the lexer report ambiguity.
        # Judge those by their words; any other ambiguity plus a mention denies.
        plain = not policy_segments(_plain_inline_osascript(command))[2]
        if _mentions(command, osascript=not plain):
            return True
    return any(_segment_hit(s) for s in segments + coarse_only)


def _strip(text: str) -> str:
    return re.sub(r"[\"'\\]", "", text)


def _expand(value: str) -> str:
    home = os.path.expanduser("~")
    value = re.sub(r"^~(?=/|$)", lambda _: home, value)
    return value.replace("${HOME}", home).replace("$HOME", home)


def _unresolvable(value: str, text: str, quoted: bool) -> bool:
    """A word the hook cannot turn into one fixed path: a variable other than
    HOME, a substitution, or an unquoted glob."""
    if value == "$" or re.search(r"\$(?!HOME\b|\{HOME\})|`", text) or re.search(r"\$(?!HOME\b|\{HOME\})|`", value):
        return True
    return not quoted and bool(re.search(r"[*?\[]", value))


def _resolves_to(cand: str, config: Path, cwd: str) -> bool:
    """True when the word is the config, a symlink to it, a glob that matches
    it, or a directory that holds it (up to the home directory)."""
    if not cand or cand == "$":
        return False
    real = os.path.realpath(config)
    parent = os.path.dirname(real)
    home = os.path.realpath(os.path.expanduser("~"))
    floor = home if real.startswith(home + os.sep) else parent
    base = cand.rstrip("/").rsplit("/", 1)[-1]
    if base == CONFIG_NAME:
        return True
    if re.search(r"[*?\[]", base) and len(re.sub(r"[*?\[\]]", "", base)) >= 4 and fnmatch.fnmatch(CONFIG_NAME, base):
        return True
    path = os.path.join(cwd, _expand(cand))
    for p in (glob.glob(path) if re.search(r"[*?\[]", path) else [path]):
        got = os.path.realpath(p)
        if got == real or (real.startswith(got.rstrip(os.sep) + os.sep) and len(got) >= len(floor)):
            return True
    return False


def _config_mention(text: str) -> bool:
    return bool(CONFIG_MENTION.search(text)) or ("--write-runner" in text and "ccgm-machine-id" in text)


def _links(name: str, args: list[str]) -> bool:
    if name == "ln":
        return True
    return name == "cp" and any(re.fullmatch(r"-[A-Za-z]*[sl][A-Za-z]*|--symbolic-link|--link", a) for a in args)


def _changes_paths(name: str, args: list[str]) -> bool:
    return (name in MUT_ALL or name in MUT_DEST or name == "dd"
            or (name in ("sed", "perl") and any(re.fullmatch(r"-[A-Za-z]*i.*|--in-place.*", a) for a in args)))


def _fed(command: str, segment: str, first: str, name: str) -> bool:
    """True when the segment runs what it is fed: a payload runner, or an
    interpreter or shell that is a pipe target or reads a redirection."""
    names = {first.rsplit("/", 1)[-1], name}
    if names & PAYLOAD_RUNNERS:
        return True
    if not any(RUNNERS.fullmatch(n) for n in names):
        return False
    before = command[:max(command.find(segment), 0)].rstrip()
    return (before.endswith("|") and not before.endswith("||")) or bool(re.search(r"<<|<(?!\()", segment))


class _Walk:
    """State carried along the segments of one command."""

    def __init__(self, config: Path, cwd: str, command: str) -> None:
        self.config, self.cwd, self.command = config, cwd, command
        self.piped = bool(PIPE.search(command))  # no read-only exemption in a pipeline
        self.area = bool(AREA.search(command))
        self.indirection = False  # a link or a variable was set earlier
        self.cwd_unknown = False


def _self_protect_segment(segment: str, walk: _Walk) -> bool:
    config, cwd = walk.config, walk.cwd
    words = segment_words(segment)
    if words is None:  # past a lexer cap
        return _config_mention(segment)
    values = ["$" if w.value is None else w.value for w in words]
    texts = [_strip(w.text) for w in words]
    normal = command_words(values)
    if normal is None:  # the front of the segment cannot be read
        return _config_mention(segment)
    assignments, argv = normal
    if "--write-runner" in values and any(v.rsplit("/", 1)[-1] == "ccgm-machine-id" for v in values):
        return True
    for k, word in enumerate(words):  # a redirection target is always a write
        match = REDIRECT.match(values[k]) if not word.quoted else None
        if match:
            j = k if match.group(1) else k + 1
            rest = match.group(1) or (values[k + 1] if k + 1 < len(values) else "")
            text = _strip(match.group(1)) if match.group(1) else (texts[k + 1] if k + 1 < len(texts) else "")
            quoted = words[j].quoted if j < len(words) else False
            if _resolves_to(rest, config, cwd) or _resolves_to(text, config, cwd):
                return True
            if ".claude" in segment and _unresolvable(rest, text, quoted):
                return True
    if not argv:
        walk.indirection = walk.indirection or bool(assignments)
        return False
    base = len(values) - len(argv)
    name = argv[0].rsplit("/", 1)[-1]
    args = argv[1:]
    items = [(v, texts[base + 1 + i], words[base + 1 + i].quoted) for i, v in enumerate(args)]
    # cwd tracking: `cd X` moves the directory later segments resolve against.
    if name in ("cd", "pushd"):
        target = next(((v, t, q) for v, t, q in items if v == "-" or not v.startswith("-")), None)
        if target is None:
            walk.cwd = os.path.expanduser("~")
        elif _unresolvable(*target) or target[0] == "-":
            walk.cwd_unknown = True
        else:
            walk.cwd = os.path.realpath(os.path.join(cwd, _expand(target[0])))
        return False
    setter = bool(assignments) or name in SETTERS or _links(name, args)
    if name in READ_ONLY and not walk.piped:
        walk.indirection = walk.indirection or setter
        return False
    if walk.cwd_unknown or (walk.area and _fed(walk.command, segment, values[0], name)):
        return True
    mention = _config_mention(segment)
    sensitive = (".claude" in segment
                 or os.path.realpath(walk.cwd) == os.path.dirname(os.path.realpath(config)))
    hit = mention
    changes = _changes_paths(name, args)
    for v, t, q in items:
        cands = [v, t] + [x.split("=", 1)[1] for x in (v, t) if "=" in x and not x.startswith("-")]
        if any(_resolves_to(c, config, walk.cwd) for c in cands):
            hit = True
        unresolved = _unresolvable(v, t, q)
        if unresolved and sensitive:
            hit = True
        if unresolved and changes and walk.indirection:  # a link or variable may point at the config
            hit = True
    walk.indirection = walk.indirection or setter
    return hit


def self_protect_hit(command: str, config: Path, cwd: str) -> bool:
    if not LEXER:
        return _config_mention(command)
    segments, coarse_only, ambiguous = policy_segments(command)
    if ambiguous and _config_mention(command):
        return True
    walk = _Walk(config, cwd, command)
    return any([_self_protect_segment(s, walk) for s in segments + coarse_only])


def load_runner(path: Path) -> tuple[str, str | None]:
    """("off", None) with no file, ("bad", None) when unusable, else ("on", uuid)."""
    try:
        text = path.read_text()
    except FileNotFoundError:
        return "off", None
    except OSError:
        return "bad", None
    try:
        runner = json.loads(text).get("runner_uuid")
    except (ValueError, AttributeError):
        return "bad", None
    if isinstance(runner, str) and runner.strip():
        return "on", runner
    return "bad", None


def _norm(uuid: str) -> str:
    return uuid.replace("-", "").strip().lower()


def machine_uuid() -> str:
    for cli in (Path.home() / ".claude" / "bin" / "ccgm-machine-id",
                Path(__file__).resolve().parents[1] / "bin" / "ccgm-machine-id"):
        if cli.is_file():
            done = subprocess.run([sys.executable, str(cli)], capture_output=True, text=True,
                                  check=True, timeout=15)
            return done.stdout.strip()
    raise FileNotFoundError("ccgm-machine-id is not installed")


def decide(command: str, *, uuid_provider=machine_uuid, config_path: Path | None = None,
           cwd: str | None = None) -> str | None:
    """A denial reason, or None to allow."""
    if not command:
        return None
    path = config_path or CONFIG.expanduser()
    if self_protect_hit(command, path, cwd or os.getcwd()):
        return (f"live-testing gate: this command changes {path} or runs `ccgm-machine-id --write-runner`. "
                "An agent must not edit the gate. Ask the operator to do it in their own terminal.")
    if not table_hit(command):
        return None
    state, runner = load_runner(path)
    if state == "off":
        return None
    if state == "bad":
        return (f"live-testing gate: {path} cannot be read or has no runner_uuid, so this "
                "live-testing command is denied. Ask the operator to rewrite it with "
                "`ccgm-machine-id --write-runner <uuid>` in their own terminal.")
    try:
        here = uuid_provider()
    except Exception:  # any failure to read the UUID fails closed
        here = None
    if here and _norm(here) == _norm(runner):
        return None
    return ("live-testing gate: this command launches an app, drives input or changes focus, "
            "and this machine is not the runner. Run it on the runner; the dev machine's "
            "focus and input belong to the operator (rule: live-testing-guard). "
            "If no runner is reachable, stop and ask.")


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(data, dict) or data.get("tool_name") != "Bash":
        return 0
    tool_input = data.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    cwd = data.get("cwd") if isinstance(data.get("cwd"), str) else None
    reason = decide(command, cwd=cwd) if isinstance(command, str) else None
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
