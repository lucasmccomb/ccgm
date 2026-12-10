"""Canary: formats.json must list every event type the readers meet.

The builder writes modules/session-log/formats.json:
  {"claude": {"event_types": [...]},
   "codex":  {"event_types": [...], "payload_types": [...], "history_columns": [...]}}
Types the readers skip (api-request-blob and the like) are listed too: the file
records what the format contains, so a new type shows up as a failure.
"""
import json
import unittest

import session_log_fixtures as F


def claude_types(lines):
    return {o["type"] for o in lines if isinstance(o, dict) and "type" in o}


def codex_types(lines):
    ev, payload = set(), set()
    for o in lines:
        ev.add(o["type"])
        if isinstance(o.get("payload"), dict) and "type" in o["payload"]:
            if o["type"] == "response_item":
                payload.add(o["payload"]["type"])
    return ev, payload


def missing_types(formats, claude_lines, codex_lines):
    gaps = []
    gaps += [("claude", t) for t in sorted(claude_types(claude_lines) - set(formats["claude"]["event_types"]))]
    ev, payload = codex_types(codex_lines)
    gaps += [("codex", t) for t in sorted(ev - set(formats["codex"]["event_types"]))]
    gaps += [("codex-payload", t) for t in sorted(payload - set(formats["codex"]["payload_types"]))]
    return gaps


def fixture_lines():
    s = "sess-fmt"
    claude = (F.standard_claude_session(s) + F.noise_lines(s, 9)
              + [{"type": "attachment", "uuid": "att", "sessionId": s},
                 {"type": "system", "uuid": "sys", "sessionId": s, "content": "x"}])
    return claude, F.codex_lines("codex-fmt", F.CWD_OTHER)


class FormatsCanary(unittest.TestCase):
    def setUp(self):
        self.assertTrue(F.FORMATS_JSON.exists(), f"missing {F.FORMATS_JSON}")
        self.formats = json.loads(F.FORMATS_JSON.read_text())

    def test_structure(self):
        self.assertIsInstance(self.formats["claude"]["event_types"], list)
        for key in ("event_types", "payload_types", "history_columns"):
            self.assertTrue(self.formats["codex"][key], key)

    def test_every_fixture_event_type_is_recorded(self):
        claude, codex = fixture_lines()
        self.assertEqual(missing_types(self.formats, claude, codex), [])

    def test_known_message_and_tool_types_are_recorded(self):
        self.assertLessEqual({"user", "assistant", "api-request-blob"},
                             set(self.formats["claude"]["event_types"]))
        self.assertLessEqual({"message", "function_call", "function_call_output"},
                             set(self.formats["codex"]["payload_types"]))

    def test_canary_fails_on_an_unrecorded_type(self):
        claude, codex = fixture_lines()
        claude = claude + [{"type": "brand-new-type-xyz", "uuid": "n"}]
        codex = codex + [{"type": "response_item", "payload": {"type": "new_payload_xyz"}}]
        gaps = missing_types(self.formats, claude, codex)
        self.assertIn(("claude", "brand-new-type-xyz"), gaps)
        self.assertIn(("codex-payload", "new_payload_xyz"), gaps)


if __name__ == "__main__":
    unittest.main()
