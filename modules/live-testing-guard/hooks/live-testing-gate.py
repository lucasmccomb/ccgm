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

Config self-protection is two coarse text rules, on every machine, while a
config file exists (with no config the gate is fully off):
1. A command whose text contains `live-testing.json` (any case) is denied. The one
   exception is a single plain segment whose program is `cat`, `head`, `tail`,
   `wc`, `stat`, `ls` or `file`, with no pipe, redirection, `$`, backtick, `;`
   or `&`.
2. A segment whose program is not in READ_ONLY (read-only inspection programs;
   `find` without -delete, -exec and the like; `rg` without --pre; or `cd`, `pushd`, `popd`, `pwd`,
   `echo`, `printf` without a redirection) is denied when an argument is
   `~`, `$HOME`, `${HOME}`, `~/.claude` or `$HOME/.claude` (with or without a
   trailing `/` or `/*`), or resolves against the hook's cwd to the home
   directory, `~/.claude`, the config's directory, or an ancestor of any.
A segment the hook cannot read is denied when its text contains `~`, `$HOME`,
`${HOME}`, `.claude` or the home path. Each argument is checked as written, after
`=` and after a short flag (`-C~/x`). A glob or brace pattern that spells the
config file name is within the stated ceiling.
`ccgm-machine-id --write-runner` is denied. The bring-up runs it outside a
Claude Bash call.

Ceiling: this gate stops accidental live testing. It is not a sandbox. Bash
indirection (a name built at run time, a program that reads a script from
elsewhere) can still reach the config, and writes through the Edit and Write
tools are not covered. A GUI app whose process name starts with a lowercase
letter and is not in GUI_LOWER passes the deny table. Widen the tables when a
real case slips through.
"""
from __future__ import annotations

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
# Rule 1 lets one plain segment of these name the config; rule 2 skips READ_ONLY programs.
RULE1_READ = frozenset({"cat", "head", "tail", "wc", "stat", "ls", "file"})
READ_ONLY = RULE1_READ | frozenset({"grep", "rg", "find", "du", "tree", "jq", "diff", "realpath"})
FIND_WRITES = re.compile(r"-(?:delete|exec|execdir|ok|okdir|fprint\w*|fls)")
CONFIG_NAME_RE = re.compile(r"live-testing\.json", re.I)
HARMLESS = frozenset({"cd", "pushd", "popd", "pwd", "echo", "printf"})  # rule 2 only, without a redirection
PLAIN_READ = re.compile(r"[|&;$`<>]")
HOME_ARG = re.compile(r"(?:~|\$HOME|\$\{HOME\})(?:/\.claude)?(?:/\*?)?")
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


def _expand(value: str) -> str:
    home = os.path.expanduser("~")
    value = re.sub(r"^~(?=/|$)", lambda _: home, value)
    return value.replace("${HOME}", home).replace("$HOME", home)


def _protected(config: Path) -> list[str]:
    home = os.path.realpath(os.path.expanduser("~"))
    return [home, os.path.join(home, ".claude"), os.path.dirname(os.path.realpath(config))]


def _forms(arg: str) -> list[str]:
    """An argument as written, the value after `=` (`--opt=~/x`) and the value
    after a short flag with an attached argument (`-C~/x`)."""
    out = [arg]
    if "=" in arg:
        out.append(arg.split("=", 1)[1])
    if re.match(r"-[A-Za-z].", arg):
        out.append(arg[2:])
    return out


def _takes_protected_dir(argv: list[str], config: Path, cwd: str) -> bool:
    protected = _protected(config)
    for arg in (form for a in argv[1:] for form in _forms(a)):
        if HOME_ARG.fullmatch(arg):
            return True
        path = os.path.join(cwd, _expand(arg))
        found = glob.glob(path) if re.search(r"[*?\[]", path) else [path]
        if path.endswith("/*"):  # the directory itself, even when empty
            found.append(path[:-2])
        for got in found:
            real = os.path.realpath(got)
            if any(p == real or p.startswith(real.rstrip(os.sep) + os.sep) for p in protected):
                return True
    return False


def _mentions_home(text: str) -> bool:
    home = os.path.expanduser("~")
    return any(m in text for m in ("~", "$HOME", "${HOME}", ".claude", home, os.path.realpath(home)))


def _read_only(name: str, args: list[str]) -> bool:
    if name not in READ_ONLY:
        return False
    if name == "find":
        return not any(FIND_WRITES.fullmatch(a) for a in args)
    if name == "rg":  # --pre runs a program on every file
        return not any(a == "--pre" or a.startswith("--pre=") for a in args)
    return True


def self_protect_hit(command: str, config: Path, cwd: str) -> bool:
    if "--write-runner" in command and "ccgm-machine-id" in command:
        return True
    if CONFIG_NAME_RE.search(command) or CONFIG_NAME_RE.search(re.sub(r"[\"'\\]", "", command)):
        if not LEXER:
            return True
        segments, coarse_only, ambiguous = policy_segments(command)
        if ambiguous or coarse_only or len(segments) != 1 or PLAIN_READ.search(command):
            return True
        words = segment_words(segments[0])
        normal = command_words(["$" if w.value is None else w.value for w in words]) if words else None
        return not (normal and normal[1] and normal[1][0].rsplit("/", 1)[-1] in RULE1_READ)
    if not LEXER:
        return False
    segments, coarse_only, ambiguous = policy_segments(command)
    for segment in segments + coarse_only:
        words = segment_words(segment)
        normal = None if words is None else command_words(["$" if w.value is None else w.value for w in words])
        if normal is None:  # unreadable: fail closed when it names home or .claude
            if _mentions_home(segment):
                return True
            continue
        name = normal[1][0].rsplit("/", 1)[-1] if normal[1] else ""
        if not name or _read_only(name, normal[1][1:]) or (name in HARMLESS and not re.search(r"[<>]", segment)):
            continue
        if _takes_protected_dir(normal[1], config, cwd):
            return True
    return False


def load_runner(path: Path) -> tuple[str, str | None]:
    """("off", None) with no file, ("bad", None) when unusable, else ("on", uuid)."""
    try:
        text = path.read_text()
    except FileNotFoundError:
        return ("bad", None) if path.is_symlink() else ("off", None)  # a dangling link is a file
    except (OSError, ValueError):  # ValueError covers UnicodeDecodeError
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
    state, runner = load_runner(path)
    if state == "off":  # no config: the gate is off, self-protection included
        return None
    if self_protect_hit(command, path, cwd or os.getcwd()):
        return (f"live-testing gate: this command names {path}, your home directory or ~/.claude, "
                "or runs `ccgm-machine-id --write-runner`, and an agent must not edit the gate. "
                "Use a read-only program, or ask the operator to do it in their own terminal.")
    if not table_hit(command):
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
