"""Seedance 2.5 makes video from a starting picture, through Vercel, and only that way.

Vercel's image-to-video docs: Seedance takes its first frame only as a LINK it fetches (never a buffer), and the start
request is capped at 300 KiB. So the picture is copied beside the task's media and handed over as a signed, encrypted,
short-lived link. What these pin:
  the catalog lists bytedance/seedance-2.5 (Vercel) for image_to_video, after Kling (automatic selection unchanged), with
  the limits it declares; the relay's dreamina-seedance entry is not added;
  the start carries the picture as {type: url, url, mediaType}, its shape as aspectRatio (always adaptive, the
  picture's own), the 480p tier and the duration, and never the picture's bytes; with no link, nothing is sent;
  the link opens only the one copy, only until it expires, says no task id, and anything else is the same 404;
  the link is made only when Seedance is the candidate about to be asked, once; a named Seedance job that cannot get one
  (a self-hosted deployment with no public https address) is refused in words before any paid call, and never becomes
  Kling or a text-only clip;
  the price is per rendered second, from the measured rate;
  the stored job never keeps the link, and the route's own log line never prints the token.
"""
from __future__ import annotations

import asyncio
import base64
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import media_plane  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
B64 = base64.b64encode(PNG).decode()
SID = "hsess" + "ab12" * 8
VERCEL = "https://ai-gateway.vercel.sh/v1"
LINK = "https://gateway.example/v1/media-input/tok.png"


def _i2v(model: str = "bytedance/seedance-2.5") -> dict:
    return next(c for c in media_plane.capability("image_to_video")["candidates"] if c["model"] == model)


def _t2v(model: str = "bytedance/seedance-2.5") -> dict:
    return next(c for c in media_plane.capability("text_to_video")["candidates"] if c["model"] == model)


# ── the catalog ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_seedance_is_listed_for_image_to_video_after_kling_with_its_own_limits():
    models = [c["model"] for c in media_plane.capability("image_to_video")["candidates"]]
    assert models[:3] == ["kling-v3", "kling-v2-6", "bytedance/seedance-2.5"], "automatic selection is unchanged"
    assert models[3:5] == ["minimax/minimax-h3-max", "minimax/minimax-h3"], "MiniMax H3 comes after"
    c = _i2v()
    assert c["provider"] == "vercel" and c["shape"] == "vercel-video" and c["accepts_input_image"] is True
    assert c["input_image_encoding"] == "url" and c["tier"] == "480p" and c["aspects"] == ["16:9", "9:16", "1:1"]
    assert c["duration_min_s"] == 4 and c["duration_max_s"] == 15 and c["verification"] == "verified"
    assert media_plane.declared_params(c) == {"prompt", "duration", "image", "aspect", "audio"}
    assert "dreamina-seedance-2-5-hc" not in models, "the relay's route is not enabled for being the same family"
    assert _t2v()["duration_min_s"] == 4


def test_list_capabilities_says_its_tier_shapes_and_floor():
    lim = media_plane.limits_of(_i2v())
    assert lim["tier"] == "480p" and lim["aspects"] == ["16:9", "9:16", "1:1"]
    assert lim["duration_min_s"] == 4 and lim["duration_max_s"] == 15 and lim["accepts_input_image"] is True
    assert media_plane.limits_of(_t2v())["aspects"] == ["16:9"], "text-to-video stays at its one verified frame"


# ── the start ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_start_carries_a_link_the_shape_the_tier_and_the_length_never_the_bytes():
    sub = media_plane.build_submit(_i2v(), VERCEL, {"prompt": "she turns and smiles", "seconds": 5, "image": B64,
                                                    "image_mime": "image/png", "image_url": LINK})
    assert sub.url == "https://ai-gateway.vercel.sh/v4/ai/video-model/start"
    assert sub.headers["ai-model-id"] == "bytedance/seedance-2.5"
    assert sub.body == {"prompt": "she turns and smiles", "duration": 5, "resolution": "480p",
                        "image": {"type": "url", "url": LINK, "mediaType": "image/png"}, "aspectRatio": "adaptive"}
    wire = json.dumps(sub.body)
    assert B64 not in wire and len(wire.encode()) < 300 * 1024
    asked = media_plane.build_submit(_i2v(), VERCEL, {"prompt": "p", "seconds": 6, "image": B64, "image_mime": "image/png",
                                                      "image_url": LINK, "aspect": "9:16"})
    # From a picture the shape is the picture's, whatever was asked. Seedance refused every render of a film asked 9:16
    # from a first frame: "the output ratio follows the first-frame image".
    assert asked.body["aspectRatio"] == "adaptive"


@pytest.mark.parametrize("url", ["", "http://gateway.example/x.png", None])
def test_with_no_https_link_nothing_is_sent(url):
    with pytest.raises(media_plane.MediaRefused, match="needs a link to the starting picture"):
        media_plane.build_submit(_i2v(), VERCEL, {"prompt": "p", "seconds": 5, "image": B64, "image_mime": "image/png",
                                                  "image_url": url})


def test_text_to_video_seedance_is_sent_exactly_as_before():
    sub = media_plane.build_submit(_t2v(), VERCEL, {"prompt": "rain", "seconds": 5, "aspect": "16:9"})
    assert sub.body == {"prompt": "rain", "duration": 5, "resolution": "480p"}


def test_what_it_can_serve_is_checked_before_any_call():
    c = _i2v()
    assert media_plane.can_serve(c, {"seconds": 5, "image": "x", "aspect": "9:16"}) == ""
    assert media_plane.can_serve(c, {"seconds": 5, "image": "x"}) == ""
    assert "its shortest is 4 s" in media_plane.can_serve(c, {"seconds": 3, "image": "x"})
    assert "its longest is 15 s" in media_plane.can_serve(c, {"seconds": 16, "image": "x"})
    assert "only renders 16:9" in media_plane.can_serve(_t2v(), {"seconds": 5, "aspect": "9:16"})


def test_the_price_is_per_rendered_second_from_the_measured_rate():
    c = _i2v()
    assert media_plane.estimated_usd(c, {"seconds": 5}) == round(0.102508 * 5, 6)
    assert media_plane.estimated_usd(c, {"seconds": 10}) == round(0.102508 * 10, 6)
    assert media_plane.estimated_usd(c, {}) is None
    assert media_plane.estimated_usd(_t2v(), {"seconds": 5}) == round(0.102508 * 5, 6), "text-to-video too"


# ── the link ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def _link(monkeypatch, mime="image/png", data=B64):
    monkeypatch.setattr(app, "PUBLIC_BASE_URL", "https://gateway.example")
    return asyncio.run(app._media_input_link(SID, data, mime))


def test_a_link_opens_its_one_copy_says_no_task_id_and_dies(monkeypatch):
    url = _link(monkeypatch)
    assert url.startswith("https://gateway.example/v1/media-input/") and url.endswith(".png") and SID not in url
    name = url.rsplit("/", 1)[1]
    rec = app._media_input_open(name)
    assert rec["s"] == SID and rec["e"] == "png" and rec["m"].startswith("in_")
    assert asyncio.run(app._blob_get(app._media_blob(SID, rec["m"], "png"), kb=app.BLOB_KB)) == PNG
    tok = name[:-4]
    assert app._media_input_open(tok[:-2] + ("AA" if tok[-2:] != "AA" else "BB") + ".png") is None, "altered"
    assert app._media_input_open(tok + ".jpg") is None, "another type"
    assert app._media_input_open("x.png") is None and app._media_input_open("") is None
    monkeypatch.setattr(app, "_MEDIA_INPUT_TTL_S", -1)
    assert app._media_input_open(name) is None, "expired"


@pytest.mark.parametrize("base,mime,data,said", [
    ("", "image/png", B64, "no public https address"),                 # the usual self-hosted deployment
    ("http://gateway.example", "image/png", B64, "no public https address"),
    ("https://gateway.example", "image/gif", B64, "PNG, JPEG or WebP"),
    ("https://gateway.example", "image/png", "!!not base64!!", "could not be read"),
])
def test_no_link_is_made_where_it_cannot_be(monkeypatch, base, mime, data, said):
    monkeypatch.setattr(app, "PUBLIC_BASE_URL", base)
    with pytest.raises(media_plane.MediaRefused, match=said):
        asyncio.run(app._media_input_link(SID, data, mime))


def test_the_route_serves_the_copy_inertly_and_everything_else_is_one_404(monkeypatch, capsys):
    name = _link(monkeypatch).rsplit("/", 1)[1]
    c = TestClient(app.app)
    r = c.get(f"/v1/media-input/{name}")
    assert r.status_code == 200 and r.content == PNG and r.headers["content-type"] == "image/png"
    assert "sandbox" in r.headers["content-security-policy"] and r.headers["x-content-type-options"] == "nosniff"
    assert c.head(f"/v1/media-input/{name}").status_code == 200
    for bad in (name[:-6] + "zz.png", name[:-4] + ".jpg", "nothing.png", "a" * 2000 + ".png"):
        assert c.get(f"/v1/media-input/{bad}").status_code == 404
    monkeypatch.setattr(app, "_MEDIA_INPUT_TTL_S", -1)
    assert c.get(f"/v1/media-input/{name}").status_code == 404
    logged = capsys.readouterr()
    assert "[media-input] served id=in_" in logged.out
    assert name[:-4] not in logged.out + logged.err, "the token is the permission: never written to a log"


# ── the walk ───────────────────────────────────────────────────────────────────────────────────────────────────────────
PROVIDERS = {"vercel": {"api_key": "k", "base_url": VERCEL, "byok": False},
             "tokenrouter": {"api_key": "k", "base_url": "https://api.tokenrouter.com/v1", "byok": False}}


def _walk(monkeypatch, link, only="bytedance/seedance-2.5", providers=PROVIDERS):
    calls: list = []

    async def call(cand, prov, params, budget):
        calls.append((cand["model"], dict(params)))
        return '{"gatewayJobId":"op1"}', None, {}
    monkeypatch.setattr(app, "_media_call", call)
    app._media_quarantine.clear()
    params = {"prompt": "she turns", "seconds": 5, "image": B64, "image_mime": "image/png", "from_media": "med_x"}
    out = asyncio.run(app._media_chain("image_to_video", params, providers, app._MediaBudget(), only=only, link=link))
    return out, calls, params


def test_a_named_seedance_job_gets_its_link_once_and_runs_only_seedance(monkeypatch):
    made: list = []

    async def link():
        made.append(1)
        return LINK
    (cand, task_id, *_rest), calls, params = _walk(monkeypatch, link)
    assert cand["model"] == "bytedance/seedance-2.5" and task_id == '{"gatewayJobId":"op1"}'
    assert made == [1] and [m for m, _ in calls] == ["bytedance/seedance-2.5"] and calls[0][1]["image_url"] == LINK
    assert "image_url" not in app._media_params_stored(params), "the stored job never keeps the link"


def test_no_public_address_refuses_a_named_seedance_job_before_any_paid_call_never_kling(monkeypatch):
    """A self-hosted deployment usually has no public https address, so no link can be made: the named job is refused
    in words, before anything is sent to anyone, and it never becomes a Kling render or a text-only clip."""
    monkeypatch.setattr(app, "PUBLIC_BASE_URL", "")

    async def link():
        return await app._media_input_link(SID, B64, "image/png")
    calls: list = []

    async def call(*a, **k):
        calls.append(a)
    monkeypatch.setattr(app, "_media_call", call)
    app._media_quarantine.clear()
    with pytest.raises(app._MediaNoModel) as e:
        asyncio.run(app._media_chain("image_to_video", {"prompt": "p", "seconds": 5, "image": B64,
                                                        "image_mime": "image/png"},
                                     PROVIDERS, app._MediaBudget(), only="bytedance/seedance-2.5", link=link))
    assert "bytedance/seedance-2.5" in e.value.text and "no public https address" in e.value.text
    assert calls == [] and e.value.billed_usd == 0.0


def test_with_no_link_maker_at_all_nothing_is_sent_either(monkeypatch):
    with pytest.raises(app._MediaNoModel) as e:
        _walk(monkeypatch, None)
    assert "no link to the starting picture can be made here" in e.value.text


def test_automatic_selection_still_starts_at_kling_and_makes_no_link(monkeypatch):
    made: list = []

    async def link():
        made.append(1)
        return LINK
    (cand, *_rest), calls, _ = _walk(monkeypatch, link, only="")
    assert cand["model"] == "kling-v3" and made == [] and "image_url" not in calls[0][1]


# ── the access log ─────────────────────────────────────────────────────────────────────────────────────────────────────
def _access_record(path: str):
    import logging
    # the record uvicorn's access logger makes for one request: (client, method, path, http version, status)
    return logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                             ("203.0.113.7:51234", "GET", path, "1.1", 200), None)


def test_the_access_log_keeps_a_links_digest_never_the_link(monkeypatch):
    """The image runs the gateway at warning, so uvicorn's access log is off by default; at info it would print every
    request path raw, and this one opens the picture for 30 minutes."""
    import hashlib
    import logging
    name = _link(monkeypatch).rsplit("/", 1)[1]
    rec = _access_record(f"/v1/media-input/{name}")
    assert logging.getLogger("uvicorn.access").filter(rec)          # the line still goes
    line = rec.getMessage()
    digest = hashlib.sha256(name.encode()).hexdigest()[:12]
    assert name[:-4] not in line and name[:20] not in line
    assert f"GET /v1/media-input/{digest}.png HTTP/1.1" in line and line.endswith(" 200")
    query = _access_record(f"/v1/media-input/{name}?x=1")
    logging.getLogger("uvicorn.access").filter(query)
    assert name[:-4] not in query.getMessage()


def test_every_other_path_in_the_access_log_is_left_as_it_came():
    import logging
    masking = app._MediaInputAccessFilter()
    for path in ("/v1/harnesses/h1/servers/mcp.media/sessions/s1/media/med_1", "/v1/mcp/media", "/v1/media-inputs/x.png",
                 "/v1/media-input"):
        for passes in (masking.filter, logging.getLogger("uvicorn.access").filter):
            rec = _access_record(path)
            assert passes(rec) and rec.args == ("203.0.113.7:51234", "GET", path, "1.1", 200)
    odd = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, "%s", ("not an access line",), None)
    assert masking.filter(odd) and odd.args == ("not an access line",)


def test_the_filter_is_on_uvicorns_access_logger_from_import():
    import logging
    assert any(isinstance(f, app._MediaInputAccessFilter) for f in logging.getLogger("uvicorn.access").filters)
