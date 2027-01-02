"""Bounded CSV and text exports in the session root. No shell, arbitrary paths or browser access."""
import csv
import hashlib
import io
import json
import os
import re
import stat
import tempfile
from pathlib import Path


def encode_rows(rows_json):
    if len(rows_json) > 128_000:
        raise ValueError
    rows = json.loads(rows_json)
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], list):
        raise ValueError
    width = len(rows[0])
    if not 1 <= width <= 256:
        raise ValueError
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    for row in rows:
        if not isinstance(row, list) or len(row) != width:
            raise ValueError
        for value in row:
            if not isinstance(value, str) or "\0" in value:
                raise ValueError
        writer.writerow(row)
    return output.getvalue().encode("utf-8")


def export_csv(root: Path, disabled, filename: str, rows_json: str, previous_sha256: str = ""):
    if "write_csv" in disabled:
        return False, "CSV export is disabled."
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}\.csv", filename):
        return False, "Use a simple filename such as results.csv."
    try:
        data = encode_rows(rows_json)
    except (ValueError, RecursionError, csv.Error):
        return False, "Use a small rectangular JSON array of strings without NUL characters."
    return _save(root, filename, data, previous_sha256)


def export_text(root: Path, disabled, filename: str, text: str):
    if "write_text" in disabled:
        return False, "Text export is disabled."
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}\.txt", filename):
        return False, "Use a simple filename such as notes.txt."
    if len(text) > 128_000 or "\0" in text:
        return False, "Use a small text file without NUL characters."
    return _save(root, filename, text.encode("utf-8"), "")


def _save(root, filename, data, previous_sha256):
    target = root / filename
    try:
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as temp:
            tmp = Path(temp.name)
            try:
                temp.write(data)
                temp.close()
                if previous_sha256:
                    info = target.lstat()
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 512_000:
                        return False, "Cannot update this file."
                    nofollow = getattr(os, "O_NOFOLLOW", 0)
                    with open(target, "rb", opener=lambda p, flags: os.open(p, flags | nofollow)) as src:
                        if hashlib.sha256(src.read(512_001)).hexdigest() != previous_sha256:
                            return False, "The file changed. Do not overwrite it."
                    os.replace(tmp, target)
                else:
                    os.link(tmp, target)
            finally:
                tmp.unlink(missing_ok=True)
    except FileExistsError:
        return False, "File exists. To update your export supply its previous SHA256."
    except OSError:
        return False, "Could not save file in the workspace."
    return True, f"Saved {filename} SHA256 {hashlib.sha256(data).hexdigest()}"
