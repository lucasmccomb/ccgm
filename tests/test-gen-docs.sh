#!/usr/bin/env bash
set -uo pipefail

# Tests for lib/gen-docs.py (issue #1182): generation, idempotence, --check
# clean / drift, missing marker, and a clean run on the real tree.

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
GEN="$REPO_ROOT/lib/gen-docs.py"
PASS=0
FAIL=0

ok()   { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail() { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

expect_exit() { # name expected actual
  if [ "$3" -eq "$2" ]; then ok "$1"; else fail "$1 (expected exit $2, got $3)"; fi
}

# A tiny repo: two modules, two presets, and the four docs holding empty blocks.
new_root() {
  local r
  r="$(mktemp -d)"
  mkdir -p "$r/modules/alpha/commands" "$r/modules/beta/skills/bsk" "$r/presets" "$r/docs"
  cat > "$r/modules/alpha/module.json" <<'JSON'
{"name":"alpha","displayName":"Alpha","description":"Alpha does a thing. It also does more.","category":"core","scope":["global"],"dependencies":[],
 "files":{"commands/hello.md":{"target":"commands/hello.md","type":"command"},"rules/a.md":{"target":"rules/a.md","type":"rule"}}}
JSON
  cat > "$r/modules/beta/module.json" <<'JSON'
{"name":"beta","displayName":"Beta","description":"Beta helps.","category":"patterns","scope":["global"],"dependencies":["alpha"],"status":"beta",
 "files":{"skills/bsk/SKILL.md":{"target":"skills/bsk/SKILL.md","type":"skill"},"hooks/h.py":{"target":"hooks/h.py","type":"hook"},"settings.partial.json":{"target":"settings.json","type":"config","merge":true}}}
JSON
  printf -- '---\ndescription: Say hello to the user\n---\n# /hello\n' > "$r/modules/alpha/commands/hello.md"
  printf -- '---\nname: bsk\ndescription: >\n  Folded skill text\n  across lines.\n---\n# bsk\n' > "$r/modules/beta/skills/bsk/SKILL.md"
  mkdir -p "$r/modules/beta/hooks"
  cat > "$r/modules/beta/settings.partial.json" <<'JSON'
{"hooks":{"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":"python3 $HOME/.claude/hooks/h.py"}]}],"SessionStart":[{"hooks":[{"type":"command","command":"python3 $HOME/.claude/hooks/h.py"}]}]}}
JSON
  printf 'Intro.\n<!-- ccgm:generated hooks-table -->\n<!-- /ccgm:generated hooks-table -->\n' > "$r/docs/hooks.md"
  cat > "$r/docs/capability-clusters.json" <<'JSON'
{"clusters":[{"name":"Greeting","items":["hello","bsk"],"extras":[{"use":"built-in `/wave`","when":"Wave at the user."}],"decision":"Say hello with `/hello`."}]}
JSON
  echo '["alpha"]' > "$r/presets/minimal.json"
  echo '["alpha","beta"]' > "$r/presets/full.json"
  echo '{"minimal":"Small.","full":"Everything."}' > "$r/docs/preset-descriptions.json"
  printf '<!-- ccgm:generated module-count -->0<!-- /ccgm:generated module-count --> in <!-- ccgm:generated category-count -->0<!-- /ccgm:generated category-count -->\n<!-- ccgm:generated modules-catalog -->\n<!-- /ccgm:generated modules-catalog -->\n' > "$r/docs/modules.md"
  printf '<!-- ccgm:generated command-count -->0<!-- /ccgm:generated command-count -->\n<!-- ccgm:generated commands-catalog -->\n<!-- /ccgm:generated commands-catalog -->\n' > "$r/docs/commands.md"
  printf 'Intro.\n<!-- ccgm:generated presets-catalog -->\n<!-- /ccgm:generated presets-catalog -->\n' > "$r/docs/presets.md"
  cat > "$r/README.md" <<'MD'
CCGM has <!-- ccgm:generated module-count -->0<!-- /ccgm:generated module-count --> modules, <!-- ccgm:generated command-count -->0<!-- /ccgm:generated command-count --> commands, <!-- ccgm:generated hook-count -->0<!-- /ccgm:generated hook-count --> hooks.
<!-- ccgm:generated readme-presets -->
<!-- /ccgm:generated readme-presets -->
<!-- ccgm:generated readme-catalog -->
<!-- /ccgm:generated readme-catalog -->
MD
  echo "$r"
}

# run <root> [args...]: prints the exit code; stderr lands in <root>/stderr.
run() {
  local root="$1"
  shift
  python3 "$GEN" --root "$root" "$@" >/dev/null 2>"$root/stderr"
  echo $?
}

echo "=== gen-docs ==="

R="$(new_root)"
expect_exit "--check on empty blocks exits 1" 1 "$(run "$R" --check)"
expect_exit "generate exits 0" 0 "$(run "$R")"
expect_exit "--check after generate exits 0" 0 "$(run "$R" --check)"

if grep -q '| \[alpha\]' "$R/docs/modules.md" && grep -q 'Alpha does a thing' "$R/docs/modules.md"; then
  ok "modules catalog has the alpha row"; else fail "modules catalog has the alpha row"; fi
if grep -q 'Folded skill text across lines.' "$R/docs/commands.md"; then
  ok "folded skill description is parsed"; else fail "folded skill description is parsed"; fi
if grep -q 'Say hello to the user' "$R/docs/commands.md"; then
  ok "command description comes from frontmatter"; else fail "command description comes from frontmatter"; fi
if grep -q 'CCGM has <!-- ccgm:generated module-count -->2<!--' "$R/README.md"; then
  ok "inline module count is 2"; else fail "inline module count is 2"; fi
if grep -q '`alpha`, `beta`' "$R/docs/presets.md"; then
  ok "preset module list is rendered"; else fail "preset module list is rendered"; fi

cp "$R/docs/modules.md" "$R/before"
run "$R" >/dev/null
if cmp -s "$R/before" "$R/docs/modules.md"; then ok "second run changes nothing"; else fail "second run changes nothing"; fi

# Planted drift: a hand edit inside a block, then a changed manifest.
sed -i.bak 's/Alpha does a thing/Hand edit/' "$R/docs/modules.md"
expect_exit "--check on hand edit exits 1" 1 "$(run "$R" --check)"
if grep -q 'docs/modules.md' "$R/stderr"; then ok "--check names the stale file"; else fail "--check names the stale file"; fi
run "$R" >/dev/null
sed -i.bak 's/"Beta helps."/"Beta helps a lot."/' "$R/modules/beta/module.json"
expect_exit "--check after manifest change exits 1" 1 "$(run "$R" --check)"
if grep -q 'docs/modules.md' "$R/stderr"; then ok "manifest drift names docs/modules.md"; else fail "manifest drift names docs/modules.md"; fi

# Hook table (docs/hooks.md): one row per hook with module and events.
run "$R" >/dev/null
if grep -q '| `h.py` | beta | PreToolUse, SessionStart |' "$R/docs/hooks.md"; then
  ok "hooks table lists h.py with its module and events"; else fail "hooks table lists h.py with its module and events"; fi
sed -i.bak 's/| beta |/| nobody |/' "$R/docs/hooks.md"
expect_exit "--check on a hand-edited hooks table exits 1" 1 "$(run "$R" --check)"
run "$R" >/dev/null

# Capability map: generated from docs/capability-clusters.json plus frontmatter.
MAP="$R/modules/capability-router/skills/capability-map/SKILL.md"
if [ -f "$MAP" ] && grep -q '^name: capability-map$' "$MAP" \
  && grep -q '| `/hello` | Say hello to the user | alpha |' "$MAP" \
  && grep -q '| `/bsk` | Folded skill text across lines. | beta |' "$MAP" \
  && grep -q 'Wave at the user.' "$MAP" && grep -q 'Say hello with `/hello`.' "$MAP"; then
  ok "capability map rows come from frontmatter and the clusters file"; else fail "capability map rows come from frontmatter and the clusters file"; fi
expect_exit "--check after generate (with the map) exits 0" 0 "$(run "$R" --check)"
sed -i.bak 's/Say hello to the user/Greet the user/' "$R/modules/alpha/commands/hello.md"
expect_exit "--check after a description change exits 1" 1 "$(run "$R" --check)"
if grep -q 'capability-map/SKILL.md' "$R/stderr"; then ok "--check names the stale capability map"; else fail "--check names the stale capability map"; fi
run "$R" >/dev/null
if grep -q '| `/hello` | Greet the user | alpha |' "$MAP"; then ok "regenerate picks up the new description"; else fail "regenerate picks up the new description"; fi
echo '{"clusters":[{"name":"X","items":["nosuchcommand"]}]}' > "$R/docs/capability-clusters.json"
expect_exit "an unknown item in a cluster exits 2" 2 "$(run "$R")"
if grep -q 'nosuchcommand' "$R/stderr"; then ok "the error names the unknown item"; else fail "the error names the unknown item"; fi

# A missing marker is a usage error, not silent success.
printf 'no markers\n' > "$R/docs/presets.md"
expect_exit "missing marker exits 2" 2 "$(run "$R" --check)"

# Bring-up: the map is a declared skill that does not exist yet (deleted, or a
# merge conflict removed it). The generator must rebuild it, not crash.
R2="$(new_root)"
mkdir -p "$R2/modules/capability-router"
cat > "$R2/modules/capability-router/module.json" <<'JSON'
{"name":"capability-router","displayName":"CR","description":"Router.","category":"commands","scope":["global"],"dependencies":[],
 "files":{"skills/capability-map/SKILL.md":{"target":"skills/capability-map/SKILL.md","type":"skill"}}}
JSON
MAP2="$R2/modules/capability-router/skills/capability-map/SKILL.md"
expect_exit "generate with the declared map file missing exits 0" 0 "$(run "$R2")"
if [ -f "$MAP2" ] && grep -q '^name: capability-map$' "$MAP2"; then ok "the missing map file is rebuilt"; else fail "the missing map file is rebuilt"; fi
expect_exit "--check after the rebuild exits 0" 0 "$(run "$R2" --check)"
rm -rf "$R2"

# Real tree.
python3 "$GEN" --check >/dev/null 2>&1
expect_exit "real tree is in sync" 0 "$?"

rm -rf "$R"
echo "gen-docs: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
