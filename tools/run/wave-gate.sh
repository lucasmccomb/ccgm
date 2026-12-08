#!/bin/sh
# wave-gate.sh <N>: move the live install to origin/main at the end of wave N.
#
# While a run is in progress the sync hook is off (CCGM_SYNC_CANONICAL=off),
# so this script is the only thing that moves the canonical clone. In order:
#   1. copies ~/.claude/settings.json to
#      ${CCGM_HOME:-$HOME/.claude}/run-backups/pre-wave-<N>/settings.json
#   2. tags the canonical clone's HEAD pre-wave-<N>
#   3. fast-forwards the clone to origin/main (stops if it cannot)
#   4. runs the clone's update.sh --prune, non-interactive
#   5. runs ccgm-doctor check-resolvable, then ccgm-doctor checks
# Any failed step stops the gate with a non-zero exit.
#
# A re-run for the same <N> keeps the existing backup and tag, which hold the
# state from before the first attempt. If only one of the two exists, the
# gate stops: recover.sh needs both.
#
# Undo: sh tools/run/recover.sh <N>
#
# Environment: CCGM_CANONICAL_DIR (default $HOME/code/ccgm), CCGM_HOME.

set -u

die() {
  echo "wave-gate: $*" >&2
  exit 1
}

case "${1:-}" in
  ''|*[!0-9]*) echo "usage: sh tools/run/wave-gate.sh <wave-number>" >&2; exit 2 ;;
esac
N="$1"
TAG="pre-wave-$N"
CLONE="${CCGM_CANONICAL_DIR:-$HOME/code/ccgm}"
SETTINGS="$HOME/.claude/settings.json"
BACKUP_DIR="${CCGM_HOME:-$HOME/.claude}/run-backups/$TAG"
BACKUP="$BACKUP_DIR/settings.json"

git -C "$CLONE" rev-parse --git-dir >/dev/null 2>&1 || die "canonical clone is not a git repository: $CLONE"
[ -f "$SETTINGS" ] || die "no settings file to back up: $SETTINGS"

have_tag=no
git -C "$CLONE" rev-parse -q --verify "refs/tags/$TAG" >/dev/null 2>&1 && have_tag=yes
have_backup=no
[ -f "$BACKUP" ] && have_backup=yes

if [ "$have_tag" = yes ] && [ "$have_backup" = yes ]; then
  echo "wave-gate: $TAG backup and tag already exist; keeping them"
elif [ "$have_tag" = no ] && [ "$have_backup" = no ]; then
  mkdir -p "$BACKUP_DIR" || die "cannot create $BACKUP_DIR"
  cp -p "$SETTINGS" "$BACKUP" || die "cannot back up $SETTINGS"
  echo "wave-gate: backed up $SETTINGS to $BACKUP"
  git -C "$CLONE" tag "$TAG" || die "cannot tag $TAG in $CLONE"
  echo "wave-gate: tagged $TAG at $(git -C "$CLONE" rev-parse HEAD)"
else
  die "$TAG has a tag=$have_tag and a backup=$have_backup; both or neither must exist"
fi

git -C "$CLONE" fetch -q origin main || die "fetch origin main failed in $CLONE"
git -C "$CLONE" merge -q --ff-only origin/main || die "$CLONE cannot fast-forward to origin/main; resolve it by hand"
echo "wave-gate: $CLONE now at $(git -C "$CLONE" rev-parse HEAD)"

CCGM_NON_INTERACTIVE=1 bash "$CLONE/update.sh" --prune < /dev/null || die "update.sh --prune failed"

DOCTOR="$HOME/.claude/bin/ccgm-doctor"
[ -x "$DOCTOR" ] || DOCTOR=ccgm-doctor
"$DOCTOR" check-resolvable || die "ccgm-doctor check-resolvable failed"
"$DOCTOR" checks || die "ccgm-doctor checks failed"

echo "wave-gate: wave $N gate passed"
