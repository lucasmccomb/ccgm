#!/usr/bin/env bash
# Build a tiny CCGM checkout for installer tests that need to edit a module.
#
#   . tests/lib/mini_root.sh
#   mini_root_build <worktree> <dest>
#
# <dest> gets the installer scripts and lib/ from <worktree>, a preset named
# "fixture", and one module, "fx-guard", that ships three hook scripts
# (fx-a.py, fx-b.py, fx-c.py) and registers each in settings.partial.json.
# Nothing here touches HOME. The installer under <dest> only writes to the
# HOME of the caller, so the caller must have set a temp HOME first.

mini_root_build() {
  local wt="${1:?usage: mini_root_build <worktree> <dest>}"
  local dest="${2:?usage: mini_root_build <worktree> <dest>}"
  local m="$dest/modules/fx-guard" n
  mkdir -p "$dest/presets" "$m/hooks"
  cp "$wt/start.sh" "$wt/update.sh" "$dest/"
  cp -R "$wt/lib" "$dest/lib"
  printf '["fx-guard"]\n' > "$dest/presets/fixture.json"
  for n in a b c; do
    printf '#!/usr/bin/env python3\nimport sys\nsys.exit(0)\n' > "$m/hooks/fx-$n.py"
  done
  mini_root_write_module "$dest" a b c
}

# mini_root_write_module <dest> <letter>...
# Rewrites fx-guard so it ships and registers exactly the listed hooks.
# Dropping a letter models "a module stopped shipping that hook upstream":
# the script file is deleted and its registration leaves the partial.
mini_root_write_module() {
  local dest="$1"; shift
  local m="$dest/modules/fx-guard" n files="" hooks=""
  for n in a b c; do
    case " $* " in *" $n "*) ;; *) rm -f "$m/hooks/fx-$n.py" ;; esac
  done
  for n in "$@"; do
    files="$files\"hooks/fx-$n.py\": {\"target\": \"hooks/fx-$n.py\", \"type\": \"hook\", \"template\": false},"
    hooks="$hooks{\"type\": \"command\", \"command\": \"python3 \$HOME/.claude/hooks/fx-$n.py\", \"timeout\": 5000},"
  done
  cat > "$m/module.json" <<JSON
{
  "name": "fx-guard",
  "displayName": "Fixture guard",
  "description": "Synthetic module for installer tests.",
  "category": "core",
  "scope": ["global"],
  "dependencies": [],
  "files": {
    ${files}
    "settings.partial.json": {"target": "settings.json", "type": "config", "merge": true, "template": false}
  },
  "tags": ["fixture"],
  "configPrompts": []
}
JSON
  cat > "$m/settings.partial.json" <<JSON
{
  "hooks": {
    "PreToolUse": [
      {"matcher": "Bash", "hooks": [${hooks%,}]}
    ]
  }
}
JSON
}

# mini_root_install <dest> [--link]
# Runs the installer from <dest> non-interactively with the fixture preset.
# Output goes to stdout; the return code is the installer's.
mini_root_install() {
  local dest="$1"; shift
  CCGM_NON_INTERACTIVE=1 CCGM_USERNAME=testuser CCGM_CODE_DIR="$HOME/code" CCGM_TIMEZONE=UTC \
    bash "$dest/start.sh" --preset fixture --scope global "$@" </dev/null
}
