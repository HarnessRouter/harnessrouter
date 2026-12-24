"""Files in a session's folder: written whole or not at all."""
import io
import os
import pathlib
import stat
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import session_files as sf  # noqa: E402


@pytest.fixture()
def ws(tmp_path):
    (tmp_path / "ws" / "sub").mkdir(parents=True)
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "kept.txt").write_text("theirs")
    return tmp_path / "ws"


def test_put_writes_text_bytes_and_a_file_and_makes_the_folders(ws):
    sf.put(ws, "a/b/c.txt", "héllo")
    sf.put(ws, "a/b/d.bin", b"\x00\x01")
    sf.put(ws, "a/e.bin", io.BytesIO(b"x" * 3_000_000))
    assert (ws / "a/b/c.txt").read_text(encoding="utf-8") == "héllo" and (ws / "a/b/d.bin").read_bytes() == b"\x00\x01"
    assert (ws / "a/e.bin").stat().st_size == 3_000_000
    assert sorted(p.name for p in (ws / "a").rglob("*")) == ["b", "c.txt", "d.bin", "e.bin"]       # nothing left beside


def test_a_file_written_again_keeps_its_permissions(ws):
    (ws / "run.sh").write_text("old")
    os.chmod(ws / "run.sh", 0o750)
    sf.put(ws, "run.sh", "new")
    assert (ws / "run.sh").read_text() == "new" and stat.S_IMODE((ws / "run.sh").stat().st_mode) == 0o750


def test_a_change_that_fails_leaves_the_file_it_had_and_nothing_beside_it(ws):
    (ws / "a.txt").write_text("before")

    class Broken:
        def read(self, _n):
            raise OSError("gone")
    with pytest.raises(OSError):
        sf.put(ws, "a.txt", Broken())
    assert (ws / "a.txt").read_text() == "before" and sorted(os.listdir(ws)) == ["a.txt", "sub"]


@pytest.mark.parametrize("rel", ["", "/etc/x", "../x", "a/../../x", "a//b", "./a", "a/.", "a\0b"])
def test_only_a_plain_relative_path_is_a_path(ws, rel):
    with pytest.raises(OSError):
        sf.put(ws, rel, "x")
    assert os.listdir(ws) == ["sub"]


def test_a_path_that_is_not_a_plain_folder_on_the_way_is_not_gone_through(ws):
    os.symlink(ws.parent / "other", ws / "way", target_is_directory=True)
    for rel in ("way/new.txt", "way/deep/new.txt", "way/kept.txt"):
        with pytest.raises(OSError):
            sf.put(ws, rel, "x")
    assert os.listdir(ws.parent / "other") == ["kept.txt"] and (ws.parent / "other/kept.txt").read_text() == "theirs"


def test_the_name_itself_is_replaced_and_not_written_through(ws):
    theirs = ws.parent / "other" / "kept.txt"
    os.symlink(theirs, ws / "a.txt")
    sf.put(ws, "a.txt", "mine")
    assert not (ws / "a.txt").is_symlink() and (ws / "a.txt").read_text() == "mine" and theirs.read_text() == "theirs"


def test_under_reads_a_path_off_its_text(ws):
    assert sf.under(ws, ws / "a" / "b") == "a/b" and sf.under(ws, f"{ws}/a/../c") == "c"
    for path in (ws, ws.parent, ws.parent / "other", "/etc"):
        with pytest.raises(OSError):
            sf.under(ws, path)


def test_what_was_left_out_is_one_line_that_names_no_path(ws, capfd):
    sf.skipped("saving a thing", FileNotFoundError(2, "No such file", str(ws / "a-name")))
    err = capfd.readouterr().err
    assert err == "[files] skipped: saving a thing (FileNotFoundError ENOENT)\n"
