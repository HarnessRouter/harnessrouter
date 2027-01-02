"""Browser Use disk state, independent of the driver SDK."""
import asyncio
import json
from types import SimpleNamespace
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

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
                    ["call", "browser_get_url", "c", "{}"]):
            with self.subTest(kind=row[0]), self.assertRaises(ValueError):
                history.save(self.root, "s1", self.rows[:1] + [row] + self.rows[-1:])
        self.assertEqual(history.load(self.root, "s1"), self.rows)

    def test_public_page_and_exact_relay_values(self):
        page = "Authorization: Bearer YOUR_KEY https://docs.example/?key=sample&token=value"
        origin = "http://127.0.0.1:40123"
        token = "hr-relay-" + "a" * 32
        mcp = "hr-mcp-" + "b" * 32
        text = f"{page} {origin}/v1 {token} {mcp}"
        data = json.dumps({"ok": True, "text": text}).replace("hr-", r"\u0068r-")
        rows = [["user", token], ["call", "browser_navigate", "id", json.dumps({"url": origin})],
                ["return", "browser_navigate", "id", data], ["assistant", text]]
        history.save(self.root, "s1", rows, private=(origin, token, mcp))
        saved = history.load(self.root, "s1")
        self.assertIn(page, json.loads(saved[2][3])["text"])
        self.assertIn(page, saved[-1][1])
        for value in (origin, token, mcp):
            self.assertNotIn(value, str(saved))
        self.assertEqual(rows[0][1], token)

    def test_oversized_page_then_follow_up(self):
        page = json.dumps({"ok": True, "text": "x" * history._LIMIT})
        huge = self.rows[:2] + [["return", "browser_get_url", "c1", page]] + self.rows[-1:]
        history.save(self.root, "s1", huge)
        saved = history.load(self.root, "s1")
        self.assertLessEqual(self.path.stat().st_size, history._LIMIT)
        self.assertEqual(saved[0], self.rows[0])
        self.assertIn("Done", saved[-1][1])
        history.save(self.root, "s1", saved + self.rows)
        self.assertEqual(history.load(self.root, "s1")[-4:], self.rows)
        history.save(self.root, "s1", huge + self.rows)
        self.assertEqual(history.load(self.root, "s1"), self.rows)

    def test_type_history_omits_field_and_preserves_submit(self):
        args = {"ref": "e1", "text": "private input", "submit": True}
        rows = [["user", "Search"], ["call", "browser_type", "c1", json.dumps(args)],
                ["return", "browser_type", "c1", self.rows[2][3]], ["assistant", "Done"]]
        history.save(self.root, "s1", rows)
        self.assertNotIn("private input", self.path.read_text())
        self.assertIs(json.loads(history.load(self.root, "s1")[1][3])["submit"], True)
        rows[1][3] = json.dumps({"ref": True})
        with self.assertRaises(ValueError):
            history.save(self.root, "s1", rows)

    def test_row_budget_keeps_whole_turns(self):
        with patch.object(history, "_MAX_ROWS", 5):
            history.save(self.root, "s1", self.rows * 2)
            self.assertEqual(history.load(self.root, "s1"), self.rows)

    def test_first_turn_stopped_or_limited_then_follow_up(self):
        for sid in ("stopped", "limited"):
            run = AsyncMock()
            run.side_effect = [asyncio.CancelledError() if sid == "stopped" else SimpleNamespace(status="limit"),
                               SimpleNamespace(status="completed", success=True, messages=[None, None], output="ok")]
            modules = {"browser_use.agent.loop": SimpleNamespace(run=run),
                       "browser_use_input": SimpleNamespace(pending=lambda output: None)}
            opts = dict(cwd=self.root, sid=sid, emit=lambda e: None)
            with patch.dict(sys.modules, modules), patch.object(history, "_restore", return_value=[None]) as restore:
                first = history.run_turn(None, "Inspect", None, "m", resume=False, **opts)
                if sid == "stopped":
                    with self.assertRaises(asyncio.CancelledError):
                        asyncio.run(first)
                else:
                    asyncio.run(first)
                prior = history.load(self.root, sid)
                self.assertEqual(prior, [["user", "Inspect"], ["assistant", history._INTERRUPTED]])

                def project(messages):
                    return [["user", run.call_args.args[1]], ["assistant", "ok"]]

                with patch.object(history, "_project", project):
                    asyncio.run(history.run_turn(None, "Continue", None, "m", resume=True, **opts))
                restore.assert_called_once_with(prior)
                self.assertEqual(history.load(self.root, sid), prior + [["user", "Continue"], ["assistant", "ok"]])

    def test_null_optional_argument_survives_retry_and_unknown_parts(self):
        def call(cid, args):
            return SimpleNamespace(part_kind="tool-call", tool_name="browser_click", tool_call_id=cid,
                                   args_as_json_str=lambda: args)

        def reply(cid):
            return SimpleNamespace(part_kind="tool-return", tool_name="browser_click", tool_call_id=cid,
                                   content={"ok": True, "text": "Clicked"})

        parts = [
            SimpleNamespace(part_kind="user-prompt", content="Open the next page"),
            call("bad", "{"), SimpleNamespace(part_kind="retry-prompt", tool_call_id="bad"),
            call("good", '{"ref":"e5","selector":null}'),
            call("unknown", "{}"), SimpleNamespace(part_kind="future-result", tool_call_id="unknown"),
            reply("unknown"), reply("good"), SimpleNamespace(part_kind="future-metadata"),
            call("dangling", "{}"), SimpleNamespace(part_kind="text", content="Opened"),
        ]
        rows = history._project([SimpleNamespace(parts=parts)])
        history.save(self.root, "s1", rows)
        saved = history.load(self.root, "s1")
        self.assertEqual([r[0] for r in saved], ["user", "call", "return", "assistant"])
        self.assertEqual([r[2] for r in saved[1:3]], ["good", "good"])
        self.assertEqual(json.loads(saved[1][3]), {"ref": "e5", "selector": None})
        self.assertEqual(saved[-1], ["assistant", "Opened"])

    def test_untrusted_disk_rows_stay_strict(self):
        for bad in (["call", "browser_get_url", "c1", '{"unexpected":null}'],
                    ["call", "browser_get_url", "c1", '{"nested":[]}'],
                    ["call", "python", "c1", "{}"], ["retry-prompt", "bad"]):
            self.path.write_text(json.dumps(dict(version=1, session="s1",
                                                 rows=self.rows[:1] + [bad] + self.rows[2:])))
            with self.subTest(row=bad), self.assertRaises(ValueError):
                history.load(self.root, "s1")

    def test_stopped_follow_up_retains_request_and_prior_observations(self):
        run = AsyncMock(side_effect=[asyncio.CancelledError(),
                                    SimpleNamespace(status="completed", success=True, messages=[], output="ok")])
        modules = {"browser_use.agent.loop": SimpleNamespace(run=run),
                   "browser_use_input": SimpleNamespace(pending=lambda output: None)}
        opts = dict(cwd=self.root, sid="s1", resume=True, emit=lambda e: None)
        with patch.dict(sys.modules, modules), patch.object(history, "_restore", return_value=[]) as restore:
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(history.run_turn(None, "Compare prices", None, "m", **opts))
            expected = self.rows + [["user", "Compare prices"], ["assistant", history._INTERRUPTED]]
            self.assertEqual(history.load(self.root, "s1"), expected)
            with patch.object(history, "_project",
                              side_effect=lambda _: [["user", run.call_args.args[1]], ["assistant", "Done"]]):
                asyncio.run(history.run_turn(None, "Continue", None, "m", **opts))
            restore.assert_called_with(expected)
            self.assertEqual(history.load(self.root, "s1"), expected + [["user", "Continue"], ["assistant", "Done"]])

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
