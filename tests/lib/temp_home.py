"""Build a throwaway HOME for tests that write under ~/.claude.

    sys.path.insert(0, "tests/lib")
    import temp_home
    os.environ["HOME"] = str(temp_home.build_temp_home(worktree))

The home holds an empty .claude, and .claude/lib points at the worktree's
hooks lib so hook code imports from the worktree. Exits non-zero, creating
nothing, when HOME is the account's real home.
"""
import os
import pwd
import sys
import tempfile
from pathlib import Path


def real_home() -> Path:
    """The account's home from the passwd entry, never from $HOME."""
    return Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()


def build_temp_home(worktree) -> Path:
    env_home = os.environ.get("HOME")
    if not env_home or Path(env_home).resolve() == real_home():
        sys.exit("temp_home: HOME is the real home; refusing")
    home = Path(tempfile.mkdtemp(prefix="ccgm-home."))
    (home / ".claude").mkdir()
    lib = Path(worktree) / "modules" / "hooks" / "lib"
    if lib.is_dir():
        (home / ".claude" / "lib").symlink_to(lib)
    return home
