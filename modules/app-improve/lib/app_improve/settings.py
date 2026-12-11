"""Generate the per-job Claude Code settings file and the spawn argv (D3, D4, D7, D7a).

The agent signs in with the owner's existing Claude Code login (subscription);
no API key is involved. The runner passes USER so the login can be found in
the keychain (docs/spike-2026-12.md).
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path

from .paths import SECRET_PATHS

# ---------------------------------------------------------------------------
# Claude Code key names, flags and rule syntax, confirmed by the U0 spike
# against SPIKED_CLAUDE_VERSION (docs/spike-2026-12.md). `doctor` warns when
# the installed claude differs. Keep every Claude-Code-specific spelling here.
SPIKED_CLAUDE_VERSION = "2.1.325"
CC_PERMISSIONS = "permissions"
CC_DENY = "deny"
CC_DEFAULT_MODE = "defaultMode"
CC_DISABLE_ALL_HOOKS = "disableAllHooks"
CC_SANDBOX = "sandbox"
CC_SANDBOX_ENABLED = "enabled"
CC_SANDBOX_FAIL_IF_UNAVAILABLE = "failIfUnavailable"
CC_SANDBOX_ALLOW_UNSANDBOXED = "allowUnsandboxedCommands"
CC_SANDBOX_AUTO_ALLOW_BASH = "autoAllowBashIfSandboxed"
CC_SANDBOX_FILESYSTEM = "filesystem"
CC_SANDBOX_ALLOW_WRITE = "allowWrite"
CC_SANDBOX_DENY_READ = "denyRead"
CC_SANDBOX_NETWORK = "network"
CC_SANDBOX_ALLOWED_DOMAINS = "allowedDomains"
PERMISSION_MODE = "auto"


def bash_rules(command):
    """Deny rules for a command run bare or with arguments."""
    return [f"Bash({command})", f"Bash({command} *)"]


# The only tools the agent gets. --restricted drops Bash unless --tools names it.
AGENT_TOOLS = "Bash,Read,Edit,Write,Glob,Grep"

# No --bare: it never reads the login. --restricted confines the file tools to
# the worktree (and --add-dir), ignores user, project and local settings files
# and turns off auto-memory; --setting-sources and --strict-mcp-config keep
# user hooks, plugins and MCP out even if --restricted changes.
SPAWN_FLAGS = [
    "-p", "--restricted",
    "--tools", AGENT_TOOLS,
    "--settings", "{settings}",
    "--setting-sources", "project",
    "--strict-mcp-config",
    "--no-session-persistence",
    "--output-format", "stream-json", "--verbose",
    "--permission-mode", PERMISSION_MODE,
    "--max-budget-usd", "{budget}",
    "--append-system-prompt-file", "{brief}",
]
# --- end of the Claude Code block -------------------------------------------

# Each secret path is denied as itself (files like ~/.npmrc) and as a folder.
READ_EDIT_DENY = (
    [f"~/{p}" for p in SECRET_PATHS]
    + [f"~/{p}/**" for p in SECRET_PATHS]
    + ["**/.env*", "**/.app-improve.json"]
)
# Agent edits to the worktree's own Claude config would load on the retry
# attempt, and edits under .git could plant hooks or change git config.
# These rules are case-sensitive; risk.py is the case-insensitive backstop.
EDIT_ONLY_DENY = ["**/.claude/**", "**/.git", "**/.git/**"]

# The agent never writes git state: the daemon commits its edits (checks.commit_worktree).
DENIED_COMMANDS = [
    "git push", "git stash", "git worktree", "git remote", "git config",
    "git commit", "git add", "git reset", "git checkout", "git rebase", "git merge",
    "gh", "security", "open", "osascript", "pkill", "killall", "launchctl",
    "curl", "wget",
    "wrangler", "supabase db push", "supabase db reset", "supabase migration",
    "npm publish", "pnpm publish", "yarn publish", "bun publish",
    "npm run deploy", "pnpm run deploy", "pnpm deploy", "yarn deploy", "bun run deploy",
    "vercel", "netlify", "firebase deploy", "flyctl", "fly deploy",
    "prisma migrate", "drizzle-kit push", "drizzle-kit migrate",
]
WEB_TOOLS = ["WebFetch", "WebSearch"]

# The agent gets no network: any allowed domain is an exfiltration path for a
# script it writes. worktreeSetup, run before the agent, is the only step
# with network, so an agent that adds a dependency fails its checks (v1 limit).
AGENT_ALLOWED_DOMAINS = []


def deny_rules(config):
    rules = []
    for pattern in READ_EDIT_DENY + list(config.get("deny", [])):
        rules += [f"Read({pattern})", f"Edit({pattern})"]
    rules += [f"Edit({p})" for p in EDIT_ONLY_DENY]
    for cmd in DENIED_COMMANDS:
        rules += bash_rules(cmd)
    if not config.get("allowWeb", False):
        rules += WEB_TOOLS
    return rules


def build_settings(config, worktree, home):
    """Return the settings dict for one job; `home` expands the sandbox read denies."""
    home = str(home).rstrip("/")
    return {
        CC_DISABLE_ALL_HOOKS: True,
        CC_PERMISSIONS: {
            CC_DEFAULT_MODE: PERMISSION_MODE,
            CC_DENY: deny_rules(config),
        },
        CC_SANDBOX: {
            CC_SANDBOX_ENABLED: True,
            CC_SANDBOX_FAIL_IF_UNAVAILABLE: True,
            CC_SANDBOX_ALLOW_UNSANDBOXED: False,
            CC_SANDBOX_AUTO_ALLOW_BASH: True,
            CC_SANDBOX_FILESYSTEM: {
                CC_SANDBOX_ALLOW_WRITE: [str(worktree)],
                CC_SANDBOX_DENY_READ: [f"{home}/{p}" for p in SECRET_PATHS],
            },
            CC_SANDBOX_NETWORK: {
                CC_SANDBOX_ALLOWED_DOMAINS: list(AGENT_ALLOWED_DOMAINS),
            },
        },
    }


def write_settings(path, settings):
    """Write settings JSON with mode 0600 and return its Path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(settings, fh, indent=2)
        fh.write("\n")
    os.chmod(path, 0o600)
    return path


def spawn_argv(claude_bin, settings_path, brief_path, remaining_budget_usd, read_dirs=()):
    """The D7a spawn line. The budget is rounded down to whole cents.

    `read_dirs` are extra folders the file tools may use (the screenshot's);
    under --restricted nothing outside the worktree is reachable otherwise.
    """
    if not os.path.isabs(str(claude_bin)):
        raise ValueError(f"claude binary must be an absolute path, got {claude_bin!r}")
    cents = math.floor(round(float(remaining_budget_usd) * 100, 6))
    if cents <= 0:
        raise ValueError(f"no budget left (remaining {remaining_budget_usd!r} USD)")
    values = {"settings": str(settings_path), "brief": str(brief_path), "budget": f"{cents / 100:.2f}"}
    argv = [str(claude_bin)] + [values[f[1:-1]] if f.startswith("{") else f for f in SPAWN_FLAGS]
    for d in read_dirs:
        argv += ["--add-dir", str(d)]
    return argv
