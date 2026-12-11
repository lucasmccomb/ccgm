"""Outcome tracking: revert detection and rejection classification on fixtures. No network: gh is mocked."""
import json
import tempfile
import unittest
from pathlib import Path

from helpers import Repo, load_cli

M = load_cli()

SHA7 = "a" * 40
SHA8 = "b" * 40


def pr(number, sha, title="t"):
    return {"number": number, "title": title, "author": "dev", "merged_at": "2026-02-01", "sha": sha}


def commit(sha, message):
    return {"sha": sha, "message": message}


class RevertDetectionTests(unittest.TestCase):
    def test_this_reverts_commit_line_matches_the_merge_sha(self):
        r = M.find_reverts([pr(7, SHA7)], [commit("r1", f"Revert x\n\nThis reverts commit {SHA7}.")])
        self.assertEqual(r, {7: ["r1"]})

    def test_abbreviated_sha_in_the_revert_line_matches(self):
        r = M.find_reverts([pr(7, SHA7)], [commit("r1", f"Revert x\n\nThis reverts commit {SHA7[:9]}.")])
        self.assertEqual(r, {7: ["r1"]})

    def test_revert_subject_citing_the_pr_number_matches(self):
        r = M.find_reverts([pr(42, SHA7)], [commit("r1", 'Revert "add thing (#42)"')])
        self.assertEqual(r, {42: ["r1"]})

    def test_pr_number_prefix_does_not_match(self):
        r = M.find_reverts([pr(4, SHA7)], [commit("r1", 'Revert "add thing (#42)"')])
        self.assertEqual(r, {})

    def test_non_revert_commit_citing_the_number_is_not_a_revert(self):
        r = M.find_reverts([pr(42, SHA7)], [commit("c1", "fix follow-up to (#42)")])
        self.assertEqual(r, {})

    def test_revert_of_another_commit_is_ignored(self):
        r = M.find_reverts([pr(7, SHA7)], [commit("r1", f"Revert y\n\nThis reverts commit {SHA8}.")])
        self.assertEqual(r, {})

    def test_pr_without_a_merge_sha_matches_by_number_only(self):
        r = M.find_reverts([pr(7, None)], [commit("r1", f"This reverts commit {SHA7}.")])
        self.assertEqual(r, {})

    def test_two_reverts_of_one_pr_are_both_listed(self):
        cs = [commit("r1", 'Revert "x (#7)"'), commit("r2", f"This reverts commit {SHA7}.")]
        self.assertEqual(M.find_reverts([pr(7, SHA7)], cs), {7: ["r1", "r2"]})


class RejectionTests(unittest.TestCase):
    def closed(self, number, author, closer):
        return {"number": number, "title": "t", "author": author, "closed_at": "x", "closed_by": closer}

    def test_closed_by_someone_else_is_a_rejection(self):
        rej, unk = M.classify_rejections([self.closed(1, "dev", "maintainer")])
        self.assertEqual([c["number"] for c in rej], [1])
        self.assertEqual(unk, [])

    def test_author_closing_their_own_pr_is_not_a_rejection(self):
        rej, _ = M.classify_rejections([self.closed(2, "dev", "dev")])
        self.assertEqual(rej, [])

    def test_missing_close_event_is_unknown_not_a_rejection(self):
        rej, unk = M.classify_rejections([self.closed(3, "dev", "")])
        self.assertEqual((rej, [c["number"] for c in unk]), ([], [3]))


def graphql_page(nodes, has_next=False, cursor=None):
    return {"data": {"search": {"pageInfo": {"hasNextPage": has_next, "endCursor": cursor}, "nodes": nodes}}}


def node(number, author, closer):
    ev = [{"actor": {"login": closer}}] if closer else []
    return {"number": number, "title": f"pr {number}", "closedAt": "2026-02-02", "author": {"login": author},
            "timelineItems": {"nodes": ev}}


class FetchAndBuildTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self._orig = M.gh_json

    def tearDown(self):
        M.gh_json = self._orig

    def fake(self, merged, pages):
        pages = list(pages)

        def gh(*args):
            self.calls.append(args)
            if args[0] == "pr":
                return merged
            return pages.pop(0)
        M.gh_json = gh

    def test_merged_fetch_normalizes_fields_and_builds_the_search_window(self):
        self.fake([{"number": 7, "title": "T", "author": {"login": "Dev"}, "mergedAt": "m",
                    "mergeCommit": {"oid": SHA7}}], [])
        out = M.fetch_merged("o/r", "2026-01-01", "2026-02-01")
        self.assertEqual(out[0]["sha"], SHA7)
        self.assertEqual(out[0]["author"], "dev")
        self.assertIn("merged:2026-01-01..2026-02-01", self.calls[0])

    def test_open_ended_window_uses_greater_equal(self):
        self.fake([], [])
        M.fetch_merged("o/r", "2026-01-01", None)
        self.assertIn("merged:>=2026-01-01", self.calls[0])

    def test_merged_fetch_at_the_limit_is_an_error(self):
        self.fake([{"number": i, "mergeCommit": None} for i in range(M.PR_LIMIT)], [])
        with self.assertRaises(M.EvalError):
            M.fetch_merged("o/r", "2026-01-01", None)

    def test_closed_fetch_follows_pagination_and_reads_the_closer(self):
        self.fake([], [graphql_page([node(1, "dev", "boss")], True, "c1"), graphql_page([node(2, "dev", "dev")])])
        out = M.fetch_closed_unmerged("o/r", "2026-01-01", None)
        self.assertEqual([(c["number"], c["closed_by"]) for c in out], [(1, "boss"), (2, "dev")])
        self.assertTrue(any("cursor=c1" in a for a in self.calls[1]))

    def test_build_outcomes_counts_and_lists(self):
        merged = [pr(7, SHA7, "seven"), pr(8, SHA8, "eight"), pr(9, "c" * 40)]
        commits = [commit("r1", f"This reverts commit {SHA7}.")]
        closed = [{"number": 20, "title": "no", "author": "dev", "closed_at": "x", "closed_by": "boss"},
                  {"number": 21, "title": "own", "author": "dev", "closed_at": "x", "closed_by": "dev"},
                  {"number": 22, "title": "?", "author": "dev", "closed_at": "x", "closed_by": ""}]
        o = M.build_outcomes("o/r", "2026-01-01", None, merged, commits, closed)
        self.assertEqual((o["merged"], o["reverted"], o["rejected"]), (3, 1, 1))
        self.assertEqual(o["reverted_prs"], [{"number": 7, "title": "seven", "reverts": ["r1"]}])
        self.assertEqual([p["number"] for p in o["rejected_prs"]], [20])
        self.assertEqual((o["closed_unmerged"], o["closer_unknown"], o["revert_rate"]), (3, 1, round(1 / 3, 4)))
        md = M.render_outcomes_md(o)
        self.assertIn("| Later reverted | 1 (33%) |", md)
        self.assertIn("- #20 no (closed by boss)", md)

    def test_git_commits_since_reads_messages_from_a_real_repo(self):
        with tempfile.TemporaryDirectory() as d:
            r = Repo(Path(d) / "r")
            first = r.commit({"a": "1"}, "first (#1)", "2026-01-01T00:00:00Z")
            r.commit({"a": "2"}, f'Revert "first (#1)"\n\nThis reverts commit {first}.', "2026-01-05T00:00:00Z")
            commits = M.git_commits_since(r.path, "2025-12-01")
            self.assertEqual(len(commits), 2)
            found = M.find_reverts([pr(1, first)], commits)
            self.assertEqual(list(found), [1])

    def test_bad_dates_and_repo_are_usage_errors(self):
        for argv in (["outcomes", "--repo", "o/r", "--since", "01-01-2026"],
                     ["outcomes", "--repo", "bad", "--since", "2026-01-01"]):
            self.assertEqual(M.main(argv), 2)

    def test_cli_writes_json_and_markdown(self):
        self.fake([{"number": 7, "title": "T", "author": {"login": "dev"}, "mergedAt": "m",
                    "mergeCommit": {"oid": SHA7}}], [graphql_page([])])
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(M.main(["outcomes", "--repo", "o/r", "--since", "2026-01-01", "--git", d,
                                     "--out", str(Path(d) / "o")]), 2)  # d is not a git repo: usage error
            r = Repo(Path(d) / "g")
            r.commit({"a": "1"}, "x", "2026-01-01T00:00:00Z")
            self.fake([{"number": 7, "title": "T", "author": {"login": "dev"}, "mergedAt": "m",
                        "mergeCommit": {"oid": SHA7}}], [graphql_page([])])
            out = Path(d) / "o"
            self.assertEqual(M.main(["outcomes", "--repo", "o/r", "--since", "2026-01-01", "--git", str(r.path),
                                     "--out", str(out)]), 0)
            self.assertEqual(json.loads((out / "outcomes.json").read_text())["merged"], 1)
            self.assertIn("| Merged | 1 |", (out / "outcomes.md").read_text())


if __name__ == "__main__":
    unittest.main()
