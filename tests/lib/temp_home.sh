#!/usr/bin/env bash
# Build a throwaway HOME for tests that write under ~/.claude.
#
#   . tests/lib/temp_home.sh
#   export HOME="$(temp_home_build "$worktree")" || exit 1
#
# Prints the new HOME on stdout. The home holds an empty .claude, and
# .claude/lib points at the worktree's hooks lib so hook code imports from
# the worktree. Returns non-zero, prints nothing and creates nothing when the
# caller's HOME is the account's real home.

# The account's home from the passwd entry, never from $HOME.
temp_home_real() {
  python3 -c 'import os, pwd; print(os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir))'
}

temp_home_build() {
  local worktree="${1:?usage: temp_home_build <worktree>}"
  local real here tmp
  real="$(temp_home_real)" || return 1
  here="$(cd "$HOME" 2>/dev/null && pwd -P)" || here="$HOME"
  if [ -z "$real" ] || [ "$here" = "$real" ]; then
    echo "temp_home: HOME is the real home; refusing" >&2
    return 1
  fi
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/ccgm-home.XXXXXX")" || return 1
  mkdir -p "$tmp/.claude"
  if [ -d "$worktree/modules/hooks/lib" ]; then
    ln -s "$worktree/modules/hooks/lib" "$tmp/.claude/lib"
  fi
  printf '%s\n' "$tmp"
}
