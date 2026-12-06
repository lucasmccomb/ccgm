#!/usr/bin/env bash
# Test suite for the three prose-rule checks in enforce-git-workflow.py
# (issue #1182):
#   1. stash creation is denied          (bypass: ALLOW_GIT_STASH=1)
#   2. AI attribution in commit messages (bypass: ALLOW_AI_ATTRIBUTION=1)
#   3. [DEBUG-xxxx] tags in committed content (bypass: ALLOW_DEBUG_TAG=1)
#
# Run: bash modules/hooks/tests/test-git-rule-checks.sh

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODULE_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
HOOK="${MODULE_ROOT}/hooks/enforce-git-workflow.py"

PASS=0
FAIL=0

assert_eq() {
    if [ "$1" = "$2" ]; then
        PASS=$((PASS + 1))
    else
        FAIL=$((FAIL + 1))
        echo "FAIL: $3"
        echo "  expected: $2"
        echo "  actual:   $1"
    fi
}

assert_contains() {
    case "$1" in
        *"$2"*) PASS=$((PASS + 1)) ;;
        *)
            FAIL=$((FAIL + 1))
            echo "FAIL: $3"
            echo "  expected substring: $2"
            echo "  actual: $1"
            ;;
    esac
}

TMP=$(mktemp -d -t git-rule-checks.XXXXXX)
trap 'rm -rf "${TMP}"' EXIT

# The tag is built at run time so this file never holds a literal tag.
TAG="[DEBUG-$(printf 'ab12')]"

new_repo() {
    local name="$1"
    git init -q -b main "${TMP}/${name}"
    (
        cd "${TMP}/${name}" || exit 1
        git config user.email a@b
        git config user.name a
        git config core.hooksPath /dev/null
        printf 'one\n' > a.txt
        git add . && git commit -q -m init
        git checkout -q -b feat-x
    )
    echo "${TMP}/${name}"
}

# run_hook <repo> <command> [env assignment] -> exit code
run_hook() {
    local repo="$1" command="$2" extra="${3:-}"
    (
        cd "${repo}" || exit 1
        [ -n "${extra}" ] && export "${extra?}"
        python3 -c "
import json, sys
sys.stdout.write(json.dumps({'session_id': 't', 'tool_name': 'Bash',
    'tool_input': {'command': sys.argv[1]}, 'cwd': sys.argv[2]}))
" "${command}" "${repo}" | python3 "${HOOK}" >/dev/null 2>&1
    )
    echo $?
}

# run_hook_err <repo> <command> -> stderr text
run_hook_err() {
    local repo="$1" command="$2"
    (
        cd "${repo}" || exit 1
        python3 -c "
import json, sys
sys.stdout.write(json.dumps({'session_id': 't', 'tool_name': 'Bash',
    'tool_input': {'command': sys.argv[1]}, 'cwd': sys.argv[2]}))
" "${command}" "${repo}" | python3 "${HOOK}" 2>&1 >/dev/null
    )
}

expect() { # expect <0|2> <repo> <command> <label> [env]
    assert_eq "$(run_hook "$2" "$3" "${5:-}")" "$1" "$4"
}

R=$(new_repo main)
CLEAN=$(new_repo other)

# --- 1. stash --------------------------------------------------------------
expect 2 "$R" "git stash" "bare stash denied"
expect 2 "$R" "git stash -u" "stash -u denied"
expect 2 "$R" "git stash -k" "stash -k denied"
expect 2 "$R" "git stash -m wip" "stash -m denied"
expect 2 "$R" "git stash push" "stash push denied"
expect 2 "$R" "git stash push -m wip -- a.txt" "stash push -m denied"
expect 2 "$R" "git stash save wip" "stash save denied"
expect 0 "$R" "git stash list" "stash list allowed"
expect 0 "$R" "git stash show -p" "stash show allowed"
expect 0 "$R" "git stash pop" "stash pop allowed"
expect 0 "$R" "git stash apply stash@{0}" "stash apply allowed"
expect 0 "$R" "git stash drop stash@{0}" "stash drop allowed"
expect 0 "$R" "git stash branch rescue" "stash branch allowed"
expect 0 "$R" "git stash --help" "stash --help allowed"
expect 0 "$R" "git stash list | head -3" "stash list in a pipe allowed"
expect 2 "$R" "git add . && git stash" "&& chain denied"
expect 2 "$R" "echo hi; git stash -u" "; chain denied"
expect 2 "$R" "git stash list && git stash" "list then stash denied"
expect 2 "$CLEAN" "git -C $R stash" "-C stash denied"
expect 2 "$R" "git -c user.name=x stash" "-c option before stash denied"
expect 0 "$R" "git stash" "bypass env allows stash" "ALLOW_GIT_STASH=1"
expect 0 "$R" "ALLOW_GIT_STASH=1 git stash" "bypass inline allows stash"
expect 0 "$R" "echo 'git stash'" "quoted mention is not a command"
expect 0 "$R" "git log --grep stash" "stash as a grep word allowed"
expect 0 "$R" "git commit-graph write" "unrelated git command allowed"
assert_contains "$(run_hook_err "$R" "git stash")" "WIP commit" "stash deny says WIP commit"
assert_contains "$(run_hook_err "$R" "git stash")" "ALLOW_GIT_STASH" "stash deny names the bypass"

# --- 2. AI attribution -----------------------------------------------------
TRAILER="Co-Authored-By: Claude <noreply@anthropic.com>"
expect 2 "$R" "git commit -m '#1: x' -m '$TRAILER'" "repeated -m trailer denied"
expect 2 "$R" "git commit -m '#1: x

$TRAILER'" "multi-line -m trailer denied"
expect 2 "$R" "git commit -m \"#1: x\" -m \"co-authored-by: Claude Opus 4 <x@y>\"" "lowercase trailer denied"
expect 2 "$R" "git commit -m '#1: x' -m 'Co-Authored-By: Anthropic <x@y>'" "Anthropic trailer denied"
expect 2 "$R" "git commit -m '#1: x' -m 'Co-Authored-By: GPT-5 <x@y>'" "AI model trailer denied"
expect 2 "$R" "git commit -m '#1: x' -m 'Co-Authored-By: Copilot <x@y>'" "Copilot trailer denied"
expect 2 "$R" "git commit -m '#1: x' -m 'Generated with [Claude Code](https://claude.com/claude-code)'" "Generated with line denied"
expect 2 "$R" "git commit -m '#1: x' -m 'Generated with Claude Code'" "plain Generated with line denied"
expect 2 "$R" "git commit -am '#1: x' -m '$TRAILER'" "-am cluster plus -m trailer denied"
expect 2 "$R" "git commit --message='#1: x

$TRAILER'" "--message= trailer denied"
HEREDOC_CMD="git commit -m \"\$(cat <<'EOF'
#1: x

$TRAILER
EOF
)\""
expect 2 "$R" "$HEREDOC_CMD" "quoted heredoc trailer denied"
BARE_HEREDOC="git commit -F - <<EOF
#1: x

$TRAILER
EOF"
expect 2 "$R" "$BARE_HEREDOC" "bare heredoc -F - trailer denied"
printf '#1: x\n\n%s\n' "$TRAILER" > "${TMP}/msg.txt"
printf '#1: x\n\nhuman work\n' > "${TMP}/msg-clean.txt"
expect 2 "$R" "git commit -F ${TMP}/msg.txt" "-F file trailer denied"
expect 2 "$R" "git commit --file=${TMP}/msg.txt" "--file= trailer denied"
expect 0 "$R" "git commit -F ${TMP}/msg-clean.txt --allow-empty" "-F clean file allowed"
expect 0 "$R" "git commit -F ${TMP}/missing.txt" "-F missing file allowed (fail open)"
expect 2 "$R" "git add . && git commit -m '#1: x' -m '$TRAILER'" "&& chain trailer denied"
expect 2 "$R" "echo hi; git commit -m '#1: x' -m '$TRAILER'" "; chain trailer denied"
expect 2 "$CLEAN" "git -C $R commit -m '#1: x' -m '$TRAILER'" "-C commit trailer denied"
expect 0 "$R" "git commit -m '#1: x' -m 'Co-Authored-By: Jane Doe <jane@example.com>' --allow-empty" "human co-author allowed"
expect 0 "$R" "git commit -m '#1: x' -m 'Co-Authored-By: Jane Doe <jane@smallmedia.com>' --allow-empty" "human co-author at smallmedia.com allowed"
expect 0 "$R" "git commit -m '#1: x' -m 'Co-Authored-By: Ai Chen <ai.chen@example.com>' --allow-empty" "co-author named Ai allowed"
expect 0 "$R" "git commit -m '#1: x' -m 'Co-Authored-By: Claude Martin <claude.martin@example.com>' --allow-empty" "co-author named Claude Martin allowed"
expect 0 "$R" "git commit -m '#1: x' -m 'Co-Authored-By: Gemini Ruiz <g.ruiz@example.com>' --allow-empty" "co-author named Gemini Ruiz allowed"
expect 0 "$R" "git commit -m '#1: tests are generated with the claude code CLI' --allow-empty" "subject saying generated with the claude code CLI allowed"
expect 2 "$R" "git commit -m '#1: x' -m 'Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>'" "Claude Sonnet 5.5 trailer denied"
expect 2 "$R" "git commit -m '#1: x' -m 'Co-Authored-By: Claude Code <noreply@anthropic.com>'" "Claude Code trailer denied"
expect 2 "$R" "git commit -m '#1: x' -m 'Co-authored-by: Copilot <copilot@github.com>'" "Copilot at github.com denied"
expect 2 "$R" "git commit -m '#1: x' -m 'Co-Authored-By: Pat Lee <pat@anthropic.com>'" "vendor email domain denied"
expect 2 "$R" "git commit -m '#1: x' -m '🤖 Generated with [Claude Code](https://claude.com/claude-code)'" "robot Generated with line denied"
expect 2 "$R" "git commit -m '#1: x' --trailer 'Co-Authored-By: Claude <noreply@anthropic.com>'" "--trailer Claude denied"
expect 2 "$R" "git commit -m '#1: x' --trailer='Co-authored-by: Copilot <copilot@github.com>'" "--trailer= Copilot denied"
expect 2 "$R" "git commit -m '#1: x' --trailer 'Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>'" "--trailer Claude Sonnet denied"
expect 0 "$R" "git commit -m '#1: x' --trailer 'Co-Authored-By: Jane Doe <jane@example.com>' --allow-empty" "--trailer human allowed"
expect 0 "$R" "git commit -m '#1: plain message' --allow-empty" "plain message allowed"
expect 0 "$R" "git commit --amend --allow-empty --no-edit" "editor-less amend allowed"
expect 0 "$R" "git commit --allow-empty" "editor commit (no message) allowed"
expect 0 "$R" "echo '$TRAILER'" "echo of a trailer is not a commit"
expect 0 "$R" "git commit -m '#1: strip Claude attribution' --allow-empty" "message that only mentions Claude allowed"
expect 0 "$R" "git commit -m '#1: x' -m '$TRAILER'" "bypass env allows trailer" "ALLOW_AI_ATTRIBUTION=1"
expect 0 "$R" "ALLOW_AI_ATTRIBUTION=1 git commit -m '#1: x' -m '$TRAILER'" "bypass inline allows trailer"
assert_contains "$(run_hook_err "$R" "git commit -m '#1: x' -m '$TRAILER'")" "ALLOW_AI_ATTRIBUTION" "attribution deny names the bypass"

# --- 3. debug tag ----------------------------------------------------------
D=$(new_repo dbg)
printf 'two\nlog %s here\n' "$TAG" >> "$D/a.txt"
expect 0 "$D" "git commit -m '#1: x'" "tag only in unstaged tree, no -a: allowed"
expect 2 "$D" "git commit -a -m '#1: x'" "-a with tagged tracked change denied"
expect 2 "$D" "git commit -am '#1: x'" "-am with tagged tracked change denied"
expect 2 "$D" "git commit --all -m '#1: x'" "--all with tagged tracked change denied"
(cd "$D" && git add a.txt)
expect 2 "$D" "git commit -m '#1: x'" "staged tag denied"
expect 2 "$D" "git add a.txt && git commit -m '#1: x'" "&& chain staged tag denied"
expect 2 "$D" "echo hi; git commit -m '#1: x'" "; chain staged tag denied"
expect 2 "$CLEAN" "git -C $D commit -m '#1: x'" "-C staged tag denied"
expect 0 "$D" "git commit -m '#1: x'" "bypass env allows tag" "ALLOW_DEBUG_TAG=1"
expect 0 "$D" "ALLOW_DEBUG_TAG=1 git commit -m '#1: x'" "bypass inline allows tag"
expect 0 "$D" "git status" "non-commit command allowed with tagged index"
MSG=$(run_hook_err "$D" "git commit -m '#1: x'")
assert_contains "$MSG" "a.txt:3" "deny lists file:line"
assert_contains "$MSG" "ALLOW_DEBUG_TAG" "deny names the bypass"
assert_contains "$MSG" "modules/hooks/tests/" "deny names the fixture exemption"

# --- debug tag: what the commit records ------------------------------------
P=$(new_repo paths)
printf 'one\n' > "$P/clean.txt"; printf 'one\n' > "$P/tagged.txt"
(cd "$P" && git add . && git commit -q -m "#1: seed")
printf 'two %s\n' "$TAG" >> "$P/tagged.txt"
printf 'two\n' >> "$P/clean.txt"
(cd "$P" && git add tagged.txt)
expect 0 "$P" "git commit -m '#1: x' clean.txt" "named clean path ignores an unrelated staged tag"
expect 0 "$P" "git commit -m '#1: x' -o clean.txt" "-o clean path ignores an unrelated staged tag"
expect 2 "$P" "git commit -m '#1: x' -i clean.txt" "-i clean path still sees the staged tag"
expect 2 "$P" "git commit -m '#1: x' tagged.txt" "named tagged path denied"
(cd "$P" && git reset -q tagged.txt)
expect 2 "$P" "git commit -m '#1: x' tagged.txt" "named tagged path denied with nothing staged"
expect 2 "$P" "git commit -m '#1: x' -o tagged.txt" "-o tagged path denied with nothing staged"
expect 2 "$P" "git commit -m '#1: x' -- tagged.txt" "-- tagged path denied"
expect 2 "$P" "git commit -i tagged.txt -m '#1: x'" "-i tagged path denied"
expect 0 "$P" "git commit -m '#1: x' clean.txt" "named clean path allowed with a tagged unstaged file"
expect 0 "$P" "git commit --dry-run -m '#1: x' tagged.txt" "--dry-run with a tagged path not blocked"
expect 0 "$P" "git commit --dry-run -a -m '#1: x'" "--dry-run -a not blocked"
(cd "$P" && git add tagged.txt)
expect 0 "$P" "git commit --dry-run -m '#1: x'" "--dry-run with a staged tag not blocked"
expect 2 "$P" "git commit -m '#1: x'" "same staged tag denied without --dry-run"

# tag removal, wrong shapes, exemptions
E=$(new_repo dbg2)
printf 'x %s\n' "$TAG" > "$E/b.txt"
(cd "$E" && git add b.txt && git commit -q -m "#1: seed")
printf 'clean\n' > "$E/b.txt"
(cd "$E" && git add b.txt)
expect 0 "$E" "git commit -m '#1: remove tag'" "removing a tag is allowed"
printf 'x [DEBUG-xyz1]\ny [DEBUG-abc]\nz [DEBUG-12345]\nw DEBUG-ab12\n' > "$E/b.txt"
(cd "$E" && git add b.txt)
expect 0 "$E" "git commit -m '#1: shapes'" "non-hex, 3-digit and unbracketed shapes allowed"
printf 'x [DEBUG-AB12]\n' > "$E/b.txt"
(cd "$E" && git add b.txt)
expect 2 "$E" "git commit -m '#1: upper hex'" "uppercase hex tag denied"
(cd "$E" && git reset -q && git checkout -q -- b.txt)

X=$(new_repo dbg3)
mkdir -p "$X/modules/hooks/tests" "$X/modules/systematic-debugging/rules" "$X/modules/other"
printf 'a %s\n' "$TAG" > "$X/modules/hooks/tests/fixture.sh"
printf 'a %s\n' "$TAG" > "$X/modules/systematic-debugging/rules/note.md"
(cd "$X" && git add modules)
expect 0 "$X" "git commit -m '#1: fixtures'" "hooks test fixtures and rule markdown exempt"
printf 'a %s\n' "$TAG" > "$X/modules/other/code.sh"
printf 'a %s\n' "$TAG" > "$X/modules/systematic-debugging/rules/code.py"
(cd "$X" && git add modules)
expect 2 "$X" "git commit -m '#1: leak'" "tag outside the exemptions denied"
assert_contains "$(run_hook_err "$X" "git commit -m '#1: leak'")" "modules/other/code.sh:1" "deny lists the offending file"
(cd "$X" && git reset -q modules/other/code.sh)
expect 2 "$X" "git commit -m '#1: py'" "non-markdown file under the rule dir denied"

# --- hardening: -F reader and diff textconv ---------------------------------
# run_hook_timeout <repo> <command> -> exit code, or 124 when the hook hangs
run_hook_timeout() {
    python3 -c "
import json, subprocess, sys
payload = json.dumps({'session_id': 't', 'tool_name': 'Bash',
    'tool_input': {'command': sys.argv[2]}, 'cwd': sys.argv[1]})
try:
    r = subprocess.run(['python3', sys.argv[3]], input=payload, text=True,
        capture_output=True, cwd=sys.argv[1], timeout=15)
    print(r.returncode)
except subprocess.TimeoutExpired:
    print(124)
" "$1" "$2" "${HOOK}"
}

F=$(new_repo fifo)
mkfifo "$F/msg.fifo"
mkdir "$F/msgdir"
assert_eq "$(run_hook_timeout "$F" "git commit -F $F/msg.fifo --allow-empty")" 0 "-F FIFO allowed without hanging"
assert_eq "$(run_hook_timeout "$F" "git commit -F $F/msgdir --allow-empty")" 0 "-F directory allowed without hanging"
printf '%s\n' "$TRAILER" > "$F/msg.txt"
assert_eq "$(run_hook_timeout "$F" "git commit -F $F/msg.txt --allow-empty")" 2 "-F regular file with trailer still denied"

T=$(new_repo textconv)
(
    cd "$T" || exit 1
    printf '*.tc diff=probe\n' > .gitattributes
    printf 'v1\n' > f.tc
    git add . && git commit -q -m "#1: seed"
    printf '#!/bin/sh\ntouch "%s/textconv-ran"\ncat "$1"\n' "${TMP}" > "${TMP}/driver.sh"
    chmod +x "${TMP}/driver.sh"
    git config diff.probe.textconv "${TMP}/driver.sh"
    printf 'v2\n' > f.tc
    git add f.tc
)
expect 0 "$T" "git commit -m '#1: x'" "commit with a textconv-configured file allowed"
assert_eq "$([ -e "${TMP}/textconv-ran" ] && echo ran || echo absent)" absent "textconv driver is not executed by the debug-tag check"

# Clean filters: the staged diff runs none; a check of the working tree (-a, or a
# named path) runs a configured clean filter. That is the accepted limit, pinned here.
FL=$(new_repo filter)
(
    cd "$FL" || exit 1
    printf '*.fl filter=probe\n' > .gitattributes
    printf 'v1\n' > f.fl
    git add . && git commit -q -m "#1: seed"
    printf '#!/bin/sh\ntouch "%s/filter-ran"\ncat\n' "${TMP}" > "${TMP}/filter.sh"
    chmod +x "${TMP}/filter.sh"
    printf 'v2\n' > f.fl
    git add f.fl
    printf 'v3\n' > f.fl
    # Set after the staging above so only the hook's own git calls can run it.
    git config filter.probe.clean "${TMP}/filter.sh"
)
expect 0 "$FL" "git commit -m '#1: x'" "commit with a clean-filter file allowed"
assert_eq "$([ -e "${TMP}/filter-ran" ] && echo ran || echo absent)" absent "staged-diff check runs no clean filter"
expect 0 "$FL" "git commit -a -m '#1: x'" "commit -a with a clean-filter file allowed"
assert_eq "$([ -e "${TMP}/filter-ran" ] && echo ran || echo absent)" ran "known limit: commit -a runs the repo's clean filter"

# --- fail open -------------------------------------------------------------
NOREPO="${TMP}/not-a-repo"; mkdir -p "$NOREPO"
expect 0 "$NOREPO" "git commit -a -m '#1: x'" "debug-tag check outside a repo allowed (fail open)"
UNBORN="${TMP}/unborn"; git init -q -b feat-x "$UNBORN"
printf 'a %s\n' "$TAG" > "$UNBORN/a.txt"
expect 0 "$UNBORN" "git commit -a -m '#1: x'" "unborn HEAD with -a allowed (git error, fail open)"
expect 0 "$R" "git stash list \"unterminated" "unparseable command allowed"

# --- dispatcher path -------------------------------------------------------
FAKE_HOME="$(mktemp -d -t gitrules_home.XXXXXX)"
trap 'rm -rf "${TMP}" "${FAKE_HOME}"' EXIT
mkdir -p "${FAKE_HOME}/.claude/lib" "${FAKE_HOME}/.claude/hooks"
cp "${MODULE_ROOT}"/lib/*.py "${FAKE_HOME}/.claude/lib/"
cp "${MODULE_ROOT}"/hooks/*.py "${FAKE_HOME}/.claude/hooks/"
printf '{"permissions":{"allow":[],"deny":[]}}\n' > "${FAKE_HOME}/.claude/settings.json"
run_dispatch() { # run_dispatch <repo> <command> -> exit code
    (
        cd "$1" || exit 1
        python3 -c "
import json, sys
sys.stdout.write(json.dumps({'tool_name': 'Bash', 'tool_input': {'command': sys.argv[1]},
    'cwd': sys.argv[2], 'permission_mode': 'bypassPermissions'}))
" "$2" "$1" | HOME="${FAKE_HOME}" python3 "${FAKE_HOME}/.claude/hooks/pretooluse-bash-dispatch.py" >/dev/null 2>&1
    )
    echo $?
}
assert_eq "$(run_dispatch "$R" "git stash")" 2 "dispatcher denies stash"
assert_eq "$(run_dispatch "$R" "git stash list")" 0 "dispatcher allows stash list"
assert_eq "$(run_dispatch "$R" "git commit -m '#1: x' -m '$TRAILER'")" 2 "dispatcher denies attribution"
(cd "$D" && git add a.txt)
assert_eq "$(run_dispatch "$D" "git commit -m '#1: x'")" 2 "dispatcher denies debug tag"

echo ""
echo "test-git-rule-checks.sh: ${PASS} passed, ${FAIL} failed"
[ "${FAIL}" -eq 0 ] || exit 1
exit 0
