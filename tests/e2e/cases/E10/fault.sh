#!/usr/bin/env bash
# Seeded fault for case E10: the prune step skipped.
# Leaves a post-install script that puts the legacy registrations back, as if
# the installer had never removed them. run.sh sources it after the upgrade.
# Contract: apply the fault inside "$E2E_STATE"; run.sh then runs with the same E2E_STATE.
cat > "${E2E_STATE:?E2E_STATE is not set}/post-install.sh" <<'POST'
jq --arg c 'python3 $HOME/.claude/hooks/fixture-alpha.py' \
  '.hooks.PreToolUse = ((.hooks.PreToolUse // []) + [{matcher: "Bash", hooks: [{type: "command", command: $c, timeout: 5000}]}])' \
  "$HOME/.claude/settings.json" > "$HOME/.claude/settings.json.fault" \
  && mv "$HOME/.claude/settings.json.fault" "$HOME/.claude/settings.json"
POST
echo "E10 fault: a legacy registration restored after the upgrade"
