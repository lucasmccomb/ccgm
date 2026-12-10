#!/usr/bin/env python3
"""Unit tests for ccgm-reliability-match. Run: python3 test-reliability-match.py"""

import json
import os
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin", "ccgm-reliability-match")

CHECKLIST = """# Reliability checklist

## RC-001: --resume loads old transcripts

- **Trigger:**
  - paths: `src/session/**`, `src/messages/*.ts`
  - added: `^\\s*(export )?(type|interface) \\w*Message`
  - note: only when the message shape changes
- **Check:** Load a transcript saved before this change with `--resume`; confirm the new field defaults safely.
- **Incidents:** #101, #145

## RC-002: Migrations are idempotent

- **Trigger:**
  - paths: `db/migrations/*.sql`
- **Check:** Run the migration twice against a scratch database; the second run must not fail.
- **Incidents:** #88

## RC-003: Retry loops have a cap

- **Trigger:**
  - added: `while\\s*\\(\\s*true\\s*\\)`
  - removed: `maxRetries`
- **Check:** Find the loop's exit condition and name the bound.
- **Incidents:** abc1234

## RC-004: Config keys documented

- **Trigger:**
  - paths: `config/**`
- **Check:** Confirm README lists every new key.
- **Incidents:** #7
"""


def sh(cwd, *args):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True)


def write(root, path, text):
    full = os.path.join(root, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w") as f:
        f.write(text)


def commit(root, msg):
    sh(root, "git", "add", "-A")
    sh(root, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", msg)


class MatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        sh(self.root, "git", "init", "-q", "-b", "main")
        write(self.root, ".claude/reliability-checklist.md", CHECKLIST)
        write(self.root, "src/session/store.ts", "export const a = 1\n")
        write(self.root, "README.md", "hello\n")
        commit(self.root, "base")

    def tearDown(self):
        self.tmp.cleanup()

    def branch(self, name="feature"):
        sh(self.root, "git", "checkout", "-q", "-b", name)

    def match(self, base="main", head="HEAD"):
        r = subprocess.run([BIN, base, head], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def ids(self, out):
        return [m["id"] for m in out["matched"]]

    def test_fires_exactly_the_matching_items(self):
        self.branch()
        write(self.root, "src/session/store.ts", "export const a = 1\nexport interface StoredMessage {}\n")
        write(self.root, "db/migrations/001.sql", "create table t();\n")
        commit(self.root, "change")
        out = self.match()
        self.assertEqual(self.ids(out), ["RC-001", "RC-002"])
        self.assertEqual(out["items_total"], 4)
        rc1 = out["matched"][0]
        self.assertEqual(rc1["reasons"][0]["kind"], "added")
        self.assertIn("transcript", rc1["check"])
        self.assertEqual(rc1["incidents"], "#101, #145")
        self.assertEqual(rc1["note"], "only when the message shape changes")

    def test_unrelated_diff_fires_nothing(self):
        self.branch()
        write(self.root, "README.md", "hello world\n")
        commit(self.root, "docs")
        self.assertEqual(self.match()["matched"], [])

    def test_paths_and_regex_are_anded(self):
        self.branch()
        # Regex would match, but the file is outside RC-001's paths.
        write(self.root, "lib/other.ts", "export interface FooMessage {}\n")
        commit(self.root, "other")
        self.assertNotIn("RC-001", self.ids(self.match()))

    def test_regex_only_item_matches_any_file_and_removed_lines(self):
        self.branch()
        write(self.root, "lib/loop.js", "while (true) { go() }\n")
        commit(self.root, "loop")
        self.assertEqual(self.ids(self.match()), ["RC-003"])
        sh(self.root, "git", "checkout", "-q", "main")
        write(self.root, "lib/retry.js", "const maxRetries = 3\n")
        commit(self.root, "retry")
        self.branch("second")
        write(self.root, "lib/retry.js", "const x = 3\n")
        commit(self.root, "drop cap")
        self.assertEqual(self.ids(self.match()), ["RC-003"])

    def test_glob_star_does_not_cross_directories(self):
        self.branch()
        write(self.root, "src/messages/deep/x.ts", "export const q = 1\n")
        write(self.root, "db/migrations/sub/002.sql", "select 1;\n")
        commit(self.root, "deep")
        self.assertEqual(self.match()["matched"], [])

    def test_item_added_in_head_does_not_fire(self):
        self.branch()
        write(self.root, ".claude/reliability-checklist.md", CHECKLIST + """
## RC-005: Brand new item

- **Trigger:**
  - paths: `docs/**`
- **Check:** Look at docs.
- **Incidents:** #9
""")
        write(self.root, "docs/a.md", "x\n")
        commit(self.root, "add item and docs")
        out = self.match()
        self.assertNotIn("RC-005", self.ids(out))
        self.assertEqual(out["items_total"], 4)

    def test_item_removed_in_head_still_fires(self):
        self.branch()
        write(self.root, ".claude/reliability-checklist.md", "# empty\n")
        write(self.root, "db/migrations/001.sql", "select 1;\n")
        commit(self.root, "drop checklist")
        self.assertEqual(self.ids(self.match()), ["RC-002"])

    def test_no_checklist_on_base(self):
        sh(self.root, "git", "rm", "-q", ".claude/reliability-checklist.md")
        commit(self.root, "rm")
        self.branch()
        write(self.root, "README.md", "x\n")
        commit(self.root, "c")
        out = self.match()
        self.assertFalse(out["checklist_found"])
        self.assertEqual(out["matched"], [])

    def test_malformed_item_is_reported_not_fatal(self):
        write(self.root, ".claude/reliability-checklist.md", """## RC-9: Bad regex

- **Trigger:**
  - added: `(unclosed`
- **Check:** x
- **Incidents:** #1

## RC-10: Good

- **Trigger:**
  - paths: `README.md`
- **Check:** y
- **Incidents:** #2
""")
        commit(self.root, "bad")
        self.branch()
        write(self.root, "README.md", "x\n")
        commit(self.root, "c")
        out = self.match()
        self.assertEqual(self.ids(out), ["RC-10"])
        self.assertEqual(out["errors"][0]["id"], "RC-9")

    def use_checklist(self, text):
        write(self.root, ".claude/reliability-checklist.md", text)
        commit(self.root, "checklist")
        self.branch()

    def test_added_line_starting_with_plusplus_is_seen(self):
        self.use_checklist("""## RC-20: plusplus

- **Trigger:**
  - added: `^\\+\\+evil`
- **Check:** x
- **Incidents:** #1
""")
        write(self.root, "lib/a.txt", "++evil\n")  # diff line is "+++evil"
        commit(self.root, "c")
        self.assertEqual(self.ids(self.match()), ["RC-20"])

    def test_removed_line_starting_with_dashdash_is_seen(self):
        write(self.root, "lib/a.txt", "--x\nkeep\n")
        commit(self.root, "seed")
        self.use_checklist("""## RC-21: dashdash

- **Trigger:**
  - removed: `^--x`
- **Check:** x
- **Incidents:** #1
""")
        write(self.root, "lib/a.txt", "keep\n")  # diff line is "---x"
        commit(self.root, "c")
        self.assertEqual(self.ids(self.match()), ["RC-21"])

    def test_path_containing_space_b_slash(self):
        self.use_checklist("""## RC-22: odd path

- **Trigger:**
  - paths: `dir b/*.sql`
  - added: `drop table`
- **Check:** x
- **Incidents:** #1
""")
        write(self.root, "dir b/x.sql", "drop table t;\n")
        commit(self.root, "c")
        out = self.match()
        self.assertEqual(self.ids(out), ["RC-22"])
        self.assertEqual(out["matched"][0]["reasons"][0]["file"], "dir b/x.sql")
        self.assertEqual(out["errors"], [])

    def test_path_with_spaces_and_unicode(self):
        self.use_checklist("""## RC-23: spaced path

- **Trigger:**
  - paths: `my docs/*.md`
- **Check:** x
- **Incidents:** #1
""")
        write(self.root, "my docs/r\u00e9sum\u00e9 notes.md", "x\n")
        commit(self.root, "c")
        out = self.match()
        self.assertEqual(self.ids(out), ["RC-23"])
        self.assertEqual(out["matched"][0]["reasons"][0]["file"], "my docs/r\u00e9sum\u00e9 notes.md")

    def test_binary_and_mode_only_changes_do_not_misalign_sections(self):
        self.use_checklist("""## RC-24: after odd files

- **Trigger:**
  - paths: `z/**`
  - added: `needle`
- **Check:** x
- **Incidents:** #1
""")
        with open(os.path.join(self.root, "a.bin"), "wb") as f:
            f.write(b"\x00\x01\x02")
        write(self.root, "z/f.txt", "needle\n")
        commit(self.root, "c")
        out = self.match()
        self.assertEqual(self.ids(out), ["RC-24"])
        self.assertEqual(out["errors"], [])

    def test_unresolvable_base_exits_2(self):
        sh(self.root, "git", "rm", "-q", ".claude/reliability-checklist.md")
        commit(self.root, "rm")
        r = subprocess.run([BIN, "nope"], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)

    def test_usage_exits_2(self):
        r = subprocess.run([BIN], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
