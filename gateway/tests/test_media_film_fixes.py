"""A film comes out whole. A film made through the media tools came out with three stills where clips should be, no
music, no voice and no words on screen. Read off its own jobs:
  - three clips rendered and were paid for, and their files were never fetched: one RuntimeError on the fetch failed
    each job for good (the event loop raises it on a pooled connection the file host has closed), so the film held
    three stills. The fetch now asks again on a fresh connection, and a file still not in hand leaves the job open for
    the next poll, until its own age limit;
  - the Seedance retries never ended: Vercel answered `status: error` ("the output ratio follows the first-frame
    image": the clip was asked 9:16 while starting from a picture) and an `error` status read as `unknown`;
  - the spoken line was made, paid for and thrown away: Vercel's tts-1 answers MPEG-2 frames (ff f3 ..., 24 kHz) and
    only MPEG-1's ff fb was known as audio;
  - no music at all: the one music route needs an ElevenLabs account nobody connected, while Vercel serves ElevenLabs
    Music (musicLengthMs 15000 -> a 15.05 s track; told no length it makes 180 s);
  - the title and the end line were placed and put on the timeline and never drawn: the export skipped every layer
    that was not a clip, without a word.
"""
from __future__ import annotations

import asyncio
import base64
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import media_plane  # noqa: E402

VERCEL = "https://ai-gateway.vercel.sh/v1"


def _cand(cap, model, provider):
    for c in media_plane.capability(cap)["candidates"]:
        if c["model"] == model and c["provider"] == provider:
            return c
    raise AssertionError(f"{model} on {provider} is not in {cap}")


# ── the spoken line ───────────────────────────────────────────────────────────────────────────
def test_every_mp3_frame_header_is_audio_and_aac_is_not_taken_for_one():
    for head in (b"\xff\xfb\x90\x64", b"\xff\xfa\x90\x64", b"\xff\xf3\xc4\xc4", b"\xff\xf2\xc4\xc4",
                 b"\xff\xe3\x18\xc4", b"\xff\xe2\x18\xc4"):
        assert media_plane.sniff(head + b"\x00" * 64) == ("audio/mpeg", "mp3"), head.hex()
    assert media_plane.sniff(b"\xff\xf1\x50\x80" + b"\x00" * 64) == ("", "")      # an AAC (ADTS) frame: layer 00
    assert media_plane.sniff(b"\xff\xeb\x90\x64" + b"\x00" * 64) == ("", "")      # version 01 is reserved
    assert media_plane.sniff(b"\xff\xd8\xff\xe0" + b"\x00" * 64) == ("image/jpeg", "jpg")


# ── Seedance from a picture ───────────────────────────────────────────────────────────────────
def test_a_clip_that_starts_from_a_picture_keeps_the_pictures_shape():
    c = _cand("image_to_video", "bytedance/seedance-2.5", "vercel")
    pic = {"image": base64.b64encode(b"x").decode(), "image_mime": "image/jpeg",
           "image_url": "https://media.example/frame.jpg"}
    asked = media_plane.build_submit(c, VERCEL, {"prompt": "x", "seconds": 5, "aspect": "9:16", **pic})
    assert asked.body["aspectRatio"] == "adaptive"
    plain = media_plane.build_submit(c, VERCEL, {"prompt": "x", "seconds": 5, **pic})
    assert plain.body["aspectRatio"] == "adaptive"
    # From words alone the shape asked for is still the shape sent.
    t2v = _cand("text_to_video", "bytedance/seedance-2.5", "vercel")
    words = media_plane.build_submit(t2v, VERCEL, {"prompt": "x", "seconds": 5, "aspect": "16:9"})
    assert words.body.get("aspectRatio") in (None, "16:9")


def test_a_render_vercel_reports_as_error_is_failed_with_its_reason():
    c = _cand("image_to_video", "bytedance/seedance-2.5", "vercel")
    doc = {"status": "error", "error": {"message": "Video generation failed (InvalidParameter): the output ratio follows "
                                                   "the first-frame image."}, "response": {}, "providerMetadata": {}}
    st, payload, err, _ = media_plane.read_poll(c, 200, doc)
    assert st == "failed" and payload is None and "InvalidParameter" in err
    assert media_plane.read_poll(c, 500, {"error": "The operation was aborted due to timeout"})[0] == "unknown"
    assert media_plane.read_poll(c, 200, {"status": "pending"})[0] == "running"


# ── music ─────────────────────────────────────────────────────────────────────────────────────
def test_music_is_served_through_vercel_after_a_deployments_own_elevenlabs():
    chain = [(c["model"], c["provider"]) for c in media_plane.capability("text_to_music")["candidates"]]
    assert chain[:2] == [("elevenlabs/music-v1", "elevenlabs"), ("elevenlabs/music-v2", "vercel")]
    c = _cand("text_to_music", "elevenlabs/music-v2", "vercel")
    assert media_plane.estimated_usd(c, {"prompt": "x", "seconds": 30}) == 0.075
    assert media_plane.stood_down(c) == ""
    assert media_plane.declared_params(c) == {"prompt", "duration"}


def test_with_only_vercel_connected_music_resolves_to_vercel():
    cand, _ = media_plane.resolve("text_to_music", {"prompt": "x", "seconds": 30}, {"vercel"}, {})
    assert cand is not None and (cand["model"], cand["provider"]) == ("elevenlabs/music-v2", "vercel")
    first, _ = media_plane.resolve("text_to_music", {"prompt": "x", "seconds": 30}, {"vercel", "elevenlabs"}, {})
    assert (first["model"], first["provider"]) == ("elevenlabs/music-v1", "elevenlabs")


def test_the_vercel_music_call_always_names_its_length():
    c = _cand("text_to_music", "elevenlabs/music-v2", "vercel")
    sub = media_plane.build_submit(c, VERCEL, {"prompt": "warm acoustic", "seconds": 15})
    assert sub.url == "https://ai-gateway.vercel.sh/v4/ai/speech-model"
    assert sub.headers["ai-model-id"] == "elevenlabs/music-v2"
    assert sub.body == {"text": "warm acoustic", "outputFormat": "mp3",
                        "providerOptions": {"elevenlabs": {"musicLengthMs": 15000}}}
    assert set(sub.tunables) <= media_plane.declared_params(c)
    with pytest.raises(media_plane.MediaRefused):
        media_plane.build_submit(c, VERCEL, {"prompt": "warm acoustic"})      # told no length it makes 180 s


def test_the_vercel_music_answer_is_read_as_audio_and_an_empty_one_is_not():
    c = _cand("text_to_music", "elevenlabs/music-v2", "vercel")
    mp3 = b"ID3\x04\x00\x00\x00\x00\x00\x22" + b"\x00" * 64
    _, pay = media_plane.read_submit(c, 200, {"audio": base64.b64encode(mp3).decode(), "warnings": [],
                                              "providerMetadata": {"gateway": {"cost": 0.0376}}})
    assert pay.data == mp3 and pay.mime == "audio/mpeg"
    with pytest.raises(media_plane.MediaEmpty):
        media_plane.read_submit(c, 200, {"warnings": []})


# ── the finished file ─────────────────────────────────────────────────────────────────────────
def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def _no_check(url):
    return None


@pytest.mark.parametrize("first", ["broken", 503, 429, 408])
def test_a_finished_file_is_fetched_again_when_the_connection_breaks_or_the_host_is_busy(monkeypatch, first):
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            if first == "broken":
                raise RuntimeError("unable to perform operation on <TCPTransport closed=True>; the handler is closed")
            return httpx.Response(first, content=b"busy")
        return httpx.Response(200, content=b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32)

    monkeypatch.setattr(app, "_media_fetch_client", lambda: _client(handler))
    monkeypatch.setattr(app, "_provider_url_check", _no_check)
    monkeypatch.setattr(app, "_MEDIA_FETCH_PAUSE_S", 0, raising=False)
    data = asyncio.run(app._media_fetch("https://cdn.example/clip.mp4?sig=secret"))
    assert data[4:8] == b"ftyp" and len(calls) == 2


def test_a_fetch_that_keeps_breaking_is_a_transient_failure_and_names_no_address(monkeypatch, capsys):
    calls = []

    def handler(request):
        calls.append(1)
        raise RuntimeError("unable to perform operation on https://cdn.example/clip.mp4?sig=secret")

    monkeypatch.setattr(app, "_media_fetch_client", lambda: _client(handler))
    monkeypatch.setattr(app, "_provider_url_check", _no_check)
    monkeypatch.setattr(app, "_MEDIA_FETCH_PAUSE_S", 0, raising=False)
    with pytest.raises(app.MediaFetchTransient) as e:
        asyncio.run(app._media_fetch("https://cdn.example/clip.mp4?sig=secret"))
    assert len(calls) == app._MEDIA_FETCH_TRIES == 3
    assert "RuntimeError" in str(e.value) and "sig=secret" not in str(e.value)
    out = capsys.readouterr().out
    assert "RuntimeError" in out and "sig=secret" not in out and "cdn.example/clip" not in out


def test_an_expired_or_refused_file_is_not_retried(monkeypatch):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(403, content=b"expired")

    monkeypatch.setattr(app, "_media_fetch_client", lambda: _client(handler))
    monkeypatch.setattr(app, "_provider_url_check", _no_check)
    with pytest.raises(media_plane.MediaEmpty) as e:
        asyncio.run(app._media_fetch("https://cdn.example/clip.mp4"))
    assert not isinstance(e.value, app.MediaFetchTransient) and len(calls) == 1


def _fetch_counting(monkeypatch, failure):
    """Fetch once through `_media_fetch` with every try failing as `failure` does: how many tries, and the pauses."""
    calls, pauses = [], []

    def handler(request):
        calls.append(1)
        raise failure("no file", request=request)

    async def pause(s):
        pauses.append(s)

    monkeypatch.setattr(app, "_media_fetch_client", lambda: _client(handler))
    monkeypatch.setattr(app, "_provider_url_check", _no_check)
    monkeypatch.setattr(app.asyncio, "sleep", pause)
    with pytest.raises(app.MediaFetchTransient):
        asyncio.run(app._media_fetch("https://cdn.example/clip.mp4"))
    return len(calls), pauses


@pytest.mark.parametrize("timeout", [httpx.ReadTimeout, httpx.ConnectTimeout])
def test_a_fetch_that_timed_out_is_not_tried_again_until_the_next_poll(monkeypatch, timeout):
    """Each try may wait up to 300 s and the sweeper polls one job after another, so three timed-out tries in a row held
    every other job's poll up for as long as 15 minutes. A try that timed out is the last in its poll; the job stays
    open (test_a_paid_render_whose_file_could_not_be_fetched_stays_running) and the next poll tries again."""
    assert _fetch_counting(monkeypatch, timeout) == (1, [])


def test_a_connection_that_broke_is_asked_again_after_half_a_second_then_one(monkeypatch):
    assert _fetch_counting(monkeypatch, httpx.ConnectError) == (app._MEDIA_FETCH_TRIES, [0.5, 1.0])


def test_a_paid_render_whose_file_never_came_down_ends_at_its_age_limit_as_billed_and_says_so(monkeypatch):
    """A render kept open because its finished file did not come down, and aged out, said "The provider never finished
    this render". It did finish: it billed and delivered nothing, and it ends in the sentence that failure gets when it
    ends a request, with its money counted and no other render bought. A render the provider really never finished
    still says so."""
    async def providers():
        return {"tokenrouter": {"api_key": "k", "base_url": "https://relay.example/v1"}}

    async def fetch(url):
        raise app.MediaFetchTransient("the finished file could not be fetched (ConnectError)")

    async def save(j):
        pass

    async def no_other_render(*a, **k):
        raise AssertionError("an aged-out job bought another render")

    monkeypatch.setattr(app, "_media_providers", providers)
    monkeypatch.setattr(app, "_media_fetch", fetch)
    monkeypatch.setattr(app, "_media_job_save", save)
    monkeypatch.setattr(app, "_media_job_resubmit", no_other_render)
    monkeypatch.setattr(app, "_media_call", no_other_render)
    monkeypatch.setattr(app, "_media_quarantine", {})
    done = {"code": "success", "data": {"status": "SUCCESS", "result_url": "https://cdn.example/c.mp4"}}
    working = {"code": "success", "data": {"status": "IN_PROGRESS"}}
    ended = {}
    for name, answer in (("fetched_never", done), ("finished_never", working)):
        monkeypatch.setattr(app, "_media_client", lambda a=answer: _client(lambda r: httpx.Response(200, json=a)))
        job = {"id": f"mjob_{name}", "capability": "image_to_video", "model": "kling-v3", "provider": "tokenrouter",
               "provider_task_id": "t1", "status": "running", "usd": 0.56, "poll_backoff_s": 60,
               "created_at": (time.time() - media_plane.JOB_MAX_S - 5) * 1000}
        ended[name] = asyncio.run(app._media_job_poll(job, app._MediaBudget()))
    job = ended["fetched_never"]
    assert job["status"] == "failed" and job["last_poll"] == "fetch_failed"
    assert "never finished" not in job["error"], job["error"]
    assert job["error"].startswith("the finished file could not be fetched")
    assert job["error"].endswith("— the render failed. TokenRouter may have charged your TokenRouter account for "
                                 "the attempt. Nothing further was bought; ask again if you want another attempt.")
    assert job["attempts"] == [{"model": "kling-v3", "error": "the finished file could not be fetched", "billed": True,
                                "provider": "tokenrouter"}]
    assert job["billed_usd"] == 0.56
    job = ended["finished_never"]
    assert job["status"] == "failed" and job["error"] == "The provider never finished this render."
    assert job["billed_usd"] == 0.56


def test_a_paid_render_whose_file_could_not_be_fetched_stays_running(monkeypatch):
    """The render is done and paid for: the next poll fetches it again, until the job's own age limit."""
    c = _cand("image_to_video", "kling-v3", "tokenrouter")
    assert c["shape"] == "video-generation"
    job = {"id": "mjob_x", "capability": "image_to_video", "model": "kling-v3", "provider": "tokenrouter",
           "provider_task_id": "t1", "status": "running", "usd": 0.56,
           "created_at": time.time() * 1000, "poll_backoff_s": 20}

    async def providers():
        return {"tokenrouter": {"api_key": "k", "base_url": "https://relay.example/v1"}}

    def poll_handler(request):
        return httpx.Response(200, json={"code": "success", "data": {"status": "SUCCESS",
                                                                      "result_url": "https://cdn.example/c.mp4"}})

    async def fetch(url):
        raise app.MediaFetchTransient("the finished file could not be fetched (RuntimeError)")

    saved = []

    async def save(j):
        saved.append(dict(j))

    async def billable(j, err, budget):
        raise AssertionError("a file not yet fetched is not a failed render")

    monkeypatch.setattr(app, "_media_providers", providers)
    monkeypatch.setattr(app, "_media_client", lambda: _client(poll_handler))
    monkeypatch.setattr(app, "_media_fetch", fetch)
    monkeypatch.setattr(app, "_media_job_save", save)
    monkeypatch.setattr(app, "_media_job_billable_failure", billable)
    out = asyncio.run(app._media_job_poll(job, app._MediaBudget()))
    assert out["status"] == "running" and out["last_poll"] == "fetch_failed" and saved
    assert out["next_poll_at"] > time.time() * 1000, "due later, not polled again at once"


# ── the title and the end line ────────────────────────────────────────────────────────────────
def _textfile(f: str) -> str:
    return open(f.split("textfile=")[1].split(":")[0], encoding="utf-8").read()


def test_a_text_layer_is_drawn_centred_line_by_line_from_a_file_as_written(tmp_path):
    words = "We travel light: 100% \\ ours"
    filters, last = media_plane.text_layer_filters(words, W=1080, H=1920, at=0.0, span=2.0,
                                                   pos="center", workdir=str(tmp_path), last="vcat", j=0)
    assert last == "vtx0" and filters
    f = filters[0]
    assert f.startswith("[vcat]drawtext=") and filters[-1].endswith("[vtx0]")
    assert "x=(w-text_w)/2" in f and "enable='between(t,0.000,2.000)'" in f
    # The words reach ffmpeg in a file, never in the filter string, and are drawn as written.
    assert "100%" not in "".join(filters) and "expansion=none" in f
    assert " ".join(_textfile(x) for x in filters) == words


def test_a_long_line_is_wrapped_and_every_line_is_its_own_centred_draw(tmp_path):
    words = "Secure. Light. Building together, one night at a time."
    filters, last = media_plane.text_layer_filters(words, W=1080, H=1920, at=28.0, span=2.0, pos="bl",
                                                   workdir=str(tmp_path), last="vov1", j=2)
    assert len(filters) >= 2 and last == "vtx2"
    texts = [_textfile(f) for f in filters]
    assert " ".join(texts) == words
    assert all(len(t) <= media_plane.text_chars_per_line(1080, 1920) for t in texts)
    ys = [float(f.split(":y=")[1].split(":")[0]) for f in filters]
    assert ys == sorted(ys) and ys[0] > 1920 / 2                           # bottom of the frame, top line first
    top, _ = media_plane.text_layer_filters("A title", W=1080, H=1920, at=0, span=2, pos="tl",
                                            workdir=str(tmp_path), last="vcat", j=3)
    assert float(top[0].split(":y=")[1].split(":")[0]) < 1920 / 2          # top of the frame


def test_cjk_words_are_drawn_with_the_cjk_font(tmp_path):
    filters, _ = media_plane.text_layer_filters("我们轻装出行", W=1080, H=1920, at=0, span=2, pos="center",
                                                workdir=str(tmp_path), last="vcat", j=0)
    assert "NotoSansCJK" in filters[0]
    assert media_plane.text_font("We travel light").endswith("DejaVuSans-Bold.ttf")


def test_the_export_draws_a_text_layer_instead_of_dropping_it():
    el = media_plane.text_element("We travel light", x=0, y=0, w=400)
    scene = {"elements": [el], "timeline": {"overlays": [{"elementId": el["id"], "startS": 0, "inS": 0, "outS": 2,
                                                          "position": "center", "layer": 1, "scale": 1}]}}
    plan = app._media_overlay_plan(scene)
    assert plan == [{"text": "We travel light", "in_s": 0.0, "out_s": 2.0, "still": True, "start_s": 0.0, "layer": 1,
                     "pos": "center", "scale": 1.0}]
    # A layer naming something that is neither a clip nor words is still skipped.
    blank = media_plane.text_element("   ", x=0, y=0)
    scene["elements"].append(blank)
    scene["timeline"]["overlays"].append({"elementId": blank["id"], "startS": 0})
    assert len(app._media_overlay_plan(scene)) == 1


def test_set_timeline_says_a_text_layer_is_drawn():
    tool = next(t for t in app._MEDIA_MCP_TOOLS if t["name"] == "set_timeline")
    assert "text" in tool["description"].lower() and "drawn" in tool["description"].lower()


# With ffmpeg, the words are really drawn: the filter graph runs and the film keeps its length.
needs_ffmpeg = pytest.mark.skipif(not media_plane.have_ffmpeg(), reason="no ffmpeg on this box")


def _clip(path: str, seconds: float = 2.0) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-f", "lavfi", "-i", f"color=c=blue:s=320x180:d={seconds}",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-t", str(seconds), path],
                   capture_output=True, check=True)


@needs_ffmpeg
def test_a_film_with_words_on_it_is_cut_at_its_planned_length(tmp_path):
    if not os.path.exists(media_plane.TEXT_FONTS["latin"]):
        pytest.skip("no DejaVu Sans Bold on this box")
    shot = str(tmp_path / "shot.mp4")
    _clip(shot)
    out = str(tmp_path / "film.mp4")
    info = media_plane.assemble([{"path": shot, "in_s": 0, "out_s": 2.0, "still": False}], [], fps=24,
                                resolution="320x180", out_path=out,
                                overlays=[{"text": "We travel light: 100% \\ ours, one night at a time", "in_s": 0.0,
                                           "out_s": 1.5, "still": True, "start_s": 0.0, "layer": 1, "pos": "bl"}])
    assert abs(info["seconds"] - 2.0) < 0.5 and info["bytes"] > 0


@needs_ffmpeg
def test_without_the_font_the_export_refuses_and_says_why(tmp_path, monkeypatch):
    shot = str(tmp_path / "shot.mp4")
    _clip(shot)
    monkeypatch.setitem(media_plane.TEXT_FONTS, "latin", str(tmp_path / "no-such-font.ttf"))
    with pytest.raises(media_plane.ExportRefused, match="no font to draw the film's words"):
        media_plane.assemble([{"path": shot, "in_s": 0, "out_s": 2.0, "still": False}], [], fps=24,
                             resolution="320x180", out_path=str(tmp_path / "film.mp4"),
                             overlays=[{"text": "A title", "in_s": 0.0, "out_s": 1.0, "still": True, "start_s": 0.0}])
    assert not os.path.exists(tmp_path / "film.mp4")


# ── the sound ─────────────────────────────────────────────────────────────────────────────────
def _audio_graph(monkeypatch, tmp_path, audio) -> str:
    """The filter graph an export hands ffmpeg for two 3 s shots and `audio`, read without running ffmpeg."""
    out = str(tmp_path / "film.mp4")
    ran = []

    def run(cmd, timeout):
        ran.append(cmd)
        Path(out).write_bytes(b"\x00" * 16)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(media_plane, "have_ffmpeg", lambda: True)
    monkeypatch.setattr(media_plane, "probe_file",
                        lambda p: {"seconds": 6.0 if p == out else 3.0, "width": 180, "height": 320, "has_audio": True})
    monkeypatch.setattr(media_plane, "_run", run)
    shots = [{"path": str(tmp_path / f"s{n}.mp4"), "in_s": 0.0, "out_s": 3.0, "still": False} for n in (0, 1)]
    media_plane.assemble(shots, audio, fps=30, resolution="180x320", out_path=out, overlays=[])
    (cmd,) = ran
    return cmd[cmd.index("-filter_complex") + 1]


def test_a_film_that_mixes_music_in_is_summed_and_mastered_and_a_film_of_shots_alone_is_not(monkeypatch, tmp_path):
    """amix divides every input by the number of inputs, and nothing set the finished loudness: a film with its score in
    it played at a mean of -49 dB, silent on a phone. A mix is summed, then mastered to -14 LUFS (true peak -1.5 dB),
    where short-video apps play, and set back to 48 kHz; the limiter still catches peaks."""
    graph = _audio_graph(monkeypatch, tmp_path, [{"path": str(tmp_path / "bed.mp3"), "start_s": 0.0, "gain_db": -6.0}])
    mix = next(f for f in graph.split(";") if "amix=" in f)
    assert ":normalize=0" in mix, mix
    order = [mix.index(s) for s in ("amix=", "loudnorm=I=-14:TP=-1.5:LRA=11", "aresample=48000", "alimiter=limit=0.95")]
    assert order == sorted(order) and mix.endswith("[aout]"), mix
    alone = _audio_graph(monkeypatch, tmp_path, [])
    assert "amix" not in alone and "loudnorm" not in alone


@needs_ffmpeg
def test_a_film_with_music_comes_out_at_social_loudness(tmp_path):
    """Two silent shots and a quiet score asked at -6 dB: with the mix divided by its inputs and nothing setting the
    finished loudness, the film played far below what a phone makes audible. Summed and mastered, its mean lands inside
    -20..-10 dB."""
    d = str(tmp_path)

    def run(*args):
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], capture_output=True, check=True)

    for n, c in ((0, "navy"), (1, "darkgreen")):
        run("-f", "lavfi", "-i", f"color=c={c}:s=180x320:d=3:r=30", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
            "-t", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", f"{d}/s{n}.mp4")
    run("-f", "lavfi", "-i", "sine=frequency=330:sample_rate=48000:duration=6", "-af", "volume=-24dB",
        "-c:a", "pcm_s16le", f"{d}/bed.wav")
    shots = [{"path": f"{d}/s{n}.mp4", "in_s": 0.0, "out_s": 3.0, "still": False} for n in (0, 1)]
    media_plane.assemble(shots, [{"path": f"{d}/bed.wav", "start_s": 0.0, "gain_db": -6.0}], fps=30,
                         resolution="180x320", out_path=f"{d}/film.mp4", overlays=[])
    p = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-ss", "1", "-t", "4", "-i", f"{d}/film.mp4",
                        "-af", "volumedetect", "-vn", "-f", "null", "-"], capture_output=True, text=True)
    mean = float(re.search(r"mean_volume: (-?[0-9.]+) dB", p.stderr).group(1))
    assert -20.0 <= mean <= -10.0, f"the mixed film's mean is {mean} dB"
