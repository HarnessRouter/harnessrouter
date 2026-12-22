"""Wan 3.0, Kling 3.0, Veo 3.1 Fast and Grok Imagine Video 1.5 make video through Vercel AI Gateway.

Measured 2026-12-17: each from text and from a starting picture, with sound and without (17 short clips). What these pin:
  the request is the one that was measured, field by field: the picture ITSELF in it ({type: file, mediaType, data}), so a
  deployment with no public https address makes a film too;
  the picture is sent as a JPEG of at most 200 KB, since Vercel takes at most 300 KiB for a start: upright, as a person sees
  it, and with nothing of what the file carried beside its pixels; what is no still picture is refused and nothing is sent;
  a large one is made smaller before anything copies it, and one is made ready at a time;
  the clip's shape: Wan is told "adaptive", Kling and Grok keep the picture's told nothing, Veo is told the nearest of its two
  and crops;
  each is sold at its own price, with sound and silent, and Grok's starting picture costs a cent;
  a deployment with no public address is not told that a model which fetches a link is one it can use.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
from PIL import Image, ImageCms

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import media_plane  # noqa: E402

VERCEL = "https://ai-gateway.vercel.sh/v1"
PROVIDERS = {"vercel": {"api_key": "k", "base_url": VERCEL, "byok": False}}
WAN, VEO, GROK = "alibaba/wan-v3.0-video", "google/veo-3.1-fast-generate-001", "spacexai/grok-imagine-video-1.5"
KLING_T, KLING_I = "klingai/kling-v3.0-t2v", "klingai/kling-v3.0-i2v"


def _c(cap: str, model: str) -> dict:
    return next(c for c in media_plane.capability(cap)["candidates"] if c["model"] == model and c["provider"] == "vercel")


def _picture(w=846, h=484, fmt="JPEG", noise=False, mode="RGB") -> bytes:
    im = Image.effect_noise((w, h), 90).convert(mode) if noise else Image.new(mode, (w, h), 120)
    out = io.BytesIO()
    im.save(out, format=fmt)
    return out.getvalue()


FRAME = _picture()


def _ask(data=FRAME, **more) -> dict:
    return {"prompt": "rain", "seconds": 4, "image": base64.b64encode(data).decode(), "image_mime": "image/jpeg",
            "image_small": media_plane.small_picture(data), **more}


SENT = {"type": "file", "mediaType": "image/jpeg", "data": media_plane.small_picture(FRAME)["data"]}


# ── the catalog ─────────────────────────────────────────────────────────────────────────────
def test_they_come_after_minimax_h3_so_automatic_selection_is_the_one_it_was():
    for cap, kling in (("text_to_video", KLING_T), ("image_to_video", KLING_I)):
        models = [c["model"] for c in media_plane.capability(cap)["candidates"]]
        at = models.index("minimax/minimax-h3") + 1
        assert models[at:at + 4] == [WAN, kling, VEO, GROK]
    connected = {"vercel", "tokenrouter"}
    assert media_plane.resolve("text_to_video", {"seconds": 5}, connected)[0]["model"] == "bytedance/seedance-2.5"
    assert media_plane.resolve("image_to_video", {"seconds": 5, "image": "x"}, connected)[0]["model"] == "kling-v3"


@pytest.mark.parametrize("cap,model,no,yes", [
    ("text_to_video", WAN, 1, 2), ("image_to_video", WAN, 1, 15), ("text_to_video", KLING_T, 2, 3),
    ("image_to_video", KLING_I, 2, 15), ("text_to_video", VEO, 5, 6), ("image_to_video", VEO, 10, 8),
    ("text_to_video", GROK, 0.5, 1), ("image_to_video", GROK, 16, 15)])
def test_a_length_it_does_not_make_is_refused_before_a_call(cap, model, no, yes):
    ask = _ask() if cap == "image_to_video" else {"prompt": "p"}
    assert media_plane.can_serve(_c(cap, model), {**ask, "seconds": yes}) == ""
    assert model in media_plane.can_serve(_c(cap, model), {**ask, "seconds": no})


# ── the request, as it was measured ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("model,said,body", [
    (WAN, {"aspect": "9:16"}, {"resolution": "720p", "aspectRatio": "9:16"}),
    (WAN, {"aspect": "16:9", "audio": False}, {"resolution": "720p", "aspectRatio": "16:9", "generateAudio": False}),
    (KLING_T, {"aspect": "9:16"}, {"aspectRatio": "9:16"}),
    (KLING_T, {"aspect": "16:9", "audio": True}, {"aspectRatio": "16:9", "generateAudio": True}),
    (VEO, {"aspect": "9:16"}, {"aspectRatio": "9:16"}),
    (VEO, {"aspect": "16:9", "audio": False}, {"aspectRatio": "16:9", "generateAudio": False}),
    (GROK, {"aspect": "9:16"}, {"resolution": "480p", "aspectRatio": "9:16"}),
    (GROK, {"aspect": "16:9", "audio": False}, {"resolution": "480p", "aspectRatio": "16:9", "generateAudio": False}),
])
def test_the_start_from_text(model, said, body):
    sub = media_plane.build_submit(_c("text_to_video", model), VERCEL, {"prompt": "rain", "seconds": 4, **said})
    assert sub.url == "https://ai-gateway.vercel.sh/v4/ai/video-model/start" and sub.headers["ai-model-id"] == model
    assert sub.body == {"prompt": "rain", "duration": 4, **body}


CROP = {"providerOptions": {"vertex": {"resizeMode": "crop"}}}


@pytest.mark.parametrize("model,said,body", [
    (WAN, {}, {"resolution": "720p", "aspectRatio": "adaptive"}),
    (WAN, {"audio": False, "aspect": "16:9"}, {"resolution": "720p", "aspectRatio": "adaptive", "generateAudio": False}),
    (KLING_I, {"aspect": "16:9"}, {}),
    (KLING_I, {"audio": True}, {"generateAudio": True}),
    (VEO, {}, {"aspectRatio": "16:9", **CROP}),
    (VEO, {"audio": False, "aspect": "9:16"}, {"aspectRatio": "9:16", "generateAudio": False, **CROP}),
    (GROK, {}, {"resolution": "480p"}),
    (GROK, {"audio": False}, {"resolution": "480p", "generateAudio": False}),
])
def test_the_start_from_a_picture_carries_the_picture_and_no_link(model, said, body):
    sub = media_plane.build_submit(_c("image_to_video", model), VERCEL, _ask(**said))
    assert sub.headers["ai-model-id"] == model
    assert sub.body == {"prompt": "rain", "duration": 4, "image": SENT, **body}


def test_veo_is_told_the_shape_the_picture_is_nearest_to():
    for size, shape in (((720, 1280), "9:16"), ((700, 1000), "9:16"), ((1200, 900), "16:9"), ((1344, 768), "16:9")):
        sub = media_plane.build_submit(_c("image_to_video", VEO), VERCEL, _ask(_picture(*size)))
        assert sub.body["aspectRatio"] == shape
    assert "Veo" not in media_plane.can_serve(_c("image_to_video", VEO), _ask(aspect="16:9"))
    assert media_plane.can_serve(_c("image_to_video", VEO), _ask(aspect="1:1")) != "", "it makes no square clip"


@pytest.mark.parametrize("small", [None, {}, {"data": ""}, "x"])
def test_with_no_picture_made_ready_nothing_is_sent(small):
    with pytest.raises(media_plane.MediaRefused):
        media_plane.build_submit(_c("image_to_video", WAN), VERCEL, _ask(image_small=small))


# ── the picture ─────────────────────────────────────────────────────────────────────────────
def _read(got: dict) -> Image.Image:
    im = Image.open(io.BytesIO(base64.b64decode(got["data"])))
    im.load()
    assert im.format == "JPEG" and got["mime"] == "image/jpeg" and im.size == (got["width"], got["height"])
    return im


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_a_small_picture_keeps_its_size(fmt):
    assert _read(media_plane.small_picture(_picture(fmt=fmt))).size == (846, 484)


def _phone_photo(w, h, fmt="JPEG", noise=False) -> bytes:
    """A portrait photo as a phone stores it: lying on its side, marked to be turned (orientation 6), with where it was
    taken. Its top, as a person sees it, is red: the stored picture's LEFT edge."""
    im = Image.effect_noise((w, h), 60).convert("RGB") if noise else Image.new("RGB", (w, h), (40, 90, 200))
    im.paste((255, 0, 0), (0, 0, w // 4, h))
    exif = Image.Exif()
    exif[0x0112], exif[0x010F] = 6, "PHONEMAKER"
    exif.get_ifd(0x8825).update({1: "N", 2: (48.0, 51.0, 29.0), 3: "E", 4: (2.0, 17.0, 40.0)})
    out = io.BytesIO()
    im.save(out, format=fmt, exif=exif, **({"comment": b"SECRETNOTE"} if fmt == "JPEG" else {}))
    return out.getvalue()


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
@pytest.mark.parametrize("w,h,noise", [(640, 480, False), (2400, 1800, True)])
def test_a_phones_portrait_photo_is_sent_upright_and_without_where_it_was_taken(w, h, noise, fmt):
    data = _phone_photo(w, h, fmt, noise)
    assert (len(data) > media_plane.PICTURE_BYTES_MAX) is noise, "one under the limit and one over it"
    got = media_plane.small_picture(data)
    im = _read(got)
    assert got["height"] > got["width"] and abs(got["height"] / got["width"] - 4 / 3) < 0.01
    top, bottom = (im.getpixel((im.width // 2, int(im.height * at))) for at in (0.05, 0.95))
    assert top[0] > 200 and top[2] < 60 and not (bottom[0] > 200 and bottom[2] < 60), "its top is at the top"
    sent = base64.b64decode(got["data"])
    assert not im.getexif() and not {"exif", "xmp", "comment", "photoshop"} & set(im.info)
    assert b"Exif" not in sent and b"PHONEMAKER" not in sent and b"SECRETNOTE" not in sent
    body = media_plane.build_submit(_c("image_to_video", VEO), VERCEL, _ask(data)).body
    assert body["aspectRatio"] == "9:16", "the clip is the shape a person sees"


def _swapped_profile() -> bytes:
    """A colour profile whose red is green and whose green is red: sRGB's own, with the two names exchanged. What a file
    with it stores as red, a person sees as green."""
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    assert icc.count(b"rXYZ") == icc.count(b"gXYZ") == 1
    return icc.replace(b"rXYZ", b"!XYZ").replace(b"gXYZ", b"rXYZ").replace(b"!XYZ", b"gXYZ")


@pytest.mark.parametrize("fmt,mode", [("JPEG", "RGB"), ("PNG", "RGB"), ("PNG", "RGBA"), ("WEBP", "RGB")])
def test_the_colours_sent_are_the_ones_a_person_sees(fmt, mode):
    """An iPhone's photo names a wider set of colours (Display P3); without its profile its reds are dull."""
    def sent(icc):
        out = io.BytesIO()
        Image.new("RGB", (400, 300), (230, 20, 20)).convert(mode).save(out, format=fmt, **({"icc_profile": icc} if icc else {}))
        return _read(media_plane.small_picture(out.getvalue())).getpixel((200, 150))
    r, g, b = sent(_swapped_profile())
    assert g > 200 and r < 60 and b < 60, "read through its profile"
    for icc in (None, b"not a profile"):
        r, g, b = sent(icc)
        assert r > 200 and g < 60 and b < 60, "no profile, or one that cannot be read, changes nothing"


def test_a_16_bit_grey_picture_keeps_its_greys():
    im = Image.new("I;16", (256, 64))
    im.putdata([(i % 256) * 257 for i in range(256 * 64)])
    out = io.BytesIO()
    im.save(out, format="PNG")
    got = _read(media_plane.small_picture(out.getvalue()))
    assert all(abs(got.getpixel((x, 30))[0] - x) < 6 for x in (5, 60, 128, 200, 250))


def test_a_mark_that_cannot_be_read_turns_nothing_and_refuses_nothing():
    out = io.BytesIO()
    Image.new("RGB", (640, 480), 120).save(out, format="JPEG", exif=b"Exif\0\0II*\0\xff\xff\xff\xff")
    assert _read(media_plane.small_picture(out.getvalue())).size == (640, 480)


def test_a_phones_two_picture_jpeg_is_its_photo():
    out = io.BytesIO()
    Image.new("RGB", (800, 600), (200, 30, 30)).save(out, format="MPO", save_all=True,
                                                     append_images=[Image.new("RGB", (200, 150), (0, 0, 255))])
    with Image.open(io.BytesIO(out.getvalue())) as im:
        assert im.format == "MPO" and im.n_frames == 2
    im = _read(media_plane.small_picture(out.getvalue()))
    assert im.size == (800, 600) and im.getpixel((400, 300))[0] > 180


@pytest.mark.parametrize("fmt,mode", [("PNG", "RGBA"), ("PNG", "RGB"), ("PNG", "P"), ("PNG", "L"), ("JPEG", "RGB")])
def test_a_large_picture_is_made_smaller_before_anything_copies_it(monkeypatch, fmt, mode):
    out = io.BytesIO()
    Image.new(mode, (7300, 5470), 120 if mode in ("P", "L") else None).save(out, format=fmt, compress_level=1)
    seen: list = []
    for name in ("convert", "resize", "transpose", "copy"):
        real = getattr(Image.Image, name)

        def spy(self, *a, _real=real, _name=name, **k):
            # dropping pixels straight to the smaller size is the one thing done to the whole picture
            if not (_name == "resize" and a[1:2] == (Image.NEAREST,)):
                seen.append((_name, self.size))
            return _real(self, *a, **k)
        monkeypatch.setattr(Image.Image, name, spy)
    got = media_plane.small_picture(out.getvalue())
    assert max(got["width"], got["height"]) == 2048
    assert seen and max(max(size) for _n, size in seen) <= 4096, seen


def test_one_picture_is_made_ready_at_a_time_and_the_rest_wait_off_the_shared_threads(monkeypatch):
    at_once, most, threads = 0, 0, set()

    def one(data):
        nonlocal at_once, most
        at_once += 1
        most = max(most, at_once)
        threads.add(threading.current_thread().name)
        time.sleep(0.02)
        at_once -= 1
        return {"data": base64.b64encode(data).decode()}
    monkeypatch.setattr(media_plane, "small_picture", one)

    async def several():
        return await asyncio.gather(*[media_plane.small_picture_of(base64.b64encode(b"%d" % i).decode()) for i in range(6)])
    got = asyncio.run(several())
    assert most == 1 and [base64.b64decode(g["data"]) for g in got] == [b"%d" % i for i in range(6)]
    assert len(threads) == 1 and next(iter(threads)).startswith("picture")


def test_a_larger_one_is_the_same_picture_as_a_jpeg_that_fits_the_start():
    data = _picture(1600, 900, "PNG", noise=True)
    assert len(data) > 1_000_000
    got = media_plane.small_picture(data)
    sent = base64.b64decode(got["data"])
    assert got["mime"] == "image/jpeg" and len(sent) <= media_plane.PICTURE_BYTES_MAX
    with Image.open(io.BytesIO(sent)) as im:
        assert im.format == "JPEG" and im.size == (got["width"], got["height"])
        assert abs(im.width / im.height - 16 / 9) < 0.01 and min(im.size) >= 300
    body = media_plane.build_submit(_c("image_to_video", WAN), VERCEL, _ask(data, prompt="x" * 8000)).body
    assert len(json.dumps(body)) < 300 * 1024, "the most Vercel takes for a start"


def test_webp_and_transparency_become_a_jpeg_on_white():
    clear = Image.new("RGBA", (400, 400), (255, 0, 0, 0))
    out = io.BytesIO()
    clear.save(out, format="PNG")
    got = media_plane.small_picture(out.getvalue(), limit=len(out.getvalue()) - 1 if len(out.getvalue()) > 4000 else 4000)
    assert got["width"] == 400
    out = io.BytesIO()
    clear.save(out, format="WEBP", lossless=True)
    with Image.open(io.BytesIO(base64.b64decode(media_plane.small_picture(out.getvalue())["data"]))) as im:
        assert min(im.convert("RGB").getpixel((200, 200))) > 250


def _animated() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (64, 64), 1).save(out, format="WEBP", save_all=True, append_images=[Image.new("RGB", (64, 64), 200)])
    return out.getvalue()


def _bomb(w=9000, h=9000, fmt="PNG") -> bytes:
    out = io.BytesIO()
    Image.new("1", (w, h)).convert("1" if fmt == "PNG" else "RGB").save(out, format=fmt)
    return out.getvalue()


@pytest.mark.parametrize("data", [b"", b"not a picture", b"GIF89a" + b"\0" * 40, FRAME[:200], _animated(), _bomb(),
                                  _bomb(4100, 3000, "WEBP")])
def test_what_is_not_one_still_picture_is_refused(data):
    with pytest.raises(media_plane.MediaRefused):
        media_plane.small_picture(data)


# ── the price ───────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cap,model,secs,silent,loud", [
    ("text_to_video", WAN, 3, 0.30, 0.30), ("image_to_video", WAN, 3, 0.30, 0.30),
    ("text_to_video", KLING_T, 3, 0.504, 0.756), ("image_to_video", KLING_I, 3, 0.504, 0.756),
    ("text_to_video", VEO, 4, 0.40, 0.60), ("image_to_video", VEO, 4, 0.40, 0.60),
    ("text_to_video", GROK, 3, 0.24, 0.24), ("image_to_video", GROK, 3, 0.25, 0.25)])
def test_each_is_sold_at_what_was_charged_with_sound_and_without(cap, model, secs, silent, loud):
    c, ask = _c(cap, model), {"seconds": secs, **({"image": "x"} if cap == "image_to_video" else {})}
    assert media_plane.estimated_usd(c, {**ask, "audio": False}) == pytest.approx(silent)
    assert media_plane.estimated_usd(c, {**ask, "audio": True}) == pytest.approx(loud)
    assert media_plane.estimated_usd(c, ask) == pytest.approx(loud if c["sound"]["default"] else silent)
    assert media_plane.limits_of(c)["sound"] == {"default": c["sound"]["default"], "can_be_set": True}
    assert media_plane.estimated_usd(c, {}) is None, "no length, no price"


# ── the walk and the listing on a deployment with no public address ─────────────────────────
def _walk(monkeypatch, params, link=None):
    calls: list = []

    async def call(cand, prov, params, budget):
        calls.append((cand["model"], media_plane.build_submit(cand, prov["base_url"], params).body))
        return "task_1", None, {}
    monkeypatch.setattr(app, "_media_call", call)
    app._media_quarantine.clear()
    return asyncio.run(app._media_chain("image_to_video", params, PROVIDERS, app._MediaBudget(), link=link)), calls


def test_with_no_link_to_give_the_clip_is_made_by_a_model_that_takes_the_picture_itself(monkeypatch):
    params = {"prompt": "rain", "seconds": 4, "image": base64.b64encode(FRAME).decode(), "image_mime": "image/jpeg"}
    (cand, *_), calls = _walk(monkeypatch, params)
    assert cand["model"] == WAN and [m for m, _ in calls] == [WAN]
    assert calls[0][1]["image"] == SENT
    assert "image_small" not in app._media_params_stored(params), "no picture in a job's record"


def test_a_picture_that_cannot_be_read_buys_nothing_anywhere(monkeypatch):
    params = {"prompt": "rain", "seconds": 4, "image": base64.b64encode(b"not a picture").decode(), "image_mime": "image/png"}
    with pytest.raises(app._MediaNoModel) as e:
        _walk(monkeypatch, params)
    assert "could not be read" in e.value.text


# ── a finished clip ───────────────────────────────────────────────────────────────────────────────────────────────────
CLIP = b"\x00\x00\x00\x18ftypmp42" + b"c" * 3000


def _ended(monkeypatch, video: dict):
    """One poll of a render that Vercel says is completed with `video` -> (the job, bytes landed, addresses fetched)."""
    landed, fetched = [], []

    async def land(job, data, transcript=""):
        landed.append(data)
        return {**job, "status": "succeeded"}

    async def fetch(url):
        refused = await app._provider_url_check(url)
        if refused:
            raise media_plane.MediaEmpty(refused)
        fetched.append(url)
        return CLIP

    async def outside(host, port):
        return None

    async def billable(job, err, budget):
        job.update({"status": "failed", "error": err})
        return False

    async def providers():
        return PROVIDERS
    answer = {"status": "completed", "videos": [video], "warnings": [], "providerMetadata": {"gateway": {"cost": "0.4"}}}
    monkeypatch.setattr(app, "_media_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=answer))))
    for name, fn in (("_media_job_land", land), ("_media_fetch", fetch), ("_internal_target", outside),
                     ("_media_job_billable_failure", billable), ("_media_providers", providers)):
        monkeypatch.setattr(app, name, fn)
    job = {"id": "mjob_1", "capability": "image_to_video", "model": VEO, "provider": "vercel", "status": "running",
           "provider_task_id": json.dumps({"gatewayJobId": "job_1"}), "params": {}, "created_at": time.time() * 1000}
    return asyncio.run(app._media_job_poll(job, app._MediaBudget())), landed, fetched


def test_a_small_clip_that_comes_inside_the_answer_is_kept(monkeypatch):
    # Vercel sends a small clip in the answer itself and gives a large one an address ("base64 ... carries the bytes
    # inline", its video page). Only the address was looked at, so a finished, paid clip was thrown away.
    inline = {"type": "base64", "data": base64.b64encode(CLIP).decode(), "mediaType": "video/mp4"}
    job, landed, fetched = _ended(monkeypatch, inline)
    assert (job["status"], landed, fetched) == ("succeeded", [CLIP], [])


def test_a_clip_with_an_address_is_fetched_from_it(monkeypatch):
    url = "https://ai-gateway.vercel.sh/v4/ai/video-model/content?token=t"
    job, landed, fetched = _ended(monkeypatch, {"type": "url", "url": url, "mediaType": "video/mp4"})
    assert (job["status"], landed, fetched) == ("succeeded", [CLIP], [url])


def test_an_address_of_another_kind_is_refused_and_the_log_names_the_kind_only(monkeypatch, capsys):
    job, landed, _ = _ended(monkeypatch, {"type": "url", "url": "gs://a-bucket/private/clip.mp4"})
    assert job["status"] == "failed" and not landed
    said = capsys.readouterr().out
    assert "refused a provider file address of the kind gs" in said and "bucket" not in said and "clip.mp4" not in said


def _listed(monkeypatch, base: str, args: dict) -> dict:
    async def providers():
        return PROVIDERS
    monkeypatch.setattr(app, "_media_providers", providers)
    monkeypatch.setattr(app, "PUBLIC_BASE_URL", base)
    app._media_quarantine.clear()
    out = asyncio.run(app._media_tool_call("list_capabilities", args, "h", "", "o", ""))
    doc = json.loads(out["content"][0]["text"])
    return next(c for c in doc["capabilities"] if c["name"] == "image_to_video")


def test_the_listing_offers_what_this_deployment_can_really_use(monkeypatch):
    row = _listed(monkeypatch, "", {"seconds": 5})
    models = {m["model"]: m for m in row["models"]}
    assert row["available"] and row["model"] == WAN, "not Seedance, which would be refused at the first clip"
    for model in ("bytedance/seedance-2.5", "minimax/minimax-h3-max", "minimax/minimax-h3"):
        assert models[model]["available"] is False and "no public https address" in models[model]["reason"]
    for model in (WAN, KLING_I, GROK):
        assert models[model]["available"] is True
    assert row["checked_parameters"] == {"seconds": 5}
    public = _listed(monkeypatch, "https://gw.example", {"seconds": 5})
    assert public["model"] == "bytedance/seedance-2.5"
    silent = _listed(monkeypatch, "https://gw.example", {"seconds": 5, "audio": False})
    h3 = next(m for m in silent["models"] if m["model"] == "minimax/minimax-h3")
    assert h3["available"] is False and "always makes a sound track" in h3["reason"]
