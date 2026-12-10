#!/usr/bin/env python3
"""Adversarial splitter rows (issue #1217, security review).

The splitter feeds security decisions, so doubt must fail closed: a lexer
that under-splits is a bypass. Rows cover ANSI-C quotes, comments, quoted
heredoc delimiters, substitutions inside unquoted heredoc bodies and inside
$((...)), ambiguous input (which must never auto-allow), and branch-guard's
inline hatch, which needs both splits to agree.

Rows run the real hook path through the harness in test_chained_commands.py
(temp HOME, fixture repos, scrubbed env).

Run: python3 -m unittest modules/hooks/tests/test_shell_segments_adversarial.py
"""
from __future__ import annotations

import importlib
import sys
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
    # The lexer drops a real comment, but the coarse split never strips
    # comments, so the commit after `#` still counts: fail closed.
    row("comment-hides-chain", "git status # && git commit -m x", "main", "deny"),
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
# 3. $((...)) contents are lexed; an unmatched $(( is $( plus a subshell.
ARITH = [
    row("arith-reset-ahead", "echo $(( $(git reset --hard origin/main) ))", "feat_ahead", "deny"),
    row("arith-backtick-stash", "echo $(( `git stash` ))", "feat", "deny", why="stash"),
    row("arith-procsub-stash", "echo $(( 1 + $(cat <(git stash)) ))", "feat", "deny", why="stash"),
    row("arith-unmatched-is-subshell", "echo $((git stash) )", "feat", "deny", why="stash"),
    row("arith-plain-ok", "echo $((1 + 2))", "feat", "allow"),
]
# Ambiguous input never auto-allows.
AMBIGUOUS = [
    row("unterminated-single", "echo 'oops ; git push origin 1217-demo", "feat", AT_LEAST_ASK),
    row("unterminated-double", 'echo "oops ; git status', "feat", AT_LEAST_ASK),
    row("unterminated-subst", "echo $(git status", "feat", AT_LEAST_ASK),
    row("unterminated-heredoc", "cat <<EOF\nno end", "feat", AT_LEAST_ASK),
    row("case-pattern-paren", "case x in a) git add . ;; esac", "main", "deny", via="guard"),
]
# 4. branch-guard: the inline hatch counts only when both splits agree.
GUARD_UNION = [
    row("hatch-quoted-operator", 'ALLOW_MAIN_COMMIT=1 git commit -m "a && b"', "main", "deny", via="guard"),
    row("hatch-simple", "ALLOW_MAIN_COMMIT=1 git commit -m x", "main", "allow", via="guard"),
]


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
        segs, _ = self.mod.policy_segments('git commit -m "a && git push"')
        self.assertIn('git commit -m "a && git push"', segs)
        self.assertIn('git push"', segs)


if __name__ == "__main__":
    unittest.main()
