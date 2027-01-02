"""Exercise both discovery and dispatch without importing the isolated SDK."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from browser_use_browser import BrowserAccess  # noqa: E402


class BrowserAccessTests(unittest.TestCase):
    def setUp(self):
        self.plugs = Mock()
        self.plugs.name = "plugs"
        self.plugs.tools.return_value = [{"name": name} for name in (
            "browser_navigate", "browser_get_url", "browser_snapshot", "browser_extract_text",
            "browser_wait_for", "browser_eval", "python", "finish_from_repl", "other_read")]

    def test_policy_applies_at_both_boundaries(self):
        access = BrowserAccess.discover(self.plugs, ["browser_snapshot", "mcp__plugs__browser_get_url"])
        self.assertEqual(access.names, {"browser_navigate", "browser_extract_text"})
        for name in ("browser_snapshot", "browser_get_url", "browser_click", "browser_eval",
                     "python", "finish_from_repl", "other_read"):
            with self.subTest(name=name), self.assertRaises(PermissionError):
                access.call(name, {})
        self.plugs.call.assert_not_called()

    def test_interactions_require_explicit_grants(self):
        for action in ("browser_click", "browser_type", "browser_scroll", "browser_press_key"):
            with self.subTest(action=action):
                self.plugs.tools.return_value = [{"name": action}]
                for off, server in (([action], {}), (["mcp__plugs__" + action], {}),
                                    ([], {"disabled_tools": [action]})):
                    denied = BrowserAccess.discover(self.plugs, off, server=server)
                    self.assertFalse(denied.names)
                    with self.assertRaises(PermissionError):
                        denied.call(action, {})
                self.plugs.call.assert_not_called()
                self.plugs.call.return_value = (False, "revoked")
                self.assertEqual(BrowserAccess.discover(self.plugs).call(action, {}), (False, "revoked"))
                self.plugs.call.assert_called_once_with(action, {})
                self.plugs.call.reset_mock()

    def test_server_and_harness_exclusions_are_additive(self):
        server = {"disabled_tools": ["browser_snapshot"], "disabledTools": ["browser_navigate"]}
        access = BrowserAccess.discover(self.plugs, ["mcp__plugs__browser_get_url"], server=server)
        self.assertEqual(access.names, {"browser_extract_text"})
        for tool in ("browser_snapshot", "browser_navigate", "browser_get_url"):
            with self.subTest(tool=tool), self.assertRaises(PermissionError):
                access.call(tool, {})
        self.plugs.call.assert_not_called()

    def test_malformed_exclusions_fail_closed(self):
        for bad in ("browser_snapshot", {"browser_snapshot": True}, [None]):
            with self.subTest(policy=bad), self.assertRaises(ValueError):
                BrowserAccess.discover(self.plugs, server={"disabled_tools": bad})
        self.plugs.tools.assert_not_called()

    def test_missing_action_fails_closed(self):
        self.plugs.tools.return_value = []
        access = BrowserAccess.discover(self.plugs)
        self.assertFalse(access.names)
        with self.assertRaises(PermissionError):
            access.call("browser_navigate", {"url": "example.com"})
        self.plugs.call.assert_not_called()

    def test_gateway_refusal_is_preserved(self):
        access = BrowserAccess.discover(self.plugs)
        args = {"url": "https://example.com"}
        self.plugs.call.return_value = (False, "denied")
        self.assertEqual(access.call("browser_navigate", args), (False, "denied"))
        self.plugs.call.assert_called_once_with("browser_navigate", args)

    def test_other_server_is_rejected(self):
        self.plugs.name = "unrelated"
        with self.assertRaises(ValueError):
            BrowserAccess.discover(self.plugs)
        self.plugs.tools.assert_not_called()


if __name__ == "__main__":
    unittest.main()
