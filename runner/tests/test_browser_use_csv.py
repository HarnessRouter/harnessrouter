import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from browser_use_csv import export_csv  # noqa: E402


class CsvTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "items.csv"
        self.rows = [["id", "name"], ["3", 'Aster, "North"'], ["1", "Caf\u00e9\nSouth"]]
        self.data = json.dumps(self.rows)

    def test_create_and_update(self):
        ok, result = export_csv(self.root, [], self.file.name, self.data)
        self.assertTrue(ok)
        with self.file.open(encoding="utf-8", newline="") as stream:
            self.assertEqual(list(csv.reader(stream)), self.rows)
        before = self.file.read_bytes()
        for version in ("", "0" * 64):
            self.assertFalse(export_csv(self.root, [], self.file.name, '[["changed"]]', version)[0])
            self.assertEqual(self.file.read_bytes(), before)
        version = result.split()[-1]
        with patch("browser_use_csv.os.replace", side_effect=OSError):
            self.assertFalse(export_csv(self.root, [], self.file.name, '[["changed"]]', version)[0])
        self.assertEqual(self.file.read_bytes(), before)
        self.assertTrue(export_csv(self.root, [], self.file.name, '[["changed"]]', version)[0])
        self.assertEqual(self.file.read_bytes(), b"changed\r\n")
        self.assertEqual(list(self.root.iterdir()), [self.file])

    def test_page_values_round_trip_verbatim(self):
        rows = [["handle", "phone", "change", "text"],
                ["@openai", "+1 555 0100", "-5%", "=1+1"],
                [" @name", "+44 20", "-unknown", " =SUM(A1)"]]
        ok, result = export_csv(self.root, [], self.file.name, json.dumps(rows))
        self.assertTrue(ok, result)
        with self.file.open(encoding="utf-8", newline="") as stream:
            self.assertEqual(list(csv.reader(stream)), rows)

    def test_policy_path_and_data(self):
        self.assertFalse(export_csv(self.root, ["write_csv"], self.file.name, self.data)[0])
        for name in ("../escape.csv", ".harness/a.csv", "/x.csv", "file.py", "a\\b.csv"):
            self.assertFalse(export_csv(self.root, [], name, self.data)[0])
        for data in ("{", "[]", "[[]]", '[[1]]', '[["a"],["a","b"]]', '[["a\\u0000b"]]', " " * 128001):
            self.assertFalse(export_csv(self.root, [], self.file.name, data)[0])
        self.assertFalse(list(self.root.iterdir()))

    @unittest.skipUnless(sys.platform == "linux", "Linux workspace links")
    def test_link_is_never_followed(self):
        target = self.root / "other"
        target.write_bytes(b"untouched")
        self.file.symlink_to(target)
        for version in ("", "0" * 64):
            self.assertFalse(export_csv(self.root, [], self.file.name, self.data, version)[0])
        self.assertEqual(target.read_bytes(), b"untouched")
        self.assertTrue(self.file.is_symlink())
