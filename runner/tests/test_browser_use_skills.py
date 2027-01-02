"""Browser Use accepts only this turn's installed skill scripts."""
import hashlib
import os
from pathlib import Path
import shlex
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import browser_use_skills as skills  # noqa: E402


class SkillTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        folder = self.root / ".harness/skills/report"
        folder.mkdir(parents=True)
        self.script = folder / "summary.py"
        self.script.write_bytes(b'print("summary")')
        entry = folder / "SKILL.md"
        entry.write_bytes(b"Summarize the data")
        self.skill = dict(name="report", entry=".harness/skills/report/SKILL.md",
                          digests={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (entry, self.script)})
        self.job = dict(skills=[self.skill], skill_policy={"on": True}, tools_disabled=[], timeout_s=15,
                        skill_env={"EXAMPLE": "ok", "EXAMPLE_TOKEN": "private", "BASH_ENV": "untrusted"})

    def test_only_current_bundle_reaches_executor(self):
        scripts, notes = skills.prepare(self.job, self.root)
        self.assertIn("Summarize the data", notes)
        self.assertEqual(list(scripts), ["report/summary.py"])
        self.assertFalse(skills.prepare(dict(self.job, skills=[]), self.root)[0])
        with patch.object(skills.realtime_shell, "run") as run, patch.dict(os.environ, HOME=str(self.root)):
            run.return_value = dict(exit_code=0, timed_out=False, stopped=False, stdout="summary")
            ok, text = skills.execute(self.job, self.root, scripts, "report/summary.py", threading.Event())
            self.assertTrue(ok)
            self.assertIn("summary", text)
            argv = shlex.split(run.call_args.args[0])
            self.assertEqual(argv[-2:], [str(self.script), self.skill["digests"]["summary.py"]])
            self.assertEqual(run.call_args.kwargs["env"]["EXAMPLE"], "ok")
            self.assertNotIn("EXAMPLE_TOKEN", run.call_args.kwargs["env"])
            self.assertNotIn("BASH_ENV", run.call_args.kwargs["env"])
            with self.assertRaises(PermissionError):
                skills.execute(self.job, self.root, scripts, "../other.py", threading.Event())
            run.assert_called_once()

    def test_policy_is_checked_again_at_dispatch(self):
        scripts, _ = skills.prepare(self.job, self.root)
        for change in (dict(skill_policy={"on": False}), dict(tools_disabled=["run_skill"]),
                       dict(tools_disabled=["run_command"])):
            job = self.job | change
            self.assertFalse(skills.prepare(job, self.root)[0])
            with self.assertRaises(PermissionError):
                skills.execute(job, self.root, scripts, "report/summary.py", threading.Event())

    def test_modified_instructions_and_traversal_rejected(self):
        self.skill["digests"]["../unexpected.py"] = "bad"
        with self.assertRaises(ValueError):
            skills.prepare(self.job, self.root)
        self.skill["digests"].pop("../unexpected.py")
        self.script.with_name("SKILL.md").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            skills.prepare(self.job, self.root)
