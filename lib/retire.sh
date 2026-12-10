#!/usr/bin/env bash
# CCGM - Retire modules that were removed from the repo.
#
# A module the install manifest lists but modules/ no longer holds is retired.
# `update.sh --prune` removes what the install wrote for it, using the same
# ownership rules as the rest of prune and uninstall:
#   - a symlink into the CCGM checkout is CCGM's, live or dangling;
#   - a copied file is CCGM's only while its sha256 still equals the hash the
#     installer recorded in the manifest (fileHashes). A changed file, and a
#     copied file with no recorded hash (an install from before fileHashes
#     existed), is the user's: it stays and is reported;
#   - hook registrations go through prune_settings_hooks.
# Requires: lib/ui.sh, lib/modules.sh, lib/merge.sh sourced; jq.

# --- sha256 of a file ---
ccgm_sha256() {
  if command -v shasum &>/dev/null; then
    shasum -a 256 "$1" | awk '{print $1}'
  else
    sha256sum "$1" | awk '{print $1}'
  fi
}

# --- Print the manifest's modules that modules/ no longer holds ---
# Usage: list_retired_modules "$manifest" "$ccgm_root"
list_retired_modules() {
  local manifest="$1" root="$2" mod
  while IFS= read -r mod; do
    [ -n "$mod" ] && [ ! -f "${root}/modules/${mod}/module.json" ] && printf '%s\n' "$mod"
  done < <(jq -r '.modules[]?' "$manifest" 2>/dev/null)
  return 0
}

# --- Print {path: sha256} for the copied files this install owns ---
# Usage: manifest_file_hashes_json "$old_manifest_or_empty"
# Reads INSTALLED_FILES and CARRIED_FILES (files an --add run took over from the
# previous manifest). A carried file keeps the hash recorded earlier, so a user
# edit made since is not blessed; a carried file with no earlier hash gets none.
# Every other regular file was written by this run and is hashed now.
manifest_file_hashes_json() {
  local old="$1" f h carried lines=""
  for f in ${INSTALLED_FILES[@]+"${INSTALLED_FILES[@]}"}; do
    [ -L "$f" ] && continue
    [ -f "$f" ] || continue
    carried=false
    case "$(printf '\n%s\n' "${CARRIED_FILES[@]+"${CARRIED_FILES[@]}"}")" in *"
$f
"*) carried=true ;; esac
    if [ "$carried" = true ]; then
      h=""
      [ -n "$old" ] && [ -f "$old" ] && h=$(jq -r --arg f "$f" '.fileHashes[$f] // empty' "$old" 2>/dev/null)
      [ -n "$h" ] || continue
    else
      h=$(ccgm_sha256 "$f")
    fi
    lines="${lines}${f}	${h}
"
  done
  printf '%s' "$lines" | jq -R -s '[split("\n")[] | select(length > 0) | split("\t") | {(.[0]): .[1]}] | add // {}'
}

# --- Retire every module the manifest lists that modules/ no longer holds ---
# Usage: retire_modules "$claude_dir" "$manifest" "$ccgm_root"
# Files the manifest lists that no remaining module ships belong to the retired
# modules (the manifest does not record the owning module, and a retired
# module's own module.json is gone). Returns 0.
retire_modules() {
  local claude_dir="$1" manifest="$2" root="$3"
  local retired=() surviving=() mod target f
  while IFS= read -r mod; do
    [ -n "$mod" ] && retired+=("$mod")
  done < <(list_retired_modules "$manifest" "$root")
  [ ${#retired[@]} -gt 0 ] || return 0

  while IFS= read -r mod; do
    [ -n "$mod" ] && [ -f "${root}/modules/${mod}/module.json" ] && surviving+=("$mod")
  done < <(jq -r '.modules[]?' "$manifest")

  # Everything a remaining module still ships, plus the merge targets.
  local shipped orphans
  shipped=$(mktemp); orphans=$(mktemp)
  for mod in ${surviving[@]+"${surviving[@]}"}; do
    while IFS='|' read -r _ target _; do
      printf '%s\n' "${claude_dir}/${target}"
    done < <(get_module_files "$mod" 2>/dev/null)
  done > "$shipped"
  jq -r '.mergedFiles[]?.target' "$manifest" >> "$shipped"
  jq -r --arg d "${claude_dir}/" '.files[]? | select(startswith($d))' "$manifest" \
    | grep -vxF -f "$shipped" | grep -v '/settings\.json$' > "$orphans" || true

  local removed=0 kept=0 hash
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    if [ -L "$f" ]; then
      if _link_into_root "$f" "$root"; then
        rm -f "$f"; removed=$((removed + 1))
      else
        ui_warn "Kept (a link CCGM did not make): ${f#"$claude_dir/"}"; kept=$((kept + 1))
      fi
    elif [ -f "$f" ]; then
      hash=$(jq -r --arg f "$f" '.fileHashes[$f] // empty' "$manifest")
      if [ -n "$hash" ] && [ "$hash" = "$(ccgm_sha256 "$f")" ]; then
        rm -f "$f"; removed=$((removed + 1))
      else
        ui_warn "Kept (changed since install, or no recorded hash): ${f#"$claude_dir/"}"; kept=$((kept + 1))
      fi
    fi
  done < "$orphans"

  # Hook registrations first: ownership reads the manifest's files[].
  [ -f "${claude_dir}/settings.json" ] \
    && prune_settings_hooks "${claude_dir}/settings.json" "$claude_dir" "$root" "$manifest" ${surviving[@]+"${surviving[@]}"}

  local retired_json orphans_json tmp
  retired_json=$(printf '%s\n' "${retired[@]}" | jq -R . | jq -s .)
  orphans_json=$(jq -R . < "$orphans" | jq -s .)
  tmp=$(mktemp)
  jq --argjson r "$retired_json" --argjson o "$orphans_json" \
    '.modules -= $r | .files = ((.files // []) - $o) | .fileHashes = ((.fileHashes // {}) | with_entries(select(.key as $k | $o | index($k) | not)))' \
    "$manifest" > "$tmp" && mv "$tmp" "$manifest"
  rm -f "$shipped" "$orphans"

  for mod in "${retired[@]}"; do
    ui_success "Retired module no longer in the repo: $mod"
  done
  ui_info "Removed $removed file(s), kept $kept the user changed."
  return 0
}
