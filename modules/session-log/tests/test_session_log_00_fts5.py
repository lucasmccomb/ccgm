"""First test (prerequisite P6): the SQLite build must provide FTS5 with the
tokenizers the index uses. No implementation needed; this must pass."""
import sqlite3
import unittest


class Fts5Available(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")

    def test_fts5_compiled_in(self):
        opts = [r[0] for r in self.con.execute("PRAGMA compile_options")]
        self.assertIn("ENABLE_FTS5", opts, "SQLite lacks FTS5 (prerequisite P6)")

    def test_porter_unicode61_external_content(self):
        self.con.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, text TEXT, tool_name TEXT)")
        self.con.execute(
            "CREATE VIRTUAL TABLE events_fts USING fts5(text, tool_name, "
            "content='events', content_rowid='id', tokenize='porter unicode61')")
        self.con.execute("INSERT INTO events(id,text,tool_name) VALUES (1,'running the tests','Bash')")
        self.con.execute("INSERT INTO events_fts(rowid,text,tool_name) VALUES (1,'running the tests','Bash')")
        hit = self.con.execute("SELECT rowid FROM events_fts WHERE events_fts MATCH 'run'").fetchall()
        self.assertEqual(hit, [(1,)])

    def test_code_tokenizer_keeps_identifier_characters(self):
        self.con.execute(
            "CREATE VIRTUAL TABLE code_fts USING fts5(text, tokenize=\"unicode61 tokenchars '_-.'\")")
        self.con.execute("INSERT INTO code_fts(text) VALUES ('ERR_NO_SPACE in my-file.py')")
        hit = self.con.execute("SELECT count(*) FROM code_fts WHERE code_fts MATCH '\"my-file.py\"'").fetchone()
        self.assertEqual(hit, (1,))


if __name__ == "__main__":
    unittest.main()
