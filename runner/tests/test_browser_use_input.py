"""Exercise the runner's input gate and event shape without the isolated SDK."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ask_user_mcp as ask  # noqa: E402
from browser_use_input import SHOWN, enabled, incomplete  # noqa: E402


class InputTests(unittest.TestCase):
    def test_explicit_opt_in_only(self):
        job = {"tools_disabled": []}
        self.assertFalse(enabled(job))
        self.assertFalse(enabled(dict(job, input_requests="false")))
        self.assertTrue(enabled(dict(job, input_requests=True)))
        self.assertFalse(enabled(dict(job, input_requests=True, autonomous=True)))

    def test_disabled_aliases(self):
        for name in ("ask_user", SHOWN):
            with self.subTest(name=name):
                self.assertFalse(enabled({"tools_disabled": [name], "input_requests": True}))

    def test_form_event_pair_and_result(self):
        request, why = ask.validate_request({"questions": [
            {"kind": "number", "prompt": "How many rows?"},
            {"kind": "confirm", "prompt": "Include headers?"}]})
        self.assertFalse(why)
        events = []
        result = incomplete("s1", request, events.append)
        self.assertEqual(result["reason"], "input_required")
        self.assertEqual(result["session_id"], "s1")
        self.assertEqual(result["input_request"]["kind"], "form")
        self.assertEqual(ask.check_reported(result["input_request"]), request)
        call, reply = [e["message"]["content"][0] for e in events]
        self.assertEqual(call["name"], SHOWN)
        self.assertEqual(call["id"], reply["tool_use_id"])
        self.assertFalse(result["is_error"])
