#!/usr/bin/env bash
# Seeded fault for case E9: a hook declared by a module but not registered.
# Leaves a post-install script that deletes one hook registration from each
# preset's settings.json, after the installer wrote it. run.sh sources it.
# Contract: apply the fault inside "$E2E_STATE"; run.sh then runs with the same E2E_STATE.
cat > "${E2E_STATE:?E2E_STATE is not set}/post-install.sh" <<'POST'
if [ -f "$HOME/.claude/settings.json" ] && jq -e '(.hooks // {}) | length > 0' "$HOME/.claude/settings.json" >/dev/null; then
  jq 'del(.hooks[(.hooks | keys[0])][0].hooks[0])' "$HOME/.claude/settings.json" > "$HOME/.claude/settings.json.fault" \
    && mv "$HOME/.claude/settings.json.fault" "$HOME/.claude/settings.json"
fi
POST
echo "E9 fault: one registration deleted from each installed settings.json"
