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

osascript is denied off the runner unless the script is passed inline with
`-e` and holds none of OSASCRIPT_WORDS. A script from a file or stdin is denied.

Self-disable guard: a Bash command that writes, moves, deletes, truncates or
chmods live-testing.json (by any path that resolves to it, a symlink to it, a
glob that matches it, or a directory that holds it), and any command that runs
`ccgm-machine-id --write-runner`, is denied on every machine, whether or not
the config exists. An unreadable segment that mentions live-testing.json is
denied. The bring-up runs `--write-runner` outside a Claude Bash call.
Writes through the Edit or Write tools are out of scope for this hook.

Ceiling: a GUI app whose process name starts with a lowercase letter and is
not in GUI_LOWER passes the gate. A glob or relative name reached after a
`cd` is caught only by its name (four or more literal characters) or when
the command mentions `.claude`. A file name assembled at run time passes.
Widen the table when a real case slips through.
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
OSASCRIPT_WORDS = ("tell application", "system events", "keystroke", "key code", "key down", "click",
                   "activate", "launch", "reopen", "open", "frontmost", "run")
CONFIG_NAME = "live-testing.json"
CONFIG_MENTION = re.compile(r"live-testing\.json")
MUT_ALL = frozenset({
    "rm", "rmdir", "unlink", "mv", "tee", "truncate", "chmod", "chown", "chgrp", "chflags", "ln",
    "touch", "shred", "sponge", "patch", "ed", "ex", "vi", "vim", "nano", "emacs", "xattr",
})
MUT_DEST = frozenset({"cp", "install", "rsync", "ditto"})  # only the destination changes
MUT_ANCESTOR = frozenset({"rm", "rmdir", "mv", "chmod", "chown", "chgrp", "chflags", "shred"})
INTERPRETERS = re.compile(r"(python|perl|ruby|php|node|nodejs|awk|gawk|sh|bash|zsh|dash|ksh|xargs|eval)[0-9.]*")
FIND_ACTIONS = frozenset({"-delete", "-exec", "-execdir", "-ok", "-okdir"})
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
    """True unless the script is inline (`-e`) and holds none of OSASCRIPT_WORDS."""
    scripts, i = [], 0
    while i < len(args):
        if args[i] == "-e" and i + 1 < len(args):
            scripts.append(args[i + 1])
            i += 2
        elif args[i] in ("-l", "-s") and i + 1 < len(args):
            i += 2
        else:
            return True  # a file, stdin, -i or an option this gate does not know
    joined = " ".join(scripts).lower()
    return not scripts or "$" in joined or any(w in joined for w in OSASCRIPT_WORDS)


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


def _names_config(candidates: list[str], config: Path, cwd: str, ancestor: bool) -> bool:
    """True when a word names the config: by file name, by a glob with four or
    more literal characters that matches the name, or by a path that resolves
    to it (symlinks, `..` and `~` included), or to a directory that holds it."""
    real = os.path.realpath(config)
    for cand in candidates:
        if not cand or cand == "$":
            continue
        base = cand.rstrip("/").rsplit("/", 1)[-1]
        if base == CONFIG_NAME:
            return True
        globby = re.search(r"[*?\[]", base)
        if globby and len(re.sub(r"[*?\[\]]", "", base)) >= 4 and fnmatch.fnmatch(CONFIG_NAME, base):
            return True
        path = os.path.join(cwd, _expand(cand))
        paths = glob.glob(path) if re.search(r"[*?\[]", path) else [path]
        for p in paths:
            got = os.path.realpath(p)
            if got == real or (ancestor and real.startswith(got.rstrip(os.sep) + os.sep)):
                return True
    return False


def _config_mention(text: str) -> bool:
    return bool(CONFIG_MENTION.search(text)) or ("--write-runner" in text and "ccgm-machine-id" in text)


def _self_disable_segment(segment: str, config: Path, cwd: str, claude_text: bool) -> bool:
    words = segment_words(segment)
    if words is None:  # past a lexer cap
        return _config_mention(segment)
    values = ["$" if w.value is None else w.value for w in words]
    texts = [_strip(w.text) for w in words]
    normal = command_words(values)
    if normal is None:  # the front of the segment cannot be read
        return _config_mention(segment)
    if "--write-runner" in values and any(v.rsplit("/", 1)[-1] == "ccgm-machine-id" for v in values):
        return True
    for k, word in enumerate(words):  # redirection to the config
        match = REDIRECT.match(values[k]) if not word.quoted else None
        if match:
            target = match.group(1) or (values[k + 1] if k + 1 < len(values) else "")
            tail = texts[k + 1] if not match.group(1) and k + 1 < len(texts) else match.group(1)
            if _names_config([target, tail], config, cwd, False):
                return True
    argv = normal[1]
    if not argv:
        return False
    base = len(values) - len(argv)
    name = argv[0].rsplit("/", 1)[-1]
    args = list(zip(argv[1:], texts[base + 1:]))
    pairs = [(v, t) for v, t in args if not v.startswith("-")]
    mention = _config_mention(segment)
    if name in MUT_ALL:
        if mention or any(_names_config([v, t], config, cwd, name in MUT_ANCESTOR) for v, t in pairs):
            return True
        return claude_text and any(re.search(r"[*?\[]", v) for v, _ in pairs)
    if name in MUT_DEST:
        return bool(pairs) and _names_config(list(pairs[-1]), config, cwd, False)
    if name == "dd":
        return any(v.startswith("of=") and _names_config([v[3:], t[3:]], config, cwd, False) for v, t in args)
    if name in ("sed", "perl") and any(re.fullmatch(r"-[A-Za-z]*i.*|--in-place.*", v) for v, _ in args):
        return mention or any(_names_config([v, t], config, cwd, False) for v, t in pairs)
    if name == "find" and FIND_ACTIONS & set(argv):
        return mention or any(_names_config([v, t], config, cwd, True) for v, t in pairs)
    if INTERPRETERS.fullmatch(name):
        return mention
    return False


def self_disable_hit(command: str, config: Path, cwd: str) -> bool:
    if not LEXER:
        return _config_mention(command)
    segments, coarse_only, ambiguous = policy_segments(command)
    if ambiguous and _config_mention(command):
        return True
    claude_text = ".claude" in command or str(config.parent) in command
    return any(_self_disable_segment(s, config, cwd, claude_text) for s in segments + coarse_only)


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
    if self_disable_hit(command, path, cwd or os.getcwd()):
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
