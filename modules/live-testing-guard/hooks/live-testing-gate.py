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

Ceiling: an osascript script read from a file, and a GUI app whose process
name starts with a lowercase letter and is not in GUI_LOWER, pass the gate.
Widen the table when a real case slips through.
"""
from __future__ import annotations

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
OSASCRIPT_VERBS = re.compile(r"\b(keystroke|click|activate)\b", re.I)
OPEN_FLAG = re.compile(r"-[A-Za-z]*[ab][A-Za-z]*")

# Raw-text reading, used only where the lexer cannot read the command.
MENTIONS = (
    re.compile(r"\bopen\b[^\n;&|]*?(?:\s-[A-Za-z]*[ab](?!\w)|\.app\b)"),
    re.compile(r"\bsimctl\b[^\n;&|]*\b(?:launch|boot|io|openurl)\b"),
    re.compile(r"\bcliclick\b"),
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


def _mentions(text: str) -> bool:
    if any(rx.search(text) for rx in MENTIONS):
        return True
    if re.search(r"\bosascript\b", text) and OSASCRIPT_VERBS.search(text):
        return True
    for found in re.finditer(r"\b(?:killall|pkill)\b", text):
        if any(_gui_target(t) for t in _kill_targets(re.findall(r"[^\s'\"]+", text[found.end():]))):
            return True
    return False


def _argv_hit(argv: list[str], segment: str) -> bool:
    name, args = argv[0].rsplit("/", 1)[-1], argv[1:]
    if name == "open":
        return any(OPEN_FLAG.fullmatch(a) or a.rstrip("/").endswith(".app") for a in args)
    if name == "xcrun":
        return "simctl" in args and bool(SIMCTL & set(args[args.index("simctl") + 1:]))
    if name == "osascript":
        return bool(OSASCRIPT_VERBS.search(segment))
    if name == "cliclick":
        return True
    if name in ("killall", "pkill"):
        return any(_gui_target(t) for t in _kill_targets(args))
    return "$" in name and _mentions(segment)  # program name only known at run time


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
    if ambiguous and _mentions(command):
        return True
    return any(_segment_hit(s) for s in segments + coarse_only)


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


def decide(command: str, *, uuid_provider=machine_uuid, config_path: Path | None = None) -> str | None:
    """A denial reason, or None to allow."""
    if not command or not table_hit(command):
        return None
    path = config_path or CONFIG.expanduser()
    state, runner = load_runner(path)
    if state == "off":
        return None
    if state == "bad":
        return (f"live-testing gate: {path} cannot be read or has no runner_uuid, so this "
                "live-testing command is denied. Fix it with `ccgm-machine-id --write-runner <uuid>`.")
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
    reason = decide(command) if isinstance(command, str) else None
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
