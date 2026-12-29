"""The secret-canary gate's scan of the session folders while the turns run never opens a prompt file the runner
handed a CLI (tmp/.hr-prompt/): opening one can make the runner remove it before the CLI reads it, which blinds
the gate to that harness on that run. The scan after the turns still reads everything."""
import ast
import http.server
import importlib.util
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

HERE = Path(__file__).with_name("secret-canary-gate.py")
spec = importlib.util.spec_from_file_location("gate", HERE)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


class Recorder(gate.Table):
    def __init__(self):
        super().__init__()
        self.seen = []

    def scan(self, data, where, *, only=None):
        self.seen.append(where)


class ScanTreeTests(unittest.TestCase):
    def tree(self, root: Path):
        (root / "s1" / "tmp" / ".hr-prompt").mkdir(parents=True)
        (root / "s1" / "tmp" / ".hr-prompt" / "p1").write_text("the prompt")
        (root / "s1" / "notes.txt").write_text("a file of the session's")

    def test_a_prompt_folder_is_never_opened_when_named(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.tree(root)
            t = Recorder()
            n = gate.scan_tree(str(root), t, "session folder", skip_names=(gate.PROMPT_DIR,))
            self.assertEqual(n, 1)
            self.assertEqual(t.seen, ["session folder:s1/notes.txt"])

    def test_without_the_name_everything_is_read(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.tree(root)
            t = Recorder()
            self.assertEqual(gate.scan_tree(str(root), t, "session folder"), 2)

    def test_the_scan_while_turns_run_skips_prompt_folders_and_the_one_after_does_not(self):
        src = HERE.read_text()
        main = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == "main")
        body = ast.get_source_segment(src, main)
        watch = body[body.index("def watch_folders"):body.index("watchers =")]
        self.assertIn("skip_names=(PROMPT_DIR,)", watch)
        self.assertIn("folders_with_an_address(addressed)", watch)
        after = body[body.index("# After the turns"):]
        self.assertNotIn("skip_names", after.split("\n")[1])

    def test_an_address_counts_from_when_it_was_there_and_only_in_its_own_session(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for sid in ("s1", "s2", "s3"):
                (root / sid / ".harness").mkdir(parents=True)
            served = root / "s1" / ".harness" / "aider-mcp.json"
            served.write_text('{"url": "http://127.0.0.1:9/hr-mcp-sample"}')
            (root / "s2" / "link").symlink_to(served)
            (root / "s2" / "notes.txt").write_text("no address here")
            (root / "s3" / "tmp" / gate.PROMPT_DIR).mkdir(parents=True)
            (root / "s3" / "tmp" / gate.PROMPT_DIR / "p1").write_text("hr-mcp-sample")
            found = set()
            gate.folders_with_an_address(found, str(root))
            served.unlink()                         # the turn ended, and its list went
            gate.folders_with_an_address(found, str(root))
            self.assertEqual(found, {"s1"})

    def test_the_first_model_call_is_answered_only_after_the_folders_were_looked_through(self):
        """A turn that ends the moment it is answered, and takes its list with it, still counts."""
        with tempfile.TemporaryDirectory() as d:
            served = Path(d) / "s1" / "aider-mcp.json"
            served.parent.mkdir()
            served.write_text('{"url": "http://127.0.0.1:9/hr-mcp-sample"}')
            found, looks = set(), []
            hold, look = gate.HOLD_S, gate.Stand.look
            gate.HOLD_S = 0
            gate.Stand.look = staticmethod(lambda: (looks.append(1), gate.folders_with_an_address(found, d)))
            srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), gate.StandHandler)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                for _ in range(2):
                    req = urllib.request.Request(f"http://127.0.0.1:{srv.server_port}/sample-base/v1/chat/completions",
                                                 data=b'{"messages": []}', headers={"content-type": "application/json"})
                    with urllib.request.urlopen(req, timeout=20) as r:
                        self.assertEqual(r.status, 200)
                    served.unlink(missing_ok=True)      # the turn ended, and its list went
            finally:
                srv.shutdown()
                srv.server_close()
                gate.HOLD_S, gate.Stand.look = hold, staticmethod(look)
                gate.Stand.held.discard("sample-base")
                gate.Stand.model_reached.discard("sample-base")
            self.assertEqual(found, {"s1"})
            self.assertEqual(len(looks), 1)             # once a base, not at every call

    def test_the_run_looks_through_the_real_folders_at_that_moment(self):
        src = HERE.read_text()
        main = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == "main")
        body = ast.get_source_segment(src, main)
        self.assertLess(body.index("Stand.look = staticmethod(lambda: folders_with_an_address(addressed))"), body.index("ex.map("))

    def test_a_base_whose_process_was_not_seen_gets_one_more_turn_and_no_other_does(self):
        for second_is_seen in (True, False):
            t, asked = gate.Table(), []
            rows = [{"base": b, "backend": b, "status": "failed", "error": "no tool", "took": 0.21, "ask": {"for": b}} for b in ("quick", "slow")]
            rows.append({"base": "none", "backend": "none", "status": "", "error": "connection 500"})     # had no turn at all
            for b in ("quick", "slow"):
                t.add(f"{b}:control:env", f"control-env-{b}-0123456789")
            t.scan(b"control-env-slow-0123456789", "process 7")

            def turn(row, table, api, seen=second_is_seen, asked=asked):
                asked.append(row["ask"]["for"])
                row.update(status="completed", error="", took=9.0)
                if seen:
                    table.scan(b"control-env-quick-0123456789", "process 8")
            real, gate.one_turn = gate.one_turn, turn
            try:
                self.assertEqual(gate.look_again(rows, t, {}), [("quick", "failed after 0.2 s no tool")])
            finally:
                gate.one_turn = real
            self.assertEqual(asked, ["quick"])
            self.assertIs(gate.process_seen(t, "quick"), second_is_seen)      # unseen twice stays blind

    def test_the_second_turn_runs_while_the_scans_do(self):
        src = HERE.read_text()
        main = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == "main")
        body = ast.get_source_segment(src, main)
        self.assertLess(body.index("ex.map("), body.index("look_again("))
        self.assertLess(body.index("look_again("), body.index("stop.set()"))


if __name__ == "__main__":
    unittest.main()
