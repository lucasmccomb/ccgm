#!/usr/bin/env bash
# CCGM - Settings.json deep merge via jq
# Merges partial settings into a target settings.json

# --- Check jq availability ---
_require_jq() {
  if ! command -v jq &>/dev/null; then
    echo "WARNING: jq is required for settings.json merging but not found." >&2
    echo "  Install: brew install jq (macOS) or apt install jq (Linux)" >&2
    return 1
  fi
  return 0
}

# --- jq helpers shared by merge_settings and prune_settings_hooks ---
# Callers pass --arg hooksdir <claude_dir>/hooks. A command's "script" is a path
# that starts with $HOME/.claude/hooks/, ${HOME}/.claude/hooks/, ~/.claude/hooks/
# or the expanded hooks dir. The path may be quoted (and then may hold spaces).
# Anything else, such as $CLAUDE_PROJECT_DIR/.claude/hooks/x.py, has no script.
# hook_key is the command with one leading interpreter removed, so
# "python3 X" and "X" are one registration; arguments stay significant.
_CCGM_JQ_HOOK_DEFS=$(cat <<'JQ'
def rx_esc: gsub("(?<c>[\\\\.^$*+?()\\[\\]{}|/])"; "\\" + .c);
def hook_anchors: (["$HOME/.claude/hooks/", "${HOME}/.claude/hooks/", "~/.claude/hooks/", ($hooksdir + "/")] | map(rx_esc) | join("|"));
def hook_rel:
  if type != "object" then null else
    (.command // "") as $c
    | ([$c | match("[\"\\x27](?:" + hook_anchors + ")([^\"\\x27]+)[\"\\x27]"; "g") | .captures[0].string]
       + [$c | match("(?:^|\\s)(?:" + hook_anchors + ")(\\S+)"; "g") | .captures[0].string])
    | .[0]
  end;
def cmd_key: if type == "object" then ((.command // tojson) | sub("^(python3?|bash|sh|zsh|node)\\s+"; "")) else tostring end;
JQ
)

# --- Deep merge two JSON files ---
# Usage: merge_settings "/target/settings.json" "/partial/settings.json"
# Merges partial into target with special handling for:
# - permissions.allow: concatenate + deduplicate
# - permissions.deny: concatenate + deduplicate
# - hooks: deep merge (combine hook arrays by event type)
# - Everything else: recursive object merge (partial wins on conflicts)
merge_settings() {
  local target="$1"
  local partial="$2"

  _require_jq || return 1

  if [ ! -f "$partial" ]; then
    echo "WARNING: Partial settings file not found: $partial" >&2
    return 1
  fi

  # If target doesn't exist, just copy the partial
  if [ ! -f "$target" ]; then
    cp "$partial" "$target"
    return 0
  fi

  # Validate both files are valid JSON
  if ! jq empty "$target" 2>/dev/null; then
    echo "ERROR: Invalid JSON in target: $target" >&2
    return 1
  fi
  if ! jq empty "$partial" 2>/dev/null; then
    echo "ERROR: Invalid JSON in partial: $partial" >&2
    return 1
  fi

  # Perform the merge
  local merged
  merged=$(jq -s --arg hooksdir "$HOME/.claude/hooks" "$_CCGM_JQ_HOOK_DEFS"'
    # Order-preserving dedup: keep first occurrence, preserve input order.
    # (jq builtin `unique` sorts, which reshuffles human-curated allow/deny lists.)
    def dedup_ordered:
      reduce .[] as $x ([]; if any(.[]; . == $x) then . else . + [$x] end);

    # Identity of one hook entry within its event: matcher + command with any
    # interpreter prefix removed (see cmd_key), so "python3 X" and "X" are one
    # registration and different arguments are two.
    def hook_key($m):
      cmd_key | $m + "\t" + .;

    # Drop any hook entry whose (matcher, command) already appeared in an
    # earlier group or earlier in the same group; drop groups left empty.
    def dedup_hook_groups:
      reduce .[] as $g ({seen: {}, out: []};
        . as $st
        | ($g.matcher // "") as $m
        | (($g.hooks // []) | reduce .[] as $h ({s: $st.seen, l: []};
            ($h | hook_key($m)) as $k
            | if .s[$k] then . else {s: (.s + {($k): true}), l: (.l + [$h])} end)) as $r
        | {seen: $r.s,
           out: (if ($r.l | length) > 0 then $st.out + [($g | .hooks = $r.l)] else $st.out end)})
      | .out;

    # Custom deep merge function
    def deep_merge(a; b):
      a as $a | b as $b |
      if ($a | type) == "object" and ($b | type) == "object" then
        ($a | keys) + ($b | keys) | unique | map(
          . as $key |
          if ($key == "allow" or $key == "deny") and
             (($a[$key] | type) == "array") and
             (($b[$key] | type) == "array") then
            # Array merge with order-preserving deduplication for allow/deny.
            # Base entries keep their curated order; new unique entries are appended.
            { ($key): (($a[$key] + $b[$key]) | dedup_ordered) }
          elif ($key == "hooks" or $key == "enabledPlugins") and
               (($a[$key] | type) == "object") and
               (($b[$key] | type) == "object") then
            # Deep merge for hooks and plugins
            { ($key): deep_merge($a[$key]; $b[$key]) }
          elif (($a[$key] | type) == "object") and
               (($b[$key] | type) == "object") then
            # Recursive merge for objects
            { ($key): deep_merge($a[$key]; $b[$key]) }
          elif (($a[$key] | type) == "array") and
               (($b[$key] | type) == "array") then
            # Arrays: concatenate and deduplicate, preserving first-seen order.
            # Hook event arrays (PreToolUse, etc.) are deduplicated per
            # (matcher, command), not per group: re-running the installer
            # used to append a group whose membership differed slightly and
            # every command in it then ran twice per event (#1059).
            (($a[$key] + $b[$key]) as $arr
             | if ($arr | length) > 0 and ($arr | all(type == "object" and (.hooks | type) == "array")) then
                 { ($key): ($arr | dedup_hook_groups) }
               else
                 { ($key): ([$arr | .[] | tojson] | dedup_ordered | [.[] | fromjson]) }
               end)
          elif $b | has($key) then
            { ($key): $b[$key] }
          else
            { ($key): $a[$key] }
          end
        ) | add // {}
      elif ($b | type) == "null" then
        $a
      else
        $b
      end;

    # defaultMode belongs under permissions; Claude Code ignores a top-level
    # copy, so a stray one is removed on every merge.
    deep_merge(.[0]; .[1]) | del(.defaultMode)
  ' "$target" "$partial" 2>/dev/null)

  if [ -z "$merged" ]; then
    echo "ERROR: Merge failed for $target + $partial" >&2
    return 1
  fi

  echo "$merged" | jq '.' > "$target"
}

# --- Is a path a symlink into the CCGM root (live or dangling)? ---
# Usage: _link_into_root "/path" "$ccgm_root"
_link_into_root() {
  local f="$1" root="$2" link dir root_phys
  [ -L "$f" ] || return 1
  root_phys=$(cd -P "$root" 2>/dev/null && pwd -P) || root_phys="$root"
  link=$(readlink "$f")
  case "$link" in /*) ;; *) link="$(dirname "$f")/$link" ;; esac
  case "$link" in "$root"/*|"$root_phys"/*) return 0 ;; esac
  dir=$(cd -P "$(dirname "$link")" 2>/dev/null && pwd -P) || return 1
  case "$dir/" in "$root"/*|"$root_phys"/*) return 0 ;; esac
  return 1
}

# --- List hook files under <claude_dir>/hooks that are symlinks into the CCGM root ---
# Usage: list_ccgm_hook_links "$claude_dir" "$ccgm_root"
# Prints one path relative to hooks/ per line. Call it BEFORE
# repair_dangling_symlinks, which deletes the dangling ones, and pass the
# output to prune_settings_hooks in CCGM_PRIOR_HOOK_LINKS. That is how a hook
# deleted upstream still counts as CCGM's on an install with no manifest.
list_ccgm_hook_links() {
  local claude_dir="$1" root="$2" f
  [ -d "$claude_dir/hooks" ] || return 0
  while IFS= read -r f; do
    _link_into_root "$f" "$root" && printf '%s\n' "${f#"$claude_dir/hooks/"}"
  done < <(find "$claude_dir/hooks" -type l 2>/dev/null)
  return 0
}

# --- Prune CCGM-owned hook registrations that are stale ---
# Usage: prune_settings_hooks "/settings.json" "$claude_dir" "$ccgm_root" "$manifest" module...
# Run after the install plan has merged every module. $manifest is the install
# manifest from BEFORE this run (it lists the files the last install wrote).
#
# A script is CCGM's when it sits under <claude_dir>/hooks and is a symlink into
# $ccgm_root, is named in the previous manifest files[], or is listed in
# CCGM_PRIOR_HOOK_LINKS. Ownership then applies per registration. A live
# registration of a CCGM script is stale when
#   - no installed module declares the script at all, or
#   - a module declares it for the same (event, matcher) with a different command
#     (an upstream change of arguments).
# A registration of a CCGM script under an (event, matcher) no module declares
# for it is hand-added and stays. Commands with no $HOME/.claude/hooks script
# are foreign and stay. Duplicates (same event, matcher and command, ignoring an
# interpreter prefix) collapse to the first. Deny entries that match no real
# command (SQL keywords) are dropped.
prune_settings_hooks() {
  local target="$1" claude_dir="$2" ccgm_root="$3" manifest="$4"
  shift 4

  _require_jq || return 1
  [ -f "$target" ] || return 0
  jq empty "$target" 2>/dev/null || return 0
  local hooksdir="$claude_dir/hooks"

  # Declared hooks: every settings merge source of every installed module.
  local partials=() mod mjson src
  for mod in "$@"; do
    mjson="$ccgm_root/modules/$mod/module.json"
    [ -f "$mjson" ] || continue
    while IFS= read -r src; do
      [ -f "$ccgm_root/modules/$mod/$src" ] && partials+=("$ccgm_root/modules/$mod/$src")
    done < <(jq -r '.files // {} | to_entries[] | select(.value.merge == true and .value.target == "settings.json") | .key' "$mjson" 2>/dev/null)
  done
  local declared='[]'
  if [ ${#partials[@]} -gt 0 ]; then
    declared=$(jq -s -c --arg hooksdir "$hooksdir" "$_CCGM_JQ_HOOK_DEFS"'
      [.[] | .hooks // {} | to_entries[] | .key as $e | .value[]? | (.matcher // "") as $m
       | .hooks[]? | select(type == "object")
       | hook_rel as $r | select($r != null) | [$e, $m, $r, cmd_key]]' "${partials[@]}" 2>/dev/null) || declared='[]'
  fi

  # Scripts live settings reference under the hooks dir, then the CCGM-owned subset.
  local owned='[]' rel f
  while IFS= read -r rel; do
    [ -n "$rel" ] || continue
    f="$hooksdir/$rel"
    if _link_into_root "$f" "$ccgm_root" \
       || printf '%s\n' "${CCGM_PRIOR_HOOK_LINKS:-}" | grep -qxF -- "$rel" \
       || { [ -f "$manifest" ] && jq -e --arg f "$f" '(.files // []) | index($f) != null' "$manifest" >/dev/null 2>&1; }; then
      owned=$(jq -c --arg r "$rel" '. + [$r]' <<<"$owned")
    fi
  done < <(jq -r --arg hooksdir "$hooksdir" "$_CCGM_JQ_HOOK_DEFS"'
      [.hooks // {} | .[]? | .[]? | .hooks[]? | hook_rel | select(. != null)] | unique[]' "$target" 2>/dev/null)

  local result
  result=$(jq --arg hooksdir "$hooksdir" --argjson declared "$declared" --argjson owned "$owned" "$_CCGM_JQ_HOOK_DEFS"'
    def stale($e; $m):
      hook_rel as $r | cmd_key as $k
      | $r != null and ($owned | any(. == $r))
        and (([$declared[] | select(.[2] == $r)] | length) == 0
             or (([$declared[] | select(.[0] == $e and .[1] == $m and .[2] == $r)] | length) > 0
                 and ([$declared[] | select(.[0] == $e and .[1] == $m and .[3] == $k)] | length) == 0));
    if (.hooks | type) == "object" then
      .hooks |= with_entries(
        .key as $e
        | .value |= (
            reduce .[] as $g ({seen: {}, out: []};
              . as $st
              | ($g.matcher // "") as $m
              | (($g.hooks // []) | reduce .[] as $h ({s: $st.seen, l: []};
                  ([$e, $m, ($h | cmd_key)] | tojson) as $k
                  | if ($h | type) == "object" and ($h | stale($e; $m)) then .
                    elif .s[$k] then .
                    else {s: (.s + {($k): true}), l: (.l + [$h])} end)) as $r2
              | {seen: $r2.s,
                 out: (if ($r2.l | length) > 0 then $st.out + [($g | .hooks = $r2.l)] else $st.out end)})
            | .out))
      | .hooks |= with_entries(select((.value | length) > 0))
    else . end
    | if (.permissions.deny | type) == "array"
      then .permissions.deny -= ["Bash(DROP:*)", "Bash(TRUNCATE:*)", "Bash(DELETE FROM:*)"]
      else . end
  ' "$target" 2>/dev/null)

  if [ -z "$result" ]; then
    echo "ERROR: Prune failed for $target" >&2
    return 1
  fi
  if [ "$(jq -c . "$target")" != "$(jq -c . <<<"$result")" ]; then
    echo "$result" | jq '.' > "$target"
  fi
}

# --- Record a CCGM-contributed merge partial as a sidecar ---
# Usage: record_merged_partial "/abs/target/settings.json" "/abs/partial.json" "$global_dir"
# Persists the exact (already template-expanded) partial that was merged into a
# merge target so uninstall can later subtract precisely those keys/entries.
# Sidecars live under "${store_dir}/.ccgm-merged/<sha>.json".
# Echoes a single-line JSON object: {"target": "...", "partial": "<sidecar>"}.
# Requires jq.
record_merged_partial() {
  local target="$1"
  local partial_src="$2"
  local store_dir="$3"

  command -v jq &>/dev/null || return 1

  local merged_dir="${store_dir}/.ccgm-merged"
  mkdir -p "$merged_dir"

  # Hash target + content so re-merging the same contribution is idempotent and
  # two different targets never collide.
  local sha
  if command -v shasum &>/dev/null; then
    sha=$( { printf '%s\0' "$target"; cat "$partial_src"; } | shasum -a 256 | awk '{print $1}')
  elif command -v sha256sum &>/dev/null; then
    sha=$( { printf '%s\0' "$target"; cat "$partial_src"; } | sha256sum | awk '{print $1}')
  else
    # Fallback: derive a stable-ish name from the target path only.
    sha=$(printf '%s' "$target" | cksum | awk '{print $1}')
  fi

  local sidecar="${merged_dir}/${sha}.json"
  cp "$partial_src" "$sidecar"

  jq -n -c --arg target "$target" --arg partial "$sidecar" \
    '{target: $target, partial: $partial}'
}

# --- Un-merge a CCGM-contributed partial out of a settings.json ---
# Usage: unmerge_settings "/target/settings.json" "/path/to/contributed-partial.json"
# Inverse of merge_settings. Removes ONLY the keys/entries CCGM contributed,
# leaving any user-authored keys intact. The partial is the exact (template-
# expanded) JSON that was merged in at install time, recorded in the manifest's
# mergedFiles[] array.
#
# Subtraction rules mirror the merge rules:
# - permissions.allow / permissions.deny (and other arrays, e.g. hook event
#     arrays): remove the entries the partial contributed; keep user entries
# - hooks / enabledPlugins / nested objects: recurse, then drop keys that
#     become empty objects so empty scaffolding does not linger
# - scalar / non-array leaf keys: remove only when the live value still equals
#     the contributed value (a user override is left untouched)
#
# After subtraction, if the file reduces to an empty object ({}), it is removed.
# Returns 0 on success. If the target does not exist, this is a no-op (0).
unmerge_settings() {
  local target="$1"
  local partial="$2"

  _require_jq || return 1

  # Nothing to un-merge from a file that is already gone.
  [ -f "$target" ] || return 0

  if [ ! -f "$partial" ]; then
    echo "WARNING: Recorded partial not found, leaving target untouched: $partial" >&2
    return 0
  fi

  if ! jq empty "$target" 2>/dev/null; then
    echo "ERROR: Invalid JSON in target, refusing to un-merge: $target" >&2
    return 1
  fi
  if ! jq empty "$partial" 2>/dev/null; then
    echo "ERROR: Invalid JSON in recorded partial: $partial" >&2
    return 1
  fi

  local result
  result=$(jq -s '
    # subtract(live; contributed) -> live with contributed removed
    def subtract(a; b):
      a as $a | b as $b |
      if ($a | type) == "object" and ($b | type) == "object" then
        # For every key the contribution touched, subtract it from live.
        reduce ($b | keys[]) as $key ($a;
          if ($a | has($key) | not) then
            .
          elif (($a[$key] | type) == "array") and (($b[$key] | type) == "array") then
            # Remove contributed array entries (by value). Keeps user entries.
            ( ($a[$key]) - ($b[$key]) ) as $remaining
            | if ($remaining | length) == 0 then del(.[$key])
              else .[$key] = $remaining end
          elif (($a[$key] | type) == "object") and (($b[$key] | type) == "object") then
            ( subtract($a[$key]; $b[$key]) ) as $nested
            | if ($nested | length) == 0 then del(.[$key])
              else .[$key] = $nested end
          elif ($a[$key] == $b[$key]) then
            # Identical leaf the contribution provided: remove it.
            del(.[$key])
          else
            # User overrode the value after install: leave it alone.
            .
          end
        )
      else
        $a
      end;
    subtract(.[0]; .[1])
  ' "$target" "$partial" 2>/dev/null)

  if [ -z "$result" ]; then
    echo "ERROR: Un-merge failed for $target - $partial" >&2
    return 1
  fi

  # If the file is now an empty object, the user has nothing left here: remove it.
  if [ "$(echo "$result" | jq -c '.')" = "{}" ]; then
    rm -f "$target"
    return 0
  fi

  echo "$result" | jq '.' > "$target"
}

# --- Initialize empty settings.json ---
# Creates a minimal valid settings.json if none exists
init_settings() {
  local target="$1"

  if [ -f "$target" ]; then
    return 0
  fi

  echo '{}' > "$target"
}
