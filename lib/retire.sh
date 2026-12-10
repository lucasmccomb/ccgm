#!/usr/bin/env bash
# CCGM - Retire modules that were removed from the repo.
#
# A module is retired when the install manifest lists it, modules/<name> is gone
# from the checkout, and the checkout's git history still shows what it shipped.
# `update.sh --prune` removes what the install wrote for it:
#   - a symlink into the checkout is CCGM's, live or dangling;
#   - a copied file is CCGM's when its bytes match what the installer recorded
#     (manifest fileHashes) or, with no recorded hash, match some version of
#     modules/<name>/<src> in the checkout's git history;
#   - a file that matches neither is the user's: it stays, stays listed in
#     files[], and keeps the module in modules[], so the drift check keeps
#     reporting it until the user removes it by hand;
#   - the module's recorded settings merge is un-merged, except registrations
#     of hook files that were kept.
# Only files the module's last module.json in git history names are considered,
# so a surviving module's dropped file is never touched.
# Requires: lib/ui.sh, lib/modules.sh, lib/merge.sh sourced; jq; git.

# --- sha256 of a file ---
ccgm_sha256() {
  if command -v shasum &>/dev/null; then
    shasum -a 256 "$1" | awk '{print $1}'
  else
    sha256sum "$1" | awk '{print $1}'
  fi
}

# --- Resolve a directory to its physical path ---
_retire_realpath() { (cd -P "$1" 2>/dev/null && pwd -P); }

# --- Does the manifest belong to this checkout? ---
# Usage: retire_root_ok "$manifest" "$ccgm_root"
# Retirement compares the manifest with modules/, so it is only sound when the
# manifest was written by the checkout that runs the update.
retire_root_ok() {
  local recorded here rec_real
  recorded=$(jq -r '.ccgmRoot // empty' "$1" 2>/dev/null)
  [ -n "$recorded" ] || return 1
  rec_real=$(_retire_realpath "$recorded") || return 1
  here=$(_retire_realpath "$2") || return 1
  [ "$rec_real" = "$here" ]
}

# --- Print the modules the manifest lists whose directory is missing ---
# Usage: list_retired_modules "$manifest" "$ccgm_root"
# Only modules with a module.json in git history count: without it nothing says
# what the module installed.
list_retired_modules() {
  local manifest="$1" root="$2" mod
  while IFS= read -r mod; do
    [ -n "$mod" ] || continue
    [ -d "${root}/modules/${mod}" ] && continue
    _retire_history_json "$root" "$mod" >/dev/null 2>&1 && printf '%s\n' "$mod"
  done < <(jq -r '.modules[]?' "$manifest" 2>/dev/null)
  return 0
}

# --- Print the manifest's modules that modules/ lacks and git history cannot show ---
# Nothing says what these installed, so nothing is retired; callers report them.
list_unknown_modules() {
  local manifest="$1" root="$2" mod
  while IFS= read -r mod; do
    [ -n "$mod" ] || continue
    [ -d "${root}/modules/${mod}" ] && continue
    _retire_history_json "$root" "$mod" >/dev/null 2>&1 || printf '%s\n' "$mod"
  done < <(jq -r '.modules[]?' "$manifest" 2>/dev/null)
  return 0
}

# --- The module's last module.json from git history ---
_retire_history_json() {
  local root="$1" mod="$2" sha
  sha=$(git -C "$root" log -1 --format=%H -- "modules/${mod}/module.json" 2>/dev/null)
  [ -n "$sha" ] || return 1
  git -C "$root" show "${sha}^:modules/${mod}/module.json" 2>/dev/null
}

# --- Every blob id modules/<mod>/<src> had in git history ---
_retire_blob_ids() {
  local root="$1" mod="$2" src="$3" sha
  while IFS= read -r sha; do
    # The deleting commit has no blob; `|| true` keeps that from tripping set -e.
    [ -n "$sha" ] && { git -C "$root" rev-parse -q --verify "${sha}:modules/${mod}/${src}" 2>/dev/null || true; }
  done < <(git -C "$root" log --format=%H -- "modules/${mod}/${src}" 2>/dev/null)
  return 0
}

# --- Print src|target|merge for each file the module's last module.json names ---
_retire_history_files() {
  _retire_history_json "$1" "$2" \
    | jq -r '.files // {} | to_entries[] | "\(.key)|\(.value.target)|\(.value.merge // false)"'
}

# --- Would retirement remove this installed file? ---
# Usage: _retire_file_is_ours "$manifest" "$root" "$mod" "$src" "$f"
# A missing file counts as ours (nothing to keep). A symlink is ours when it
# points into the checkout. A copy is ours when its bytes match the recorded
# hash or, with none recorded, some version of the source in git history.
_retire_file_is_ours() {
  local manifest="$1" root="$2" mod="$3" src="$4" f="$5" hash id ids
  if [ -L "$f" ]; then
    _link_into_root "$f" "$root"; return
  fi
  [ -f "$f" ] || return 0
  hash=$(jq -r --arg f "$f" '(.fileHashes | objects)[$f] // empty' "$manifest" 2>/dev/null)
  if [ -n "$hash" ]; then
    [ "$hash" = "$(ccgm_sha256 "$f")" ]; return
  fi
  id=$(git hash-object -- "$f" 2>/dev/null)
  [ -n "$id" ] || return 1
  while IFS= read -r ids; do
    [ "$ids" = "$id" ] && return 0
  done < <(_retire_blob_ids "$root" "$mod" "$src")
  return 1
}

# --- Count the retired module's installed files that retirement would keep ---
# Usage: retired_module_kept_count "$claude_dir" "$manifest" "$ccgm_root" "$mod"
retired_module_kept_count() {
  local claude_dir="$1" manifest="$2" root="$3" mod="$4" src target merge f n=0
  while IFS='|' read -r src target merge; do
    [ "$merge" = "true" ] && continue
    f="${claude_dir}/${target}"
    jq -e --arg f "$f" '(.files // []) | index($f) != null' "$manifest" >/dev/null 2>&1 || continue
    _retire_file_is_ours "$manifest" "$root" "$mod" "$src" "$f" || n=$((n + 1))
  done < <(_retire_history_files "$root" "$mod")
  printf '%s\n' "$n"
}

# --- Absolute install paths of a retired module that the manifest lists ---
# Usage: retired_module_files "$claude_dir" "$manifest" "$ccgm_root" "$mod"
retired_module_files() {
  local claude_dir="$1" manifest="$2" root="$3" mod="$4" src target merge f
  while IFS='|' read -r src target merge; do
    [ "$merge" = "true" ] && continue
    f="${claude_dir}/${target}"
    jq -e --arg f "$f" '(.files // []) | index($f) != null' "$manifest" >/dev/null 2>&1 && printf '%s\n' "$f"
  done < <(_retire_history_files "$root" "$mod")
  return 0
}

# --- Print the manifest with retired modules' files removed from files[] ---
# prune_settings_hooks treats files[] as CCGM-owned; a kept retired file must
# not count, or its registrations would be dropped as stale.
manifest_without_retired_files() {
  local claude_dir="$1" manifest="$2" root="$3" mod all='[]' list
  while IFS= read -r mod; do
    [ -n "$mod" ] || continue
    list=$(retired_module_files "$claude_dir" "$manifest" "$root" "$mod" | jq -R . | jq -s .)
    all=$(jq -c --argjson l "$list" '. + $l' <<<"$all")
  done < <(list_retired_modules "$manifest" "$root")
  jq --argjson r "$all" '.files = ((.files // []) - $r)' "$manifest"
}

# --- Treat a fileHashes that is not an object as absent, with one warning ---
normalize_file_hashes() {
  local manifest="$1" tmp
  jq -e '(.fileHashes // {}) | type == "object"' "$manifest" >/dev/null 2>&1 && return 0
  ui_warn "Manifest fileHashes is not an object; treating it as absent."
  tmp=$(mktemp)
  jq '.fileHashes = {}' "$manifest" > "$tmp" && mv "$tmp" "$manifest"
}

# --- Print {path: sha256} for the copied files this install owns ---
# Usage: manifest_file_hashes_json "$old_manifest_or_empty"
# Reads INSTALLED_FILES and CARRIED_FILES (files an --add run took over from the
# previous manifest). A carried file keeps the hash recorded earlier, so a user
# edit made since is not blessed; a carried file with no earlier hash gets none.
# Every other regular file was written by this run and is hashed now.
manifest_file_hashes_json() {
  local old="$1" f c h carried lines=""
  for f in ${INSTALLED_FILES[@]+"${INSTALLED_FILES[@]}"}; do
    [ -L "$f" ] && continue
    [ -f "$f" ] || continue
    carried=false
    for c in ${CARRIED_FILES[@]+"${CARRIED_FILES[@]}"}; do
      [ "$c" = "$f" ] && { carried=true; break; }
    done
    if [ "$carried" = true ]; then
      h=""
      [ -n "$old" ] && [ -f "$old" ] && h=$(jq -r --arg f "$f" '(.fileHashes | objects)[$f] // empty' "$old" 2>/dev/null)
      [ -n "$h" ] || continue
    else
      h=$(ccgm_sha256 "$f")
    fi
    lines="${lines}${f}	${h}
"
  done
  printf '%s' "$lines" | jq -R -s '[split("\n")[] | select(length > 0) | split("\t") | {(.[0]): .[1]}] | add // {}'
}

# --- Remove empty directories left by removed files ---
# Only the parents of removed files, never claude_dir or a standard install dir.
_retire_rmdir_parents() {
  local claude_dir="$1" f d d_rel top; shift
  for f in "$@"; do
    d=$(dirname "$f")
    while [ "$d" != "$claude_dir" ] && [ "${d#"$claude_dir"/}" != "$d" ]; do
      d_rel="${d#"$claude_dir"/}"; top="${d_rel%%/*}"
      case "$d_rel" in commands|rules|hooks|lib|scripts|agents|skills) break ;; esac
      rmdir "$d" 2>/dev/null || break
      d=$(dirname "$d")
    done
  done
}

# --- Retire every module the manifest lists that modules/ no longer holds ---
# Usage: retire_modules "$claude_dir" "$manifest" "$ccgm_root"
# Returns 0 (skipping retirement) when the checkout is not the manifest's, git
# history is missing, or a surviving module's file list cannot be read.
retire_modules() {
  local claude_dir="$1" manifest="$2" root="$3"
  local retired=() unknown=() mod
  while IFS= read -r mod; do
    [ -n "$mod" ] && retired+=("$mod")
  done < <(list_retired_modules "$manifest" "$root")
  while IFS= read -r mod; do
    [ -n "$mod" ] && unknown+=("$mod")
  done < <(list_unknown_modules "$manifest" "$root")
  [ $(( ${#retired[@]} + ${#unknown[@]} )) -gt 0 ] || return 0

  if ! retire_root_ok "$manifest" "$root"; then
    ui_warn "Not retiring ${retired[*]:-} ${unknown[*]:-}: this checkout ($root) is not the one that wrote the manifest ($(jq -r '.ccgmRoot // "none recorded"' "$manifest")). Run update.sh from that checkout."
    return 0
  fi
  for mod in ${unknown[@]+"${unknown[@]}"}; do
    ui_warn "Removed module $mod not found in git history; nothing retired"
  done
  [ ${#retired[@]} -gt 0 ] || return 0

  # Targets a surviving module still ships. An unreadable module aborts the run.
  local shipped listing target
  shipped=$(mktemp)
  while IFS= read -r mod; do
    [ -n "$mod" ] && [ -d "${root}/modules/${mod}" ] || continue
    if ! listing=$(get_module_files "$mod" 2>/dev/null); then
      ui_warn "Cannot read the file list of module $mod; not retiring anything."
      rm -f "$shipped"; return 0
    fi
    while IFS='|' read -r _ target _; do
      [ -n "$target" ] && printf '%s\n' "${claude_dir}/${target}"
    done <<<"$listing"
  done < <(jq -r '.modules[]?' "$manifest") > "$shipped"

  # Settings partials the surviving modules still supply: their entries are not un-merged.
  local surv_files=() sp
  while IFS= read -r mod; do
    [ -n "$mod" ] && [ -d "${root}/modules/${mod}" ] || continue
    while IFS='|' read -r src _ _ _ merge; do
      [ "$merge" = "true" ] && [ -f "${root}/modules/${mod}/${src}" ] && surv_files+=("${root}/modules/${mod}/${src}")
    done < <(get_module_files "$mod" 2>/dev/null | awk -F'|' '$2 == "settings.json"')
  done < <(jq -r '.modules[]?' "$manifest")
  local surv_json='[]'
  [ ${#surv_files[@]} -gt 0 ] && surv_json=$(jq -s -c '.' "${surv_files[@]}")

  local src tgt merge f ids id tmp
  for mod in "${retired[@]}"; do
    local removed=() kept=() kept_targets=() entry_partials=() partial_ids=()
    while IFS='|' read -r src tgt merge; do
      if [ "$merge" = "true" ]; then
        [ "$tgt" = "settings.json" ] && partial_ids+=($(_retire_blob_ids "$root" "$mod" "$src"))
        continue
      fi
      f="${claude_dir}/${tgt}"
      grep -qxF -- "$f" "$shipped" && continue
      jq -e --arg f "$f" '(.files // []) | index($f) != null' "$manifest" >/dev/null || continue
      if [ -e "$f" ] || [ -L "$f" ]; then
        if _retire_file_is_ours "$manifest" "$root" "$mod" "$src" "$f"; then removed+=("$f"); else kept+=("$f"); kept_targets+=("$tgt"); fi
      else
        removed+=("$f")   # already gone: drop it from the manifest
      fi
    done < <(_retire_history_files "$root" "$mod")

    for f in ${removed[@]+"${removed[@]}"}; do
      [ -e "$f" ] || [ -L "$f" ] && rm -f "$f"
    done
    _retire_rmdir_parents "$claude_dir" ${removed[@]+"${removed[@]}"}

    # Un-merge the module's recorded settings partial, keeping registrations of kept hook files.
    local kept_json removed_json
    kept_json=$(printf '%s\n' ${kept_targets[@]+"${kept_targets[@]}"} | jq -R . | jq -s 'map(select(length > 0))')
    while IFS= read -r f; do
      [ -n "$f" ] && [ -f "$f" ] || continue
      id=$(git hash-object -- "$f" 2>/dev/null)
      for ids in ${partial_ids[@]+"${partial_ids[@]}"}; do
        [ "$ids" = "$id" ] && { entry_partials+=("$f"); break; }
      done
    done < <(jq -r '.mergedFiles[]?.partial' "$manifest")
    # Each partial to un-merge, as "<partial file>|<settings target>". With no
    # recorded sidecar (manifests from before mergedFiles), use the module's
    # partial versions from git history against the global settings.json.
    local work=() p t
    for f in ${entry_partials[@]+"${entry_partials[@]}"}; do
      while IFS= read -r t; do work+=("${f}|${t}"); done < <(jq -r --arg p "$f" '.mergedFiles[]? | select(.partial == $p) | .target' "$manifest" | sort -u)
    done
    if [ ${#entry_partials[@]} -eq 0 ]; then
      for id in ${partial_ids[@]+"${partial_ids[@]}"}; do
        p=$(mktemp); git -C "$root" cat-file -p "$id" > "$p" 2>/dev/null && work+=("${p}|${claude_dir}/settings.json")
      done
    fi
    for p in ${work[@]+"${work[@]}"}; do
      f="${p%%|*}"; t="${p#*|}"
      tmp=$(mktemp)
      jq --argjson k "$kept_json" --argjson sv "$surv_json" '
        def minus($b):
          . as $a
          | if ($a | type) == "object" and ($b | type) == "object" then
              reduce ($a | keys[]) as $key ({};
                if ($b | has($key)) then
                  ($a[$key] | minus($b[$key])) as $v
                  | if $v == null or $v == [] or $v == {} then . else .[$key] = $v end
                else .[$key] = $a[$key] end)
            elif ($a | type) == "array" and ($b | type) == "array" then ($a - $b)
            elif $a == $b then null
            else $a end;
        (if .hooks then
          .hooks |= (with_entries(.value |= (map(.hooks |= map(select((.command // "") as $c | ($k | any(. as $t | $c | contains($t))) | not))
                                                | select((.hooks | length) > 0)))))
          | .hooks |= with_entries(select((.value | length) > 0))
          | if (.hooks | length) == 0 then del(.hooks) else . end
        else . end)
        | reduce $sv[] as $s (.; minus($s))' "$f" > "$tmp"
      unmerge_settings "$t" "$tmp" || ui_warn "Could not un-merge $t for $mod; left untouched."
      rm -f "$tmp"
    done
    for p in ${work[@]+"${work[@]}"}; do rm -f "${p%%|*}"; done

    removed_json=$(printf '%s\n' ${removed[@]+"${removed[@]}"} | jq -R . | jq -s 'map(select(length > 0))')
    local partials_json
    partials_json=$(printf '%s\n' ${entry_partials[@]+"${entry_partials[@]}"} | jq -R . | jq -s 'map(select(length > 0))')
    tmp=$(mktemp)
    jq --arg m "$mod" --argjson rm "$removed_json" --argjson ps "$partials_json" --argjson keep "${#kept[@]}" '
      (if $keep == 0 then .modules -= [$m] else . end)
      | .files = ((.files // []) - $rm)
      | .fileHashes = ((.fileHashes // {}) | with_entries(select(.key as $k | ($rm | index($k)) | not)))
      | .mergedFiles = ((.mergedFiles // []) | map(select(.partial as $p | ($ps | index($p)) | not)))' \
      "$manifest" > "$tmp" && mv "$tmp" "$manifest"

    if [ ${#kept[@]} -eq 0 ]; then
      ui_success "Retired module no longer in the repo: $mod (removed ${#removed[@]} file(s))"
    else
      ui_warn "Retired module $mod: removed ${#removed[@]} file(s), kept ${#kept[@]} modified; remove by hand:"
      for f in "${kept[@]}"; do ui_warn "  Kept (modified): ${f#"$claude_dir/"}"; done
    fi
  done
  rm -f "$shipped"
  return 0
}
