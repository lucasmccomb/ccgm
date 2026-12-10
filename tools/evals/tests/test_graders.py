"""Tests for the eval graders (Epic 30): regex, file_exists and command."""
import sys
import tempfile
import unittest
from pathlib import Path

EVALS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EVALS))

import graders  # noqa: E402
from graders import Context, FAIL, INCOMPLETE, PASS  # noqa: E402


class GraderTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.work = Path(self._tmp.name) / "work"
        self.work.mkdir()
        self.case = Path(self._tmp.name) / "case"
        self.case.mkdir()

    def ctx(self, output="hello world", transcript="", timeout_s=10):
        return Context(workdir=self.work, output=output, transcript=transcript,
                       case_dir=self.case, env={"PATH": "/usr/bin:/bin"}, timeout_s=timeout_s)

    def test_frontmatter_split(self):
        meta, body = graders.parse_frontmatter("---\nname: a\npattern: 'x: y'\n---\nbody text\n")
        self.assertEqual(meta, {"name": "a", "pattern": "x: y"})
        self.assertEqual(body, "body text\n")

    def test_frontmatter_absent(self):
        self.assertEqual(graders.parse_frontmatter("just text"), ({}, "just text"))

    def test_regex_pass_and_fail(self):
        self.assertEqual(graders.grade({"type": "regex", "pattern": r"hel+o"}, self.ctx()).status, PASS)
        self.assertEqual(graders.grade({"type": "regex", "pattern": r"^bye"}, self.ctx()).status, FAIL)

    def test_regex_targets(self):
        (self.work / "out.txt").write_text("from file", encoding="utf-8")
        spec = {"type": "regex", "pattern": "from file", "target": "file:out.txt"}
        self.assertEqual(graders.grade(spec, self.ctx()).status, PASS)
        spec = {"type": "regex", "pattern": "TOOLCALL", "target": "transcript"}
        self.assertEqual(graders.grade(spec, self.ctx(transcript="a TOOLCALL b")).status, PASS)

    def test_regex_invalid_pattern_is_incomplete(self):
        self.assertEqual(graders.grade({"type": "regex", "pattern": "("}, self.ctx()).status, INCOMPLETE)

    def test_regex_missing_target_file_is_fail(self):
        spec = {"type": "regex", "pattern": "x", "target": "file:nope.txt"}
        self.assertEqual(graders.grade(spec, self.ctx()).status, FAIL)

    def test_file_exists(self):
        (self.work / "a").mkdir()
        (self.work / "a" / "b.txt").write_text("x", encoding="utf-8")
        self.assertEqual(graders.grade({"type": "file_exists", "path": "a/b.txt"}, self.ctx()).status, PASS)
        self.assertEqual(graders.grade({"type": "file_exists", "path": "a/c.txt"}, self.ctx()).status, FAIL)

    def test_file_exists_rejects_escape(self):
        for bad in ("../x", "/etc/hosts"):
            self.assertEqual(graders.grade({"type": "file_exists", "path": bad}, self.ctx()).status, INCOMPLETE, bad)

    def test_command_exit_codes(self):
        self.assertEqual(graders.grade({"type": "command", "command": "true"}, self.ctx()).status, PASS)
        self.assertEqual(graders.grade({"type": "command", "command": "false"}, self.ctx()).status, FAIL)

    def test_command_missing_executable_is_incomplete(self):
        spec = {"type": "command", "command": "ccgm-eval-no-such-command --x"}
        self.assertEqual(graders.grade(spec, self.ctx()).status, INCOMPLETE)

    def test_command_timeout_is_incomplete(self):
        spec = {"type": "command", "command": "sleep 5"}
        self.assertEqual(graders.grade(spec, self.ctx(timeout_s=1)).status, INCOMPLETE)

    def test_command_sees_work_and_case_dirs(self):
        (self.case / "probe.sh").write_text('#!/bin/sh\ntest -f "$WORK_DIR/made.txt"\n', encoding="utf-8")
        (self.case / "probe.sh").chmod(0o755)
        spec = {"type": "command", "command": "$CASE_DIR/probe.sh"}
        self.assertEqual(graders.grade(spec, self.ctx()).status, FAIL)
        (self.work / "made.txt").write_text("x", encoding="utf-8")
        self.assertEqual(graders.grade(spec, self.ctx()).status, PASS)

    def test_missing_or_unknown_key_is_a_config_error_not_a_pass(self):
        for spec in ({"type": "regex"}, {"type": "regex", "patern": "x"}, {"type": "regex", "pattern": ""},
                     {"type": "regex", "pattern": "hello", "extra": "1"},
                     {"type": "file_exists"}, {"type": "file_exists", "path": "x", "oops": "1"},
                     {"type": "command"}, {"type": "command", "command": "true", "oops": "1"}):
            self.assertEqual(graders.grade(spec, self.ctx()).status, INCOMPLETE, spec)

    def test_command_oserror_is_incomplete(self):
        (self.work / "noshebang").write_bytes(b"\x00\x01binary")
        (self.work / "noshebang").chmod(0o755)
        spec = {"type": "command", "command": "./noshebang"}
        self.assertEqual(graders.grade(spec, self.ctx()).status, INCOMPLETE)

    def test_unknown_type_is_incomplete(self):
        self.assertEqual(graders.grade({"type": "llm"}, self.ctx()).status, INCOMPLETE)

    def test_load_graders_reads_markdown_files(self):
        gdir = self.case / "graders"
        gdir.mkdir()
        (gdir / "a.md").write_text("---\ntype: regex\npattern: ok\n---\n", encoding="utf-8")
        (gdir / "b.md").write_text("---\ntype: file_exists\npath: x\n---\n", encoding="utf-8")
        loaded = graders.load_graders(self.case)
        self.assertEqual([g["name"] for g in loaded], ["a", "b"])
        self.assertEqual(loaded[0]["type"], "regex")


if __name__ == "__main__":
    unittest.main()
