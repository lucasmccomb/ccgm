# Legacy install fixture

A synthetic copy of the install layout CCGM wrote before the hash manifest existed. Case E10 (Upgrade) installs over it. Every path, module name, hook name and id here is invented.

`home/` stands in for a user's home directory. It holds:

- `.claude/settings.json` with six legacy hook entries from three invented modules (`fixture-guard`, `fixture-log`, `fixture-sync`).
- One duplicate registration: `fixture-alpha.py` appears twice under `PreToolUse`, as a repeated install leaves it.
- One hand-added hook, `local-notify.py`, under `UserPromptSubmit`. No sidecar records it, so an upgrade must keep it.
- `.claude/.ccgm-merged/<sha>.json`: one sidecar merge file per module, as `lib/merge.sh` `record_merged_partial` writes them.
- `.claude/.ccgm-manifest.json` in the old format: modules, files and mergedFiles, with no per-file hashes.
- `.claude/hooks/`: one inert script per registered hook.

`__HOME__` and `__CCGM_ROOT__` are placeholders. A test copies `home/` into a temp dir and replaces them with the temp home and the CCGM checkout.
