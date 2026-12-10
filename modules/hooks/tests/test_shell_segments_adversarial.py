#!/usr/bin/env python3
"""Adversarial splitter rows (issue #1217, security reviews).

The splitter feeds security decisions, so doubt must fail closed: a lexer
that under-splits is a bypass. Rows cover ANSI-C quotes, comments, quoted
heredoc delimiters, substitutions inside unquoted heredoc bodies and inside
$((...)), keywords followed by a tab, and ambiguous input, which must never
auto-allow. Deny and hard blocks need the lexer's own segments; a finding
only the coarse safety split sees raises the verdict to ask at most.
Inputs past the depth and length caps resolve to ask quickly and never crash.

Rows run the real hook path through the harness in test_chained_commands.py
(temp HOME, fixture repos, scrubbed env).

Run: python3 -m unittest modules/hooks/tests/test_shell_segments_adversarial.py
"""
from __future__ import annotations

import importlib
import importlib.util
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_chained_commands as tc  # noqa: E402

row = tc.row
AT_LEAST_ASK = ("ask", "deny")


def setUpModule() -> None:
    tc.setUpModule()


def tearDownModule() -> None:
    tc.tearDownModule()


# 1. Lexer differentials.
ANSI_C = [
    row("ansi-guard-add", "echo $'a\\'b' ; git add .", "main", "deny", via="guard"),
    row("ansi-commit-main", "echo $'a\\'b' ; git commit -m \"#1217: x\"", "main", "deny", via="dispatch"),
    row("ansi-force-push-main", "echo $'a\\'b' ; git push --force origin main", "feat", "deny"),
    row("ansi-stash", "echo $'it\\'s' && git stash", "feat", "deny", why="stash"),
]
COMMENTS = [
    # The lexer drops a real comment; the coarse split never strips
    # comments, so the commit after `#` still prompts (coarse-only: ask).
    row("comment-hides-chain", "git status # && git commit -m x", "main", "ask"),
    # A `#` inside a word is not a comment.
    row("hash-after-escaped-space", "echo a\\ # && git push --force origin main", "feat", "deny"),
    row("hash-after-quote", 'echo "x"# ; git commit -m y', "main", "deny"),
    row("hash-after-quoted-hash", "echo '#'# && git commit -m y", "main", "deny"),
    row("hash-after-escaped-operator", "echo a\\;# && git commit -m y", "main", "deny"),
    row("hash-after-substitution", "echo $(true)# && git commit -m y", "main", "deny"),
    row("comment-ends-at-newline", "echo x # note\ngit add .", "main", "deny", via="guard"),
    row("newline-indented-commit", "echo ok\n git commit -m x", "main", "deny"),
    row("hash-inside-word-is-not-comment", "echo a#b && git add .", "main", "deny", via="guard"),
]
HEREDOC_DELIMS = [
    row("delim-partly-quoted", 'cat <<E"O"F\nbody\nEOF\ngit add .', "main", "deny", via="guard"),
    row("delim-backslash", "cat <<\\EOF\nbody\nEOF\ngit stash", "feat", "deny", why="stash"),
    row("delim-split-quotes", "cat <<'E'OF\nbody\nEOF\ngit stash", "feat", "deny", why="stash"),
    row("delim-dash-tabs", "cat <<-EOF\n\tbody\n\tEOF\ngit stash", "feat", "deny", why="stash"),
]
# 2. Unquoted heredoc bodies run their substitutions.
HEREDOC_BODIES = [
    row("body-dollar-paren-push", "cat <<EOF\n$(git push --force origin main)\nEOF", "feat", "deny"),
    row("body-dollar-paren-add", "cat <<EOF\n$(git add .)\nEOF", "main", "deny", via="guard"),
    row("body-backtick-stash", "cat <<EOF\n`git stash`\nEOF", "feat", "deny", why="stash"),
    row("body-arith-subst", "cat <<EOF\n$(( $(git stash) ))\nEOF", "feat", "deny", why="stash"),
]
# 3. $((...)) contents are lexed. An unmatched $(( is ambiguous (ask); the
#    coarse split still sees the command inside it.
ARITH = [
    row("arith-reset-ahead", "echo $(( $(git reset --hard origin/main) ))", "feat_ahead", "deny"),
    row("arith-backtick-stash", "echo $(( `git stash` ))", "feat", "deny", why="stash"),
    row("arith-procsub-stash", "echo $(( 1 + $(cat <(git stash)) ))", "feat", "deny", why="stash"),
    row("arith-unmatched-asks", "echo $((git stash) )", "feat", AT_LEAST_ASK),
    row("arith-plain-ok", "echo $((1 + 2))", "feat", "allow"),
]
# Ambiguous input never auto-allows.
AMBIGUOUS = [
    row("unterminated-single", "echo 'oops ; git push origin 1217-demo", "feat", AT_LEAST_ASK),
    row("unterminated-double", 'echo "oops ; git status', "feat", AT_LEAST_ASK),
    row("unterminated-subst", "echo $(git status", "feat", AT_LEAST_ASK),
    row("unterminated-heredoc", "cat <<EOF\nno end", "feat", AT_LEAST_ASK),
    row("case-pattern-paren", "case x in a) git add . ;; esac", "main", "ask", via="guard"),
]
# 4. branch-guard: the inline hatch reads the lexer's segment when the lexer
#    is certain, so common commit messages keep working.
HEREDOC_HATCH = "ALLOW_MAIN_COMMIT=1 git commit -m \"$(cat <<'EOF'\nRelease 1.2.3\nEOF\n)\""
GUARD_UNION = [
    row("hatch-quoted-operator", 'ALLOW_MAIN_COMMIT=1 git commit -m "a && b"', "main", "allow", via="guard"),
    row("hatch-paren-message", 'ALLOW_MAIN_COMMIT=1 git commit -m "Release 1.2.3 (build 45)"', "main",
        "allow", via="guard"),
    row("hatch-semi-pipe-message", 'ALLOW_MAIN_COMMIT=1 git commit -m "a; b | c"', "main", "allow", via="guard"),
    row("hatch-heredoc-message", HEREDOC_HATCH, "main", "allow", via="guard"),
    row("hatch-simple", "ALLOW_MAIN_COMMIT=1 git commit -m x", "main", "allow", via="guard"),
    row("hatch-ambiguous-not-honored", "ALLOW_MAIN_COMMIT=1 git commit -m x; echo 'oops", "main",
        "deny", via="guard"),
]
# 5. Keywords followed by a tab (or `time -p`) are stripped like a space.
C_MAIN = 'git commit -m "#1217: x"'
TAB_KEYWORDS = [
    row("if-tab-commit", f"if\t{C_MAIN}; then :; fi", "main", "deny"),
    row("then-tab-commit", f"if true; then\t{C_MAIN}; fi", "main", "deny"),
    row("do-tab-commit", f"while true; do\t{C_MAIN}; break; done", "main", "deny"),
    row("bang-tab-commit", f"!\t{C_MAIN}", "main", "deny"),
    row("time-tab-commit", f"time\t{C_MAIN}", "main", "deny"),
    row("time-p-commit", f"time -p {C_MAIN}", "main", "deny"),
    row("bang-tab-force-push", "!\tgit push --force origin main", "feat", "deny"),
]
# 6. Bodies the shell runs are lexed as commands: function and named coproc
#    bodies, heredocs fed to a shell, and nested backtick substitutions.
RUN_BODIES = [
    row("function-body", f"f(){{ {C_MAIN}; }}; f", "main", "deny"),
    row("function-keyword-body", f"function f {{ {C_MAIN}; }}; f", "main", "deny"),
    row("coproc-named-body", f"coproc X {{ {C_MAIN}; }}", "main", "deny"),
    row("sh-heredoc", f"sh <<EOF\n{C_MAIN}\nEOF", "main", "deny"),
    row("bash-quoted-heredoc", f"bash <<'EOF'\n{C_MAIN}\nEOF", "main", "deny"),
    row("nested-backtick", "echo `echo \\`" + C_MAIN + "\\``", "main", "deny"),
    row("cat-heredoc-stays-text", f"cat <<'EOF'\n{C_MAIN}\nEOF", "main", ("allow", "ask")),
]
# 7. Quoted text never hard-blocks; coarse-only findings prompt at most.
QUOTED_TEXT = [
    row("quoted-commit-in-echo", 'echo "note: (git commit -m x)"', "main", ("allow", "ask")),
    row("quoted-add-in-issue-body", 'gh issue create --title x --body "run (git add .) then see"', "main",
        ("allow", "ask")),
    row("stash-named-in-message", 'git commit -m "#1217: drop (git stash) use"', "feat", ("allow", "ask")),
    row("redirect-not-split", "echo hi 2>&1", "feat", "allow"),
]
# 8. Crash and timeout shapes from the review: each resolves quickly, without
#    a crash, to at least ask. Past a cap the lexer gives no reading, so the
#    coarse pieces stand in for its segments and still deny.
FP = "git push --force origin main"
CAPS = [
    row("nest-600-force-push", "echo " + "$(" * 600 + "true" + ")" * 600 + f" && {FP}", "feat", "deny"),
    row("nest-600-commit-main", "echo " + "$(" * 600 + "true" + ")" * 600 + f" && {C_MAIN}", "main", "deny"),
    row("arith-unclosed-20", "echo " + "$((" * 20 + f" ; {FP}", "feat", "deny"),
    row("long-1mb-commit-main", "echo " + "a" * 1_000_000 + f" && {C_MAIN}", "main", "deny"),
    row("subshell-600-force-push", "(" * 600 + FP + ")" * 600, "feat", "deny"),
    row("brace-600-force-push", "{ " * 600 + FP + "; }" * 600, "feat", "deny"),
    row("long-quoted-semis-commit", 'echo "' + "a;" * 300_000 + f'" && {C_MAIN}', "main", "deny"),
    row("nest-600-force-push-bypass", "echo " + "$(" * 600 + "true" + ")" * 600 + f" && {FP}", "feat", "deny",
        via="dispatch", mode="bypassPermissions"),
]
# Each hook call in a CAPS row must finish inside this bound (seconds).
HOOK_BOUND = 1.0
# Lexer-level shapes; each must return within the wall-clock bound.
SLOW_SHAPES = {
    "dollar-nest-1000": "$(" * 1000 + "true" + ")" * 1000,
    "subshell-nest-1000": "(" * 1000 + "true" + ")" * 1000,
    "brace-nest-1000": "{ " * 1000 + "true" + "; }" * 1000,
    "dq-nest-500": '"$(' * 500 + "x" + ')"' * 500,
    "arith-unclosed-20": "echo " + "$((" * 20,
    "arith-unclosed-200": "echo " + "$((" * 200,
    "arith-dq-unclosed-10": "echo " + '$(( "$((' * 10,
    "word-16k": "echo " + "a" * 16_000,
    "word-60k": "echo " + "a" * 60_000,
    "word-1mb": "echo " + "a" * 1_000_000,
    "semis-300k": "echo " + "a;" * 300_000,
    "quotes-200k": "echo " + '"a" ' * 200_000,
    "many-heredocs": "cat " + "<<E " * 2000 + "\n" + "E\n" * 2000,
    "heredoc-200k-lines": "cat <<E\n" + "x\n" * 200_000 + "E",
    "unterminated-heredoc-substs": "cat <<E\n" + "$(x)\n" * 50_000,
}
WALL_CLOCK_BOUND = 1.0


class Test01AdversarialRows(tc.TableCase):
    def test_ansi_c_quotes(self):
        self.check_rows(ANSI_C)

    def test_comments(self):
        self.check_rows(COMMENTS)

    def test_heredoc_delimiters(self):
        self.check_rows(HEREDOC_DELIMS)

    def test_heredoc_bodies(self):
        self.check_rows(HEREDOC_BODIES)

    def test_arithmetic(self):
        self.check_rows(ARITH)

    def test_ambiguous_never_allows(self):
        self.check_rows(AMBIGUOUS)

    def test_branch_guard_union(self):
        self.check_rows(GUARD_UNION)

    def test_keywords_followed_by_a_tab(self):
        self.check_rows(TAB_KEYWORDS)

    def test_quoted_text_never_hard_blocks(self):
        self.check_rows(QUOTED_TEXT)

    def test_bodies_the_shell_runs(self):
        self.check_rows(RUN_BODIES)

    def test_caps_resolve_without_crashing(self):
        self.check_rows(CAPS)

    def test_caps_finish_within_the_bound(self):
        for r in CAPS:
            hooks = 1 if r.via != "both" else 2
            with self.subTest(id=r.id):
                start = time.monotonic()
                tc.run_row(r)
                elapsed = time.monotonic() - start
                self.assertLess(elapsed, HOOK_BOUND * hooks, f"{r.id}: {elapsed:.2f}s")


class Test02Lexer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(tc.LIB_DIR))
        cls.mod = importlib.import_module("shell_segments")

    def test_ansi_c_quote_is_one_word(self):
        self.assertEqual(self.mod.split_segments("echo $'a\\'b' ; git add ."), ["echo $'a\\'b'", "git add ."])

    def test_comment_is_dropped(self):
        self.assertEqual(self.mod.split_segments("git status # && git commit -m x"), ["git status"])

    def test_hash_inside_a_word_is_not_a_comment(self):
        for cmd in ("echo a\\ # && git commit -m y", 'echo "x"# ; git commit -m y',
                    "echo a\\;# && git commit -m y", "echo $(true)# && git commit -m y"):
            with self.subTest(cmd=cmd):
                self.assertIn("git commit -m y", self.mod.split_segments(cmd))

    def test_coarse_split_never_strips_comments(self):
        self.assertIn("git commit -m x", self.mod.coarse_segments("git status # && git commit -m x"))

    def test_quoted_delimiter_body_is_literal(self):
        segs = self.mod.split_segments("cat <<'EOF'\n$(git stash)\nEOF")
        self.assertEqual(len(segs), 1)
        self.assertNotIn("git stash", segs)

    def test_unquoted_delimiter_body_substitution_is_a_segment(self):
        self.assertIn("git stash", self.mod.split_segments("cat <<EOF\n$(git stash)\nEOF"))

    def test_ambiguity_is_reported(self):
        for cmd in ("echo 'x", 'echo "x', "echo $(x", "echo `x", "cat <<EOF\nx", "a )", "echo $'x"):
            with self.subTest(cmd=cmd):
                self.assertTrue(self.mod.segment_command(cmd)[1])
        for cmd in ("git status && git log", "cat <<EOF\nx\nEOF", "echo $((1 + 2))", "echo $'a\\'b'"):
            with self.subTest(cmd=cmd):
                self.assertFalse(self.mod.segment_command(cmd)[1])

    def test_policy_segments_union_the_coarse_split(self):
        lexed, coarse_only, ambiguous = self.mod.policy_segments('git commit -m "a && git push"')
        self.assertEqual(lexed, ['git commit -m "a && git push"'])
        self.assertIn('git push"', coarse_only)
        self.assertFalse(ambiguous)

    def test_coarse_split_keeps_redirections(self):
        for cmd in ("echo hi 2>&1", "echo hi &>/dev/null", "echo hi >&2", "cat <&3", "echo hi >| f"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.mod.coarse_segments(cmd), [cmd])

    def test_tab_after_keyword(self):
        for kw in ("if", "then", "do", "!", "time", "time -p"):
            with self.subTest(kw=kw):
                self.assertIn("git commit -m x", self.mod.split_segments(f"{kw}\tgit commit -m x"))

    def test_shapes_finish_within_the_bound(self):
        for name, cmd in SLOW_SHAPES.items():
            with self.subTest(shape=name):
                self.mod.segment_command.cache_clear() if hasattr(self.mod.segment_command, "cache_clear") else None
                start = time.monotonic()
                self.mod.policy_segments(cmd)
                elapsed = time.monotonic() - start
                self.assertLess(elapsed, WALL_CLOCK_BOUND, f"{name}: {elapsed:.2f}s")

    def test_capped_input_falls_back_to_the_coarse_pieces(self):
        cmd = "echo " + "$(" * 100 + "true" + ")" * 100 + " && git add ."
        lexed, coarse_only, ambiguous = self.mod.policy_segments(cmd)
        self.assertTrue(ambiguous)
        self.assertIn("git add .", lexed)
        self.assertEqual(coarse_only, [])

    def test_caps_report_ambiguity(self):
        for name in ("dollar-nest-1000", "subshell-nest-1000", "brace-nest-1000", "dq-nest-500",
                     "word-60k", "word-1mb"):
            with self.subTest(shape=name):
                self.assertTrue(self.mod.segment_command(SLOW_SHAPES[name])[1])

    def test_branch_guard_coarse_pattern_matches_the_lib(self):
        spec = importlib.util.spec_from_file_location(
            "bg", tc.WORKTREE / "modules" / "branch-guard" / "hooks" / "branch-guard.py")
        bg = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bg)
        self.assertEqual(bg._FALLBACK_SPLIT.pattern, self.mod.COARSE_SPLIT.pattern)


if __name__ == "__main__":
    unittest.main()
