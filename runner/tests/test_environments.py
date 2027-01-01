"""Environments (runner/environments.py): the source a person edits, an archive import that keeps
the tree and drops what must not land, a build that snapshots the source and installs what the
manifests declare, versions with an atomic active pointer, the mount link sessions are told, and
the variables and instructions a turn gets."""
import io
import json
import os
import pathlib
import stat
import sys
import tarfile
import threading
import time
import zipfile

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import environments as E  # noqa: E402


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "ENV_ROOT", str(tmp_path / "environments"))
    monkeypatch.setattr(E, "ENV_MOUNT", str(tmp_path / "env"))
    return tmp_path


def test_source_files_round_trip_and_the_tree_counts_them(store):
    E.write_file("henv_a", "scripts/render.py", b"print('hi')\n")
    E.write_file("henv_a", "config.yaml", b"a: 1\n")
    E.make_dir("henv_a", "assets/brand")
    data, ctype = E.read_file("henv_a", "scripts/render.py")
    assert data == b"print('hi')\n" and ctype.startswith("text/")
    t = E.tree("henv_a")
    assert {e["path"] for e in t if e["dir"]} == {"assets", "assets/brand", "scripts"}
    assert {e["path"] for e in t if not e["dir"]} == {"scripts/render.py", "config.yaml"}
    assert E.source_stat("henv_a") == {"count": 2, "bytes": 17}
    E.delete_path("henv_a", "scripts")
    assert {e["path"] for e in E.tree("henv_a")} == {"assets", "assets/brand", "config.yaml"}


@pytest.mark.parametrize("change,path,detail", [
    ("write", "a/b.txt", "a file is at `a`, so `a/b.txt` cannot be made"),
    ("write", "a/b/c.txt", "a file is at `a`, so `a/b/c.txt` cannot be made"),
    ("mkdir", "a", "a file is at `a`"),
    ("mkdir", "a/b", "a file is at `a`, so `a/b` cannot be made"),
])
def test_source_change_refuses_a_file_in_the_needed_path_without_changing_source(store, change, path, detail):
    env_id = "henv_file_conflict"
    E.write_file(env_id, "a", b"kept bytes")
    src = E.source_dir(env_id)
    key = str(src)
    paths_before = [entry["path"] for entry in E.tree(env_id)]
    bytes_before = (src / "a").read_bytes()
    total_before = E._source_totals[key]

    with pytest.raises(HTTPException) as exc:
        if change == "write":
            E.write_file(env_id, path, b"new")
        else:
            E.make_dir(env_id, path)

    assert exc.value.status_code == 400 and exc.value.detail == detail
    assert [entry["path"] for entry in E.tree(env_id)] == paths_before
    assert (src / "a").read_bytes() == bytes_before
    assert E._source_totals[key] == total_before


def test_a_path_out_of_the_source_is_refused(store):
    E.write_file("henv_a", "ok.txt", b"x")
    for bad in ("../x", "/etc/passwd", "a/../../x", ".", ""):
        with pytest.raises(HTTPException) as e:
            E.write_file("henv_a", bad, b"x")
        assert e.value.status_code == 400
    with pytest.raises(HTTPException):
        E.read_file("henv_a", "../ok.txt")
    with pytest.raises(HTTPException):
        E._check_id("../henv")


def test_the_file_count_does_not_stop_where_the_tree_does(store, monkeypatch):
    """The count and the size were read off the listing, so a larger project was reported as TREE_MAX entries."""
    monkeypatch.setattr(E, "TREE_MAX", 3)
    for i in range(4):
        E.write_file("henv_many", f"d{i}/a.txt", b"12345")
    assert len(E.tree("henv_many")) == 3
    assert E.source_stat("henv_many") == {"count": 4, "bytes": 20}
    assert E.source_stat("henv_none") == {"count": 0, "bytes": 0}


def test_import_strips_one_wrapping_directory_and_drops_escapes_and_links(store, tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("proj-main/run.py", "print(1)\n")
        zf.writestr("proj-main/scripts/lib/util.py", "x = 1\n")
        zf.writestr("proj-main/../evil.txt", "no")
        info = zipfile.ZipInfo("proj-main/link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    p = tmp_path / "up.zip"
    p.write_bytes(buf.getvalue())
    out = E.import_archive("henv_z", str(p))
    assert out["written"] == 2 and out["skipped"] == 2
    assert {e["path"] for e in E.tree("henv_z") if not e["dir"]} == {"run.py", "scripts/lib/util.py"}
    assert not (E.source_dir("henv_z") / "link").exists()
    # a tarball with no wrapper keeps its top level; replace= wipes what was there
    t = tmp_path / "up.tgz"
    with tarfile.open(t, "w:gz") as tf:
        for name, text in (("a.txt", "A"), ("d/b.txt", "B")):
            ti = tarfile.TarInfo(name); data = text.encode(); ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        ti = tarfile.TarInfo("d/ln"); ti.type = tarfile.SYMTYPE; ti.linkname = "../../x"
        tf.addfile(ti)
    out = E.import_archive("henv_z", str(t), replace=True)
    assert out["written"] == 2 and out["skipped"] == 1
    assert {e["path"] for e in E.tree("henv_z") if not e["dir"]} == {"a.txt", "d/b.txt"}


def test_a_zip_made_in_finder_is_the_project_alone(store, tmp_path):
    """Finder puts a __MACOSX folder beside the one it packs. The project stayed one folder down, where a build looks
    for no requirements.txt, and macOS's files came in with it."""
    p = tmp_path / "proj.zip"
    with zipfile.ZipFile(p, "w") as zf:
        for name, text in (("proj/", ""), ("proj/requirements.txt", "six\n"), ("__MACOSX/proj/._requirements.txt", "mac"),
                           ("proj/src/run.py", "print(1)\n"), ("__MACOSX/._proj", "mac")):
            zf.writestr(name, text)
    out = E.import_archive("henv_mac", str(p))
    assert out["written"] == 2 and out["skipped"] == 0 and out["count"] == 2
    assert {e["path"] for e in E.tree("henv_mac")} == {"requirements.txt", "src", "src/run.py"}


@pytest.mark.parametrize("archive_format", ["zip", "tar"])
@pytest.mark.parametrize("wrapper, directory_entry", [("", False), ("project/", False), ("project/", True)])
def test_import_keeps_a_single_file_with_or_without_a_wrapping_directory(
    store, tmp_path, archive_format, wrapper, directory_entry,
):
    data = b"a single file\n"
    p = tmp_path / ("single." + archive_format)
    if archive_format == "zip":
        with zipfile.ZipFile(p, "w") as zf:
            if directory_entry:
                zf.writestr(wrapper, b"")
            zf.writestr(wrapper + "new.txt", data)
    else:
        with tarfile.open(p, "w") as tf:
            if directory_entry:
                directory = tarfile.TarInfo(wrapper)
                directory.type = tarfile.DIRTYPE
                tf.addfile(directory)
            member = tarfile.TarInfo(wrapper + "new.txt")
            member.size = len(data)
            tf.addfile(member, io.BytesIO(data))

    out = E.import_archive("henv_single", str(p))
    assert out["written"] == 1 and out["skipped"] == 0
    assert E.source_stat("henv_single") == {"count": 1, "bytes": len(data)}
    assert E.read_file("henv_single", "new.txt")[0] == data
    assert {e["path"] for e in E.tree("henv_single")} == {"new.txt"}


def test_import_normalizes_dot_and_backslash_paths_and_strips_wrapped_root(store, tmp_path):
    # mixed `./` prefix and normal paths must not abort with 400
    mixed = tmp_path / "mixed.tgz"
    with tarfile.open(mixed, "w:gz") as tf:
        for name, text in (("./a.py", "a"), ("b.py", "b")):
            ti = tarfile.TarInfo(name); data = text.encode(); ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    out = E.import_archive("henv_mixed_dot", str(mixed))
    assert out["written"] == 2 and out["skipped"] == 0
    assert {e["path"] for e in E.tree("henv_mixed_dot") if not e["dir"]} == {"a.py", "b.py"}

    # inner `./` segments under a wrapper strip cleanly and do not abort
    inner = tmp_path / "inner.tgz"
    with tarfile.open(inner, "w:gz") as tf:
        for name, text in (("proj/./a.py", "a"), ("proj/b.py", "b")):
            ti = tarfile.TarInfo(name); data = text.encode(); ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    out = E.import_archive("henv_inner_dot", str(inner))
    assert out["written"] == 2 and out["skipped"] == 0
    assert {e["path"] for e in E.tree("henv_inner_dot") if not e["dir"]} == {"a.py", "b.py"}

    # `tar -czf proj.tar.gz ./proj/` strips both `./` and the single `proj/` wrapper
    dot_root = tmp_path / "dot_root.tgz"
    with tarfile.open(dot_root, "w:gz") as tf:
        for d in ("./", "./proj/"):
            ti = tarfile.TarInfo(d); ti.type = tarfile.DIRTYPE
            tf.addfile(ti)
        for name, text in (("./proj/a.py", "a"), ("./proj/b.py", "b")):
            ti = tarfile.TarInfo(name); data = text.encode(); ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    out = E.import_archive("henv_dot_root", str(dot_root))
    assert out["written"] == 2 and out["skipped"] == 0
    assert {e["path"] for e in E.tree("henv_dot_root") if not e["dir"]} == {"a.py", "b.py"}

    # Windows backslash paths strip the single wrapping directory
    win = tmp_path / "win.zip"
    with zipfile.ZipFile(win, "w") as zf:
        zf.writestr("proj\\a.py", "a")
        zf.writestr("proj\\b.py", "b")
    out = E.import_archive("henv_win_zip", str(win))
    assert out["written"] == 2 and out["skipped"] == 0
    assert {e["path"] for e in E.tree("henv_win_zip") if not e["dir"]} == {"a.py", "b.py"}

    # `..` segments are still dropped without being resolved
    dotdot = tmp_path / "dotdot.tgz"
    with tarfile.open(dotdot, "w:gz") as tf:
        for name, text in (("proj/sub/../a.py", "no"), ("proj/b.py", "b")):
            ti = tarfile.TarInfo(name); data = text.encode(); ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    out = E.import_archive("henv_dotdot", str(dotdot))
    assert out["written"] == 1 and out["skipped"] == 1
    assert {e["path"] for e in E.tree("henv_dotdot") if not e["dir"]} == {"b.py"}


def test_failed_archive_import_preserves_existing_source(store, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    E.write_file("henv_keep", "scripts/render.py", b"print('keep')\n")
    os.chmod(E.source_dir("henv_keep") / "scripts" / "render.py", 0o755)
    E.write_file("henv_keep", "config.yaml", b"a: 1\n")

    bad_txt = tmp_path / "bad.txt"
    bad_txt.write_bytes(b"not an archive\n")

    corrupt_zip = tmp_path / "corrupt.zip"
    with zipfile.ZipFile(corrupt_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("good.txt", b"first\n")
        zf.writestr("broken.txt", b"hello world " * 10)
    zraw = bytearray(corrupt_zip.read_bytes())
    zraw[zraw.find(b"hello world")] ^= 0xFF
    corrupt_zip.write_bytes(bytes(zraw))
    assert zipfile.is_zipfile(corrupt_zip)

    trunc_tar = tmp_path / "trunc.tar.gz"
    with tarfile.open(trunc_tar, "w:gz") as tf:
        for i in range(5):
            payload = (f"file {i} " * 200).encode()
            ti = tarfile.TarInfo(f"f{i}.txt")
            ti.size = len(payload)
            tf.addfile(ti, io.BytesIO(payload))
    traw = trunc_tar.read_bytes()
    trunc_tar.write_bytes(traw[:len(traw) // 2])
    assert tarfile.is_tarfile(trunc_tar)

    conflict_zip = tmp_path / "conflict.zip"
    with zipfile.ZipFile(conflict_zip, "w") as zf:
        zf.writestr("other.txt", b"ok\n")
        zf.writestr("foo", b"as file\n")
        zf.writestr("foo/bar.txt", b"nested\n")

    for bad_path in (bad_txt, corrupt_zip, trunc_tar, conflict_zip):
        with pytest.raises(HTTPException) as exc:
            E.import_archive("henv_keep", str(bad_path), replace=True)
        assert exc.value.status_code == 400, bad_path.name
        assert E.source_stat("henv_keep") == {"count": 2, "bytes": 19}, bad_path.name
        assert E.read_file("henv_keep", "scripts/render.py")[0] == b"print('keep')\n"
        assert os.stat(E.source_dir("henv_keep") / "scripts" / "render.py").st_mode & 0o111

    with pytest.raises(HTTPException) as exc:
        E.import_archive("henv_keep", str(corrupt_zip), replace=False)
    assert exc.value.status_code == 400
    assert not (E.source_dir("henv_keep") / "good.txt").exists()

    with pytest.raises(HTTPException) as exc:
        E.import_archive("henv_never", str(bad_txt), replace=True)
    assert exc.value.status_code == 400
    assert not E.env_dir("henv_never").exists()

    app = FastAPI()
    app.include_router(E.router)
    resp = TestClient(app).post("/environments/henv_keep/import", params={"replace": 1}, content=b"not an archive")
    assert resp.status_code == 400
    assert E.source_stat("henv_keep") == {"count": 2, "bytes": 19}


def test_an_archive_that_unpacks_past_the_caps_is_refused_and_leaves_nothing(store, tmp_path, monkeypatch):
    """A small upload can unpack to a full disk (a zip of zeros is about 1000:1), and staging is under
    /tmp, every organization's disk on a shared runner. The bytes are counted as they are written,
    never taken from the archive's own size fields, and the entries are counted before any is."""
    import tempfile

    stage_root = tmp_path / "tmp"
    stage_root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(stage_root))
    monkeypatch.setattr(E, "ARCHIVE_MAX_BYTES", 10_000)
    monkeypatch.setattr(E, "ARCHIVE_MAX_MEMBERS", 5)
    E.write_file("henv_cap", "keep.txt", b"keep\n")

    zbomb = tmp_path / "zeros.zip"
    with zipfile.ZipFile(zbomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("a.txt", b"ok\n")
        zf.writestr("zeros.bin", b"\0" * 50_000)
    tbomb = tmp_path / "zeros.tar.gz"
    with tarfile.open(tbomb, "w:gz") as tf:
        for name, size in (("a.txt", 3), ("b.bin", 6_000), ("c.bin", 6_000)):   # past the cap only together
            ti = tarfile.TarInfo(name)
            ti.size = size
            tf.addfile(ti, io.BytesIO(b"\0" * size))
    many_zip = tmp_path / "many.zip"
    with zipfile.ZipFile(many_zip, "w") as zf:
        for i in range(6):
            zf.writestr(f"f{i}.txt", b"x")
    many_tar = tmp_path / "many.tar"
    with tarfile.open(many_tar, "w") as tf:
        for i in range(6):
            ti = tarfile.TarInfo(f"f{i}.txt")
            ti.size = 1
            tf.addfile(ti, io.BytesIO(b"x"))

    for bad, says in ((zbomb, "unpacks to more than 10000 bytes"), (tbomb, "unpacks to more than 10000 bytes"),
                      (many_zip, "more than 5 entries"), (many_tar, "more than 5 entries")):
        for replace in (True, False):
            with pytest.raises(HTTPException) as exc:
                E.import_archive("henv_cap", str(bad), replace=replace)
            assert exc.value.status_code == 413 and says in exc.value.detail, (bad.name, exc.value.detail)
            assert E.source_stat("henv_cap") == {"count": 1, "bytes": 5}, bad.name
            assert list(stage_root.iterdir()) == [], bad.name

    ok = tmp_path / "five.zip"
    with zipfile.ZipFile(ok, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for i in range(5):
            zf.writestr(f"f{i}.txt", b"\0" * 2_000)                   # exactly at both caps
    assert E.import_archive("henv_cap", str(ok), replace=True)["written"] == 5
    assert list(stage_root.iterdir()) == []


def test_archive_import_refuses_escape_symlink_and_preserves_merge_modes(store, tmp_path):
    E.write_file("henv_sym", "keep.txt", b"ok\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, E.source_dir("henv_sym") / "linkdir")

    escape_zip = tmp_path / "escape.zip"
    with zipfile.ZipFile(escape_zip, "w") as zf:
        zf.writestr("a.txt", b"partial\n")
        zf.writestr("linkdir/pwn.txt", b"escape\n")

    with pytest.raises(HTTPException) as exc:
        E.import_archive("henv_sym", str(escape_zip), replace=False)
    assert exc.value.status_code == 400
    assert not (outside / "pwn.txt").exists()
    assert not (E.source_dir("henv_sym") / "a.txt").exists()

    E.write_file("henv_merge", "existing.txt", b"keep\n")
    merge_tar = tmp_path / "merge.tar.gz"
    with tarfile.open(merge_tar, "w:gz") as tf:
        for name, data, mode in (("bin/run.sh", b"#!/bin/sh\necho ok\n", 0o755), ("note.txt", b"hi\n", 0o644)):
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            ti.mode = mode
            tf.addfile(ti, io.BytesIO(data))

    E.import_archive("henv_merge", str(merge_tar), replace=False)
    src = E.source_dir("henv_merge")
    assert (src / "existing.txt").read_bytes() == b"keep\n"
    assert os.stat(src / "bin" / "run.sh").st_mode & 0o111
    assert not (os.stat(src / "note.txt").st_mode & 0o111)
    assert oct(os.stat(src).st_mode & 0o777) == "0o700"


@pytest.mark.parametrize("kind", ["archive", "git"])
@pytest.mark.parametrize("existing, staged, conflict", [
    ({"a": b"keep\n"}, {"new.txt": b"new\n", "a/inner": b"inner\n"}, "a"),
    ({"d/keep.txt": b"keep\n"}, {"first.txt": b"first\n", "d": b"file\n"}, "d"),
    ({"a/b": b"keep\n"}, {"new.txt": b"new\n", "a/b/c": b"deep\n"}, "a/b"),
])
def test_merge_import_refuses_kind_conflicts_before_writing(
    store, tmp_path, monkeypatch, kind, existing, staged, conflict,
):
    env_id = "henv_conflict"
    for name, data in existing.items():
        E.write_file(env_id, name, data)
    before = [(e["path"], e["dir"]) for e in E.tree(env_id)]

    if kind == "archive":
        upload = tmp_path / "conflict.zip"
        with zipfile.ZipFile(upload, "w") as zf:
            for name, data in staged.items():
                zf.writestr(name, data)
        invoke = lambda replace=False: E.import_archive(env_id, str(upload), replace=replace)
    else:
        def fake_clone(cmd, **kw):
            repo = pathlib.Path(cmd[-1])
            (repo / ".git").mkdir(parents=True)
            for name, data in staged.items():
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        monkeypatch.setattr(E, "_fetch_repo", fake_clone)
        invoke = lambda replace=False: E.import_git(env_id, "https://example.com/repo.git", replace=replace)

    with pytest.raises(HTTPException) as exc:
        invoke()
    assert exc.value.status_code == 400 and conflict in exc.value.detail
    assert [(e["path"], e["dir"]) for e in E.tree(env_id)] == before
    for name, data in existing.items():
        assert E.read_file(env_id, name)[0] == data

    invoke(replace=True)
    assert {e["path"] for e in E.tree(env_id) if not e["dir"]} == set(staged)


@pytest.mark.skipif(os.name != "posix", reason="backslashes are POSIX file-name characters")
def test_copy_without_links_keeps_a_root_file_backslash_literal(tmp_path):
    stage = tmp_path / "stage"
    dst = tmp_path / "dst"
    stage.mkdir()
    dst.mkdir()
    (stage / "a\\b").write_bytes(b"new\n")
    (dst / "a\\b").write_bytes(b"old\n")
    (dst / "a" / "b").mkdir(parents=True)

    E._copy_without_links(str(stage), dst)

    assert (dst / "a\\b").read_bytes() == b"new\n"
    assert (dst / "a" / "b").is_dir()


@pytest.mark.skipif(os.name != "posix", reason="backslashes are POSIX file-name characters")
def test_copy_without_links_checks_the_normalized_staged_directory_path(tmp_path):
    stage = tmp_path / "stage"
    dst = tmp_path / "dst"
    (stage / "x\\y").mkdir(parents=True)
    (stage / "first.txt").write_bytes(b"first\n")
    (stage / "x\\y" / "f").write_bytes(b"new\n")
    (dst / "x" / "y" / "f").mkdir(parents=True)

    with pytest.raises(HTTPException) as exc:
        E._copy_without_links(str(stage), dst)

    assert exc.value.status_code == 400
    assert "x\\y/f" in exc.value.detail
    assert not (dst / "first.txt").exists()


def test_import_conflict_detail_is_utf8_encodable_for_surrogate_names():
    detail = E._import_conflict_detail("bad-\udcff-name")

    assert detail == r"the import conflicts with existing path bad-\udcff-name"
    assert detail.encode("utf-8")


def test_merge_import_preserves_existing_destination_symlink_behaviour(store, tmp_path):
    E.write_file("henv_links", "real/keep.txt", b"keep\n")
    E.write_file("henv_links", "target.txt", b"target\n")
    src = E.source_dir("henv_links")
    os.symlink("real", src / "linked-dir")
    os.symlink("target.txt", src / "linked-file")
    upload = tmp_path / "links.zip"
    with zipfile.ZipFile(upload, "w") as zf:
        zf.writestr("linked-dir/new.txt", b"through directory link\n")
        zf.writestr("linked-file", b"replacement\n")

    E.import_archive("henv_links", str(upload))
    assert (src / "real" / "new.txt").read_bytes() == b"through directory link\n"
    assert not (src / "linked-file").is_symlink()
    assert (src / "linked-file").read_bytes() == b"replacement\n"
    assert (src / "target.txt").read_bytes() == b"target\n"


def test_merge_import_refuses_directory_over_link_to_file(store, tmp_path):
    E.write_file("henv_link_conflict", "target.txt", b"target\n")
    src = E.source_dir("henv_link_conflict")
    os.symlink("target.txt", src / "linked-dir")
    upload = tmp_path / "link-conflict.zip"
    with zipfile.ZipFile(upload, "w") as zf:
        zf.writestr("other.txt", b"other\n")
        zf.writestr("linked-dir/new.txt", b"nested\n")

    with pytest.raises(HTTPException) as exc:
        E.import_archive("henv_link_conflict", str(upload))
    assert exc.value.status_code == 400
    assert (src / "target.txt").read_bytes() == b"target\n"
    assert (src / "linked-dir").is_symlink()
    assert not (src / "other.txt").exists()


def _wait(env_id, n, timeout=240):
    for _ in range(timeout * 4):
        rec = E.build_record(env_id, n)
        if rec and rec["status"] in ("ready", "failed"):
            return rec
        time.sleep(0.25)
    raise AssertionError("build did not finish")


def test_a_build_snapshots_the_source_installs_and_becomes_the_active_read_only_layer(store):
    E.write_file("henv_b", "scripts/render.py", b"import sys\nprint(sys.prefix)\n")
    E.write_file("henv_b", "requirements.txt", b"")               # a venv with nothing in it: no network needed
    E.write_file("henv_b", "node_modules/left/over.js", b"//")     # never copied: the build installs its own
    E.write_file("henv_b", "run.sh", b"#!/bin/sh\necho run\n")
    os.chmod(E.source_dir("henv_b") / "run.sh", 0o755)
    E.start_build("henv_b", 1, "content-studio")
    rec = _wait("henv_b", 1)
    assert rec["status"] == "ready", rec["log"]
    v1 = E.version_dir("henv_b", 1)
    assert (v1 / "scripts" / "render.py").is_file() and not (v1 / "node_modules").exists()
    assert (v1 / ".venv" / "bin" / "python3").exists() or (v1 / ".venv" / "bin" / "python").exists()
    assert any(p["manager"] == "pip" and p["name"] == "pip" for p in rec["packages"])
    assert rec["files"] > 3 and rec["bytes"] > 0
    # the layer is its group's to read and nobody else's; the source is the runner's alone
    assert oct(os.stat(v1 / "scripts" / "render.py").st_mode & 0o777) == "0o640"
    assert oct(os.stat(v1 / "run.sh").st_mode & 0o777) == "0o750"
    assert oct(os.stat(v1).st_mode & 0o777) == "0o750"
    assert oct(os.stat(E.source_dir("henv_b")).st_mode & 0o777) == "0o700"
    assert E.active_version("henv_b") == 1
    link = E.mount_path("content-studio")
    assert os.path.islink(link) and pathlib.Path(link).resolve() == v1.resolve()
    assert E.versions("henv_b")[0]["version"] == 1 and E.versions("henv_b")[0]["status"] == "ready"
    # the source changes; sessions keep seeing the build until the next one
    E.write_file("henv_b", "scripts/render.py", b"print('v2')\n")
    assert (v1 / "scripts" / "render.py").read_bytes() == b"import sys\nprint(sys.prefix)\n"
    E.start_build("henv_b", 2, "content-studio")
    assert _wait("henv_b", 2)["status"] == "ready"
    assert E.active_version("henv_b") == 2 and pathlib.Path(link).resolve() == E.version_dir("henv_b", 2).resolve()
    # rollback is the pointer, nothing is rebuilt
    E.activate_version("henv_b", 1, "content-studio")
    assert E.active_version("henv_b") == 1 and pathlib.Path(link).resolve() == v1.resolve()
    with pytest.raises(HTTPException):
        E.activate_version("henv_b", 9, "content-studio")
    E.delete_environment("henv_b", "content-studio")
    assert not E.env_dir("henv_b").exists() and not os.path.lexists(link)


def test_a_build_started_the_moment_the_last_one_says_it_is_over_is_not_refused(store, monkeypatch):
    """The record's last word comes a moment before the build's thread ends. Held in that moment here, on purpose."""
    real, over = E._write_record, []

    def slow_to_end(dst, rec):
        real(dst, rec)
        if rec["status"] in ("ready", "failed"):
            over.append(rec["status"])
            time.sleep(0.5)
    monkeypatch.setattr(E, "_write_record", slow_to_end)
    E.write_file("henv_m", "setup.sh", b"#!/bin/sh\nexit 3\n")
    E.start_build("henv_m", 1, "moment")
    while not over:
        time.sleep(0.01)
    assert E._build_running("henv_m", 1)
    E.start_build("henv_m", 2, "moment")
    assert _wait("henv_m", 2)["status"] == "failed"


def test_a_build_is_refused_while_another_is_still_working(store):
    E.write_file("henv_w", "setup.sh", b"#!/bin/sh\nsleep 3\n")
    E.start_build("henv_w", 1, "working")
    with pytest.raises(HTTPException) as e:
        E.start_build("henv_w", 2, "working")
    assert e.value.status_code == 409 and "another version" in e.value.detail
    assert _wait("henv_w", 1)["status"] == "ready"


def test_a_failed_build_records_why_and_never_becomes_active(store):
    E.write_file("henv_f", "setup.sh", b"#!/bin/sh\necho preparing\nexit 3\n")
    E.start_build("henv_f", 1, "broken")
    rec = _wait("henv_f", 1)
    assert rec["status"] == "failed" and "exited 3" in rec["error"] and "preparing" in rec["log"]
    assert E.active_version("henv_f") is None
    with pytest.raises(HTTPException) as e:
        E.resolve({"id": "henv_f", "slug": "broken"})
    assert e.value.status_code == 409


def test_when_the_record_says_ready_the_version_is_already_the_active_one(store, monkeypatch):
    """The record is what a reader waits on. It was written before the version became active, and a
    turn started the moment it read "ready" was refused with "the environment has no built version"
    (issue #401). Asked here at the instant the ready record is written, not after it."""
    seen = []
    real = E._write_record

    def spy(dst, rec):
        if rec.get("status") == "ready":
            seen.append((E.active_version("henv_o"), E.resolve({"id": "henv_o", "slug": "ordered"})["version"]))
        real(dst, rec)
    monkeypatch.setattr(E, "_write_record", spy)
    E.write_file("henv_o", "setup.sh", b"#!/bin/sh\necho preparing\n")
    E.start_build("henv_o", 1, "ordered")
    assert _wait("henv_o", 1)["status"] == "ready"
    assert seen == [(1, 1)]


def test_a_source_write_during_a_build_snapshot_waits_for_the_snapshot(store, monkeypatch):
    """#425: `_build` copied the source in its own thread while `write_file` could still land, so a
    version could hold `a/` from before a write and `z/` from after it — a state the source was
    never in. The snapshot takes the environment's source lock, and this asks the question at the
    moment the copy is standing between two directories."""
    E.write_file("henv_k", "a/one.py", b"old a\n")
    E.write_file("henv_k", "z/two.py", b"old z\n")
    inside_copy, release = threading.Event(), threading.Event()
    real_copytree = E.shutil.copytree

    def slow_copytree(src, dst, **kw):
        real_copytree(pathlib.Path(src) / "a", pathlib.Path(dst) / "a", dirs_exist_ok=True)
        inside_copy.set()                 # the build is mid-copy, past a/, before z/
        release.wait(30)
        real_copytree(pathlib.Path(src) / "z", pathlib.Path(dst) / "z", dirs_exist_ok=True)
    monkeypatch.setattr(E.shutil, "copytree", slow_copytree)

    # the count in the build log is read with the same hold the copy takes, so it describes the
    # tree this build copied rather than whatever the source looked like a moment later
    reads = []
    real_count = E.source_stat

    def spy_count(env):
        out = real_count(env)
        lock = getattr(E, "_source_lock", None)      # absent before the fix: the read is not held
        reads.append((out["count"], bool(lock is not None and lock(env).locked())))
        return out
    monkeypatch.setattr(E, "source_stat", spy_count)

    landed = threading.Event()

    def writer():
        E.write_file("henv_k", "z/three.py", b"new z\n")
        landed.set()
    thread = threading.Thread(target=writer)
    E.start_build("henv_k", 1, "mixed")
    assert inside_copy.wait(30), "the build never reached the copy"
    thread.start()
    assert not landed.wait(0.5), "the write landed while the build was inside the snapshot"
    release.set()
    thread.join(30)
    assert landed.is_set()

    rec = _wait("henv_k", 1)
    assert rec["status"] == "ready", rec["log"]
    v1 = E.version_dir("henv_k", 1)
    assert (v1 / "a" / "one.py").read_bytes() == b"old a\n"
    assert (v1 / "z" / "two.py").read_bytes() == b"old z\n"
    assert not (v1 / "z" / "three.py").exists()               # one whole state, not a mix of two
    assert (2, True) in reads, reads                          # a/one.py + z/two.py, counted under the hold
    # the write is not lost, only ordered: the next build holds it
    E.start_build("henv_k", 2, "mixed")
    assert _wait("henv_k", 2)["status"] == "ready"
    assert (E.version_dir("henv_k", 2) / "z" / "three.py").read_bytes() == b"new z\n"


@pytest.mark.parametrize("change,env_id", [("make_dir", "henv_md"), ("delete_path", "henv_dp"),
                                           ("import_archive", "henv_ia"), ("import_git", "henv_ig")])
def test_the_snapshot_holds_every_change_to_the_source_not_only_a_write(store, monkeypatch, change, env_id):
    """#425 asks for the interleaving to be tested rather than for a lock to exist. `make_dir`,
    `delete_path` and the two imports change the source just as `write_file` does, so each is
    another way a version can hold a state the source was never in."""
    E.write_file(env_id, "a/one.py", b"old a\n")
    E.write_file(env_id, "z/two.py", b"old z\n")
    archive = store / "one.zip"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("from_archive.txt", "in archive\n")
    archive.write_bytes(buf.getvalue())
    if change == "import_git":
        # the clone is the part that must stay OUTSIDE the hold, so it is not what is being asked
        # here: git is answered without a network and the swap-in is what the test watches
        def no_clone(cmd, **kw):
            class R:
                returncode, stdout, stderr = 0, "", ""
            return R()
        monkeypatch.setattr(E, "_fetch_repo", no_clone)

    inside_copy, release, landed = threading.Event(), threading.Event(), threading.Event()
    real_copytree = E.shutil.copytree

    def slow_copytree(src, dst, **kw):
        real_copytree(pathlib.Path(src) / "a", pathlib.Path(dst) / "a", dirs_exist_ok=True)
        inside_copy.set()
        release.wait(30)
        real_copytree(pathlib.Path(src) / "z", pathlib.Path(dst) / "z", dirs_exist_ok=True)
    monkeypatch.setattr(E.shutil, "copytree", slow_copytree)

    def worker():
        if change == "make_dir":
            E.make_dir(env_id, "z/deep")
        elif change == "delete_path":
            E.delete_path(env_id, "z/two.py")
        elif change == "import_git":
            E.import_git(env_id, "https://example.invalid/repository.git")
        else:
            E.import_archive(env_id, str(archive), replace=False)
        landed.set()
    thread = threading.Thread(target=worker)
    E.start_build(env_id, 1, "held")
    assert inside_copy.wait(30), "the build never reached the copy"
    thread.start()
    assert not landed.wait(0.5), f"{change} landed while the build was inside the snapshot"
    release.set()
    thread.join(30)
    assert landed.is_set(), f"{change} never finished after the snapshot released"

    paths = {e["path"] for e in E.tree(env_id)}
    if change == "make_dir":
        assert "z/deep" in paths
    elif change == "delete_path":
        assert "z/two.py" not in paths
    elif change == "import_git":
        assert {"a/one.py", "z/two.py"} <= paths        # swapped in, and the source is still there
    else:
        assert "from_archive.txt" in paths
    assert _wait(env_id, 1)["status"] == "ready"


def test_a_build_whose_last_write_fails_leaves_the_active_version_as_it_was(store, monkeypatch):
    E.write_file("henv_l", "setup.sh", b"#!/bin/sh\necho preparing\n")
    E.start_build("henv_l", 1, "last")
    assert _wait("henv_l", 1)["status"] == "ready" and E.active_version("henv_l") == 1
    real = E._write_record
    failed_once = []

    def refuse_ready(dst, rec):
        if rec.get("status") == "ready" and rec.get("version") == 2 and not failed_once:
            failed_once.append(1)
            raise OSError("no space left on device")
        real(dst, rec)
    monkeypatch.setattr(E, "_write_record", refuse_ready)
    E.start_build("henv_l", 2, "last")
    rec = _wait("henv_l", 2)
    assert rec["status"] == "failed" and "no space" in rec["error"]
    assert E.active_version("henv_l") == 1                      # version 1 still serves
    assert E.resolve({"id": "henv_l", "slug": "last"})["version"] == 1
    # and a first build that fails the same way leaves the environment with no version at all
    failed_once.clear()
    monkeypatch.setattr(E, "_write_record", lambda dst, rec: (_ for _ in ()).throw(OSError("no space left on device"))
                        if rec.get("status") == "ready" else real(dst, rec))
    E.write_file("henv_n", "setup.sh", b"#!/bin/sh\necho preparing\n")
    E.start_build("henv_n", 1, "none")
    assert _wait("henv_n", 1)["status"] == "failed" and E.active_version("henv_n") is None


def test_a_build_that_stopped_without_recording_its_end_reads_as_failed(store, monkeypatch):
    """The record is the build's only report. When its last write fails (_build swallows that one)
    or the runner restarts under a build, the record says building with no thread behind it, and
    every read said building for good. The build's own read and the versions, which the gateway
    takes the environment's status from, answer it as failed; a build still running is building."""
    E.write_file("henv_s", "setup.sh", b"#!/bin/sh\necho preparing\nexit 3\n")
    real = E._write_record
    monkeypatch.setattr(E, "_write_record", lambda dst, rec: (_ for _ in ()).throw(OSError("no space left on device"))
                        if rec.get("status") == "failed" else real(dst, rec))
    E.start_build("henv_s", 1, "stopped")
    for _ in range(960):
        with E._builds_lock:
            if "henv_s:1" not in E._builds:
                break
        time.sleep(0.25)
    assert E.build_record("henv_s", 1)["status"] == "building"        # what the disk still says
    rec = E.r_build_status("henv_s", 1)
    assert rec["status"] == "failed" and rec["error"] == "the build stopped before it recorded its end"
    assert rec["stage"] == "" and rec["finished_at"] >= rec["started_at"]
    assert [(v["version"], v["status"]) for v in E.versions("henv_s")] == [(1, "failed")]

    class Alive:
        def is_alive(self):
            return True
    monkeypatch.setitem(E._builds, "henv_s:1", Alive())             # the same record while a build runs
    assert E.r_build_status("henv_s", 1)["status"] == "building"
    assert E.versions("henv_s")[0]["status"] == "building"


class _Between:
    """A build record that something happens to right after read number `after`: a build ending or
    starting between two of a reader's looks, which on a clock is one run in many."""
    def __init__(self, monkeypatch, env_id, rec, happens, after=1):
        self.rec, self.reads, self.running = rec, 0, False

        def read(eid, n):
            assert (eid, n) == (env_id, 1)
            self.reads += 1
            seen = self.rec
            if self.reads == after:
                happens(self)
            return seen
        monkeypatch.setattr(E, "build_record", read)
        monkeypatch.setattr(E, "_build_running", lambda eid, n: self.running)


BUILDING = {"version": 1, "status": "building", "started_at": 100, "finished_at": None, "error": "", "stage": "copying files"}
READY = {**BUILDING, "status": "ready", "finished_at": 105, "stage": ""}


def _both_reads(env_id):
    """The build's own read and the versions' row for it: they must say the same."""
    return [lambda: E.r_build_status(env_id, 1), lambda: E.versions(env_id)[0]]


@pytest.mark.parametrize("which", [0, 1], ids=["build", "versions"])
def test_a_build_that_ends_between_the_looks_at_its_record_and_its_thread_reads_as_its_end(store, monkeypatch, which):
    """The read held a record that said building, found no thread, and answered failed though the
    build was ready and its record said so."""
    E.version_dir("henv_r", 1).mkdir(parents=True)

    def ends(b):
        b.rec, b.running = READY, False
    b = _Between(monkeypatch, "henv_r", BUILDING, ends)
    b.running = True
    assert _both_reads("henv_r")[which]()["status"] == "ready"
    b.rec = BUILDING                                                # nothing moves any more: it stopped
    assert _both_reads("henv_r")[which]()["status"] == "failed"


@pytest.mark.parametrize("which", [0, 1], ids=["build", "versions"])
@pytest.mark.parametrize("wrote", [False, True], ids=["before its first write", "after its first write"])
@pytest.mark.parametrize("after", [1, 2])
def test_a_build_that_starts_between_the_looks_is_never_called_failed(store, monkeypatch, which, wrote, after):
    """Over the record a stopped build of the same version left: the new build is running."""
    E.version_dir("henv_q", 1).mkdir(parents=True)

    def starts(b):
        b.running = True
        if wrote:
            b.rec = {**BUILDING, "started_at": 200}
    _Between(monkeypatch, "henv_q", BUILDING, starts, after)
    assert _both_reads("henv_q")[which]()["status"] == "building"


@pytest.mark.parametrize("which", [0, 1], ids=["build", "versions"])
def test_a_build_that_starts_and_ends_between_the_looks_reads_as_its_end(store, monkeypatch, which):
    """Whether a stopped build's record was there before it or none at all, which was answered as no such build."""
    E.version_dir("henv_p", 1).mkdir(parents=True)
    for before in (BUILDING, None):
        _Between(monkeypatch, "henv_p", before, lambda b: setattr(b, "rec", READY))
        assert _both_reads("henv_p")[which]()["status"] == "ready"


def test_a_build_that_has_started_and_written_nothing_yet_is_building_not_missing(store, monkeypatch):
    with pytest.raises(HTTPException) as e:
        E.r_build_status("henv_g", 1)
    assert e.value.status_code == 404 and e.value.detail == "no such build"
    E.version_dir("henv_g", 1).mkdir(parents=True)
    assert E.versions("henv_g")[0]["status"] == "unknown"           # a version's folder with no record and no build
    monkeypatch.setattr(E, "_build_running", lambda env_id, n: True)
    rec = E.r_build_status("henv_g", 1)
    assert (rec["version"], rec["status"], rec["stage"]) == (1, "building", "starting")
    assert E.versions("henv_g")[0]["status"] == "building"


def test_the_turn_gets_the_path_the_variables_and_the_instructions(store):
    E.write_file("henv_t", "requirements.txt", b"")
    E.write_file("henv_t", "package.json", json.dumps({"name": "p", "version": "1.0.0", "private": True}).encode())
    E.start_build("henv_t", 1, "studio")
    rec = _wait("henv_t", 1)
    assert rec["status"] == "ready", rec["log"]
    applied = E.resolve({"id": "henv_t", "slug": "studio", "entry": "python3 run.py"})
    link = E.mount_path("studio")
    assert applied == {"id": "henv_t", "slug": "studio", "path": link, "version": 1, "entry": "python3 run.py"}
    env = {"PATH": "/usr/bin", "NODE_PATH": "/tools/node_modules"}
    E.apply_env(env, applied)
    assert env["PROJECT_ROOT"] == link and env["PYTHONPATH"] == link
    assert env["PATH"].startswith(link + "/.venv/bin:") and env["PATH"].endswith(":/usr/bin")
    assert env["VIRTUAL_ENV"] == link + "/.venv"
    if (pathlib.Path(link) / "node_modules").is_dir():   # npm made one even with no dependencies
        assert env["NODE_PATH"].startswith(link + "/node_modules:")
    doc = "\n".join(E.doc_section(applied))
    assert "## Project environment" in doc and link in doc and "READ-ONLY" in doc and "python3 run.py" in doc
    assert E.doc_section(None) == []
    # the mount link survives a restart: remade from the store when it is gone
    os.unlink(link)
    assert E.resolve({"id": "henv_t", "slug": "studio"})["path"] == link and os.path.islink(link)


def test_each_environment_gets_its_own_group_and_its_builds_run_as_it(store, monkeypatch):
    """The group model needs root; what a test process can pin is the allocation, the identity a
    build step gets, the group a turn joins, and that none of it applies off root."""
    E.write_file("henv_g1", "a.txt", b"a")
    assert E.env_gid("henv_g1") is None and E._build_as("henv_g1") == {} and E.secure_store() == 0   # not root: modes only
    owned, made = {}, []

    def at(p, dir_fd=None) -> str:     # the path a call names, whether whole or relative to a directory descriptor
        if dir_fd is None:
            return str(p)
        if sys.platform == "darwin":
            import fcntl
            base = fcntl.fcntl(dir_fd, fcntl.F_GETPATH, b"\0" * 1024).split(b"\0", 1)[0].decode()
        else:
            base = os.readlink(f"/proc/self/fd/{dir_fd}")
        return os.path.join(base, p)

    def chown(p, u, g, *, dir_fd=None, follow_symlinks=True):
        owned[at(p, dir_fd)] = (u, g)
    monkeypatch.setattr(E.os, "geteuid", lambda: 0)
    monkeypatch.setattr(E.os, "chown", chown)
    monkeypatch.setattr(E.os, "lchown", lambda p, u, g: owned.__setitem__(str(p), (u, g)))
    monkeypatch.setattr(E, "_account", lambda n: made.append(n))
    real_stat = os.stat

    def fake_stat(p, *a, **k):        # the directory's group is the record: replay what chown set
        st = real_stat(p, *a, **k)
        if isinstance(p, (str, os.PathLike)) and at(p, k.get("dir_fd")) in owned:
            fields = list(tuple(st))
            fields[4], fields[5] = owned[at(p, k.get("dir_fd"))]
            return os.stat_result(fields)
        return st
    monkeypatch.setattr(E.os, "stat", fake_stat)
    E._claim("henv_g1"); E._claim("henv_g2")
    g1, g2 = E.env_gid("henv_g1"), E.env_gid("henv_g2")
    assert g1 and g2 and g1 != g2 and E.GID_BASE <= g1 < E.GID_BASE + E.GID_SPAN and made == [g1, g2]
    assert owned[str(E.env_dir("henv_g1"))] == (0, g1) and oct(real_stat(E.env_dir("henv_g1")).st_mode & 0o777) == "0o750"
    assert E._claim("henv_g1") == E.env_dir("henv_g1") and E.env_gid("henv_g1") == g1      # stable: read back, not reallocated
    assert E._build_as("henv_g1") == {"user": g1, "group": g1, "extra_groups": []}
    # a layer made read-only for the group is chowned root:group, links included
    v = E.version_dir("henv_g1", 1); (v / "bin").mkdir(parents=True); (v / "bin" / "tool").write_bytes(b"#!/bin/sh\n")
    os.chmod(v / "bin" / "tool", 0o755); os.symlink("tool", v / "bin" / "alias")
    E._read_only(v, g1)
    assert owned[str(v)] == (0, g1) and owned[str(v / "bin" / "tool")] == (0, g1) and owned[str(v / "bin" / "alias")] == (0, g1)
    assert oct(real_stat(v / "bin" / "tool").st_mode & 0o777) == "0o750"
    # the turn joins the group of the environment at its mount, and no group for a path outside the range
    assert E.reader_gid(str(v)) == g1 and E.reader_gid(str(store)) is None and E.reader_gid("") is None


def test_the_slug_is_a_path_segment(store):
    assert E.slug_ok("content-studio") and E.slug_ok("a.b_c") and not E.slug_ok("../x") and not E.slug_ok("a/b") and not E.slug_ok("")


def test_declared_specs_are_checked_and_the_runtimes_are_what_the_box_has(store):
    assert E.clean_specs(["pyyaml==6.0.2", "sharp@0.33.5", "@scope/pkg@1.0.0", "ffmpeg", "bad spec!", "", "pyyaml==6.0.2", "../x"]) == \
        ["pyyaml==6.0.2", "sharp@0.33.5", "@scope/pkg@1.0.0", "ffmpeg"]
    rt = E.runtimes()
    assert isinstance(rt["python"], list) and all(v.startswith("3.") for v in rt["python"]) and isinstance(rt["apt"], bool)
    # a declared pip package with no network still records what was asked; the manifests path is unchanged
    E.write_file("henv_d", "run.py", b"print(1)\n")
    E.start_build("henv_d", 1, "declared", spec={"pip": [], "npm": [], "apt": [], "python": rt["python"][-1] if rt["python"] else ""})
    rec = _wait("henv_d", 1)
    assert rec["status"] == "ready" and rec["declared"] == {"pip": [], "npm": [], "apt": []}


def test_a_build_writes_its_record_as_each_step_ends_with_the_stage(store, monkeypatch):
    """The record on disk is what the owner reads while a build runs: written as steps end, with
    the step's name, not only when the build is over."""
    writes: list[tuple[str, int]] = []
    real = E._write_record

    def spy(dst, rec):
        writes.append((str(rec.get("stage")), len(rec.get("log") or [])))
        real(dst, rec)
    monkeypatch.setattr(E, "_write_record", spy)
    E.write_file("henv_s", "requirements.txt", b"")
    E.write_file("henv_s", "setup.sh", b"#!/bin/sh\necho preparing\n")
    E.start_build("henv_s", 1, "staged")
    rec = _wait("henv_s", 1)
    assert rec["status"] == "ready" and rec["stage"] == ""
    stages = [w[0] for w in writes]
    assert stages[0] == "starting" and "copying files" in stages and "python packages" in stages and "setup.sh" in stages and "finishing" in stages
    assert len(writes) >= 8, writes     # the start, each stage, and after each command's line and output
    logs = [w[1] for w in writes]
    assert logs == sorted(logs) and logs[-1] > logs[0]   # the log only grows between writes


def test_a_package_check_asks_the_registry_and_refuses_what_is_not_there(monkeypatch):
    answers = {
        "https://pypi.org/pypi/numpy/json": (200, {"info": {"name": "numpy", "version": "2.5.3"}, "releases": {"2.5.3": [], "2.5.2": []}}),
        "https://pypi.org/pypi/numpyy/json": (404, {}),
        "https://registry.npmjs.org/@types%2Fnode": (200, {"dist-tags": {"latest": "24.1.0"}, "versions": {"24.1.0": {}, "22.0.0": {}}}),
        "https://registry.npmjs.org/no-such-pkg-xyz": (404, {}),
    }
    monkeypatch.setattr(E, "_http_json", lambda url: answers.get(url, (503, {})))
    ok = E.check_package("pip", "numpy")
    assert ok["exists"] is True and ok["latest"] == "2.5.3" and ok["version"] == "" and not ok["error"]
    pinned = E.check_package("pip", "numpy==2.5.2")
    assert pinned["exists"] is True and pinned["version"] == "2.5.2"
    missing_pin = E.check_package("pip", "numpy==9.9")
    assert missing_pin["exists"] is True and missing_pin["version"] == "" and "9.9 is not published" in missing_pin["error"] and "2.5.3" in missing_pin["error"]
    gone = E.check_package("pip", "numpyy")
    assert gone["exists"] is False and "not on PyPI" in gone["error"]
    scoped = E.check_package("npm", "@types/node@24.1.0")
    assert scoped["exists"] is True and scoped["name"] == "@types/node" and scoped["version"] == "24.1.0"
    assert E.check_package("npm", "no-such-pkg-xyz")["exists"] is False
    down = E.check_package("pip", "requests")
    assert down["exists"] is None and "could not be asked" in down["error"]
    with pytest.raises(HTTPException):
        E.check_package("cargo", "serde")
    with pytest.raises(HTTPException):
        E.check_package("pip", "not a spec !!")
    # apt: the box's own lists
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd[:2])
        class R:
            stdout = ""
            returncode = 0
        out = R()
        if cmd[:2] == ["apt-cache", "policy"]:
            out.stdout = "jq:\n  Installed: (none)\n  Candidate: 1.7.1-3\n" if cmd[2] == "jq" else "N: Unable to locate package nope\n"
        if cmd[:2] == ["apt-cache", "madison"]:
            out.stdout = " jq | 1.7.1-3 | http://deb.debian.org bookworm/main amd64 Packages\n"
        return out
    monkeypatch.setattr(E.subprocess, "run", fake_run)
    monkeypatch.setattr(E, "_apt_lists", lambda: None)
    apt = E.check_package("apt", "jq=1.7.1-3")
    assert apt["exists"] is True and apt["latest"] == "1.7.1-3" and apt["version"] == "1.7.1-3"
    assert E.check_package("apt", "nope")["exists"] is False


def test_whether_the_box_already_has_a_system_package_is_dpkgs_answer_and_asks_no_registry(monkeypatch):
    """A kit that declares only what the image holds needs no environment built (gateway
    _kit_environment_in_image), so the question must be answered on a box with no network: dpkg alone,
    never apt's lists. Unclear is None, and the gateway then builds."""
    asked = []

    def fake_run(cmd, **kw):
        asked.append(cmd)
        class R:
            stdout = ""
            returncode = 0
        out = R()
        name = cmd[-1]
        if name == "ffmpeg":
            out.stdout = "installed\t7:5.1.6-0+deb12u1\n"
        elif name == "libc6":                       # two architectures of one package
            out.stdout = "installed\t2.36-9\ninstalled\t2.36-9\n"
        elif name == "removed-once":                # known to dpkg, not installed: its configuration is all that is left
            out.stdout = "config-files\t1.0\n"
        elif name == "jq":
            out.returncode = 1                      # dpkg-query: no packages found matching jq
        else:
            out.returncode = 2                      # dpkg itself failed
        return out
    monkeypatch.setattr(E.subprocess, "run", fake_run)
    monkeypatch.setattr(E, "_tool_env", lambda: {})
    monkeypatch.setattr(E, "_apt_lists", lambda: (_ for _ in ()).throw(AssertionError("the registry was asked")))
    have = E.apt_installed("ffmpeg")
    assert have == {"manager": "apt", "name": "ffmpeg", "spec": "ffmpeg", "installed": True, "version": "7:5.1.6-0+deb12u1"}
    assert asked[0][:2] == ["dpkg-query", "-W"] and asked[0][-1] == "ffmpeg"
    assert E.apt_installed("libc6")["installed"] is True
    assert E.apt_installed("jq")["installed"] is False
    assert E.apt_installed("removed-once")["installed"] is False
    assert E.apt_installed("broken")["installed"] is None
    # a pin is installed only at that version, in either spelling of the operator
    assert E.apt_installed("ffmpeg=7:5.1.6-0+deb12u1")["installed"] is True
    assert E.apt_installed("ffmpeg==7:5.1.6-0+deb12u1")["installed"] is True
    assert E.apt_installed("ffmpeg=7:6.0-1")["installed"] is False
    # a range is one a build refuses, so it is never "already here", and dpkg is not asked
    n = len(asked)
    assert E.apt_installed("ffmpeg>=5")["installed"] is False and len(asked) == n
    with pytest.raises(HTTPException):
        E.apt_installed("not a spec !!")

    def gone(cmd, **kw):
        raise FileNotFoundError("dpkg-query")
    monkeypatch.setattr(E.subprocess, "run", gone)
    assert E.apt_installed("ffmpeg")["installed"] is None


def _apt_install_argv(monkeypatch, tmp_path, names):
    """The `apt-get install` command line `_apt_into_layer` hands the box for these declared specs,
    with `_run` stubbed: no apt, no network, no image, and the same argv a build would get."""
    calls = []

    def fake_run(log, cmd, cwd, env, deadline, run_as=None, flush=None):
        calls.append(cmd)
        if cmd[:3] == ["apt-get", "install", "-y"]:
            archives = tmp_path / "apt-archives"
            archives.mkdir(parents=True, exist_ok=True)
            (archives / "jq_1.7.1-3_amd64.deb").write_bytes(b"!")   # what apt would have downloaded
    monkeypatch.setattr(E, "_run", fake_run)
    layer = tmp_path / "layer"
    layer.mkdir(exist_ok=True)
    E._apt_into_layer([], layer, names, {}, str(tmp_path), time.time() + 60)
    return next(c for c in calls if c[:3] == ["apt-get", "install", "-y"])


def test_an_apt_spec_reaches_apt_as_the_version_the_declaration_names(monkeypatch, tmp_path):
    """#427: the pin was cut off before `apt-get` ran, so the layer held a different version than
    the record declared and nothing said so. A pin apt cannot satisfy must fail the build instead."""
    exact = _apt_install_argv(monkeypatch, tmp_path, ["jq=1.7.1-3"])
    assert "jq=1.7.1-3" in exact and "jq" not in exact
    # pip's `==` is not apt's grammar: it arrives as the single `=` apt parses
    doubled = _apt_install_argv(monkeypatch, tmp_path, ["jq==1.7.1-3"])
    assert "jq==1.7.1-3" not in doubled and "jq=1.7.1-3" in doubled
    # a range: apt has no syntax for one, and installing the newest whatever the range says would be
    # #427's silent substitution again, so the build fails naming it before apt runs at all
    for specs in (["jq>=1.6"], ["jq=1.7.1-3", "libyaml>=0.2", "curl"]):
        with pytest.raises(RuntimeError, match=r"cannot hold to (jq>=1\.6|libyaml>=0\.2)"):
            _apt_install_argv(monkeypatch, tmp_path, specs)
    # a bare name keeps its shape: only a pin gets the `=` joined back on
    bare = _apt_install_argv(monkeypatch, tmp_path, ["jq"])
    assert "jq" in bare and not any("=" in str(a) and a.startswith("jq") for a in bare)
    # several declarations keep their own arms, and the package specs are still the last words
    mixed = _apt_install_argv(monkeypatch, tmp_path, ["jq=1.7.1-3", "libyaml==0.2.5-1", "curl"])
    assert mixed[-3:] == ["jq=1.7.1-3", "libyaml=0.2.5-1", "curl"]
    assert mixed[:2] == ["apt-get", "install"] and "Debug::NoLocking=1" in mixed
    # #427's remaining question: a pin older than a version the image already has is planned by apt
    # as a downgrade, and `-y` alone stops on "Packages were downgraded and -y was used without
    # --allow-downgrades". The download goes to the layer's own cache, so the plan is all it changes.
    assert all("--allow-downgrades" in argv for argv in (exact, doubled, bare, mixed))


def test_a_range_is_a_name_with_no_pin_for_every_manager(monkeypatch):
    """`spec_parts` documents that a range is a name with no pin, and both the build's apt line and
    the console's package check read through it. Looking for the pin operator first broke that
    promise for every range that ends in `=`: `jq>=1.6` came back as the name `jq>`."""
    for spec, want in (("jq", ("jq", "")),
                       ("jq=1.7.1-3", ("jq", "1.7.1-3")),
                       ("jq==1.7.1-3", ("jq", "1.7.1-3")),
                       ("jq>=1.6", ("jq", "")),
                       ("jq<=1.6", ("jq", "")),
                       ("jq~=1.6", ("jq", "")),
                       ("jq!=1.6", ("jq", "")),
                       ("jq>1.6", ("jq", "")),
                       ("jq<1.6", ("jq", ""))):
        assert E.spec_parts(spec, "apt") == want, spec
        assert E.spec_parts(spec, "pip") == want, spec
    assert E.spec_parts("@types/node@24.1.0", "npm") == ("@types/node", "24.1.0")

    # and the registry is asked about the package a range names, not about `jq>`: before, an apt
    # range was looked up as a package literally called `jq>`, which is never in the box's lists
    def fake_run(cmd, **kw):
        class R:
            stdout, returncode = "", 0
        out = R()
        if cmd[:2] == ["apt-cache", "policy"]:
            assert cmd[2] == "jq", cmd      # the name, with no operator left glued to it
            out.stdout = "jq:\n  Installed: (none)\n  Candidate: 1.7.1-3\n"
        if cmd[:2] == ["apt-cache", "madison"]:
            out.stdout = " jq | 1.7.1-3 | http://deb.debian.org bookworm/main amd64 Packages\n"
        return out
    monkeypatch.setattr(E.subprocess, "run", fake_run)
    monkeypatch.setattr(E, "_apt_lists", lambda: None)
    ranged = E.check_package("apt", "jq>=1.6")
    assert ranged["exists"] is True and ranged["latest"] == "1.7.1-3" and ranged["version"] == ""
    # and it is refused there, with the reason, so the console never adds a range apt cannot hold to
    assert "cannot hold to jq>=1.6" in ranged["error"] and "jq=1.7.1-3" in ranged["error"]


def test_a_git_import_lands_files_and_directories_and_never_follows_a_link(store, tmp_path, monkeypatch):
    """A link a repository commits is dropped and counted, like an archive's; following it as root
    wrote what it pointed at into the source (reported privately). The clone gets the build's
    environment, without the runner's secrets."""
    outside = tmp_path / "outside"
    (outside / "dir").mkdir(parents=True)
    (outside / "private.txt").write_text("not for the environment")
    (outside / "dir" / "inner.txt").write_text("nor this")
    monkeypatch.setenv("HR_SECRET_KEY", "runner-secret-value")
    monkeypatch.setenv("HARNESS_INTERNAL_KEY", "runner-internal-value")
    seen = {}

    def fake_clone(cmd, **kw):
        seen["env"] = kw.get("env") or {}
        repo = pathlib.Path(cmd[-1])
        (repo / ".git").mkdir(parents=True)
        (repo / "src").mkdir()
        (repo / "README.md").write_text("hello\n")
        (repo / "src" / "run.sh").write_text("echo hi\n")
        os.chmod(repo / "src" / "run.sh", 0o755)
        os.symlink(outside / "private.txt", repo / "leak.txt")
        os.symlink(outside / "dir", repo / "src" / "linked-dir")
        os.symlink("README.md", repo / "readme-alias")
        return None
    monkeypatch.setattr(E, "_fetch_repo", fake_clone)
    out = E.import_git("henv_g", "https://example.com/repo.git")
    assert out["written"] == 2 and out["skipped"] == 3, out
    files = {e["path"] for e in E.tree("henv_g") if not e["dir"]}
    assert files == {"README.md", "src/run.sh"}
    src = E.source_dir("henv_g")
    assert not any(p.is_symlink() for p in src.rglob("*"))
    assert all("not for the environment" not in p.read_text() and "nor this" not in p.read_text()
               for p in src.rglob("*") if p.is_file())
    assert os.stat(src / "src" / "run.sh").st_mode & 0o111
    assert "HR_SECRET_KEY" not in seen["env"] and "HARNESS_INTERNAL_KEY" not in seen["env"]
    assert seen["env"]["GIT_TERMINAL_PROMPT"] == "0"


def test_a_deleted_environment_takes_down_only_its_own_path(store):
    """Deleting keeps the files for 30 days and frees the name at once; by the time the files go,
    another environment may be mounted under that name, and its path must stay."""
    def point(env_id, slug):
        E.env_dir(env_id).mkdir(parents=True, exist_ok=True)
        os.makedirs(E.ENV_MOUNT, exist_ok=True)
        link = E.mount_path(slug)
        if os.path.lexists(link):
            os.unlink(link)
        os.symlink(str(E.active_link(env_id)), link)

    a, b = "henv_" + "a" * 32, "henv_" + "b" * 32
    point(a, "data")
    E.drop_mount("data", a)                      # the delete: its path goes, its files stay
    assert not os.path.lexists(E.mount_path("data")) and E.env_dir(a).is_dir()
    point(b, "data")                             # the name is taken by another environment
    E.drop_mount("data", a)
    E.delete_environment(a)                      # the sweep, 30 days later: no name given
    assert os.readlink(E.mount_path("data")) == str(E.active_link(b))
    assert not E.env_dir(a).exists()


def test_taking_a_path_down_refuses_a_name_that_is_not_one_segment(store):
    for slug in ("../outside", "a/b", "", ".."):
        with pytest.raises(HTTPException):
            E.drop_mount(slug, "henv_" + "a" * 32)


def test_a_pinned_git_clone_connects_to_the_address_the_gateway_classified(store, monkeypatch):
    """On a shared deployment the gateway hands over host:port:address; git must not resolve the
    name again when it connects (a DNS rebind), nor follow a redirect to a name it would resolve."""
    seen = []

    def fake_run(cmd, **kw):
        seen.append(cmd)
        os.makedirs(cmd[-1], exist_ok=True)
        pathlib.Path(cmd[-1], "README.md").write_text("hi\n")
        return None
    monkeypatch.setattr(E, "_fetch_repo", fake_run)
    E.import_git("henv_" + "c" * 32, "https://git.example/team/repo.git", pin="git.example:443:140.82.112.3")
    E.import_git("henv_" + "c" * 32, "git@git.example:team/repo.git", pin="git.example:22:140.82.112.3")
    E.import_git("henv_" + "c" * 32, "https://git.example/team/repo.git")
    https, ssh, unpinned = seen
    assert https[:5] == ["git", "-c", "http.curloptResolve=git.example:443:140.82.112.3",
                         "-c", "http.followRedirects=false"]
    assert ssh[:3] == ["git", "-c", "core.sshCommand=ssh -o HostName=140.82.112.3 -o HostKeyAlias=git.example"]
    assert unpinned[:2] == ["git", "clone"]
    # through the route, as the gateway sends it
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(E.router)
    r = TestClient(app).post(f"/environments/henv_{'c' * 32}/import",
                             params={"git_url": "https://git.example/team/repo.git", "git_pin": "git.example:443:140.82.112.3"})
    assert r.status_code == 200 and seen[-1][:3] == ["git", "-c", "http.curloptResolve=git.example:443:140.82.112.3"]
    for bad in ("git.example:443:not-an-address", "git.example::140.82.112.3", "a b:22:140.82.112.3"):
        with pytest.raises(HTTPException):
            E.import_git("henv_" + "c" * 32, "git@git.example:team/repo.git" if " " in bad else
                         "https://git.example/team/repo.git", pin=bad)


def test_pinned_git_clone_handles_ipv6_literal_hosts(store, monkeypatch):
    seen: list[list[str]] = []

    def fake_run(cmd, **kw):
        seen.append(cmd)
        os.makedirs(cmd[-1], exist_ok=True)
        pathlib.Path(cmd[-1], "README.md").write_text("hi\n")
        return None

    monkeypatch.setattr(E, "_fetch_repo", fake_run)
    eid = "henv_" + "e" * 32
    E.import_git(eid, "https://[2606:4700::6810:1]/org/repo.git",
                 pin="[2606:4700::6810:1]:443:2606:4700::6810:1")
    E.import_git(eid, "http://[2606:4700::6810:1]/org/repo.git",
                 pin="[2606:4700::6810:1]:80:2606:4700::6810:1")
    E.import_git(eid, "https://[2606:4700:0000::6810:1]:8443/org/repo.git",
                 pin="[2606:4700:0000::6810:1]:8443:2606:4700::6810:1")
    E.import_git(eid, "https://git.example/org/repo.git",
                 pin="git.example:443:2606:4700::6810:1")
    E.import_git(eid, "ssh://git@[2606:4700::6810:1]/org/repo.git",
                 pin="[2606:4700::6810:1]:22:2606:4700::6810:1")
    E.import_git(eid, "git@[2606:4700::6810:1]:org/repo.git",
                 pin="[2606:4700::6810:1]:22:2606:4700::6810:1")

    https_lit, http_lit, https_port, https_name_v6, ssh_lit, scp_lit = seen
    assert https_lit[:4] == ["git", "-c", "http.followRedirects=false", "clone"]
    assert http_lit[:4] == ["git", "-c", "http.followRedirects=false", "clone"]
    assert https_port[:4] == ["git", "-c", "http.followRedirects=false", "clone"]
    assert https_name_v6[:5] == ["git", "-c", "http.curloptResolve=git.example:443:[2606:4700::6810:1]",
                                 "-c", "http.followRedirects=false"]
    want_ssh = ["git", "-c", "core.sshCommand=ssh -o HostName=2606:4700::6810:1 -o HostKeyAlias=2606:4700::6810:1"]
    assert ssh_lit[:3] == want_ssh
    assert scp_lit[:3] == want_ssh

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(E.router)
    r = TestClient(app).post(
        f"/environments/{eid}/import",
        params={"git_url": "https://[2606:4700::6810:1]/org/repo.git",
                "git_pin": "[2606:4700::6810:1]:443:2606:4700::6810:1"},
    )
    assert r.status_code == 200 and seen[-1][:4] == ["git", "-c", "http.followRedirects=false", "clone"]

    for url, bad_pin in (
        ("https://[2606:4700::6810:1]/org/repo.git", "2606:4700::6810:1:443:2606:4700::6810:1"),
        ("https://git.example/org/repo.git", "[git.example]:443:140.82.112.3"),
        ("https://140.82.112.3/org/repo.git", "[140.82.112.3]:443:140.82.112.3"),
        ("https://evil.example/org/repo.git", "[2606:4700::6810:1]:443:2606:4700::6810:1"),
        ("https://[2606:4700::6810:1]:8443/org/repo.git", "[2606:4700::6810:1]:443:2606:4700::6810:1"),
        ("https://[2606:4700::6810:1]/org/repo.git", "[2606:4700::6810:1]:443:2606:4700::6810:2"),
        ("https://[2606:4700::6810:1]/org/repo.git", "[2606:4700::6810:1]:0:2606:4700::6810:1"),
        ("https://[2606:4700::6810:1]/org/repo.git", "[2606:4700::6810:1]:70000:2606:4700::6810:1"),
        # a zone id: ipaddress parses any text after "%", and the ssh command line is run by a shell
        ("ssh://git@[2606:4700::6810:1]/org/repo.git", "[2606:4700::6810:1%$(id)]:22:2606:4700::6810:1"),
        ("git@[2606:4700::6810:1]:org/repo.git", "[2606:4700::6810:1%eth0]:22:2606:4700::6810:1"),
        ("git@git.example:org/repo.git", "git.example:22:2606:4700::6810:1%$(id)"),
        ("https://[2606:4700::6810:1%25eth0]/org/repo.git", "[2606:4700::6810:1%eth0]:443:2606:4700::6810:1%eth0"),
    ):
        with pytest.raises(HTTPException) as exc:
            E.import_git(eid, url, pin=bad_pin)
        assert exc.value.status_code == 400


def test_git_accepts_ipv6_literal_pin_args_without_curl_resolve_error():
    import shutil
    import subprocess

    if not shutil.which("git"):
        pytest.skip("git not installed")
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    args = E._git_pin_args("http://[::1]:1/org/repo.git", "[::1]:1:::1")
    r = subprocess.run(
        ["git", *args, "ls-remote", "http://[::1]:1/org/repo.git"],
        capture_output=True, text=True, timeout=5, env=env,
    )
    assert r.returncode != 0
    assert "Couldn't parse CURLOPT_RESOLVE entry" not in r.stderr
    assert "connect" in r.stderr.lower(), r.stderr


def test_a_write_waiting_on_a_snapshot_or_a_slow_import_leaves_the_runner_answering(store, monkeypatch):
    """The runner answers every turn from one event loop. A write waiting for the source lock, or a
    git clone, run on that loop froze every other request until it ended (on 0.32.8 a 4.6 s import
    kept the runner's /healthz waiting 4.3 s); both now run in a worker thread."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(E.router)

    @app.get("/ping")
    async def ping():
        return {}

    eid = "henv_" + "d" * 32
    E.write_file(eid, "a.txt", b"1")
    done: dict = {}

    def ping_seconds(c):
        """How long the loop took to answer, or None when it had not answered in 2 s."""
        out: dict = {}
        th = threading.Thread(target=lambda: (t0 := time.time(), c.get("/ping"), out.update(s=time.time() - t0)), daemon=True)
        th.start()
        th.join(2.0)
        return out.get("s")

    with TestClient(app) as c:              # one client, one event loop, as in the runner
        lock = E._source_lock(eid)
        lock.acquire()                      # a build is inside its snapshot
        try:
            w = threading.Thread(target=lambda: done.update(w=c.put(f"/environments/{eid}/source",
                                                                    params={"path": "a.txt"}, content=b"2")), daemon=True)
            w.start()
            time.sleep(0.3)
            waited = ping_seconds(c)
            still_waiting = "w" not in done     # the write is held until the snapshot ends
        finally:
            lock.release()
        w.join(10)
        assert waited is not None and waited < 1.0, f"the runner did not answer while a write waited ({waited})"
        assert still_waiting and done["w"].status_code == 200 and E.read_file(eid, "a.txt")[0] == b"2"

        monkeypatch.setattr(E, "import_git", lambda *a, **k: (time.sleep(1.5), {"imported": "git"})[1])
        g = threading.Thread(target=lambda: done.update(g=c.post(f"/environments/{eid}/import",
                                                                 params={"git_url": "https://git.example/x.git"})), daemon=True)
        g.start()
        time.sleep(0.3)
        waited = ping_seconds(c)
        g.join(10)
        assert waited is not None and waited < 1.0, f"the runner did not answer while a git import ran ({waited})"
        assert done["g"].status_code == 200


def test_a_pip_pin_finds_its_version_whatever_zeros_it_ends_in(monkeypatch):
    """pip installs 2.32.0 for `requests==2.32`, but the check said 2.32 was not published."""
    releases = {v: [] for v in ("2.32.0", "2.32.3", "1.0", "10", "3.0rc1")}
    monkeypatch.setattr(E, "_http_json", lambda url: (200, {"info": {"name": "requests", "version": "10"}, "releases": releases}))
    for pin, want in (("2.32", "2.32.0"), ("2.32.0", "2.32.0"), ("2.32.3", "2.32.3"), ("1", "1.0"), ("1.0.0", "1.0"),
                      ("10.0", "10"), ("3.0rc1", "3.0rc1")):
        out = E.check_package("pip", f"requests=={pin}")
        assert out["version"] == want and out["error"] == "", pin
    for pin in ("2.3", "2.32.1", "3.0", "100"):
        assert "is not published" in E.check_package("pip", f"requests=={pin}")["error"], pin


def test_an_npm_range_is_a_name_with_no_pin(monkeypatch):
    """npm's ranges went through as exact pins, so `lodash@^4.17.0` was checked against the
    registry's exact versions and refused as "not published" though npm installs it."""
    for spec in ("lodash@^4.17.0", "lodash@~4.17", "lodash@>=4", "lodash@4.x", "lodash@*", "lodash@1 || 2"):
        assert E.spec_parts(spec, "npm") == ("lodash", ""), spec
    for spec, want in (("lodash@4.17.21", ("lodash", "4.17.21")), ("@types/node@24.1.0", ("@types/node", "24.1.0")),
                       ("lodash@1.0.0-rc.1", ("lodash", "1.0.0-rc.1")), ("lodash", ("lodash", ""))):
        assert E.spec_parts(spec, "npm") == want, spec
    answers = {"https://registry.npmjs.org/lodash": (200, {"dist-tags": {"latest": "4.17.21"},
                                                          "versions": {"4.17.21": {}, "4.17.20": {}}})}
    monkeypatch.setattr(E, "_http_json", lambda url: answers.get(url, (503, {})))
    ranged = E.check_package("npm", "lodash@^4.17.0")
    assert ranged["exists"] is True and ranged["error"] == "" and ranged["version"] == ""
    assert "not published" in E.check_package("npm", "lodash@9.9.9")["error"]


def test_an_npm_version_with_parts_left_out_is_a_range(monkeypatch):
    """npm installs the newest 4.x for `lodash@4`, but the check looked for a version called "4" and said it was not
    published."""
    for spec in ("lodash@4", "lodash@4.17", "lodash@0"):
        assert E.spec_parts(spec, "npm") == ("lodash", ""), spec
    assert E.spec_parts("@types/node@22", "npm") == ("@types/node", "")
    for spec, pin in (("lodash@4.17.21", "4.17.21"), ("lodash@next", "next"), ("lodash@4.0.0-beta", "4.0.0-beta")):
        assert E.spec_parts(spec, "npm") == ("lodash", pin), spec
    monkeypatch.setattr(E, "_http_json", lambda url: (200, {"dist-tags": {"latest": "4.17.21"}, "versions": {"4.17.21": {}}}))
    out = E.check_package("npm", "lodash@4")
    assert out["exists"] is True and out["error"] == "" and out["version"] == ""


def test_a_pip_wildcard_pin_is_a_name_with_no_pin(monkeypatch):
    """PEP 440's prefix match (`numpy==1.4.*`) is every release beginning `1.4.`, not one version,
    the way npm's `lodash@4.x` is not. It went through as an exact pin, so it was checked against
    PyPI's exact releases and refused as "not published" though pip installs it."""
    for spec in ("numpy==1.4.*", "numpy==1.*", "numpy == 1.4.* "):
        assert E.spec_parts(spec, "pip") == ("numpy", ""), spec
    for spec, want in (("numpy==1.4.0", ("numpy", "1.4.0")), ("numpy==1.4.0rc1", ("numpy", "1.4.0rc1")),
                       ("numpy", ("numpy", ""))):
        assert E.spec_parts(spec, "pip") == want, spec

    answers = {"https://pypi.org/pypi/numpy/json": (200, {"info": {"version": "2.3.1", "name": "numpy"},
                                                          "releases": {"1.4.0": {}, "1.4.1": {}, "2.3.1": {}}})}
    monkeypatch.setattr(E, "_http_json", lambda url: answers.get(url, (503, {})))
    ranged = E.check_package("pip", "numpy==1.4.*")
    assert ranged["exists"] is True and ranged["error"] == "" and ranged["version"] == ""
    assert "not published" in E.check_package("pip", "numpy==9.9.9")["error"]
    # and an apt declaration keeps its pin verbatim: apt has no wildcard, so `=1.4.*` is a pin
    # that is genuinely not in the sources, which is what the check should say.
    assert E.spec_parts("jq=1.4.*", "apt") == ("jq", "1.4.*")


def test_an_npm_dist_tag_resolves_to_its_version(monkeypatch):
    """#494: `lodash@latest` names a dist-tag, not a version — the check resolves the tag
    instead of reporting it "not published". An unknown tag keeps the error."""
    answers = {
        "https://registry.npmjs.org/lodash": (200, {
            "dist-tags": {"latest": "4.17.21", "next": "4.17.22-beta.0"},
            "versions": {"4.17.21": {}, "4.17.20": {}},
        }),
    }
    monkeypatch.setattr(E, "_http_json", lambda url: answers.get(url, (503, {})))
    tagged = E.check_package("npm", "lodash@latest")
    assert tagged["exists"] is True and tagged["version"] == "4.17.21" and not tagged["error"]
    other_tag = E.check_package("npm", "lodash@next")
    assert other_tag["version"] == "4.17.22-beta.0" and not other_tag["error"]
    unknown = E.check_package("npm", "lodash@no-such-tag")
    assert unknown["version"] == "" and "no-such-tag is not published" in unknown["error"]
    exact = E.check_package("npm", "lodash@9.9.9")
    assert exact["version"] == "" and "9.9.9 is not published" in exact["error"]
    pinned = E.check_package("npm", "lodash@4.17.20")
    assert pinned["version"] == "4.17.20" and not pinned["error"]


def test_an_apt_epoch_is_a_spec_the_check_recommends_and_both_the_check_and_the_build_accept(monkeypatch, tmp_path):
    """An apt version may carry an epoch (`7:4.4.2-0ubuntu0.22.04.1`), and `_SPEC_RE` left `:` out of
    its version class, so the spec `check_package` itself tells an owner to declare came back from
    `check_package` as HTTP 400 "that is not a package spec" and was dropped from a build's
    declaration by `clean_specs` with no error at all. The rest of the file already reads epochs:
    the `Candidate:` line is split once on `:`, and `_apt_packages` decodes `%3a` back to one."""
    candidate = "7:4.4.2-0ubuntu0.22.04.1"

    def fake_run(cmd, **kw):
        class R:
            stdout, stderr, returncode = "", "", 0
        out = R()
        if cmd[:2] == ["apt-cache", "policy"]:
            assert cmd[2] == "ffmpeg", cmd
            out.stdout = f"ffmpeg:\n  Installed: (none)\n  Candidate: {candidate}\n"
        if cmd[:2] == ["apt-cache", "madison"]:
            out.stdout = f" ffmpeg | {candidate} | http://archive.ubuntu.com jammy/main amd64 Packages\n"
        return out
    monkeypatch.setattr(E.subprocess, "run", fake_run)
    monkeypatch.setattr(E, "_apt_lists", lambda: None)

    # the round trip: the advice a range gets names a spec, and that spec is accepted
    advice = E.check_package("apt", "ffmpeg>=7")["error"]
    recommended = advice.split(", or ", 1)[1].split(" to pin", 1)[0]
    assert recommended == f"ffmpeg={candidate}", advice
    pinned = E.check_package("apt", recommended)
    assert pinned["error"] == "" and pinned["exists"] is True and pinned["version"] == candidate
    assert E.spec_parts(recommended, "apt") == ("ffmpeg", candidate)

    # and the build keeps it instead of silently dropping it: it reaches apt-get as declared
    assert E.clean_specs([recommended]) == [recommended]
    argv = _apt_install_argv(monkeypatch, tmp_path, [recommended])
    assert argv[-1] == f"ffmpeg={candidate}", argv

    # the gate is still a gate: the colon is admitted only as apt's epoch, so nothing else a colon
    # introduces becomes a spec, and a malformed version is refused as before
    for bad in ("foo@npm:other", "pkg@https://example.invalid/x", "ffmpeg=1:2:3", ":1.0",
                "ffmpeg=99999:1.0", "jq==1.0;rm -rf /", "jq=1.0 2.0"):
        assert E.clean_specs([bad]) == [], bad
        with pytest.raises(HTTPException) as e:
            E.check_package("apt", bad)
        assert e.value.status_code == 400 and e.value.detail == "that is not a package spec", bad

    # `_SPEC_RE` is shared with pip and npm, which have no epoch: their own spellings are unchanged
    for ok in ("requests==2.31.0", "numpy==1.4.*", "numpy>=1.4", "lodash@^4.17.0", "lodash@4.x",
               "@types/node@24.1.0", "lodash@latest", "jq"):
        assert E.clean_specs([ok]) == [ok], ok


# ── #761: a total for the source, and a cap on a git clone ─────────────────────────────────────────
def test_the_source_has_a_total_and_a_change_past_it_leaves_the_source_as_it_was(store, tmp_path, monkeypatch):
    """Each write, merge and import is capped on its own; without a total, repeated ones grow one
    environment's source without limit. Every way in is checked before anything changes."""
    monkeypatch.setattr(E, "SOURCE_MAX_BYTES", 100)
    monkeypatch.setattr(E, "SOURCE_MAX_ENTRIES", 5)
    E.write_file("henv_q", "a.txt", b"x" * 60)
    with pytest.raises(HTTPException) as exc:
        E.write_file("henv_q", "b.txt", b"x" * 41)                 # 101 bytes in all
    assert exc.value.status_code == 413 and "more than 100 bytes" in exc.value.detail
    assert E.source_stat("henv_q") == {"count": 1, "bytes": 60}
    E.write_file("henv_q", "a.txt", b"x" * 100)                    # an overwrite counts its new size only
    E.write_file("henv_q", "a.txt", b"x" * 10)
    with pytest.raises(HTTPException) as exc:
        E.make_dir("henv_q", "d1/d2/d3/d4/d5")                     # 1 + 5 entries
    assert exc.value.status_code == 413 and "more than 5 entries" in exc.value.detail
    with pytest.raises(HTTPException) as exc:
        E.write_file("henv_q", "d1/d2/d3/d4/f.txt", b"x")          # the parents it makes count too
    assert exc.value.status_code == 413 and "more than 5 entries" in exc.value.detail
    assert {e["path"] for e in E.tree("henv_q")} == {"a.txt"}
    E.write_file("henv_q", "d1/d2/f.txt", b"x")                    # a.txt, d1, d2, f.txt: 4 entries
    E.make_dir("henv_q", "d1/d3")                                  # 5: exactly at the cap
    assert E._usage(E.source_dir("henv_q")) == (5, 11)

    def zip_of(files):
        path = tmp_path / f"{len(list(tmp_path.iterdir()))}.zip"
        with zipfile.ZipFile(path, "w") as zf:
            for name, data in files.items():
                zf.writestr(name, data)
        return str(path)
    before = {e["path"] for e in E.tree("henv_q")}
    with pytest.raises(HTTPException) as exc:                      # a merge: one more entry is one too many
        E.import_archive("henv_q", zip_of({"new.txt": b"x"}))
    assert exc.value.status_code == 413 and {e["path"] for e in E.tree("henv_q")} == before
    E.import_archive("henv_q", zip_of({"a.txt": b"y" * 50}))      # merged over an existing file: its new size
    assert E._usage(E.source_dir("henv_q")) == (5, 51)
    with pytest.raises(HTTPException) as exc:
        E.import_archive("henv_q", zip_of({"a.txt": b"y" * 100}))  # 100 + 1: past the bytes
    assert exc.value.status_code == 413 and E._usage(E.source_dir("henv_q")) == (5, 51)
    with pytest.raises(HTTPException) as exc:
        E.import_archive("henv_q", zip_of({"big.bin": b"z" * 101}), replace=True)
    assert exc.value.status_code == 413 and E._usage(E.source_dir("henv_q")) == (5, 51)
    out = E.import_archive("henv_q", zip_of({"big.bin": b"z" * 100}), replace=True)   # a replace counts only itself
    assert out["count"] == 1 and out["bytes"] == 100
    E.write_file("henv_q", "big.bin", b"z" * 100)                    # establish a kept total for the git import

    def fake_clone(cmd, **kw):
        repo = pathlib.Path(cmd[-1])
        (repo / ".git").mkdir(parents=True)
        (repo / ".git" / "pack").write_bytes(b"p" * 500)          # the clone's own data is not the source's
        (repo / "one.txt").write_bytes(b"x")
    monkeypatch.setattr(E, "_fetch_repo", fake_clone)
    with pytest.raises(HTTPException) as exc:
        E.import_git("henv_q", "https://example.com/repo.git")    # 100 + 1 bytes
    assert exc.value.status_code == 413 and E.source_stat("henv_q") == {"count": 1, "bytes": 100}
    assert str(E.source_dir("henv_q")) not in E._source_totals
    assert E.import_git("henv_q", "https://example.com/repo.git", replace=True)["bytes"] == 1


def test_a_source_already_past_the_total_can_shrink_but_not_grow(store, monkeypatch):
    """A cap lowered under an environment that holds more must not lock it: its owner can still
    overwrite, delete and replace their way back under it."""
    E.write_file("henv_over", "a.bin", b"x" * 300)
    E.write_file("henv_over", "b.bin", b"x" * 300)
    monkeypatch.setattr(E, "SOURCE_MAX_BYTES", 100)
    E.write_file("henv_over", "a.bin", b"x" * 200)                 # 500: still past, but less
    with pytest.raises(HTTPException):
        E.write_file("henv_over", "a.bin", b"x" * 201)
    E.delete_path("henv_over", "b.bin")
    assert E.source_stat("henv_over") == {"count": 1, "bytes": 200}


# ── #776: keep the source total instead of walking the whole source on every change ──────────────
def test_source_changes_keep_an_exact_total_without_rewalking_the_source(store, monkeypatch):
    real_usage = E._usage
    roots = []

    def usage(root):
        roots.append(pathlib.Path(root))
        return real_usage(root)

    monkeypatch.setattr(E, "_usage", usage)
    env_id = "henv_kept"
    src = E.source_dir(env_id)

    E.write_file(env_id, "first.txt", b"first")
    assert roots == [src]
    roots.clear()

    E.write_file(env_id, "nested/new.txt", b"new")
    E.write_file(env_id, "nested/new.txt", b"x")
    E.write_file(env_id, "nested/new.txt", b"longer than before")
    E.make_dir(env_id, "empty/child")
    E.make_dir(env_id, "empty/child")
    E.write_file(env_id, "remove.txt", b"gone")
    E.write_file(env_id, "remove/a.txt", b"a")
    E.write_file(env_id, "remove/deep/b.txt", b"bb")
    E.delete_path(env_id, "remove.txt")
    E.delete_path(env_id, "remove")

    # Measuring the removed subtree is allowed; no later change measures the whole source.
    assert src not in roots


def test_source_changes_keep_an_exact_total_after_each_change(store):
    env_id = "henv_exact"
    src = E.source_dir(env_id)
    key = str(src)

    def exact():
        assert E._source_totals[key] == E._usage(src)

    E.write_file(env_id, "first.txt", b"first")
    exact()
    E.write_file(env_id, "nested/new.txt", b"new")
    exact()
    E.write_file(env_id, "nested/new.txt", b"x")
    exact()
    E.write_file(env_id, "nested/new.txt", b"longer than before")
    exact()
    E.make_dir(env_id, "empty/child")
    exact()
    E.make_dir(env_id, "empty/child")
    exact()
    E.write_file(env_id, "remove.txt", b"gone")
    exact()
    E.write_file(env_id, "remove/a.txt", b"a")
    exact()
    E.write_file(env_id, "remove/deep/b.txt", b"bb")
    exact()
    E.delete_path(env_id, "remove.txt")
    exact()
    E.delete_path(env_id, "remove")
    exact()


def test_delete_environment_takes_the_source_lock(store):
    env_id = "henv_delete_lock"
    E.write_file(env_id, "keep.txt", b"keep")
    src = E.source_dir(env_id)
    key = str(src)
    thread = threading.Thread(target=E.delete_environment, args=(env_id,))

    with E._source_lock(env_id):
        thread.start()
        thread.join(0.5)
        assert thread.is_alive() and src.is_dir()

    thread.join(2)
    assert not thread.is_alive()
    assert not E.env_dir(env_id).exists() and key not in E._source_totals


def test_partial_delete_drops_the_kept_total(store, monkeypatch):
    env_id = "henv_partial_delete"
    E.write_file(env_id, "remove/first.txt", b"first")
    E.write_file(env_id, "remove/second.txt", b"second")
    src = E.source_dir(env_id)
    key = str(src)

    def partial_rmtree(path):
        (pathlib.Path(path) / "first.txt").unlink()
        raise OSError("partial delete")

    with monkeypatch.context() as m:
        m.setattr(E.shutil, "rmtree", partial_rmtree)
        with pytest.raises(OSError, match="partial delete"):
            E.delete_path(env_id, "remove")

    assert key not in E._source_totals
    E.write_file(env_id, "after.txt", b"after")
    assert E._source_totals[key] == E._usage(src)


def test_partial_archive_import_drops_the_kept_total(store, tmp_path, monkeypatch):
    env_id = "henv_partial_import"
    E.write_file(env_id, "keep.txt", b"keep")
    src = E.source_dir(env_id)
    key = str(src)
    archive = tmp_path / "partial.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("new.txt", b"new")

    def partial_copy(_src, dst):
        (dst / "partial.txt").write_bytes(b"partial")
        raise OSError("partial import")

    with monkeypatch.context() as m:
        m.setattr(E, "_copy_without_links", partial_copy)
        with pytest.raises(OSError, match="partial import"):
            E.import_archive(env_id, str(archive))

    assert key not in E._source_totals
    E.write_file(env_id, "after.txt", b"after")
    assert E._source_totals[key] == E._usage(src)


def test_source_total_is_recounted_after_a_failed_change(store, monkeypatch):
    real_usage = E._usage
    env_id = "henv_kept"
    src = E.source_dir(env_id)
    key = str(src)

    E.write_file(env_id, "first.txt", b"first")
    E.write_file(env_id, "nested/new.txt", b"longer than before")
    E.make_dir(env_id, "empty/child")
    monkeypatch.setattr(E, "SOURCE_MAX_BYTES", real_usage(src)[1])
    with pytest.raises(HTTPException) as exc:
        E.write_file(env_id, "past-cap.txt", b"x")
    assert exc.value.status_code == 413
    assert E._source_totals[key] == real_usage(src)

    E._source_totals.pop(key)
    roots = []

    def usage(root):
        roots.append(pathlib.Path(root))
        return real_usage(root)

    monkeypatch.setattr(E, "_usage", usage)
    with pytest.raises(HTTPException) as exc:
        E.write_file(env_id, "still-past-cap.txt", b"x")
    assert exc.value.status_code == 413 and roots == [src]
    roots.clear()
    with pytest.raises(HTTPException):
        E.write_file(env_id, "still-past-cap.txt", b"x")
    assert roots == []


def test_a_failed_write_forces_a_recount_and_a_users_hr_tmp_file_is_left_alone(store, monkeypatch):
    real_usage = E._usage
    env_id = "henv_recount"
    src = E.source_dir(env_id)
    key = str(src)
    E.write_file(env_id, "keep.txt", b"keep")

    with monkeypatch.context() as m:
        m.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("replace failed")))
        with pytest.raises(OSError, match="replace failed"):
            E.write_file(env_id, "failed/deep/file.txt", b"partial")
    assert key not in E._source_totals
    assert (src / "failed/deep").is_dir()
    assert not (src / "failed/deep/file.txt.hr-tmp").exists()
    assert not any(path.name.startswith(".hr-tmp-") for path in src.rglob("*"))

    roots = []

    def usage(root):
        roots.append(pathlib.Path(root))
        return real_usage(root)

    monkeypatch.setattr(E, "_usage", usage)
    E.write_file(env_id, "after-failure.txt", b"ok")
    assert roots == [src]
    assert E._source_totals[key] == real_usage(src)

    E.write_file(env_id, "user.txt.hr-tmp", b"user file")
    roots.clear()
    E.write_file(env_id, "user.txt", b"replacement")
    assert roots == [] and E._source_totals[key] == real_usage(src)
    assert (src / "user.txt.hr-tmp").read_bytes() == b"user file"
    E.make_dir(env_id, "after-temporary")
    assert roots == []
    assert E._source_totals[key] == real_usage(src)

    real_mkdir = pathlib.Path.mkdir

    def fail_target_mkdir(path, *args, **kwargs):
        if path == src / "a/b":
            raise OSError("mkdir failed")
        return real_mkdir(path, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(pathlib.Path, "mkdir", fail_target_mkdir)
        with pytest.raises(OSError, match="mkdir failed"):
            E.make_dir(env_id, "a/b")
    assert key not in E._source_totals


def test_write_file_uses_a_short_private_temporary_name_and_plain_open_mode(store):
    env_id = "henv_temporary"
    long_name = "a" * 251 + ".txt"
    E.write_file(env_id, long_name, b"long name")
    assert E.read_file(env_id, long_name)[0] == b"long name"

    src = E.source_dir(env_id)
    (src / "x.txt.hr-tmp").mkdir()
    E.write_file(env_id, "x.txt", b"beside directory")
    assert E.read_file(env_id, "x.txt")[0] == b"beside directory"

    control = src / "control.bin"
    with open(control, "wb") as f:
        f.write(b"control")
    E.write_file(env_id, "written.bin", b"written")
    assert stat.S_IMODE(os.stat(src / "written.bin").st_mode) == stat.S_IMODE(os.stat(control).st_mode)
    assert not any(path.name.startswith(".hr-tmp-") for path in src.rglob("*"))


def test_imports_and_environment_deletion_drop_the_kept_total(store, tmp_path, monkeypatch):
    env_id = "henv_invalidate"
    src = E.source_dir(env_id)
    key = str(src)

    def archive(name, files):
        path = tmp_path / name
        with zipfile.ZipFile(path, "w") as zf:
            for rel, data in files.items():
                zf.writestr(rel, data)
        return str(path)

    E.write_file(env_id, "keep.txt", b"k")
    E.import_archive(env_id, archive("merge.zip", {"nested/imported.txt": b"imported"}))
    assert key not in E._source_totals
    imported_usage = E._usage(src)
    monkeypatch.setattr(E, "SOURCE_MAX_BYTES", imported_usage[1])
    with pytest.raises(HTTPException) as exc:
        E.write_file(env_id, "too-much.txt", b"x")
    assert exc.value.status_code == 413

    E.write_file(env_id, "keep.txt", b"")
    assert E._source_totals[key] == E._usage(src)
    E.import_archive(env_id, archive("replace.zip", {"only.txt": b"only"}), replace=True)
    assert key not in E._source_totals
    E.make_dir(env_id, "empty")
    assert E._source_totals[key] == E._usage(src)

    E.delete_environment(env_id)
    assert key not in E._source_totals and not E.env_dir(env_id).exists()
    E.write_file(env_id, "new.txt", b"new")
    assert E._source_totals[key] == E._usage(src) == (1, 3)


def test_delete_without_a_total_does_not_walk_or_create_and_a_root_link_recounts(store, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(E, "_usage", lambda root: (_ for _ in ()).throw(AssertionError("walked the source")))
        with pytest.raises(HTTPException) as exc:
            E.delete_path("henv_absent", "missing")
    assert exc.value.status_code == 404 and not E.env_dir("henv_absent").exists()

    env_id = "henv_root_link"
    E.write_file(env_id, "keep.txt", b"keep")
    src = E.source_dir(env_id)
    key = str(src)
    kept = E._source_totals[key]
    with pytest.raises(HTTPException) as exc:
        E.delete_path(env_id, "missing")
    assert exc.value.status_code == 404 and E._source_totals[key] == kept

    os.symlink(".", src / "legacy")
    E.delete_path(env_id, "legacy")
    E.write_file(env_id, "after.txt", b"after")
    assert E._source_totals[key] == E._usage(src)


def _git_repo(path, files: dict, attrs: str = ""):
    """A real repository with one commit of `files`, served to the clone as file://."""
    import subprocess
    path.mkdir(parents=True)
    run = lambda *a: subprocess.run(["git", "-C", str(path), *a], check=True, capture_output=True,
                                    env={**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"})
    run("init", "-q", "-b", "main")
    if attrs:
        (path / ".gitattributes").write_text(attrs)
    for name, data in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_bytes(data)
    run("add", "-A")
    run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "one")
    return "file://" + str(path)


def _bomb_repo(path):
    """A commit whose tree names one tree ten times, seven levels deep: a few kilobytes to download,
    ten million files to check out."""
    import subprocess
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    path.mkdir(parents=True)
    git = lambda *a, inp=None: subprocess.run(["git", "-C", str(path), *a], check=True, capture_output=True,
                                              input=inp, env=env).stdout.decode().strip()
    git("init", "-q", "-b", "main")
    blob = git("hash-object", "-w", "--stdin", inp=b"x")
    tree = git("mktree", inp=f"100644 blob {blob}\tf\n".encode())
    for _ in range(7):
        tree = git("mktree", inp="".join(f"040000 tree {tree}\td{i}\n" for i in range(10)).encode())
    commit = git("-c", "user.email=t@t", "-c", "user.name=t", "commit-tree", tree, "-m", "bomb")
    git("update-ref", "refs/heads/main", commit)
    return "file://" + str(path)


@pytest.fixture
def local_git(monkeypatch, tmp_path):
    """import_git, cloning the file:// address given instead of the https one it is handed (the
    route refuses file://), through the real _fetch_repo and the real git."""
    import shutil as sh
    if not sh.which("git"):
        pytest.skip("git not installed")
    real, steps, target = E._fetch_repo, [], {}
    real_step = E._git_step

    def step(cmd, *a, **kw):
        steps.append(cmd)
        return real_step(cmd, *a, **kw)
    monkeypatch.setattr(E, "_git_step", step)
    monkeypatch.setattr(E, "_fetch_repo", lambda cmd, **kw: real(cmd[:-2] + [target["url"], cmd[-1]], **kw))
    stage_root = tmp_path / "tmp"
    stage_root.mkdir()
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(stage_root))

    def clone(env_id, url, **kw):
        target["url"] = url
        return E.import_git(env_id, "https://example.invalid/repo.git", **kw)
    clone.steps, clone.stage_root = steps, stage_root
    return clone


def test_a_git_import_past_a_cap_is_refused_before_a_file_is_checked_out(store, tmp_path, monkeypatch, local_git):
    """The tree's entries and bytes are read from git before anything is checked out, and the
    download is measured while it runs. Past any cap: 413, nothing checked out, the temporary
    directory gone and the source as it was."""
    monkeypatch.setattr(E, "ARCHIVE_MAX_BYTES", 10_000)
    monkeypatch.setattr(E, "ARCHIVE_MAX_MEMBERS", 5)
    E.write_file("henv_gc", "keep.txt", b"keep\n")
    big = _git_repo(tmp_path / "big", {"a.bin": os.urandom(10_001)})
    many = _git_repo(tmp_path / "many", {f"f{i}.txt": b"x" for i in range(6)})
    bomb = _bomb_repo(tmp_path / "bomb")
    for url, says in ((big, "checks out to more than 10000 bytes"), (many, "more than 5 entries"),
                      (bomb, "more than 5 entries")):
        for replace in (True, False):
            local_git.steps.clear()
            started = time.monotonic()
            with pytest.raises(HTTPException) as exc:
                local_git("henv_gc", url, replace=replace)
            assert exc.value.status_code == 413 and says in exc.value.detail, (url, exc.value.detail)
            assert time.monotonic() - started < 30, url
            assert not any("checkout" in c for c in local_git.steps), local_git.steps
            assert E.source_stat("henv_gc") == {"count": 1, "bytes": 5}
            assert list(local_git.stage_root.iterdir()) == []

    monkeypatch.setattr(E, "ARCHIVE_MAX_BYTES", 10 ** 9)
    monkeypatch.setattr(E, "GIT_MAX_BYTES", 5_000)                  # random bytes do not compress
    with pytest.raises(HTTPException) as exc:
        local_git("henv_gc", big)
    assert exc.value.status_code == 413 and "more than 5000 bytes to download" in exc.value.detail
    assert E.source_stat("henv_gc") == {"count": 1, "bytes": 5}
    assert list(local_git.stage_root.iterdir()) == []


def test_a_git_import_within_the_caps_lands_each_file_at_its_size_in_git(store, tmp_path, monkeypatch, local_git):
    """The listing is the plan for what lands, so a checkout must write each blob as git holds it:
    a working-tree-encoding or eol attribute in the repository's own .gitattributes changes nothing."""
    monkeypatch.setattr(E, "ARCHIVE_MAX_MEMBERS", 5)                # .gitattributes, a.txt, b.crlf, sub, sub/c
    url = _git_repo(tmp_path / "ok", {"a.txt": "hello\n".encode("utf-16-le"), "b.crlf": b"l1\nl2\n",
                                      "sub/c.sh": b"echo hi\n"},
                    attrs="*.txt working-tree-encoding=UTF-16LE\n*.crlf text eol=crlf\n")
    out = local_git("henv_gok", url)
    assert out["written"] == 4, out
    src = E.source_dir("henv_gok")
    assert (src / "b.crlf").read_bytes() == b"l1\nl2\n"
    assert (src / "a.txt").read_bytes() == b"hello\n"               # as stored: UTF-8, not re-encoded
    assert not (src / ".git").exists() and list(local_git.stage_root.iterdir()) == []
    # no loose ref file per tag (a repository can tag one commit a million times), no host
    # template hooks in the clone, no hooks at all at checkout
    clone_cmd, checkout_cmd = local_git.steps
    assert {"--no-tags", "--template=", "--no-checkout", "core.hooksPath=/dev/null",
            "transfer.unpackLimit=1", "fetch.unpackLimit=1"} <= set(clone_cmd), clone_cmd
    assert "core.hooksPath=/dev/null" in checkout_cmd and "core.fsmonitor=false" in checkout_cmd
    empty = _git_repo(tmp_path / "empty", {})                     # one commit with an empty tree
    assert local_git("henv_gempty", empty)["written"] == 0


def test_a_git_import_of_a_tag_or_of_a_repository_with_no_commit(store, tmp_path, local_git):
    """--no-tags skips the tags a clone would otherwise write, not the one asked for; and a repository
    with no commit at all has no tree to list, so it lands nothing rather than failing the listing."""
    import subprocess
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    url = _git_repo(tmp_path / "tagged", {"v.txt": b"one\n"})
    repo = url.removeprefix("file://")
    git = lambda *a: subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", *a],
                                    check=True, capture_output=True, env=env)
    git("tag", "-a", "v1", "-m", "first")
    pathlib.Path(repo, "v.txt").write_bytes(b"two\n")
    git("commit", "-q", "-am", "two")
    local_git("henv_gtag", url, ref="v1")
    assert E.read_file("henv_gtag", "v.txt")[0] == b"one\n"
    assert list(local_git.stage_root.iterdir()) == []

    unborn = tmp_path / "unborn"
    subprocess.run(["git", "init", "-q", str(unborn)], check=True, capture_output=True, env=env)
    local_git.steps.clear()
    assert local_git("henv_gunborn", "file://" + str(unborn))["written"] == 0
    assert not any("checkout" in c for c in local_git.steps)


def test_a_symlinked_parent_directory_cannot_carry_a_write_out_of_the_source(store, tmp_path):
    # The temporary name is opened O_EXCL, which protects the final name only; the PARENT is confined by _safe_rel, which
    # resolves every component (a planted `link -> /elsewhere` directory included) and refuses a path that leaves the
    # source, before write_file makes its temporary file (the security review of #867, 2026-12-09).
    env_id = "henv_symparent"
    E.write_file(env_id, "seed.txt", b"seed")
    src = E.source_dir(env_id)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    os.symlink(outside, src / "link")
    with pytest.raises(HTTPException) as e:
        E.write_file(env_id, "link/x.txt", b"escape")
    assert e.value.status_code == 400 and "escapes" in str(e.value.detail)
    assert list(outside.iterdir()) == []


def test_a_python_that_cannot_make_a_virtualenv_is_not_offered(monkeypatch, tmp_path):
    """A python3.N on PATH without venv/ensurepip (Debian's python3.13 beside LibreOffice, before the image added
    python3-venv) made every build pinned to it fail; runtimes() offers only a minor that can make a virtualenv."""
    good, bad = tmp_path / "python3.12", tmp_path / "python3.13"
    good.write_text("#!/bin/sh\nexit 0\n")
    bad.write_text("#!/bin/sh\necho 'ModuleNotFoundError: No module named ensurepip' >&2\nexit 1\n")
    for f in (good, bad):
        f.chmod(0o755)
    monkeypatch.setattr(E, "_tool_env", lambda: {"PATH": str(tmp_path)})
    monkeypatch.setattr(E, "_venv_probes", {})
    assert E.runtimes()["python"] == ["3.12"]
    assert E._makes_venvs(str(good), {"PATH": str(tmp_path)}) and not E._makes_venvs(str(bad), {"PATH": str(tmp_path)})
    assert not E._makes_venvs(str(tmp_path / "python3.99"), {"PATH": str(tmp_path)})     # no such binary


def test_the_venv_probe_runs_once_per_binary_within_its_ttl_whatever_the_number_of_requests(monkeypatch, tmp_path):
    """GET /v1/environments/runtimes is for anyone signed in: asking it again must not start the probe again."""
    py = tmp_path / "python3.12"
    py.write_text("#!/bin/sh\nexit 0\n")
    py.chmod(0o755)
    monkeypatch.setattr(E, "_tool_env", lambda: {"PATH": str(tmp_path)})
    monkeypatch.setattr(E, "_venv_probes", {})
    runs = []
    real = E.subprocess.run
    monkeypatch.setattr(E.subprocess, "run", lambda *a, **k: runs.append(a[0]) or real(*a, **k))
    for _ in range(20):
        assert E.runtimes()["python"] == ["3.12"]
    assert sum(1 for cmd in runs if cmd and cmd[0] == str(py)) == 1
    clock = [E.time.monotonic() + E._VENV_PROBE_TTL_S + 1]
    monkeypatch.setattr(E.time, "monotonic", lambda: clock[0])
    E.runtimes()
    assert sum(1 for cmd in runs if cmd and cmd[0] == str(py)) == 2       # past the TTL it is probed once more
