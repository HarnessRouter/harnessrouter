"""Every ffmpeg and ffprobe input is confined to local files.

ffmpeg picks a demuxer by probing an input's bytes, and a demuxer opens whatever the file names: an HLS playlist kept
as a clip would fetch every segment address it lists (http://169.254.169.254/latest ...) from inside this network.
media_plane._run is the one way the gateway starts ffmpeg or ffprobe, so it confines every input there. What these pin:
  - every input of every ffmpeg (each -i, an export's shots, stills, layers and sounds; a frame read) and of every
    ffprobe carries -protocol_whitelist file,pipe among its own options;
  - an input named by its sniffed type carries -f with that type's demuxer (mp4 -> mov, webm -> matroska, mp3, wav,
    png -> png_pipe, jpg -> image2 ...), so no probe can choose a playlist's demuxer; a type not known gets the
    whitelist alone; the thread bound still sits right before each -i;
  - bytes that are a playlist are refused before ffprobe ever runs (sniff identifies no media in them);
  - with ffmpeg installed: a playlist run through _run makes no connection, and ffmpeg says the protocol is not on the
    whitelist.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import threading

import pytest

import media_plane

PLAYLIST = (b"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:10\n#EXT-X-MEDIA-SEQUENCE:0\n"
            b"#EXTINF:10.0,\nhttp://169.254.169.254/latest/meta-data/iam/security-credentials/\n#EXT-X-ENDLIST\n")
MP4_HEAD = b"\x00\x00\x00\x18ftypmp42"


@pytest.fixture
def ff(monkeypatch):
    """subprocess.run as ffmpeg and ffprobe answer it, every argv recorded: ffprobe reads 2 s of 320x240 video with
    sound, ffmpeg writes its output (the last argument)."""
    calls: list = []

    def run(cmd, *a, **kw):
        calls.append(list(cmd))
        if os.path.basename(cmd[0]) == "ffprobe":
            doc = ('{"format": {"duration": "2.0"}, "streams": [{"codec_type": "video", "width": 320, "height": 240}, '
                   '{"codec_type": "audio"}]}')
            return subprocess.CompletedProcess(cmd, 0, doc.encode(), b"")
        out = cmd[-1]
        if out.endswith(".jpg"):
            with open(out, "wb") as f:
                f.write(b"\xff\xd8\xff\xe0frame")
        elif out != "-":
            with open(out, "wb") as f:
                f.write(MP4_HEAD + b"\x00" * 64)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")
    monkeypatch.setattr(media_plane.subprocess, "run", run)
    monkeypatch.setattr(media_plane, "off_network", list)       # its own tests: test_converters_off_network.py
    monkeypatch.setattr(media_plane, "have_ffmpeg", lambda: True)
    return calls


def _inputs(cmd: list[str]) -> list[tuple[str, list[str]]]:
    """(input path, that input's own options) for each input of an ffmpeg or ffprobe argv."""
    if os.path.basename(cmd[0]) == "ffprobe":
        at = cmd.index("-i") if "-i" in cmd[:-1] else len(cmd) - 1
        return [(cmd[at + 1] if cmd[at] == "-i" else cmd[at], cmd[1:at])]
    out, start = [], 1
    for i, arg in enumerate(cmd):
        if arg == "-i":
            out.append((cmd[i + 1], cmd[start:i]))
            start = i + 2
    return out


def _confined(path: str, opts: list[str]) -> None:
    pairs = list(zip(opts, opts[1:]))
    assert ("-protocol_whitelist", "file,pipe") in pairs, f"{path} is opened without the whitelist: {opts}"
    # the whitelist is the last one named for this input, so it is the one that holds
    assert [v for k, v in pairs if k == "-protocol_whitelist"][-1] == "file,pipe", opts
    want = media_plane.DEMUXERS.get(os.path.splitext(path)[1].lstrip(".").lower())
    got = [v for k, v in pairs if k == "-f"]
    assert got == ([want] if want else []), f"{path}: -f {got}, want {want}: {opts}"


def test_every_input_of_every_ffmpeg_and_ffprobe_is_confined(ff, tmp_path):
    files = {}
    for name, head in (("shot0.png", b"\x89PNG\r\n\x1a\n"), ("shot1.mp4", MP4_HEAD), ("shot2.jpg", b"\xff\xd8\xff"),
                       ("layer0.webm", b"\x1a\x45\xdf\xa3"), ("track0.mp3", b"ID3"), ("track1.wav", b"RIFF"),
                       ("odd.bin", b"\x00")):
        p = tmp_path / name
        p.write_bytes(head + b"\x00" * 64)
        files[name] = str(p)
    media_plane.assemble(
        [{"path": files["shot0.png"], "in_s": 0.0, "out_s": 0.5, "still": True},     # 0.5 + 1.0 + 0.5: the 2 s the
         {"path": files["shot1.mp4"], "in_s": 0.0, "out_s": 1.0},                    # fake ffprobe reads the film at
         {"path": files["shot2.jpg"], "in_s": 0.0, "out_s": 0.5, "still": True}],
        [{"path": files["track0.mp3"], "start_s": 0.0, "gain_db": 0.0},
         {"path": files["track1.wav"], "start_s": 0.5, "gain_db": -6.0}],
        fps=24, resolution="320x240", out_path=str(tmp_path / "film.mp4"),
        overlays=[{"path": files["layer0.webm"], "in_s": 0.0, "out_s": 1.0, "start_s": 0.5, "layer": 1,
                   "has_audio": True}])
    media_plane.grab_frame(files["shot1.mp4"])
    media_plane.probe_file(files["odd.bin"])
    media_plane.probe(MP4_HEAD + b"\x00" * 64, "mp4")

    ffmpegs = [c for c in ff if os.path.basename(c[0]) == "ffmpeg"]
    probes = [c for c in ff if os.path.basename(c[0]) == "ffprobe"]
    assert len(ffmpegs) == 2 and len(probes) >= 6, ff
    export = ffmpegs[0]
    assert [p for p, _ in _inputs(export)] == [files["shot0.png"], files["shot1.mp4"], files["shot2.jpg"],
                                               files["layer0.webm"], files["track0.mp3"], files["track1.wav"]]
    for cmd in ff:
        ins = _inputs(cmd)
        assert ins, cmd
        for path, opts in ins:
            _confined(path, opts)
    for cmd in ffmpegs:
        for i, arg in enumerate(cmd):
            if arg == "-i":
                assert cmd[i - 2] == "-threads", f"the thread bound no longer sits before {cmd[i + 1]}: {cmd}"
    # the forced demuxers, read off the export's argv: what ffmpeg's own probe picks for each type
    assert [dict(zip(o, o[1:])).get("-f") for _, o in _inputs(export)] == ["png_pipe", "mov", "image2", "matroska",
                                                                          "mp3", "wav"]
    # an input of a type not known: the whitelist alone
    odd = next(c for c in probes if c[-1] == files["odd.bin"])
    assert "-f" not in odd and odd[-3:] == ["-protocol_whitelist", "file,pipe", files["odd.bin"]]


def test_a_playlist_kept_under_a_clips_name_is_read_by_the_clips_demuxer_never_the_playlists(ff, tmp_path):
    clip = tmp_path / "shot0.mp4"
    clip.write_bytes(PLAYLIST)
    media_plane.probe_file(str(clip))
    media_plane.assemble([{"path": str(clip), "in_s": 0.0, "out_s": 2.0}], [], fps=24, resolution="320x240",
                         out_path=str(tmp_path / "film.mp4"))
    media_plane.grab_frame(str(clip))
    assert ff
    read = 0
    for cmd in ff:
        for path, opts in _inputs(cmd):
            _confined(path, opts)
            assert dict(zip(opts, opts[1:]))["-f"] == "mov", opts      # the clip, and the cut's own film.mp4 after it
            read += path == str(clip)
    assert read == 5, "probed alone, then probed and cut, then probed and a frame read: five inputs of the clip"
    # a playlist under a name that says no type: the whitelist alone, which no segment address passes
    named = tmp_path / "list.m3u8"
    named.write_bytes(PLAYLIST)
    ff.clear()
    media_plane.probe_file(str(named))
    (path, opts), = _inputs(ff[0])
    _confined(path, opts)
    assert "-f" not in opts


def test_playlist_bytes_are_refused_before_ffprobe_runs(ff, tmp_path):
    assert media_plane.sniff(PLAYLIST) == ("", "")
    for kind in ("video", "audio", "image"):
        with pytest.raises(media_plane.MediaEmpty):
            media_plane.verify(kind, PLAYLIST)
    on_disk = tmp_path / "landed.mp4"
    on_disk.write_bytes(PLAYLIST)
    with pytest.raises(media_plane.MediaEmpty):
        media_plane.verify_file("video", str(on_disk))
    assert ff == [], "ffprobe ran on bytes that are no media"


def test_confined_leaves_a_callers_own_format_and_anything_else_alone():
    cmd = ["ffmpeg", "-nostdin", "-f", "mp3", "-i", "/t/a.mp4", "-c", "copy", "/t/out.mp4"]
    got = media_plane.confined(cmd)
    assert got == ["ffmpeg", "-nostdin", "-f", "mp3", "-protocol_whitelist", "file,pipe", "-i", "/t/a.mp4",
                   "-c", "copy", "/t/out.mp4"]
    # a whitelist a caller wrote cannot widen it: ours is named after it, and the last one named holds
    wide = media_plane.confined(["ffprobe", "-protocol_whitelist", "file,http,tcp", "/t/a.wav"])
    assert wide[-5:] == ["-protocol_whitelist", "file,pipe", "-f", "wav", "/t/a.wav"]
    assert media_plane.confined(["ls", "-i", "x"]) == ["ls", "-i", "x"]
    assert media_plane.confined([]) == []


# ── with ffmpeg installed: no connection is made ──────────────────────────────────────────────────────────────────────────
class _Listener:
    """A local TCP listener that counts every connection made to it."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.sock.settimeout(0.2)
        self.port, self.hits, self._stop = self.sock.getsockname()[1], 0, False
        self._t = threading.Thread(target=self._serve, daemon=True)
        self._t.start()

    def _serve(self):
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                continue
            self.hits += 1
            conn.close()

    def close(self):
        self._stop = True
        self._t.join(1)
        self.sock.close()


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg is not installed here")
def test_with_ffmpeg_a_playlist_through_run_makes_no_connection(tmp_path):
    srv = _Listener()
    try:
        body = (f"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:10\n#EXTINF:10.0,\n"
                f"http://127.0.0.1:{srv.port}/latest/seg0.ts\n#EXTINF:10.0,\nhttp://169.254.169.254/latest/seg1.ts\n"
                f"#EXT-X-ENDLIST\n").encode()
        named, kept = tmp_path / "list.m3u8", tmp_path / "clip.mp4"
        named.write_bytes(body)
        kept.write_bytes(body)
        for path in (named, kept):
            p = media_plane._run(["ffprobe", "-v", "error", "-show_format", "-show_streams", str(path)], timeout=30)
            assert p.returncode != 0, (path, p.stdout[:200])
            q = media_plane._run(["ffmpeg", "-nostdin", "-y", "-i", str(path), "-f", "null", "-"], timeout=30)
            assert q.returncode != 0, path
        # the playlist's own demuxer was refused the address by our whitelist, by name
        p = media_plane._run(["ffprobe", "-v", "error", "-show_format", str(named)], timeout=30)
        assert b"not on whitelist 'file,pipe'" in p.stderr, p.stderr[-400:]
        assert srv.hits == 0, f"{srv.hits} connection(s) were made"
    finally:
        srv.close()
