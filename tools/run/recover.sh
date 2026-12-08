#!/bin/sh
# recover.sh <N>: put the live install back to its state before wave N.
#
# Restores ${CCGM_HOME:-$HOME/.claude}/run-backups/pre-wave-<N>/settings.json
# to ~/.claude/settings.json and runs `git reset --hard pre-wave-<N>` in the
# canonical clone (CCGM_CANONICAL_DIR, default $HOME/code/ccgm).
#
# Plain POSIX sh that needs only git and the base system tools. It loads no
# CCGM code, so it works from a bare terminal when hooks or the install are
# broken:  sh tools/run/recover.sh <N>
#
# It changes nothing unless both the backup and the tag exist, and it prints
# what it will reset before it does.

set -u

die() {
  echo "recover: $*" >&2
  exit 1
}

case "${1:-}" in
  ''|*[!0-9]*) echo "usage: sh tools/run/recover.sh <wave-number>" >&2; exit 2 ;;
esac
N="$1"
TAG="pre-wave-$N"
CLONE="${CCGM_CANONICAL_DIR:-$HOME/code/ccgm}"
SETTINGS="$HOME/.claude/settings.json"
BACKUP="${CCGM_HOME:-$HOME/.claude}/run-backups/$TAG/settings.json"

[ -f "$BACKUP" ] || die "no settings backup at $BACKUP; nothing changed"
git -C "$CLONE" rev-parse --git-dir >/dev/null 2>&1 || die "canonical clone is not a git repository: $CLONE; nothing changed"
target="$(git -C "$CLONE" rev-parse -q --verify "refs/tags/$TAG^{commit}")" || die "no tag $TAG in $CLONE; nothing changed"
current="$(git -C "$CLONE" rev-parse HEAD)" || die "cannot read HEAD in $CLONE; nothing changed"

echo "recover: will copy $BACKUP to $SETTINGS"
echo "recover: will reset $CLONE from $current to $TAG ($target), discarding uncommitted changes"

cp "$BACKUP" "$SETTINGS" || die "cannot restore $SETTINGS"
echo "recover: settings restored"
git -C "$CLONE" reset -q --hard "$target" || die "git reset --hard $TAG failed in $CLONE"
echo "recover: $CLONE reset to $TAG"
