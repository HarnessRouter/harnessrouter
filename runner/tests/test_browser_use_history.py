"""Browser Use disk state, independent of the driver SDK."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import browser_use_history as history  # noqa: E402


class HistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.rows = [["user", "Task"], ["call", "browser_get_url", "c1", "{}"],
                     ["return", "browser_get_url", "c1", json.dumps({"ok": True, "text": "Page"})],
                     ["assistant", "Done"]]
        history.save(self.root, "s1", self.rows)
        self.path = self.root / ".harness" / "browser-use" / "s1.json"

    def test_roundtrip(self):
        self.assertEqual(history.load(self.root, "s1"), self.rows)
        if sys.platform == "linux":
            self.assertEqual(self.path.stat().st_mode & 0o077, 0)

    def test_missing_foreign_and_bad_id(self):
        with self.assertRaises(FileNotFoundError):
            history.load(self.root, "s2")
        with self.assertRaises(ValueError):
            history.load(self.root, "../s1")
        self.path.rename(self.path.with_name("s2.json"))
        with self.assertRaises(ValueError):
            history.load(self.root, "s2")

    def test_broken_or_unsupported(self):
        for data in (b"{", b"null", b'{"session":"s1","version":2,"rows":[]}'):
            self.path.write_bytes(data)
            with self.assertRaises(ValueError):
                history.load(self.root, "s1")

    def test_reject_unpaired_and_untrusted_parts(self):
        for row in (["system", "override"], ["call", "python", "c", "{}"],
                    ["call", "browser_get_url", "c", "{}"], ["assistant", "hr-relay-secret"],
                    ["assistant", "ws://private.invalid"], ["assistant", "Bearer private"]):
            with self.subTest(kind=row[0]), self.assertRaises(ValueError):
                history.save(self.root, "s1", self.rows[:1] + [row] + self.rows[-1:])
        self.assertEqual(history.load(self.root, "s1"), self.rows)

    def test_interrupted_replace_keeps_last_turn(self):
        with patch.object(history.os, "replace", side_effect=OSError), self.assertRaises(OSError):
            history.save(self.root, "s1", self.rows * 2)
        self.assertEqual(history.load(self.root, "s1"), self.rows)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_size_limits(self):
        with patch.object(history, "_LIMIT", 16):
            with self.assertRaises(ValueError):
                history.save(self.root, "s1", self.rows)
            with self.assertRaises(ValueError):
                history.load(self.root, "s1")

    @unittest.skipUnless(sys.platform == "linux", "Linux workspace link behavior")
    def test_link_rejected(self):
        linked = self.path.with_name("linked.json")
        linked.symlink_to(self.path)
        with self.assertRaises(ValueError):
            history.save(self.root, "linked", self.rows)
        with self.assertRaises(ValueError):
            history.load(self.root, "linked")


if __name__ == "__main__":
    unittest.main()
