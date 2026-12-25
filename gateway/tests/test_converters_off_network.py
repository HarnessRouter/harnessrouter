"""Who starts a converter, and that it runs with no network (media_plane.off_network, runner/no_network.py).

  - from source, ffmpeg, ffprobe and LibreOffice each start through the launcher, by a full path, with their arguments unchanged;
  - in the image the gateway starts none: without the conversion helper nothing is converted and a sentence says why;
  - from source, a system without it (macOS) converts as before;
  - on Linux: a converter really has no connection to this machine's own ports, and still has a local socket.
"""
from __future__ import annotations

import ast
import asyncio
import pathlib
import socket
import subprocess
import sys

import pytest

import app as gw
import media_plane

GATEWAY = pathlib.Path(media_plane.__file__).resolve().parent
LAUNCHED = [sys.executable, "-I", str(GATEWAY.parent / "runner" / "no_network.py"), "--"]
REAL_RUN = subprocess.run


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(media_plane, "_FILTER_HOLDS", [])


@pytest.fixture
def image(monkeypatch, tmp_path):
    (tmp_path / "there").write_text("")
    monkeypatch.setattr(media_plane, "_IMAGE", tmp_path / "there")
    monkeypatch.setattr(media_plane.conversion_helper, "SOCKET", str(tmp_path / "nobody"))


@pytest.fixture
def asked(monkeypatch):
    """The launcher's --check, answered by the test; every other command recorded and not run."""
    state = {"answer": (0, b""), "checks": 0, "ran": []}

    def run(cmd, *a, **kw):
        if cmd[-1] == "--check":
            state["checks"] += 1
            if isinstance(state["answer"], Exception):
                raise state["answer"]
            return subprocess.CompletedProcess(cmd, state["answer"][0], b"", state["answer"][1])
        state["ran"].append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, b"{}", b"")
    monkeypatch.setattr(media_plane.subprocess, "run", run)
    monkeypatch.setattr(media_plane, "have_ffmpeg", lambda: True)
    monkeypatch.setattr(media_plane.shutil, "which", lambda n: n if n.startswith("/") else f"/usr/bin/{n}")
    return state


def test_ffmpeg_and_ffprobe_start_through_the_launcher(asked):
    media_plane.probe_file("/x/shot0.mp4")
    media_plane._run(["ffmpeg", "-nostdin", "-i", "/x/shot0.mp4", "/x/out.jpg"], 5)
    probe, cut = asked["ran"]
    assert probe[:5] == [*LAUNCHED, "/usr/bin/ffprobe"] and probe[5:] == media_plane.confined(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", "/x/shot0.mp4"])[1:]
    assert cut[:5] == [*LAUNCHED, "/usr/bin/ffmpeg"] and cut[5:] == media_plane.bounded(
        media_plane.confined(["ffmpeg", "-nostdin", "-i", "/x/shot0.mp4", "/x/out.jpg"]))[1:]
    assert asked["checks"] == 1                                        # the good answer is remembered


def test_libreoffice_starts_through_the_launcher(asked, monkeypatch):
    seen = []
    monkeypatch.setattr(gw.office_pdf, "SOFFICE", "/usr/bin/soffice")
    monkeypatch.setattr(gw.office_pdf, "run_group", lambda argv, _env, _s: seen.append(argv))
    gw._convert_to_pdf(b"an office file", "docx")
    assert seen[0][:5] == [*LAUNCHED, "/usr/bin/soffice"] and "--headless" in seen[0]


BAD = [subprocess.TimeoutExpired("x", 20), OSError("no process"), (1, b"no_network: not here"), (2, b"can't open file"), (-9, b"")]
BAD_IDS = ["late", "not started", "not here", "launcher missing", "killed"]


@pytest.fixture(params=["the image's file", "the helper's folder", "both"])
def either(request, monkeypatch, tmp_path):
    """The image as each of its two signs shows it, with nobody at the socket. The folder alone: our entrypoint in an image of
    somebody else's making. Gives the folder, or None."""
    (tmp_path / "file").write_text("")
    (tmp_path / "folder").mkdir()
    file, folder = request.param != "the helper's folder", request.param != "the image's file"
    monkeypatch.setattr(media_plane, "_IMAGE", tmp_path / ("file" if file else "no-file"))
    monkeypatch.setattr(media_plane.conversion_helper, "SOCKET", str(tmp_path / ("folder" if folder else "no-folder") / "ask"))
    return tmp_path / "folder" if folder else None


def test_in_the_image_nothing_is_converted_without_the_helper_and_a_sentence_says_so(asked, either, monkeypatch, tmp_path):
    clip = tmp_path / "shot0.mp4"
    clip.write_bytes(b"a clip")
    monkeypatch.setattr(gw.office_pdf, "SOFFICE", "/usr/bin/soffice")
    monkeypatch.setattr(gw.office_pdf, "run_group", lambda argv, _env, _s: asked["ran"].append(argv))
    for start in (lambda: media_plane.probe_file(str(clip)), lambda: media_plane.grab_frame(str(clip)),
                  lambda: media_plane.assemble([{"path": str(clip), "in_s": 0.0, "out_s": 1.0}], [], fps=24, resolution="320x240",
                                               out_path=str(tmp_path / "film.mp4")),
                  lambda: gw._convert_to_pdf(b"an office file", "docx"),
                  lambda: media_plane._run(["ffprobe", str(clip)], 5), lambda: gw.office_pdf.convert(str(clip), str(tmp_path))):
        with pytest.raises(media_plane.ConversionRefused) as e:
            start()
        assert str(e.value) == media_plane.NOT_RUNNING
    assert asked["ran"] == [] and asked["checks"] == 0


def test_a_helper_that_stopped_for_good_has_a_sentence_of_its_own(asked, either, tmp_path):
    if either is None:
        return                                                         # no folder, so nowhere to say it
    clip = tmp_path / "shot0.mp4"
    clip.write_bytes(b"a clip")
    (either / media_plane.conversion_helper.STOPPED).write_text("")
    with pytest.raises(media_plane.ConversionRefused) as e:
        media_plane.probe_file(str(clip))
    assert str(e.value) == media_plane.NOT_WITH_THESE_SETTINGS == \
        "Files can't be converted with this server's settings. The server's log says why."


def test_the_preview_route_answers_with_the_sentence(image, asked, monkeypatch):
    async def owned(_r, _c): return "org", {}
    async def file_bytes(_c, _f): return b"an office file", "", "plan.docx"
    async def no_blob(_k, kb=None): return None
    for name, v in (("_owned_session", owned), ("_container_file_bytes", file_bytes), ("_blob_get", no_blob)):
        monkeypatch.setattr(gw, name, v)
    monkeypatch.setattr(gw.office_pdf, "SOFFICE", "/usr/bin/soffice")
    with pytest.raises(gw.HTTPException) as e:
        asyncio.run(gw.container_file_pdf("s", "f", request=None))
    assert e.value.status_code == 501 and e.value.detail == media_plane.NOT_RUNNING


def test_a_picture_is_kept_unmeasured_and_a_clip_is_refused(image, asked):
    got = media_plane.verify("image", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    assert got["mime"] == "image/png" and got["width"] == 0
    with pytest.raises(media_plane.ConversionRefused):
        media_plane.verify("video", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)


@pytest.mark.parametrize("answer", BAD, ids=BAD_IDS)
def test_from_source_a_system_without_it_converts_as_before(asked, answer):
    asked["answer"] = answer
    media_plane._run(["ffprobe", "x.mp4"], 5)
    assert asked["ran"] == [media_plane.confined(["ffprobe", "x.mp4"])]


def test_the_images_file_counts_as_there_when_it_cannot_be_looked_at(monkeypatch):
    def refused(_p): raise PermissionError(13, "no")
    assert not media_plane._in_the_image()                             # a source tree has none
    monkeypatch.setattr(media_plane.os, "lstat", refused)
    assert media_plane._in_the_image()


def test_the_image_makes_the_file_where_the_gateway_looks():
    text = (GATEWAY.parent / "Dockerfile").read_text(encoding="utf-8")
    name = media_plane._IMAGE.name
    assert media_plane._IMAGE.parent == GATEWAY.parent    # /app in the image, the gateway being /app/gateway
    assert f"> /app/{name}" in text and f"chmod 0444 /app/{name}" in text
    assert text.index(f"> /app/{name}") > text.index("chown -R root:root /app"), "made after the tree became root's, by root"


@pytest.mark.parametrize("word", ["http://", "https://"])
def test_no_converter_is_handed_an_address(asked, word):
    """A film's clip that came from the web is fetched by the gateway and handed over as a file. An address in a command
    would find no network, and the whitelist refuses it before that."""
    src = "".join((GATEWAY / f).read_text(encoding="utf-8") for f in ("media_plane.py",))
    starts = [ast.unparse(n) for n in ast.walk(ast.parse(src)) if isinstance(n, ast.List) and n.elts
              and isinstance(n.elts[0], ast.Constant) and n.elts[0].value in ("ffmpeg", "ffprobe")]
    assert len(starts) == 3 and not any(word in s for s in starts)
    assert "file,pipe" == media_plane.INPUT_PROTOCOLS


def test_the_gateway_starts_programs_nowhere_else():
    """A new place that starts a program has to be looked at: does it go through off_network?"""
    found = set()
    for f in GATEWAY.glob("*.py"):
        for fn in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for n in ast.walk(fn):
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and (
                            n.func.attr in ("Popen", "create_subprocess_exec", "create_subprocess_shell", "check_output", "check_call")
                            or n.func.attr in ("run", "call") and getattr(n.func.value, "id", "") == "subprocess"
                            or n.func.attr in ("system", "popen") and getattr(n.func.value, "id", "") == "os"):
                        found.add((f.name, fn.name))
    assert found == {("office_pdf.py", "run_group"), ("media_plane.py", "_run"), ("media_plane.py", "_filter_holds"),
                     ("conversion_helper.py", "quietly"), ("conversion_helper.py", "filter_holds"), ("conversion_helper.py", "as_one_user")}


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the filter is Linux's")
def test_a_converter_reaches_no_port_of_this_machine_and_keeps_a_local_socket(tmp_path):
    srv = socket.create_server(("127.0.0.1", 0))
    try:
        prog = tmp_path / "ffprobe"
        prog.write_text(f"#!{sys.executable} -I\nimport socket\nsocket.socketpair(socket.AF_UNIX); print('local')\n"
                        f"try: socket.create_connection(('127.0.0.1', {srv.getsockname()[1]}), 5); print('reached')\n"
                        "except OSError as e: print(type(e).__name__)\n")
        prog.chmod(0o755)
        plain = REAL_RUN([str(prog)], capture_output=True, text=True, timeout=30).stdout.split()
        assert plain == ["local", "reached"]                           # the control: without the launcher it does
        kept = media_plane._run([str(prog), "x.mp4"], 30).stdout.decode().split()
        assert kept == ["local", "PermissionError"], kept
    finally:
        srv.close()
