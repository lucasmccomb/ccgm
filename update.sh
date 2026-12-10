#!/usr/bin/env bash
set -euo pipefail

# CCGM - Update checker
# Checks for upstream changes and optionally re-runs installer

# --- Determine script location ---
CCGM_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# --- Source libraries ---
source "${CCGM_ROOT}/lib/ui.sh"
source "${CCGM_ROOT}/lib/modules.sh"
source "${CCGM_ROOT}/lib/repair.sh"
source "${CCGM_ROOT}/lib/merge.sh"
source "${CCGM_ROOT}/lib/template.sh"
source "${CCGM_ROOT}/lib/retire.sh"

# ============================================================
# Helper: Check installed file drift
# ============================================================
_check_installed_drift() {
  local manifest="${HOME}/.claude/.ccgm-manifest.json"
  if [ ! -f "$manifest" ] || ! command -v jq &>/dev/null; then
    return 0
  fi

  ui_header "Drift Check"

  # Prune symlinks whose source file no longer exists in the CCGM repo
  # (e.g. after a module rename). Missing files surface as drift below
  # and can be reinstalled via the existing "Install missing?" prompt.
  repair_dangling_symlinks "${HOME}/.claude"

  local link_mode
  link_mode=$(jq -r '.linkMode // false' "$manifest" 2>/dev/null)
  local preset
  preset=$(jq -r '.preset // "custom"' "$manifest" 2>/dev/null)
  local drift_count=0

  # --- Check 1: Missing modules (in preset but not installed) ---
  # missing_modules/missing_files are intentionally NOT `local`: bash 3.2 has
  # no namerefs (local -n / declare -n are bash 4.3+). _install_missing below
  # only ever READS these arrays - it never writes them back - so there is
  # nothing for a nameref to buy here; a plain script-scope global shared
  # between this function and _install_missing is simpler than any form of
  # indirection would be.
  missing_modules=()
  if [ "$preset" != "custom" ] && [ -f "${CCGM_ROOT}/presets/${preset}.json" ]; then
    local preset_modules installed_modules
    preset_modules=$(jq -r '.[]' "${CCGM_ROOT}/presets/${preset}.json" 2>/dev/null | sort)
    installed_modules=$(jq -r '.modules[]?' "$manifest" 2>/dev/null | sort)

    while IFS= read -r mod; do
      [ -z "$mod" ] && continue
      missing_modules+=("$mod")
    done < <(comm -23 <(echo "$preset_modules") <(echo "$installed_modules"))

    if [ ${#missing_modules[@]} -gt 0 ]; then
      ui_warn "${#missing_modules[@]} module(s) in '${preset}' preset but not installed:"
      for mod in "${missing_modules[@]}"; do
        local display
        display=$(get_module_display_name "$mod" 2>/dev/null)
        echo "    $mod${display:+ ($display)}"
      done
      drift_count=$((drift_count + ${#missing_modules[@]}))
    fi
  fi

  # --- Check 2: Missing files in installed modules ---
  local installed_modules
  installed_modules=$(jq -r '.modules[]?' "$manifest" 2>/dev/null)
  missing_files=()

  while IFS= read -r mod; do
    [ -z "$mod" ] && continue
    while IFS='|' read -r src target type template merge; do
      local full_src="${CCGM_ROOT}/modules/${mod}/${src}"
      local full_target="${HOME}/.claude/${target}"

      # Skip merge files (settings.json etc) - they're managed differently
      [ "$merge" = "true" ] && continue

      if [ ! -e "$full_target" ]; then
        missing_files+=("${mod}:${target}")
        ui_warn "Missing: $target (from $mod)"
        drift_count=$((drift_count + 1))
      elif [ "$link_mode" = "true" ] && [ ! -L "$full_target" ] && [ "$template" = "false" ]; then
        # In link mode, non-template files should be symlinks
        missing_files+=("${mod}:${target}")
        ui_warn "Not symlinked: $target (from $mod)"
        drift_count=$((drift_count + 1))
      fi
    done < <(get_module_files "$mod" 2>/dev/null)
  done <<< "$installed_modules"

  # --- Check 3: Content drift (copy mode only) ---
  if [ "$link_mode" != "true" ]; then
    while IFS= read -r mod; do
      [ -z "$mod" ] && continue
      while IFS='|' read -r src target type template merge; do
        local full_src="${CCGM_ROOT}/modules/${mod}/${src}"
        local full_target="${HOME}/.claude/${target}"

        if [ -f "$full_target" ] && [ -f "$full_src" ]; then
          if [ "$template" = "false" ] && [ "$merge" = "false" ]; then
            if ! diff -q "$full_src" "$full_target" &>/dev/null; then
              ui_warn "Content drift: $target"
              drift_count=$((drift_count + 1))
            fi
          fi
        fi
      done < <(get_module_files "$mod" 2>/dev/null)
    done <<< "$installed_modules"
  else
    ui_info "Link mode: existing symlinks auto-update with repo changes"
  fi

  # --- Check 4: Retired modules (installed, but removed from the repo) ---
  local retired_mod
  if retire_root_ok "$manifest" "$CCGM_ROOT"; then
    local kept_n
    while IFS= read -r retired_mod; do
      [ -z "$retired_mod" ] && continue
      kept_n=$(retired_module_kept_count "${HOME}/.claude" "$manifest" "$CCGM_ROOT" "$retired_mod")
      if [ "$kept_n" -gt 0 ]; then
        ui_warn "Retired module $retired_mod: $kept_n file(s) kept, remove by hand"
      else
        ui_warn "Retired module still installed: $retired_mod (removed from the repo; run update.sh --prune)"
      fi
      drift_count=$((drift_count + 1))
    done < <(list_retired_modules "$manifest" "$CCGM_ROOT")
    while IFS= read -r retired_mod; do
      [ -z "$retired_mod" ] && continue
      ui_warn "Removed module $retired_mod not found in git history; nothing retired"
      drift_count=$((drift_count + 1))
    done < <(list_unknown_modules "$manifest" "$CCGM_ROOT")
  fi

  # --- Report ---
  if [ $drift_count -eq 0 ]; then
    ui_success "No drift detected - installation is complete and current"
  else
    ui_warn "$drift_count issue(s) found"
  fi

  # --- Offer to fix ---
  if [ ${#missing_modules[@]} -gt 0 ] || [ ${#missing_files[@]} -gt 0 ]; then
    echo ""
    if ui_confirm "Install missing modules/files now?"; then
      _install_missing "$link_mode"
    else
      ui_info "Run ./start.sh to do a full reinstall"
    fi
  fi
}

# ============================================================
# Helper: Install missing modules and files
#
# Reads the missing_modules/missing_files arrays set by
# _check_installed_drift above (script-scope globals, not `local` -
# see the comment there). No indirection (local -n / declare -n) is
# used here - namerefs are bash 4.3+, and this installer's floor is
# bash 3.2. This function only reads missing_modules/missing_files, so
# a plain shared global is simpler than any indirection would be.
# ============================================================
_install_missing() {
  local link_mode="$1"
  local installed_count=0

  # Install files from missing modules
  for mod in ${missing_modules[@]+"${missing_modules[@]}"}; do
    ui_info "Installing module: $mod"
    while IFS='|' read -r src target type template merge; do
      local full_src="${CCGM_ROOT}/modules/${mod}/${src}"
      local full_target="${HOME}/.claude/${target}"

      mkdir -p "$(dirname "$full_target")"

      if [ "$merge" = "true" ]; then
        # Skip merge files (settings.json) - too complex for incremental install
        ui_info "  Skipped (merge): $target"
        continue
      fi

      [ -e "$full_target" ] && rm -f "$full_target"

      if [ "$link_mode" = "true" ] && [ "$template" = "false" ]; then
        ln -s "$full_src" "$full_target"
        ui_success "  Linked: $target"
      else
        cp "$full_src" "$full_target"
        ui_success "  Copied: $target"
      fi
      installed_count=$((installed_count + 1))
    done < <(get_module_files "$mod" 2>/dev/null)
  done

  # Fix missing/unsymlinked files in already-installed modules
  for entry in ${missing_files[@]+"${missing_files[@]}"}; do
    local mod="${entry%%:*}"
    local target="${entry#*:}"

    # Skip if this module was just fully installed above
    local already_done=false
    for m in ${missing_modules[@]+"${missing_modules[@]}"}; do
      [ "$m" = "$mod" ] && already_done=true
    done
    [ "$already_done" = true ] && continue

    # Find the source for this target
    while IFS='|' read -r src file_target type template merge; do
      [ "$file_target" != "$target" ] && continue
      local full_src="${CCGM_ROOT}/modules/${mod}/${src}"
      local full_target="${HOME}/.claude/${target}"

      mkdir -p "$(dirname "$full_target")"
      [ -e "$full_target" ] && rm -f "$full_target"

      if [ "$link_mode" = "true" ] && [ "$template" = "false" ]; then
        ln -s "$full_src" "$full_target"
        ui_success "  Linked: $target"
      else
        cp "$full_src" "$full_target"
        ui_success "  Copied: $target"
      fi
      installed_count=$((installed_count + 1))
    done < <(get_module_files "$mod" 2>/dev/null)
  done

  # Update manifest with newly installed modules
  if [ ${#missing_modules[@]} -gt 0 ]; then
    local manifest="${HOME}/.claude/.ccgm-manifest.json"
    local tmp_manifest
    tmp_manifest=$(mktemp)

    # Add missing modules to the modules array
    local new_modules_json
    new_modules_json=$(printf '%s\n' "${missing_modules[@]}" | jq -R . | jq -s .)
    jq --argjson new "$new_modules_json" '.modules = (.modules + $new | unique)' "$manifest" > "$tmp_manifest"

    # Add new file paths to the files array
    for mod in "${missing_modules[@]}"; do
      while IFS='|' read -r src target type template merge; do
        [ "$merge" = "true" ] && continue
        local full_target="${HOME}/.claude/${target}"
        new_modules_json=$(jq --arg f "$full_target" '.files += [$f] | .files = (.files | unique)' "$tmp_manifest")
        echo "$new_modules_json" > "$tmp_manifest"
      done < <(get_module_files "$mod" 2>/dev/null)
    done

    mv "$tmp_manifest" "$manifest"
    ui_success "Updated manifest with ${#missing_modules[@]} new module(s)"
  fi

  echo ""
  ui_success "Installed $installed_count file(s)"
}

# ============================================================
# Helper: Offer to re-run installer
# ============================================================
_offer_reinstall() {
  echo ""
  ui_header "Re-install"

  # Check if a manifest exists
  local manifest="${HOME}/.claude/.ccgm-manifest.json"
  if [ -f "$manifest" ] && command -v jq &>/dev/null; then
    local prev_preset prev_scope prev_link
    prev_preset=$(jq -r '.preset // "custom"' "$manifest")
    prev_scope=$(jq -r '.scope // "global"' "$manifest")
    prev_link=$(jq -r '.linkMode // false' "$manifest")

    ui_info "Previous installation:"
    ui_info "  Preset: $prev_preset"
    ui_info "  Scope: $prev_scope"
    ui_info "  Link mode: $prev_link"
    echo ""

    if ui_confirm "Re-run installer with same settings?"; then
      local args=("--preset" "$prev_preset" "--scope" "$prev_scope")
      if [ "$prev_link" = "true" ]; then
        args+=("--link")
      fi
      exec "${CCGM_ROOT}/start.sh" "${args[@]}"
    else
      ui_info "Run ./start.sh to configure a new installation."
    fi
  else
    if ui_confirm "Run the installer to apply updates?"; then
      exec "${CCGM_ROOT}/start.sh"
    else
      ui_info "Run ./start.sh when ready to apply updates."
    fi
  fi
}

# ============================================================
# Helper: Migrate legacy ~/.claude/mcp.json (issue #427)
# Current Claude Code reads MCP config from ~/.claude.json (managed by the
# `claude mcp` CLI), not ~/.claude/mcp.json. Pre-#427 CCGM docs told users
# to hand-edit the legacy file; entries there are silently ignored.
# This re-registers each entry via `claude mcp add-json --scope user`.
# ============================================================
_migrate_legacy_mcp_json() {
  local legacy="${HOME}/.claude/mcp.json"
  [ ! -f "$legacy" ] && return 0

  local migrate_script="${CCGM_ROOT}/lib/mcp-migrate.sh"
  if [ ! -x "$migrate_script" ]; then
    return 0
  fi

  ui_header "Legacy MCP Migration"
  ui_info "Found ${legacy} - current Claude Code reads ~/.claude.json instead."
  ui_info "Re-registering entries via 'claude mcp add-json --scope user'."
  echo ""
  bash "$migrate_script" "$legacy" || ui_warn "Some entries failed; see output above."
  echo ""
}

# ============================================================
# --prune: sync new module files and hook registrations into the live install
# (_sync_modules), then remove stale CCGM state, nothing else.
# Deletes dangling symlinks and the hook registrations CCGM owns that no
# installed module declares, and collapses duplicates (prune_settings_hooks in
# lib/merge.sh). Modules come from the install manifest, so modules added with
# --add stay. It never re-runs the installer: .ccgm.env, identity files,
# defaultMode, brew and the shell rc file are untouched. tools/run/wave-gate.sh
# passes it.
# ============================================================
PRUNE=false

# Sync the install with the checkout for the modules the manifest lists:
# install files they ship that the install lacks, and merge the hook
# registrations their settings partials declare that live settings lack.
# Only absent targets are written, so hand edits stay; only the "hooks" key of
# a partial is merged, and settings.json is rewritten only when its hooks change,
# so defaultMode, permissions and key order stay. The manifest gains only the
# files this run installs and its merge records, so uninstall finds them and
# leaves the user's files. A corrupt settings.json is an error (return 1). Global scope
# only, like the rest of --prune. Modules outside the manifest are not touched.
_sync_modules() {
  local claude_dir="$1" manifest="$2"; shift 2
  local link_mode parse_err env_file="${claude_dir}/.ccgm.env" settings="${claude_dir}/settings.json"
  link_mode=$(jq -r '.linkMode // false' "$manifest")
  if [ -f "$settings" ] && ! parse_err=$(jq empty "$settings" 2>&1); then
    ui_error "$settings is not valid JSON: $(printf '%s' "$parse_err" | head -1)" >&2
    return 1
  fi

  local mod src target template merge full_src full_target tmp live merged_entry
  local new_files=() new_merged=() new_hashes=() synced=0
  for mod in "$@"; do
    [ -f "${CCGM_ROOT}/modules/${mod}/module.json" ] || continue
    get_module_scope "$mod" | grep -qx global || continue
    while IFS='|' read -r src target _ template merge; do
      full_src="${CCGM_ROOT}/modules/${mod}/${src}"
      full_target="${claude_dir}/${target}"
      [ -f "$full_src" ] || continue
      if [ "$merge" = "true" ]; then
        [ "$target" = "settings.json" ] || continue
        tmp=$(mktemp)
        cp "$full_src" "$tmp"
        [ "$template" = "true" ] && expand_templates "$tmp" "$env_file"
        # Keep only "hooks"; a partial without hooks has nothing to merge.
        if ! jq -e '.hooks' "$tmp" >/dev/null 2>&1; then rm -f "$tmp"; continue; fi
        jq '{hooks: .hooks}' "$tmp" > "${tmp}.hooks" && mv "${tmp}.hooks" "$tmp"
        # Merge into a scratch copy and write back only "hooks", and only when
        # it changed: merge_settings re-sorts keys and drops a top-level
        # defaultMode, which this step must not do to the live file.
        live="${tmp}.live"
        if [ -f "$settings" ]; then cp "$settings" "$live"; else echo '{}' > "$live"; fi
        merge_settings "$live" "$tmp"
        if [ "$(jq -c '.hooks' "$live")" != "$(jq -c '.hooks // null' "$settings" 2>/dev/null || echo null)" ]; then
          if [ -f "$settings" ]; then
            jq --slurpfile n "$live" '.hooks = $n[0].hooks' "$settings" > "${tmp}.out"
          else
            jq '{hooks: .hooks}' "$live" > "${tmp}.out"
          fi
          mv "${tmp}.out" "$settings"
          merged_entry=$(record_merged_partial "$settings" "$tmp" "$claude_dir")
          [ -n "$merged_entry" ] && new_merged+=("$merged_entry")
          ui_success "Merged new registrations from $mod"
          synced=$((synced + 1))
        fi
        rm -f "$live"
        rm -f "$tmp"
        continue
      fi
      # Never touch or record a file that exists: it is the user's or an earlier install's.
      { [ -e "$full_target" ] || [ -L "$full_target" ]; } && continue
      mkdir -p "$(dirname "$full_target")"
      if [ "$link_mode" = "true" ] && [ "$template" = "false" ]; then
        ln -s "$full_src" "$full_target"
        ui_success "Linked: $target (from $mod)"
      else
        cp "$full_src" "$full_target"
        [ "$template" = "true" ] && expand_templates "$full_target" "$env_file"
        ui_success "Copied: $target (from $mod)"
      fi
      new_files+=("$full_target")
      [ -L "$full_target" ] || new_hashes+=("${full_target}	$(ccgm_sha256 "$full_target")")
      synced=$((synced + 1))
    done < <(get_module_files "$mod")
  done

  [ "$synced" -gt 0 ] || return 0
  local files_json='[]' merged_json='[]' hashes_json='{}' tmp_manifest
  [ ${#new_hashes[@]} -gt 0 ] && hashes_json=$(printf '%s\n' "${new_hashes[@]}" \
    | jq -R -s '[split("\n")[] | select(length > 0) | split("\t") | {(.[0]): .[1]}] | add')
  [ ${#new_files[@]} -gt 0 ] && files_json=$(printf '%s\n' "${new_files[@]}" | jq -R . | jq -s .)
  [ ${#new_merged[@]} -gt 0 ] && merged_json=$(printf '%s\n' "${new_merged[@]}" | jq -s .)
  tmp_manifest=$(mktemp)
  jq --argjson f "$files_json" --argjson m "$merged_json" --argjson h "$hashes_json" \
    '.files = ((.files // []) + $f | unique)
     | .fileHashes = ((.fileHashes // {}) + $h)
     | .mergedFiles = ((.mergedFiles // []) + $m | unique_by(.target + "|" + .partial))' \
    "$manifest" > "$tmp_manifest" && mv "$tmp_manifest" "$manifest"
}

_prune_only() {
  local claude_dir="${HOME}/.claude" manifest="${HOME}/.claude/.ccgm-manifest.json"
  if [ ! -f "$manifest" ] || ! command -v jq &>/dev/null; then
    ui_warn "--prune needs jq and an install manifest ($manifest); nothing pruned."
    return 0
  fi

  ui_header "Prune"
  normalize_file_hashes "$manifest"
  # Retired modules' files are not CCGM-owned for the hook prune below: retire_modules
  # has already un-merged the registrations their install added, so any that remain
  # are the user's (or belong to a kept file).
  local owned_manifest retired_rels retired_mod f
  owned_manifest=$(mktemp)
  manifest_without_retired_files "$claude_dir" "$manifest" "$CCGM_ROOT" > "$owned_manifest"
  retired_rels=""
  while IFS= read -r retired_mod; do
    [ -n "$retired_mod" ] || continue
    while IFS= read -r f; do
      case "$f" in "$claude_dir"/hooks/*) retired_rels="${retired_rels}${f#"$claude_dir/hooks/"}"$'\n' ;; esac
    done < <(retired_module_files "$claude_dir" "$manifest" "$CCGM_ROOT" "$retired_mod")
  done < <(list_retired_modules "$manifest" "$CCGM_ROOT")
  if [ -n "$retired_rels" ]; then
    CCGM_PRIOR_HOOK_LINKS=$(printf '%s\n' "${CCGM_PRIOR_HOOK_LINKS:-}" | grep -vxF -f <(printf '%s' "$retired_rels") || true)
    export CCGM_PRIOR_HOOK_LINKS
  fi

  repair_dangling_symlinks "$claude_dir"
  retire_modules "$claude_dir" "$manifest" "$CCGM_ROOT"
  local modules=() mod
  while IFS= read -r mod; do
    [ -n "$mod" ] && modules+=("$mod")
  done < <(jq -r '.modules[]?' "$manifest")
  _sync_modules "$claude_dir" "$manifest" ${modules[@]+"${modules[@]}"} || return 1
  prune_settings_hooks "${claude_dir}/settings.json" "$claude_dir" "$CCGM_ROOT" "$owned_manifest" ${modules[@]+"${modules[@]}"} \
    && ui_success "Pruned stale hook registrations"
}

# ============================================================
# Main
# ============================================================
main() {
  local arg
  for arg in "$@"; do
    [ "$arg" = "--prune" ] && PRUNE=true
  done
  # Before anything repairs symlinks: hooks that were links into this checkout.
  if [ "$PRUNE" = true ]; then
    CCGM_PRIOR_HOOK_LINKS=$(list_ccgm_hook_links "${HOME}/.claude" "$CCGM_ROOT")
    export CCGM_PRIOR_HOOK_LINKS
  fi

  # Step 0: Migrate legacy MCP config if present (idempotent; skips on empty)
  _migrate_legacy_mcp_json

  # Step 1: Check for CCGM repo updates
  ui_header "CCGM Update Check"

  # Verify we're in a git repo
  if ! git -C "$CCGM_ROOT" rev-parse --is-inside-work-tree &>/dev/null; then
    ui_error "CCGM directory is not a git repository: $CCGM_ROOT"
    ui_info "Cannot check for updates without git history."
    exit 1
  fi

  # Fetch latest
  ui_info "Fetching latest changes..."
  if ! git -C "$CCGM_ROOT" fetch origin 2>/dev/null; then
    ui_error "Failed to fetch from remote. Check your network connection."
    exit 1
  fi

  # Compare local vs remote
  local local_head remote_head
  local_head=$(git -C "$CCGM_ROOT" rev-parse HEAD 2>/dev/null)
  remote_head=$(git -C "$CCGM_ROOT" rev-parse origin/main 2>/dev/null || echo "")

  if [ -z "$remote_head" ]; then
    ui_warn "Could not determine remote HEAD. Skipping update check."
    exit 0
  fi

  if [ "$local_head" = "$remote_head" ]; then
    ui_success "CCGM is up to date!"
    echo ""
    # --prune first: _sync_modules is then the only writer of new files, so
    # templates are expanded; the drift check's installer would not expand them.
    [ "$PRUNE" = true ] && { _prune_only || exit 1; }
    _check_installed_drift
    exit 0
  fi

  # Show what changed
  ui_info "Updates available!"
  echo ""
  local behind_count
  behind_count=$(git -C "$CCGM_ROOT" rev-list --count HEAD..origin/main 2>/dev/null || echo "?")
  ui_info "$behind_count new commit(s) on origin/main"
  echo ""

  # Show commit log
  git -C "$CCGM_ROOT" log --oneline HEAD..origin/main 2>/dev/null | while IFS= read -r line; do
    echo "  $line"
  done
  echo ""

  # Step 2: Show changed files
  ui_header "Changed Files"

  local changed_files
  changed_files=$(git -C "$CCGM_ROOT" diff --name-only HEAD..origin/main 2>/dev/null)

  if [ -n "$changed_files" ]; then
    local module_changes=()
    local preset_changes=()
    local installer_changes=()
    local other_changes=()

    while IFS= read -r file; do
      case "$file" in
        modules/*) module_changes+=("$file") ;;
        presets/*) preset_changes+=("$file") ;;
        start.sh|update.sh|uninstall.sh|lib/*) installer_changes+=("$file") ;;
        *) other_changes+=("$file") ;;
      esac
    done <<< "$changed_files"

    if [ ${#module_changes[@]} -gt 0 ]; then
      ui_info "Module changes (${#module_changes[@]} files):"
      for f in "${module_changes[@]}"; do echo "  $f"; done
    fi

    if [ ${#preset_changes[@]} -gt 0 ]; then
      ui_info "Preset changes (${#preset_changes[@]} files):"
      for f in "${preset_changes[@]}"; do echo "  $f"; done
    fi

    if [ ${#installer_changes[@]} -gt 0 ]; then
      ui_info "Installer changes (${#installer_changes[@]} files):"
      for f in "${installer_changes[@]}"; do echo "  $f"; done
    fi

    if [ ${#other_changes[@]} -gt 0 ]; then
      ui_info "Other changes (${#other_changes[@]} files):"
      for f in "${other_changes[@]}"; do echo "  $f"; done
    fi
  fi

  # Step 3: Offer to update
  echo ""

  if ui_confirm "Pull latest changes?"; then
    ui_info "Pulling changes..."
    if git -C "$CCGM_ROOT" pull --ff-only origin main 2>/dev/null; then
      ui_success "Updated to latest version!"
    else
      ui_warn "Fast-forward pull failed. You may need to resolve conflicts manually."
      ui_info "  cd $CCGM_ROOT && git pull origin main"
      exit 1
    fi
  else
    ui_info "Skipped pull. Run 'git -C $CCGM_ROOT pull origin main' to update manually."
    exit 0
  fi

  # Step 4: Re-run installer
  if [ "$PRUNE" = true ]; then
    _prune_only || exit 1
  else
    _offer_reinstall
  fi
}

# Only run main when executed directly (./update.sh, bash update.sh) - not
# when sourced (tests/test-installer.sh sources this file to drive
# _check_installed_drift/_install_missing directly, bash-3.2-only, without
# triggering a live git fetch or the rest of the interactive flow).
if [ "${BASH_SOURCE[0]}" = "${0}" ]; then
  main "$@"
fi
