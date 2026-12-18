"""ViMax's pictures and clips through the gateway's media server (runner/vimax_media.py).

No media server and no provider is called: `Fake` stands where the wire is and answers as the
gateway's media server does (its tool results, its file routes, its budget refusal in the gateway's
own words). Most of this file needs nothing of ViMax; the last tests, which hand ViMax's own result
classes back to its own adapter module, are skipped where ViMax is not installed.

  the media server is found among a harness's MCP servers by its address, with the turn's credential
  a still: its prompt and size, one reference as from_image, several as from_images in order, and
      more than the media server takes refused with none dropped
  a reference picture is found by its content: one this module fetched is never uploaded, one it has
      not seen is uploaded once, and what it learned is there for the next turn
  no two tool calls overlap, however many ViMax starts at once
  a clip: started from its first frame, at a length the model renders, asked after until it lands
  at the session's budget the film stops: nothing more is sent, and a clip already paid for is collected
  a film that cannot be finished on what the session has left is not started, and a film of several
      scenes is held against what is left scene by scene
  a clip's price is asked for at the length the clip is asked for
  a transition video is counted by the cap and told apart from the film's clips
  every picture and clip asked of the media server is a tool call of the turn, opened when it is sent
      and closed once; a turn that asked for any says how many and what they were estimated at
"""
import importlib.util
import asyncio
import hashlib
import json
import os
import pathlib
import re
import sys
import threading
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import vimax_media as vm  # noqa: E402

URL = "https://gateway.example/v1/mcp/media"
TOKEN = "hrs_the-turns-credential"
BUDGET_REFUSAL = ("This video has already cost $25.00, which is the $25.00 limit for one session. Nothing was "
                  "generated. Ask the person whether to carry on — you cannot raise the limit yourself.")


def png(seed: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + bytes([seed]) * 40


class Fake:
    """The media server's wire. Records every request, counts the tool calls in flight, and can be told
    to refuse for budget from the Nth generation on."""

    def __init__(self):
        self.requests: list[tuple[str, str]] = []
        self.tools: list[tuple[str, dict]] = []
        self.files: dict[str, bytes] = {}
        self.jobs: dict[str, dict] = {}
        self.in_flight = self.most_in_flight = 0
        self.refuse_from: int | None = None          # the index of the first generation refused for budget
        self.picture: bytes | None = None            # what a generated picture is, when a test says
        self.fails = None                            # (name, args) -> the error a generation is answered with, or None
        self.generations = 0
        self.polls_until_ready = 2
        self.fail_job = ""                           # an error for every clip
        self.usd_per_second: float | None = None     # when set, a video's price is by the length asked about
        self.usd_with_sound: float | None = None     # when set, the price of a clip asked about with sound
        self.says: dict[str, dict] = {}              # what a generation's answer carries besides its job
        self.caps = {"capabilities": [
            {"name": "text_to_video", "available": True, "limits": {"durations_s": [5, 10], "aspects": ["16:9", "9:16"]}},
            {"name": "image_to_video", "available": True, "limits": {"durations_s": [5, 10]},
             "estimated_usd_per_unit": 2.0}],
            "session": {"budget_usd": 25.0, "spent_usd": 0.0}}
        self.auth_seen: set[str] = set()
        self.statuses: list[int] = []                # forced HTTP statuses for the next file requests
        self._lock = threading.Lock()
        self._n = 0

    def _id(self, prefix: str) -> str:
        self._n += 1
        return f"{prefix}{self._n:016x}" if prefix == "med_" else f"{prefix}{self._n}"

    def _result(self, obj=None, error: str = ""):
        text = error or json.dumps(obj)
        return 200, {}, json.dumps({"jsonrpc": "2.0", "id": 1, "result": {
            "content": [{"type": "text", "text": text}], "isError": bool(error)}}).encode()

    def send(self, method, url, headers, body, timeout):
        self.requests.append((method, url))
        self.auth_seen.add(headers.get("Authorization", ""))
        if url == URL:
            with self._lock:
                self.in_flight += 1
                self.most_in_flight = max(self.most_in_flight, self.in_flight)
            try:
                time.sleep(0.01)
                params = json.loads(body)["params"]
                return self._tool(params["name"], params["arguments"])
            finally:
                with self._lock:
                    self.in_flight -= 1
        if self.statuses:
            status = self.statuses.pop(0)
            if status != 200:
                return status, {"retry-after": "1"}, json.dumps({"error": {"message": f"refused {status}"}}).encode()
        if method == "GET":
            data = self.files.get(url.rsplit("/", 1)[-1])
            return (200, {}, data) if data else (404, {}, b"{}")
        med = self._id("med_")
        self.files[med] = body
        return 200, {}, json.dumps({"media_id": med, "kind": "image"}).encode()

    def _tool(self, name, args):
        self.tools.append((name, args))
        if name == "list_capabilities":
            if args.get("audio") is True and self.usd_with_sound is not None:
                priced = json.loads(json.dumps(self.caps))
                for row in priced["capabilities"]:
                    row["estimated_usd_per_unit"] = self.usd_with_sound
                return self._result(priced)
            if self.usd_per_second is None:
                return self._result(self.caps)
            secs = float(args.get("seconds", 6))     # as the media server: asked about no length, it answers for 6 s
            priced = json.loads(json.dumps(self.caps))
            for row in priced["capabilities"]:
                row["estimated_usd_per_unit"] = round(self.usd_per_second * secs, 6)
            return self._result(priced)
        if name in ("generate_image", "generate_video"):
            self.generations += 1
            if self.refuse_from is not None and self.generations > self.refuse_from:
                return self._result(error=BUDGET_REFUSAL)
            if self.fails is not None and self.fails(name, args):
                return self._result(error=self.fails(name, args))
            if name == "generate_video" and args.get("aspect"):
                # as the media server: a shape no model of the capability can be told is refused, not swapped
                cap = "image_to_video" if args.get("from_image") else "text_to_video"
                row = next(c for c in self.caps["capabilities"] if c["name"] == cap)
                if args["aspect"] not in (row["limits"].get("aspects") or []):
                    return self._result(error=f"No model is available for {cap} right now. Nothing was generated and nothing was charged.")
            jid = self._id("mjob_")
            said = dict(self.says.get(name) or {})                         # what the server adds: its model, its estimate
            if name == "generate_image":
                med = self._id("med_")
                self.files[med] = self.picture or png(self._n) + b"made by the server"     # never the bytes of a test's own picture
                self.jobs[jid] = {"status": "succeeded", "media_id": med}
                return self._result({"job_id": jid, "status": "succeeded", "media_id": med, **said})
            self.jobs[jid] = {"status": "running", "polls": 0}
            return self._result({"job_id": jid, "status": "running", **said})
        if name == "check_jobs":
            rows = []
            for jid in args["job_ids"]:
                job = self.jobs[jid]
                job["polls"] = job.get("polls", 0) + 1
                if job["status"] == "running" and job["polls"] >= self.polls_until_ready:
                    if self.fail_job:
                        job.update(status="failed", error=self.fail_job)
                    else:
                        med = self._id("med_")
                        self.files[med] = b"\x00\x00\x00\x18ftypmp42" + bytes([self._n]) * 30
                        job.update(status="succeeded", media_id=med)
                rows.append({"job_id": jid, **{k: v for k, v in job.items() if k != "polls"}})
            return self._result({"jobs": rows})
        return self._result(error=f"no tool called {name}")

    def called(self, name: str) -> list[dict]:
        return [a for n, a in self.tools if n == name]


@pytest.fixture(autouse=True)
def no_settings_from_outside(monkeypatch):
    """These tests say what an instance's settings do, so they start from none. Run in a container that
    was started with a cap on clips, they inherited it, and one of them waited for ever for a clip the cap
    refused (hr-verify run 2026-12-02-vimax-text-2)."""
    for name in ("HR_VIMAX_MAX_CLIPS", "VIMAX_VIDEO_QUERY_TIMEOUT_SECONDS", "VIMAX_SOUND"):
        monkeypatch.delenv(name, raising=False)


async def no_sleep(_s):
    await asyncio.sleep(0)


def film(tmp_path, fake=None, notices=None):
    fake = fake or Fake()
    f = vm.Film(vm.MediaServer(URL, {"Authorization": f"Bearer {TOKEN}"}, fake.send), tmp_path / "media.json",
                notice=(notices.append if notices is not None else None), sleep=no_sleep)
    return f, fake


def run(coro):
    return asyncio.run(coro)


def saved(tmp_path, name: str, data: bytes) -> str:
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


# ── finding the media server ──────────────────────────────────────────────────────────────────
def test_the_media_server_is_the_one_at_the_gateways_media_address_with_the_turns_credential():
    servers = [{"name": "media", "url": "https://other.example/mcp", "auth": "x"},
               {"name": "weather", "url": "https://w.example/v1/mcp/weather"},
               {"name": "films", "url": URL + "/", "auth": TOKEN, "headers": {"X-A": "1"}}]
    assert vm.find_server(servers) == {"url": URL, "headers": {"Authorization": f"Bearer {TOKEN}", "X-A": "1"}}
    assert vm.find_server(servers[:2]) is None and vm.find_server(None) is None
    assert vm.find_server([{"url": URL, "auth": "Bearer " + TOKEN}])["headers"] == {"Authorization": "Bearer " + TOKEN}
    assert vm.find_server([{"url": URL, "auth": TOKEN, "enabled": False}]) is None
    assert vm.find_server([{"url": "https://gateway.example/v1/mcp/media-other", "auth": TOKEN}]) is None
    assert vm.find_server([{"command": "media"}, "media", {"url": ""}]) is None


def test_after_the_runners_relay_the_media_server_is_known_by_what_the_gateway_wrote_on_it():
    """The runner gives every remote server a relay address and takes its credential off the entry
    (server.py _mcp_through_relay), so the address no longer says which server it is."""
    relayed = {"name": "films", "url": "http://127.0.0.1:41231/hr-mcp-0123456789abcdef0123456789abcdef/mcp",
               "transport": "http", "platform": "media"}
    assert vm.is_media_server(relayed)
    assert vm.find_server([{"name": "weather", "url": "http://127.0.0.1:41231/hr-mcp-ffff/mcp"}, relayed]) == {
        "url": relayed["url"], "headers": {}}
    assert vm.find_server([{**relayed, "enabled": False}]) is None
    for other in ({**relayed, "platform": "memories"}, {**relayed, "platform": ""}, {"name": "media", "url": relayed["url"]},
                  {"platform": "media", "url": ""}, "media", None, {"platform": "media"}):
        assert vm.find_server([other]) is None, other
    assert not vm.is_media_server({"url": "http://[bad"}) and not vm.is_media_server("media")


@pytest.mark.parametrize("tail,method,passes", [
    ("/files", "POST", True), ("/files/med_0123456789abcdef", "GET", True),
    ("/files", "GET", False), ("/files", "PUT", False), ("/files", "DELETE", False),
    ("/files/med_0123456789abcdef", "POST", False), ("/files/med_0123456789abcdef", "DELETE", False),
    ("/files/", "POST", False), ("/files/med_0123456789abcde", "GET", False), ("/files/med_0123456789abcdef0", "GET", False),
    ("/files/med_0123456789ABCDEF", "GET", False), ("/files/med_0123456789abcdef/x", "GET", False),
    ("/files/../scene", "GET", False), ("/files/med_0123456789abcdef?x=1", "GET", False), ("/scene", "GET", False),
    ("", "GET", False), ("/", "POST", False), ("files", "POST", False), ("/files" + chr(10), "POST", False),
])
def test_the_relay_passes_the_two_file_routes_in_their_own_forms_and_nothing_else(tail, method, passes):
    assert vm.file_route(tail, method) == (tail if passes else "")


# ── a still ───────────────────────────────────────────────────────────────────────────────────
def test_a_still_is_one_tool_call_and_the_bytes_behind_its_id(tmp_path):
    f, fake = film(tmp_path)
    data = run(f.image("a lighthouse at dusk", size="1600x900"))
    assert fake.called("generate_image") == [{"prompt": "a lighthouse at dusk", "size": "1600x900"}]
    med = next(iter(fake.files))
    assert data == fake.files[med] and ("GET", f"{URL}/files/{med}") in fake.requests
    assert fake.auth_seen == {f"Bearer {TOKEN}"}
    assert f.made == {"images": 1, "clips": 0, "transitions": 0}


@pytest.mark.parametrize("size", [None, "", "512", "wide", "1600x900\n", "16000000x9"])
def test_a_size_that_is_not_one_is_not_sent(tmp_path, size):
    f, fake = film(tmp_path)
    run(f.image("p", size=size))
    assert fake.called("generate_image") == [{"prompt": "p"}]


def test_a_picture_this_module_fetched_is_named_by_its_id_and_never_uploaded(tmp_path):
    f, fake = film(tmp_path)
    portrait = run(f.image("her, front view"))
    med = next(iter(fake.files))
    path = saved(tmp_path, "front.png", portrait)        # ViMax saves what it was handed, then names the path
    run(f.image("her, side view", [path]))
    assert fake.called("generate_image")[1] == {"prompt": "her, side view", "from_image": med}
    assert not [r for r in fake.requests if r == ("POST", f"{URL}/files")]


def test_a_picture_it_has_not_seen_is_uploaded_once_however_often_it_is_named(tmp_path):
    f, fake = film(tmp_path)
    frame = saved(tmp_path, "new_camera.png", png(7))     # cut out of a clip by ViMax: never fetched
    run(f.image("one", [frame]))
    run(f.image("two", [frame]))
    copy = saved(tmp_path, "copy.png", png(7))            # the same picture under another name
    run(f.image("three", [copy]))
    uploads = [r for r in fake.requests if r == ("POST", f"{URL}/files")]
    assert len(uploads) == 1
    assert len({a["from_image"] for a in fake.called("generate_image")}) == 1


def test_several_references_are_named_in_order_and_one_too_many_is_refused_with_none_dropped(tmp_path):
    f, fake = film(tmp_path)
    paths = [saved(tmp_path, f"r{i}.png", png(10 + i)) for i in range(7)]
    run(f.image("her in that kitchen", paths[:6]))
    args = fake.called("generate_image")[0]
    assert "from_image" not in args and len(args["from_images"]) == 6
    assert [fake.files[m] for m in args["from_images"]] == [png(10 + i) for i in range(6)]
    before = len(fake.requests)
    with pytest.raises(RuntimeError) as e:
        run(f.image("too many", paths))
    assert "7 reference pictures" in str(e.value) and "takes 6" in str(e.value)
    assert len(fake.requests) == before                   # nothing uploaded, nothing asked


# The media server's refusal of a picture asked with three references while the two models that take several
# were standing down (the gateway's own words; measured 2026-12-15 on the 0.46.0 film matrix).
I2I_REFUSAL = ("No model is available for image_to_image right now. google/gemini-2.5-flash-image failed 2 minutes "
               "ago; google/gemini-nano-banana-3 takes 1 input image and 3 were sent; google/gemini-3.1-flash-lite-image "
               "failed 1 minute ago; openai/gpt-5-image-mini takes 1 input image and 3 were sent.\n"
               "Nothing was generated and nothing was charged.\n"
               "Ask the person to connect a provider that can do this \u2014 you cannot connect one yourself.")


def refuse_several(name, args):
    return I2I_REFUSAL if name == "generate_image" and len(args.get("from_images") or []) > 1 else None


def test_a_picture_no_model_could_take_several_references_for_is_drawn_once_more_from_the_first(tmp_path):
    notices: list[str] = []
    f, fake = film(tmp_path, notices=notices)
    fake.fails = refuse_several
    fake.says["generate_image"] = {"model": "an-image-model", "estimated_usd": 0.039}   # what a picture that ran says it cost
    paths = [saved(tmp_path, f"r{i}.png", png(20 + i)) for i in range(3)]
    data = run(f.image("her at the window", paths, size="1600x900"))
    first, second = fake.called("generate_image")
    assert len(first["from_images"]) == 3
    assert second == {"prompt": "her at the window", "size": "1600x900", "from_image": first["from_images"][0]}
    assert fake.files[second["from_image"]] == png(20)                    # ViMax's first reference, not another
    assert data and f.made["images"] == 1
    assert notices == [vm.FIRST_REFERENCE_ONLY]
    # One picture is billed once. The refused attempt ran nothing: no job, no media made, no price added, and it is
    # counted only as the refusal it was. The retry is the one request that was asked and priced.
    assert len(fake.jobs) == 1                                            # one job: the retry's
    made = [m for m in fake.files if m not in first["from_images"]]
    assert len(made) == 1                                                 # one picture made, by the retry
    assert f.asked["generate_image"] == 1 and f.failed["generate_image"] == 1
    assert f.estimate == pytest.approx(0.039) and f.unpriced == 0         # the retry's price, once
    assert set(f.ledger.values()) == set(first["from_images"]) | set(made)  # the three uploads and the one picture


def test_the_first_reference_alone_is_asked_for_once_and_its_refusal_is_raised(tmp_path):
    f, fake = film(tmp_path, notices=[])
    fake.fails = lambda name, args: I2I_REFUSAL if name == "generate_image" else None
    paths = [saved(tmp_path, f"r{i}.png", png(30 + i)) for i in range(3)]
    with pytest.raises(RuntimeError) as e:
        run(f.image("her at the window", paths))
    assert len(fake.called("generate_image")) == 2 and "No model is available" in str(e.value)


def test_a_picture_of_one_reference_is_not_asked_for_again(tmp_path):
    notices: list[str] = []
    f, fake = film(tmp_path, notices=notices)
    fake.fails = lambda name, args: I2I_REFUSAL if name == "generate_image" else None
    with pytest.raises(RuntimeError):
        run(f.image("her at the window", [saved(tmp_path, "r.png", png(40))]))
    assert len(fake.called("generate_image")) == 1 and notices == []


@pytest.mark.parametrize("error", [
    "The provider answered with text and no image.",                                   # a render that ran
    I2I_REFUSAL.replace("takes 1 input image and 3 were sent", "takes 2 input images and 3 were sent"),
    I2I_REFUSAL.replace("Nothing was generated and nothing was charged.", ""),
    I2I_REFUSAL.replace("takes 1 input image and 3 were sent", "takes 1 input image and 4 were sent"),
])
def test_any_other_failure_of_a_picture_of_several_references_is_raised_as_it_was(tmp_path, error):
    notices: list[str] = []
    f, fake = film(tmp_path, notices=notices)
    fake.fails = lambda name, args: error if name == "generate_image" else None
    paths = [saved(tmp_path, f"r{i}.png", png(50 + i)) for i in range(3)]
    with pytest.raises(RuntimeError) as e:
        run(f.image("her at the window", paths))
    assert " ".join(str(e.value).split()) == " ".join(error.split())
    assert len(fake.called("generate_image")) == 1 and notices == []


def test_at_the_budget_a_picture_of_several_references_is_not_asked_for_again(tmp_path):
    notices: list[str] = []
    f, fake = film(tmp_path, notices=notices)
    fake.refuse_from = 0
    paths = [saved(tmp_path, f"r{i}.png", png(60 + i)) for i in range(3)]
    with pytest.raises(vm.MediaStopped):
        run(f.image("her at the window", paths))
    assert len(fake.called("generate_image")) == 1 and notices == []


def test_the_retry_is_shown_as_its_own_tool_call_after_the_refused_one(tmp_path):
    f, fake, rows = traced(tmp_path)
    fake.fails = refuse_several
    run(f.image("her at the window", [saved(tmp_path, f"r{i}.png", png(70 + i)) for i in range(3)]))
    refused_use, refused, use, got = blocks(rows)
    assert "from_images" in refused_use["input"] and refused["is_error"] is True
    assert "from_image" in use["input"] and got["is_error"] is False and use["id"] != refused_use["id"]
    assert not f.open_rows


def test_the_refusal_this_looks_for_is_in_the_gateways_own_words():
    plane = pathlib.Path(__file__).resolve().parents[2] / "gateway" / "media_plane.py"
    if not plane.is_file():
        pytest.skip("the gateway's source is not beside the runner here")
    src = plane.read_text(encoding="utf-8")
    assert 'f"No model is available for {cap_name} right now. {reason}' in src
    assert vm.NOT_CHARGED_MARK + "." in src
    assert "takes {most} input image{'' if most == 1 else 's'} and" in src and '{len(images)} were sent' in src
    assert vm.one_reference_would_do(I2I_REFUSAL, 3) and not vm.one_reference_would_do(I2I_REFUSAL, 1)


def test_what_was_learned_is_there_for_the_next_turn_and_a_damaged_record_is_not_believed(tmp_path):
    f, fake = film(tmp_path)
    frame = saved(tmp_path, "f.png", png(3))
    run(f.image("one", [frame]))
    ledger = json.loads((tmp_path / "media.json").read_text())
    assert ledger[hashlib.sha256(png(3)).hexdigest()] in fake.files
    again, _ = film(tmp_path, fake)                        # a new process, the same session
    run(again.image("two", [frame]))
    assert len([r for r in fake.requests if r == ("POST", f"{URL}/files")]) == 1
    # the file is in the workspace, where ViMax's tools can write: only an entry of the right shape is read
    (tmp_path / "media.json").write_text(json.dumps({
        hashlib.sha256(png(4)).hexdigest(): "../../other-session/med_0000000000000001",
        "not-a-hash": "med_0000000000000002", hashlib.sha256(png(5)).hexdigest(): "med_00000000000000aa"}))
    third, _ = film(tmp_path, fake)
    assert third.ledger == {hashlib.sha256(png(5)).hexdigest(): "med_00000000000000aa"}
    for bad in ("[]", "not json", ""):
        (tmp_path / "media.json").write_text(bad)
        assert film(tmp_path, fake)[0].ledger == {}


def test_however_many_vimax_starts_at_once_no_two_tool_calls_overlap(tmp_path):
    f, fake = film(tmp_path)
    frame = saved(tmp_path, "f.png", png(9))

    async def burst():
        return await asyncio.gather(*[f.image(f"still {i}") for i in range(6)],
                                    *[f.video(f"clip {i}", [frame]) for i in range(4)])

    out = run(burst())
    assert len(out) == 10 and all(out)
    assert fake.most_in_flight == 1
    assert len(fake.called("generate_image")) == 6 and len(fake.called("generate_video")) == 4


# ── a clip ────────────────────────────────────────────────────────────────────────────────────
def test_a_shape_is_asked_only_of_a_model_that_can_be_told_one(tmp_path):
    """Found live (hr-verify run 2026-12-02-vimax-film-2): every clip asked for 16:9, the models that start
    from a picture cannot be told a shape, and the media server refused each one."""
    f, fake = film(tmp_path)
    run(f.video("a wide empty street"))                                   # from text: the model lists 16:9
    assert fake.called("generate_video")[0]["aspect"] == "16:9"
    run(f.video("she turns", [saved(tmp_path, "first.png", png(1))]))     # from a picture: it lists none
    assert "aspect" not in fake.called("generate_video")[1]
    # what a model says is read once a turn, so each of these is another turn
    f, fake = film(tmp_path / "told")
    fake.caps["capabilities"][1]["limits"]["aspects"] = ["16:9"]          # a model that can be told
    run(f.video("she turns again", [saved(tmp_path, "other.png", png(3))]))
    assert fake.called("generate_video")[0]["aspect"] == "16:9"
    f, fake = film(tmp_path / "square")
    fake.caps["capabilities"][0]["limits"]["aspects"] = ["1:1"]           # one that renders another shape only
    run(f.video("a square"))
    assert "aspect" not in fake.called("generate_video")[0]


def test_a_clip_starts_from_its_first_frame_and_is_asked_after_until_it_lands(tmp_path):
    notices: list[str] = []
    f, fake = film(tmp_path, notices=notices)
    first, last = saved(tmp_path, "first.png", png(1)), saved(tmp_path, "last.png", png(2))
    seen: list[tuple] = []
    clip = run(f.video("she turns to the window", [first, last], progress=lambda *a: seen.append(a)))
    args = fake.called("generate_video")[0]
    # no shape is asked of a model that starts from a picture and cannot be told one: the server refuses it
    assert args == {"prompt": "she turns to the window", "seconds": 5.0, "from_image": args["from_image"]}
    assert fake.files[args["from_image"]] == png(1)
    assert png(2) not in fake.files.values()               # the last frame is not sent anywhere
    assert len(fake.called("check_jobs")) == fake.polls_until_ready
    assert clip.startswith(b"\x00\x00\x00\x18ftyp") and f.made["clips"] == 1
    assert [s[0] for s in seen][:2] == ["video_create", "video_status"]
    run(f.video("again", [first, last]))
    assert len(notices) == 1 and "first frame only" in notices[0]     # said once, not per clip


def test_a_clip_with_no_picture_is_made_from_its_prompt(tmp_path):
    f, fake = film(tmp_path)
    run(f.video("a wide shot of the harbour"))
    assert "from_image" not in fake.called("generate_video")[0]


def test_a_clip_the_media_server_could_not_make_fails_with_its_reason(tmp_path):
    f, fake = film(tmp_path)
    fake.fail_job = "kling-v3 refused the frame"
    with pytest.raises(RuntimeError) as e:
        run(f.video("p", [saved(tmp_path, "f.png", png(1))]))
    assert "kling-v3 refused the frame" in str(e.value) and not isinstance(e.value, vm.MediaStopped)
    assert not f.stopped                                    # one failed clip is not the budget


def test_a_clip_that_never_lands_stops_being_asked_after(tmp_path, monkeypatch):
    monkeypatch.setenv("VIMAX_VIDEO_QUERY_TIMEOUT_SECONDS", "40")
    f, fake = film(tmp_path)
    fake.polls_until_ready = 10 ** 6
    with pytest.raises(RuntimeError) as e:
        run(f.video("p"))
    assert "was not ready after 40 s" in str(e.value)
    assert len(fake.called("check_jobs")) == 4              # every 10 s


@pytest.mark.parametrize("limits,seconds", [
    ({}, 5.0), ({"durations_s": [4, 8]}, 8.0), ({"durations_s": [10, 5]}, 5.0), ({"durations_s": [3, 4]}, 4.0),
    ({"duration_min_s": 6}, 6.0), ({"duration_max_s": 4}, 4.0), ({"duration_min_s": 2, "duration_max_s": 12}, 5.0),
    ({"durations_s": ["five"]}, 5.0),
])
def test_the_length_asked_for_is_one_the_model_renders(limits, seconds):
    assert vm.clip_seconds(limits) == seconds


# ── the budget ────────────────────────────────────────────────────────────────────────────────
def test_the_words_this_looks_for_are_the_gateways_own():
    """The stop is recognised by a phrase of the media server's refusal: held to the gateway's source,
    so a reworded refusal fails here and not on a film."""
    app = pathlib.Path(__file__).resolve().parents[2] / "gateway" / "app.py"
    if not app.is_file():
        pytest.skip("the gateway's source is not beside the runner here")
    src = app.read_text(encoding="utf-8")
    at = src.index("if spent >= media_plane.SESSION_BUDGET_USD:")
    assert vm.BUDGET_MARK in re.sub(r'"\s*f?"', "", src[at:at + 700])
    assert vm.BUDGET_MARK in BUDGET_REFUSAL


def test_at_the_budget_the_film_stops_and_nothing_more_is_sent(tmp_path):
    f, fake = film(tmp_path)
    fake.refuse_from = 2
    frame = saved(tmp_path, "f.png", png(1))
    run(f.image("one"))
    run(f.image("two"))
    with pytest.raises(vm.MediaStopped) as e:
        run(f.image("three"))
    assert "media budget was reached" in str(e.value) and "2 pictures and 0 clips, which are kept" in str(e.value)
    assert "$25.00" in str(e.value)                         # the media server's own sentence is in it
    before = list(fake.requests)
    for again in (f.image("four"), f.image("five", [saved(tmp_path, "new.png", png(8))]), f.video("six", [frame])):
        with pytest.raises(vm.MediaStopped) as e2:
            run(again)
        assert str(e2.value).startswith("Not sent.")
    assert fake.requests == before                          # not a tool call, not an upload


def test_a_clip_already_started_is_still_collected_after_the_stop(tmp_path):
    f, fake = film(tmp_path)
    fake.refuse_from = 1
    fake.polls_until_ready = 3
    frame = saved(tmp_path, "f.png", png(1))

    async def both():
        clip = asyncio.ensure_future(f.video("the one already paid for", [frame]))
        for _ in range(2000):                               # ten seconds at most: a wait with no end hides a failure
            if fake.called("generate_video") or clip.done():
                break
            await asyncio.sleep(0.005)
        assert fake.called("generate_video"), f"the clip was never asked for: {clip.exception() if clip.done() else 'still waiting'}"
        with pytest.raises(vm.MediaStopped):
            await f.image("the one that meets the budget")
        return await clip

    clip = run(both())
    assert clip.startswith(b"\x00\x00\x00\x18ftyp") and f.stopped and f.made["clips"] == 1


def test_a_film_that_cannot_be_finished_is_not_started(tmp_path):
    f, fake = film(tmp_path)
    fake.caps["session"]["spent_usd"] = 9.0                 # $16 left, $2 a clip: 8 fit
    f.progress("video_clips_start", {"shot_count": 12})
    frame = saved(tmp_path, "f.png", png(1))
    with pytest.raises(vm.MediaStopped) as e:
        run(f.video("shot 0", [frame]))
    said = str(e.value)
    assert "was not started" in said and "12 clips" in said and "$24.00" in said and "$16.00" in said
    assert "covers 8" in said and "No clip was rendered" in said
    assert fake.called("generate_video") == [] and not [r for r in fake.requests if r == ("POST", f"{URL}/files")]
    with pytest.raises(vm.MediaStopped):
        run(f.image("a still after that"))                  # the stop is the film's, not the clip's
    assert fake.called("generate_image") == []


def test_the_count_is_read_after_vimax_has_had_time_to_hand_it_on(tmp_path):
    """ViMax forwards its progress every tenth of a second, and counts its clips just before it starts
    them: a clip whose frames are already on disk asks at once, and must not be let through uncounted."""
    fake = Fake()
    fake.caps["session"]["spent_usd"] = 24.0
    waits: list[float] = []

    async def arrives_meanwhile(s):
        waits.append(s)
        f.progress("video_clips_start", {"shot_count": 3})      # what the driver does when the event reaches it
        await asyncio.sleep(0)

    f = vm.Film(vm.MediaServer(URL, {}, fake.send), tmp_path / "media.json", sleep=arrives_meanwhile)
    with pytest.raises(vm.MediaStopped):
        run(f.video("shot 0", [saved(tmp_path, "f.png", png(1))]))
    assert waits and waits[0] >= 0.2 and fake.called("generate_video") == []


def test_the_film_is_held_against_the_budget_once_and_not_for_every_clip(tmp_path):
    fake = Fake()
    waits: list[float] = []

    async def sleep(s):
        waits.append(s)
        await asyncio.sleep(0)

    f = vm.Film(vm.MediaServer(URL, {}, fake.send), tmp_path / "media.json", sleep=sleep)
    frame = saved(tmp_path, "f.png", png(1))
    for i in range(3):
        run(f.video(f"shot {i}", [frame]))
    assert waits.count(0.3) == 1 and len(fake.called("generate_video")) == 3


def test_clips_started_together_all_wait_for_the_one_answer(tmp_path):
    """ViMax starts its clips at once. The first asks whether the film can be finished; the others must
    not be sent to the media server while that is being answered."""
    fake = Fake()
    waits: list[float] = []

    async def sleep(s):
        waits.append(s)
        await asyncio.sleep(0)

    f = vm.Film(vm.MediaServer(URL, {}, fake.send), tmp_path / "media.json", sleep=sleep)
    fake.caps["session"]["spent_usd"] = 24.0
    f.progress("video_clips_start", {"shot_count": 5})
    frame = saved(tmp_path, "f.png", png(1))

    async def five_at_once():
        return await asyncio.gather(*[f.video(f"shot {i}", [frame]) for i in range(5)], return_exceptions=True)

    out = run(five_at_once())
    assert all(isinstance(o, vm.MediaStopped) for o in out), out
    assert fake.called("generate_video") == [] and len(fake.called("list_capabilities")) == 1
    assert waits.count(0.3) == 1                            # the four that waited are told, not held again
    assert sum("was not started" in str(o) for o in out) == 5


def test_clips_already_on_disk_are_not_counted_against_what_is_left(tmp_path):
    f, fake = film(tmp_path)
    fake.caps["session"]["spent_usd"] = 9.0
    f.progress("video_clips_start", {"shot_count": 12})
    for _ in range(4):
        f.progress("video_clip_exists", {"shot_idx": 0})   # an earlier turn rendered four
    assert f.shots == 8
    run(f.video("shot 4", [saved(tmp_path, "f.png", png(1))]))
    assert len(fake.called("generate_video")) == 1


def scoped(progress, **scope):
    """ViMax's `_scoped_progress`, as its render pipeline has it (script2video_pipeline.py, 1.2.0). The last
    test of this file holds this copy against the installed one."""
    if progress is None:
        return None

    def emit(stage, message, metadata=None):
        payload = dict(scope)
        payload.update(metadata or {})
        progress(stage, message, payload)

    return emit


def test_what_a_call_is_for_is_read_from_the_progress_vimax_scoped_for_it():
    heard = []
    base = lambda stage, message, metadata: heard.append((stage, metadata))  # noqa: E731
    clip = scoped(scoped(base, scene_idx=2), shot_idx=4, artifact="video_clip")
    assert vm.scope_of(clip) == {"scene_idx": 2, "shot_idx": 4, "artifact": "video_clip"}
    assert vm.scope_of(scoped(base, camera_idx=1, artifact=vm.TRANSITION))["artifact"] == "transition_video"
    assert vm.scope_of(scoped(scoped(base, shot_idx=1), shot_idx=9)) == {"shot_idx": 9}      # the nearest one
    for other in (None, base, print, "progress", scoped(None, scene_idx=1), lambda *a: heard):
        assert vm.scope_of(other) == {}
    clip("video_create", "m", {"seconds": 5})                # reading it changed nothing of what it does
    assert heard == [("video_create", {"scene_idx": 2, "shot_idx": 4, "artifact": "video_clip", "seconds": 5})]


def test_a_film_of_several_scenes_is_held_against_what_is_left_scene_by_scene(tmp_path):
    """ViMax renders one scene after another and counts a scene's shots when it reaches it. The first
    scene fitting says nothing about the second."""
    fake = Fake()
    waits: list[float] = []

    async def sleep(s):
        waits.append(s)
        await asyncio.sleep(0)

    f = vm.Film(vm.MediaServer(URL, {}, fake.send), tmp_path / "media.json", sleep=sleep)
    frame = saved(tmp_path, "f.png", png(1))
    heard = lambda *a: None  # noqa: E731
    f.progress("video_clips_start", {"shot_count": 2})
    for i in range(2):
        run(f.video(f"shot {i}", [frame], scoped(scoped(heard, scene_idx=0), shot_idx=i, artifact="video_clip")))
    assert waits.count(0.3) == 1 and len(fake.called("generate_video")) == 2      # once for the scene

    fake.caps["session"]["spent_usd"] = 21.0                # $4 left, $2 a clip
    f.progress("video_clips_start", {"shot_count": 3})      # the second scene's own count
    with pytest.raises(vm.MediaStopped) as e:
        run(f.video("shot 0", [frame], scoped(scoped(heard, scene_idx=1), shot_idx=0, artifact="video_clip")))
    said = str(e.value)
    assert "3 clips" in said and "$6.00" in said and "$4.00" in said and "covers 2" in said
    assert "The 2 clips of the scenes before it are kept" in said and "No clip was rendered" not in said
    assert waits.count(0.3) == 2 and len(fake.called("generate_video")) == 2      # held again, and nothing sent
    with pytest.raises(vm.MediaStopped):
        run(f.video("shot 1", [frame], scoped(scoped(heard, scene_idx=1), shot_idx=1, artifact="video_clip")))
    assert waits.count(0.3) == 2                            # a stopped film is not held against anything again


def test_a_scene_that_fits_goes_on_after_the_one_before_it(tmp_path):
    f, fake = film(tmp_path)
    frame = saved(tmp_path, "f.png", png(1))
    heard = lambda *a: None  # noqa: E731
    for scene in range(3):
        f.progress("video_clips_start", {"shot_count": 1})
        run(f.video("shot 0", [frame], scoped(scoped(heard, scene_idx=scene), shot_idx=0, artifact="video_clip")))
    assert len(fake.called("generate_video")) == 3 and f.made["clips"] == 3 and not f.stopped


def test_a_clips_price_is_asked_for_at_the_length_the_clip_is_asked_for(tmp_path):
    """A video is priced by its length, and the media server asked about no length answers for six
    seconds. Five are asked for, so five are what the film is held against."""
    f, fake = film(tmp_path)
    fake.usd_per_second = 0.5                               # $2.50 a clip of 5 s, $3.00 one of 6 s
    fake.caps["session"]["spent_usd"] = 20.0                # $5 left: two clips of 5 s fit, two of 6 s do not
    f.progress("video_clips_start", {"shot_count": 2})
    frame = saved(tmp_path, "f.png", png(1))
    for i in range(2):
        run(f.video(f"shot {i}", [frame]))
    assert fake.called("list_capabilities") == [{"seconds": 5.0}]
    assert [a["seconds"] for a in fake.called("generate_video")] == [5.0, 5.0]


def test_a_model_that_renders_another_length_is_priced_at_that_length(tmp_path):
    f, fake = film(tmp_path)
    fake.usd_per_second = 0.5
    for row in fake.caps["capabilities"]:
        row["limits"]["durations_s"] = [6, 10]              # no clip of 5 s: 6 s is asked for, $3.00
    fake.caps["session"]["spent_usd"] = 20.0                # $5 left, and two clips of 6 s are $6
    f.progress("video_clips_start", {"shot_count": 2})
    with pytest.raises(vm.MediaStopped) as e:
        run(f.video("shot 0", [saved(tmp_path, "f.png", png(1))]))
    assert "$6.00 at $3.00 a clip" in str(e.value) and "covers 1" in str(e.value)
    assert fake.called("list_capabilities") == [{"seconds": 5.0}, {"seconds": 6.0}]
    assert fake.called("generate_video") == []


def test_a_transition_video_is_counted_by_the_cap_and_told_apart_from_the_films_clips(tmp_path, monkeypatch):
    """Where one camera follows another's shot, ViMax renders a video only to cut a frame out of it. It
    is paid for like a clip, so the cap counts it; it is no clip of the film, so it is not called one."""
    monkeypatch.setenv("HR_VIMAX_MAX_CLIPS", "2")
    f, fake = film(tmp_path)
    frame = saved(tmp_path, "f.png", png(1))
    heard = lambda *a: None  # noqa: E731
    run(f.video("two shots", [frame], scoped(heard, camera_idx=1, shot_idx=1, parent_shot_idx=0, artifact=vm.TRANSITION)))
    run(f.video("shot 0", [frame], scoped(heard, shot_idx=0, artifact="video_clip")))
    assert f.made == {"images": 0, "clips": 1, "transitions": 1} and f.started_clips == 2
    assert f.made_words() == "0 pictures and 1 clips, and 1 transition video ViMax drew a frame from"
    with pytest.raises(vm.MediaStopped):
        run(f.video("shot 1", [frame], scoped(heard, shot_idx=1, artifact="video_clip")))
    assert len(fake.called("generate_video")) == 2          # the transition was one of the two the turn may start


def test_what_was_made_names_no_transition_when_there_was_none(tmp_path):
    f, fake = film(tmp_path)
    fake.refuse_from = 1
    run(f.image("a still"))
    with pytest.raises(vm.MediaStopped) as e:
        run(f.image("one more"))
    assert "1 pictures and 0 clips, which are kept" in str(e.value) and "transition" not in str(e.value)


# ── what the turn shows of it ─────────────────────────────────────────────────────────────────
def traced(tmp_path, fake=None):
    fake = fake or Fake()
    rows: list[dict] = []
    f = vm.Film(vm.MediaServer(URL, {"Authorization": f"Bearer {TOKEN}"}, fake.send), tmp_path / "media.json",
                sleep=no_sleep, trace=rows.append)
    return f, fake, rows


def blocks(rows: list[dict]) -> list[dict]:
    return [e["message"]["content"][0] for e in rows]


def test_a_still_is_shown_as_the_media_servers_tool_call_with_what_was_sent_and_what_came_back(tmp_path):
    f, fake, rows = traced(tmp_path)
    fake.says["generate_image"] = {"model": "an-image-model", "estimated_usd": 0.034}
    run(f.image("a lighthouse at dusk", size="1600x900"))
    assert [e["type"] for e in rows] == ["assistant", "user"]                # claude's stream-json, as the runner reads it
    use, got = blocks(rows)
    assert use == {"type": "tool_use", "id": "media_1", "name": "mcp__media__generate_image",
                   "input": {"prompt": "a lighthouse at dusk", "size": "1600x900"}}
    assert got["type"] == "tool_result" and got["tool_use_id"] == "media_1" and got["is_error"] is False
    said = json.loads(got["content"])
    assert said["status"] == "succeeded" and said["media_id"] in fake.files
    assert said["model"] == "an-image-model" and said["estimated_usd"] == 0.034
    assert TOKEN not in json.dumps(rows)


def test_a_clip_is_shown_from_the_request_to_the_landing_and_asking_after_it_is_not(tmp_path):
    f, fake, rows = traced(tmp_path)
    fake.polls_until_ready = 4
    heard = lambda *a: None  # noqa: E731
    run(f.video("she turns", [saved(tmp_path, "f.png", png(1))],
                scoped(scoped(heard, scene_idx=0), shot_idx=3, artifact="video_clip")))
    assert len(fake.called("check_jobs")) == 4 and len(rows) == 2            # no row for a poll, a look at the limits or an upload
    use, got = blocks(rows)
    assert use["name"] == "mcp__media__generate_video"
    sent = fake.called("generate_video")[0]
    assert use["input"] == {**sent, "for": {"scene_idx": 0, "shot_idx": 3, "artifact": "video_clip"}}
    assert json.loads(got["content"])["status"] == "succeeded" and got["tool_use_id"] == use["id"]


def test_a_row_is_opened_when_its_request_is_sent_and_never_for_one_that_is_not(tmp_path):
    f, fake, rows = traced(tmp_path)
    fake.refuse_from = 1

    async def three_at_once():
        return await asyncio.gather(*[f.image(f"still {i}") for i in range(3)], return_exceptions=True)

    out = run(three_at_once())
    assert sum(isinstance(o, bytes) for o in out) == 1 and sum(isinstance(o, vm.MediaStopped) for o in out) == 2
    uses = [b for b in blocks(rows) if b["type"] == "tool_use"]
    results = [b for b in blocks(rows) if b["type"] == "tool_result"]
    assert [u["id"] for u in uses] == ["media_1", "media_2"]                 # the third was never sent, so never shown
    assert {r["tool_use_id"]: r["is_error"] for r in results} == {"media_1": False, "media_2": True}
    refused = next(r for r in results if r["is_error"])
    assert "media budget was reached" in refused["content"] and f.open_rows == []
    for u in uses:                                                           # opened before it was closed, each once
        at = [i for i, b in enumerate(blocks(rows)) if b.get("id") == u["id"] or b.get("tool_use_id") == u["id"]]
        assert len(at) == 2 and blocks(rows)[at[0]]["type"] == "tool_use"


def test_a_clip_that_could_not_be_made_is_closed_with_the_reason(tmp_path):
    f, fake, rows = traced(tmp_path)
    fake.fail_job = "the provider refused the prompt"
    with pytest.raises(RuntimeError):
        run(f.video("shot 0", [saved(tmp_path, "f.png", png(1))]))
    got = blocks(rows)[-1]
    assert got["is_error"] is True and "the provider refused the prompt" in got["content"] and f.open_rows == []


def test_a_turn_that_is_stopped_closes_what_it_had_shown_as_open(tmp_path):
    f, fake, rows = traced(tmp_path)
    fake.polls_until_ready = 10 ** 6                         # a clip that does not land while the test looks

    async def stopped_while_rendering():
        clip = asyncio.ensure_future(f.video("shot 0", [saved(tmp_path, "f.png", png(1))]))
        while not fake.called("check_jobs"):
            await asyncio.sleep(0)
        clip.cancel()
        await asyncio.wait({clip})
        return clip.cancelled()

    assert run(stopped_while_rendering()) is True
    assert f.open_rows == ["media_1"] and len(rows) == 1     # a cancel is not a failure the row hears of
    f.close_open()
    assert blocks(rows)[-1] == {"type": "tool_result", "tool_use_id": "media_1", "is_error": True, "content": "cancelled"}
    f.close_open()
    assert len(rows) == 2 and f.open_rows == []              # once


def test_the_turn_says_what_it_asked_for_and_what_that_was_estimated_at(tmp_path):
    f, fake, _rows = traced(tmp_path)
    assert f.account() == ""                                 # a turn that asked for nothing says nothing
    fake.says = {"generate_image": {"estimated_usd": 0.034}, "generate_video": {"estimated_usd": 0.56}}
    frame = saved(tmp_path, "f.png", png(1))
    heard = lambda *a: None  # noqa: E731
    for i in range(3):
        run(f.image(f"still {i}"))
    run(f.video("two shots", [frame], scoped(heard, artifact=vm.TRANSITION)))
    run(f.video("shot 0", [frame], scoped(heard, artifact="video_clip")))
    assert f.asked == {"generate_image": 3, "generate_video": 2}
    assert f.account() == ("This turn asked the media server for 3 pictures and 2 videos (1 of the videos was a "
                           "transition ViMax drew a frame from). The media server's estimate for them is $1.22.")


def test_an_estimate_is_never_made_up_for_what_the_media_server_gave_none_for(tmp_path):
    f, fake, _rows = traced(tmp_path)
    run(f.image("a still"))
    assert f.account() == ("This turn asked the media server for 1 picture and 0 videos. "
                           "The media server gave no estimate of their cost.")
    fake.says = {"generate_video": {"estimated_usd": 0.56}}
    run(f.video("shot 0", [saved(tmp_path, "f.png", png(1))]))
    assert f.account() == ("This turn asked the media server for 1 picture and 1 video. The media server's estimate "
                           "for 1 of them is $0.56; it gave none for the other 1.")


def test_a_request_the_media_server_refused_is_not_counted_as_asked(tmp_path):
    f, fake, _rows = traced(tmp_path)
    fake.refuse_from = 0
    with pytest.raises(vm.MediaStopped):
        run(f.image("a still"))
    assert f.asked == {"generate_image": 0, "generate_video": 0}
    assert f.account() == ("This turn asked the media server for 1 picture and 0 videos, and it answered "
                           "1 of the pictures with an error.")


def test_the_turn_counts_every_request_it_showed_a_row_for_and_says_which_were_answered_with_an_error(tmp_path):
    """Measured 2026-12-05: nine rows in the trace, six of them refused, and the turn said "3 pictures"."""
    f, fake, rows = traced(tmp_path)
    fake.fails = lambda name, args: "No model could make this picture." if "side" in args.get("prompt", "") else None
    for i in range(3):
        run(f.image(f"front {i}"))
    for i in range(6):
        with pytest.raises(RuntimeError):
            run(f.image(f"side {i}"))
    assert f.asked["generate_image"] == 3 and f.failed["generate_image"] == 6
    shown = [e for e in rows if e["type"] == "assistant"]
    assert len(shown) == 9
    assert f.account() == ("This turn asked the media server for 9 pictures and 0 videos, and it answered 6 of the "
                           "pictures with an error (the first: \"No model could make this picture.\"). "
                           "It gave no estimate of the cost of the ones it made.")
    fake.fails = None
    fake.says = {"generate_image": {"estimated_usd": 0.04}}
    run(f.image("front again"))
    assert f.account() == ("This turn asked the media server for 10 pictures and 0 videos, and it answered 6 of the "
                           "pictures with an error (the first: \"No model could make this picture.\"). The media "
                           "server's estimate for 1 of them is $0.04; it gave none for the other 3.")
    f2, fake2, _ = traced(tmp_path / "long")
    fake2.fails = lambda name, args: "x" * 1000
    with pytest.raises(RuntimeError):
        run(f2.image("a still"))
    assert ("x" * vm.ERROR_SHOWN + "...") in f2.account() and "x" * (vm.ERROR_SHOWN + 1) not in f2.account()


def test_without_a_trace_nothing_is_shown_and_nothing_else_changes(tmp_path):
    f, fake = film(tmp_path)
    run(f.image("a still"))
    assert f.made["images"] == 1 and f.open_rows == []


@pytest.mark.parametrize("change", ["no price", "no session", "no count", "odd session"])
def test_without_a_price_a_limit_or_a_count_the_film_is_not_held_back(tmp_path, change):
    f, fake = film(tmp_path)
    fake.caps["session"]["spent_usd"] = 24.0
    if change != "no count":
        f.progress("video_clips_start", {"shot_count": 12})
    if change == "no price":
        del fake.caps["capabilities"][1]["estimated_usd_per_unit"]
    if change == "no session":
        del fake.caps["session"]
    if change == "odd session":
        fake.caps["session"] = {"budget_usd": "plenty"}
    run(f.video("shot 0", [saved(tmp_path, "f.png", png(1))]))
    assert len(fake.called("generate_video")) == 1          # the hard stop at the budget is still there
    assert len(fake.called("list_capabilities")) == 1       # asked once for the whole film


def test_progress_that_says_nothing_about_the_film_is_ignored(tmp_path):
    f, _ = film(tmp_path)
    f.progress("video_clip_exists", {})                     # before any count: nothing to take from
    f.progress("frame_done", {"shot_count": 99})
    assert f.shots is None
    f.progress("video_clips_start", {"shot_count": "many"})
    assert f.shots is None
    f.progress("video_clips_start", {"shot_count": 1})
    f.progress("video_clip_exists", {})
    f.progress("video_clip_exists", {})
    assert f.shots == 0


# ── the operator's cap on clips ───────────────────────────────────────────────────────────────
def test_a_turn_starts_no_more_clips_than_the_instance_allows(tmp_path, monkeypatch):
    monkeypatch.setenv("HR_VIMAX_MAX_CLIPS", "2")
    f, fake = film(tmp_path)
    frame = saved(tmp_path, "f.png", png(1))

    async def five_at_once():
        return await asyncio.gather(*[f.video(f"shot {i}", [frame]) for i in range(5)], return_exceptions=True)

    out = run(five_at_once())
    assert len(fake.called("generate_video")) == 2          # started together, and still only two
    assert sum(isinstance(o, bytes) for o in out) == 2      # the two that were started are collected
    stops = [o for o in out if isinstance(o, vm.MediaStopped)]
    assert len(stops) == 3 and all("lets one turn start 2 clips (HR_VIMAX_MAX_CLIPS)" in str(s) for s in stops)
    with pytest.raises(vm.MediaStopped):
        run(f.image("a still after that"))                  # the film is stopped, not only its clips
    assert f.made["clips"] == 2


@pytest.mark.parametrize("value,cap", [("", None), ("0", 0), ("3", 3), (" 4 ", 4), ("-1", None), ("two", None), ("2.5", None)])
def test_the_cap_is_a_whole_number_or_there_is_none(monkeypatch, value, cap):
    monkeypatch.setenv("HR_VIMAX_MAX_CLIPS", value)
    assert vm.max_clips() == cap


def test_the_budget_stops_a_clip_the_cap_had_let_through(tmp_path, monkeypatch):
    """The cap lets a counted clip be asked for after it stops the film. The budget does not: a clip
    that meets the budget is refused by the media server, and nothing follows it."""
    monkeypatch.setenv("HR_VIMAX_MAX_CLIPS", "3")
    f, fake = film(tmp_path)
    fake.refuse_from = 1
    frame = saved(tmp_path, "f.png", png(1))

    async def four_at_once():
        return await asyncio.gather(*[f.video(f"shot {i}", [frame]) for i in range(4)], return_exceptions=True)

    out = run(four_at_once())
    assert sum(isinstance(o, bytes) for o in out) == 1 and sum(isinstance(o, vm.MediaStopped) for o in out) == 3
    assert len(fake.called("generate_video")) == 2          # the one made, and the one the budget refused
    assert "media budget was reached" in f.stopped


def test_with_no_cap_set_every_clip_is_started(tmp_path, monkeypatch):
    monkeypatch.delenv("HR_VIMAX_MAX_CLIPS", raising=False)
    f, fake = film(tmp_path)
    frame = saved(tmp_path, "f.png", png(1))
    for i in range(6):
        run(f.video(f"shot {i}", [frame]))
    assert len(fake.called("generate_video")) == 6 and not f.stopped


def test_a_cap_of_none_at_all_starts_no_clip_and_stills_are_still_made(tmp_path, monkeypatch):
    monkeypatch.setenv("HR_VIMAX_MAX_CLIPS", "0")
    f, fake = film(tmp_path)
    run(f.image("a still"))
    with pytest.raises(vm.MediaStopped):
        run(f.video("shot 0", [saved(tmp_path, "f.png", png(1))]))
    assert fake.called("generate_video") == [] and len(fake.called("generate_image")) == 1


# ── the wire ──────────────────────────────────────────────────────────────────────────────────
def test_told_to_come_back_it_comes_back_and_then_gives_up_with_the_servers_sentence(tmp_path, monkeypatch):
    waits: list[float] = []
    monkeypatch.setattr(vm.time, "sleep", lambda s: waits.append(s) if s >= 1 else None)   # the fake's own pause is not a wait
    f, fake = film(tmp_path)
    fake.statuses = [429, 200]
    run(f.image("one", [saved(tmp_path, "a.png", png(1))]))
    assert waits == [1.0]
    fake.statuses = [429, 429, 429]
    del waits[:]
    with pytest.raises(RuntimeError) as e:
        run(f.image("two", [saved(tmp_path, "b.png", png(2))]))
    assert "could not be given to the media server: refused 429" in str(e.value)
    assert waits == [1.0, 1.0, 1.0]                         # asked three times in all, and no more
    fake.statuses = [413]
    with pytest.raises(RuntimeError) as e:
        run(f.image("three", [saved(tmp_path, "c.png", png(3))]))
    assert "refused 413" in str(e.value)


def test_an_answer_that_is_not_the_media_servers_is_a_sentence_and_never_a_crash(tmp_path):
    for status, body in ((500, b"oops"), (200, b"not json"), (200, b"{}"), (401, b'{"error": {"message": "expired"}}'),
                         (200, json.dumps({"result": {"content": [{"type": "text", "text": "plain words"}]}}).encode())):
        server = vm.MediaServer(URL, {}, lambda *a, status=status, body=body: (status, {}, body))
        with pytest.raises(RuntimeError) as e:
            server.tool("generate_image", {"prompt": "p"})
        assert "media server" in str(e.value)
    server = vm.MediaServer(URL, {}, lambda *a: (404, {}, b"{}"))
    with pytest.raises(RuntimeError) as e:
        server.fetch("med_0000000000000001")
    assert "could not be fetched" in str(e.value)


def test_the_credential_is_in_no_sentence_this_raises(tmp_path):
    f, fake = film(tmp_path)
    fake.refuse_from = 0
    said = []
    for coro in (f.image("one"), f.image("two")):
        with pytest.raises(RuntimeError) as e:
            run(coro)
        said.append(str(e.value))
    fake.statuses = [403]
    g, _ = film(tmp_path / "x", fake)
    with pytest.raises(RuntimeError) as e:
        run(g._media_id(saved(tmp_path, "a.png", png(1))))
    said.append(str(e.value))
    assert len(said) == 3 and TOKEN not in json.dumps(said)
    for written in tmp_path.rglob("media.json"):
        assert TOKEN not in written.read_text()


# ── with ViMax's own classes ──────────────────────────────────────────────────────────────────
def _vimax():
    import vimax_driver as drv
    src = os.environ.get("HR_VIMAX_SRC", "") or drv.source_dir()
    if not src or not (pathlib.Path(src) / "agent_runtime" / "loop.py").is_file():
        pytest.skip("ViMax is not here: it is installed in a venv of its own (or name a tree in HR_VIMAX_SRC)")
    _rt, _prompts, adapters = drv.load_vimax(src)
    return drv, adapters


def test_vimaxs_render_tool_is_handed_generators_whose_results_it_can_save(tmp_path):
    drv, adapters = _vimax()
    f, fake = film(tmp_path)
    try:
        vm.connect(adapters, f, *drv.media_classes())
        image, video = adapters._build_image_generator(), adapters._build_video_generator()
        from tools.protocols import ImageGenerator, VideoGenerator
        assert isinstance(image, ImageGenerator) and isinstance(video, VideoGenerator)     # ViMax's own contracts

        async def make():
            front = await image.generate_single_image(prompt="her, front view")
            front.save(str(tmp_path / "front.png"))
            side = await image.generate_single_image(prompt="side", reference_image_paths=[str(tmp_path / "front.png")],
                                                     size="1600x900")
            side.save(str(tmp_path / "side.png"))
            clip = await video.generate_single_video(prompt="she turns", reference_image_paths=[str(tmp_path / "side.png")],
                                                     progress=None)
            clip.save(str(tmp_path / "video.mp4"))

        run(make())
    finally:
        drv.refuse_media(adapters)
    stills = fake.called("generate_image")
    assert (tmp_path / "front.png").read_bytes() == fake.files[stills[1]["from_image"]]     # saved as fetched, found by content
    assert stills[1]["size"] == "1600x900"
    assert (tmp_path / "side.png").read_bytes() == fake.files[fake.called("generate_video")[0]["from_image"]]
    assert (tmp_path / "video.mp4").read_bytes().startswith(b"\x00\x00\x00\x18ftyp")
    assert not [r for r in fake.requests if r == ("POST", f"{URL}/files")]


def test_the_scoped_progress_read_here_is_the_one_vimax_has():
    """`scoped` above is a copy. This holds it, and what scope_of reads, against ViMax's own function,
    taken out of its pipeline's source (importing the pipeline needs everything a render needs)."""
    import ast
    src = os.environ.get("HR_VIMAX_SRC", "") or __import__("vimax_driver").source_dir()
    if not src or not (pathlib.Path(src) / "pipelines" / "script2video_pipeline.py").is_file():
        pytest.skip("ViMax is not here: it is installed in a venv of its own (or name a tree in HR_VIMAX_SRC)")
    text = (pathlib.Path(src) / "pipelines" / "script2video_pipeline.py").read_text(encoding="utf-8")
    wanted = [n for n in ast.parse(text).body
              if isinstance(n, ast.FunctionDef) and n.name in ("_emit_render_progress", "_scoped_progress")]
    assert len(wanted) == 2
    theirs: dict = {"Dict": dict, "Any": object}
    exec(compile(ast.Module(body=wanted, type_ignores=[]), "script2video_pipeline.py", "exec"), theirs)  # noqa: S102
    heard = []
    base = lambda stage, message, metadata: heard.append(metadata)  # noqa: E731
    call = theirs["_scoped_progress"](theirs["_scoped_progress"](base, scene_idx=1), shot_idx=3, artifact=vm.TRANSITION)
    assert vm.scope_of(call) == vm.scope_of(scoped(scoped(base, scene_idx=1), shot_idx=3, artifact=vm.TRANSITION)) \
        == {"scene_idx": 1, "shot_idx": 3, "artifact": "transition_video"}
    assert f'artifact="{vm.TRANSITION}"' in text            # the word ViMax itself scopes a transition video with


def test_a_vimax_without_the_two_builders_is_not_connected():
    class Other:
        _build_image_generator = staticmethod(lambda: None)
    with pytest.raises(RuntimeError) as e:
        vm.connect(Other, None, object, object)
    assert "_build_video_generator" in str(e.value)


# ── a picture, as ViMax keeps it ──────────────────────────────────────────────────────────────
# Pillow is ViMax's own dependency: the base's CI job runs these in ViMax's environment, and the runner's
# own job, which has no Pillow, skips them.
needs_pillow = pytest.mark.skipif(importlib.util.find_spec("PIL") is None, reason="needs Pillow, which ViMax's environment has")


def big_png(w=1344, h=768, seed=7, alpha=False) -> bytes:
    """A picture that does not compress: noise, as a photograph's detail does not."""
    import io
    import random

    from PIL import Image
    rnd = random.Random(seed)
    mode, n = ("RGBA", 4) if alpha else ("RGB", 3)
    im = Image.frombytes(mode, (w, h), bytes(rnd.getrandbits(8) for _ in range(w * h * n)))
    out = io.BytesIO()
    im.save(out, format="PNG")
    return out.getvalue()


def opened(data: bytes):
    import io

    from PIL import Image
    im = Image.open(io.BytesIO(data))
    im.load()
    return im


def test_a_small_picture_is_handed_over_as_it_was_made():
    small = png(3)
    assert vm.fit_picture(small) is small
    exact = b"x" * vm.PICTURE_MAX_BYTES_DEFAULT
    assert vm.fit_picture(exact) is exact                     # at the limit is not over it


@needs_pillow
def test_a_large_picture_is_handed_over_as_a_jpeg_under_the_limit():
    """Measured 2026-12-06: first-frame candidates of 1.6 MB each, and the request that held two was refused."""
    import io

    from PIL import Image
    smooth = Image.linear_gradient("L").resize((1344, 768)).convert("RGB")     # a picture a JPEG holds at full size
    buf = io.BytesIO()
    smooth.save(buf, format="BMP")
    data = buf.getvalue()
    assert len(data) > 3_000_000
    out = vm.fit_picture(data)
    assert out[:2] == bytes([0xFF, 0xD8]) and len(out) <= vm.PICTURE_MAX_BYTES_DEFAULT
    assert opened(out).size == (1344, 768)                    # the same width and height
    assert vm.fit_picture(data, len(data)) is data            # at the limit is not over it: a picture that would shrink is left
    assert vm.fit_picture(data, len(data) - 1) is not data


@needs_pillow
def test_a_picture_no_quality_fits_is_made_smaller_and_keeps_its_shape():
    data = big_png(1344, 768)
    out = vm.fit_picture(data, 100_000)
    im = opened(out)
    assert len(out) <= 100_000 and im.format == "JPEG"
    assert im.size[0] < 1344 and abs(im.size[0] / im.size[1] - 1344 / 768) < 0.02


@needs_pillow
def test_a_transparent_picture_is_put_on_white():
    import io

    from PIL import Image
    im = Image.new("RGBA", (900, 700), (255, 0, 0, 0))        # red that cannot be seen
    noise = opened(big_png(900, 700, alpha=True))
    im.paste(noise.crop((0, 0, 450, 700)), (0, 0))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    out = opened(vm.fit_picture(buf.getvalue(), 50_000))
    assert out.mode == "RGB"
    r, g, b = out.getpixel((out.size[0] - 5, out.size[1] // 2))
    assert min(r, g, b) > 235                                 # white, not the red under the transparency


@needs_pillow
def test_what_is_not_a_still_picture_is_handed_over_as_it_came(monkeypatch):
    junk = b"not a picture " * 40_000
    assert vm.fit_picture(junk) is junk
    import io

    from PIL import Image
    frames = [Image.new("RGB", (600, 600), (i * 60, 0, 0)) for i in range(3)]
    buf = io.BytesIO()
    frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:])
    moving = buf.getvalue() + b""
    assert vm.fit_picture(moving, 100) is moving


@needs_pillow
def test_the_limit_is_the_operators_and_zero_turns_it_off(monkeypatch):
    data = big_png(400, 300)
    monkeypatch.setenv("HR_VIMAX_PICTURE_MAX_BYTES", "0")
    assert vm.picture_max_bytes() == 0 and vm.fit_picture(data) is data
    monkeypatch.setenv("HR_VIMAX_PICTURE_MAX_BYTES", "50000")
    assert vm.picture_max_bytes() == 50000 and len(vm.fit_picture(data)) <= 50000
    for bad in ("many", "-5", ""):
        monkeypatch.setenv("HR_VIMAX_PICTURE_MAX_BYTES", bad)
        assert vm.picture_max_bytes() == vm.PICTURE_MAX_BYTES_DEFAULT


@needs_pillow
def test_the_picture_vimax_keeps_is_the_fitted_one_and_passes_on_as_the_media_servers_own(tmp_path):
    """The copy ViMax keeps is for its model to look at. A model that draws from it is sent the media id."""
    f, fake, _rows = traced(tmp_path)
    original = big_png(1344, 768)
    fake.picture = original
    kept = run(f.image("a first frame"))
    assert kept != original and len(kept) <= vm.PICTURE_MAX_BYTES_DEFAULT and kept[:2] == bytes([0xFF, 0xD8])
    made = [m for m, d in fake.files.items() if d == original]
    assert len(made) == 1                                     # the media server still has what it made
    frame = saved(tmp_path, "first_frame.png", kept)          # as ViMax writes it
    before = len(fake.files)
    run(f.image("the next frame", [frame]))
    asked = [a for n, a in fake.tools if n == "generate_image"][-1]
    assert asked["from_image"] == made[0]                     # by its id: nothing was uploaded again
    assert not [1 for m, d in fake.files.items() if d == kept]
    assert len(fake.files) == before + 1                      # only the new picture


# ── a picture ViMax saved again is still the media server's ────────────────────────────────────
def saved_again(data: bytes) -> bytes:
    """As ViMax saves the candidate it chose: opened, copied, written as a PNG."""
    import io

    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        copy = im.copy()
    out = io.BytesIO()
    copy.save(out, format="PNG", compress_level=1)          # other bytes than the file it came from
    return out.getvalue()


@needs_pillow
def test_the_frame_vimax_chose_and_saved_again_goes_to_the_clip_as_the_media_servers_own(tmp_path):
    """Measured 2026-12-06: the chosen candidate was saved again as first_frame.png, 1.09 MB beside the
    171 KB it was handed as; the driver uploaded that file and the clip started from the copy."""
    for original in (big_png(1344, 768), big_png(320, 180)):            # one that is fitted, one handed over as made
        f, fake, _rows = traced(tmp_path / str(len(original)))
        fake.picture = original
        kept = run(f.image("a candidate"))
        made = [m for m, d in fake.files.items() if d == original]
        frame = saved_again(kept)
        assert frame != kept and len(made) == 1
        path = saved(tmp_path, f"first_frame_{len(original)}.png", frame)
        before = dict(fake.files)
        run(f.video("shot 0", [path]))
        asked = [a for n, a in fake.tools if n == "generate_video"][-1]
        assert asked["from_image"] == made[0]
        assert frame not in fake.files.values()                           # not uploaded
        assert f.ledger[hashlib.sha256(frame).hexdigest()] == made[0]     # and the file is known by its bytes now
        assert len([m for m in fake.files if m not in before]) == 1       # only the clip is new
        run(f.image("the next frame", [path]))                            # and known by its bytes from then on
        assert [a for n, a in fake.tools if n == "generate_image"][-1]["from_image"] == made[0]


@needs_pillow
def test_a_picture_of_the_persons_own_is_uploaded_once_and_known_when_saved_again(tmp_path):
    f, fake, _rows = traced(tmp_path)
    own = big_png(200, 120, seed=3)
    run(f.image("from mine", [saved(tmp_path, "mine.png", own)]))
    uploaded = [m for m, d in fake.files.items() if d == own]
    assert len(uploaded) == 1
    run(f.image("from mine again", [saved(tmp_path, "mine_again.png", saved_again(own))]))
    assert [a for n, a in fake.tools if n == "generate_image"][-1]["from_image"] == uploaded[0]
    other = big_png(200, 120, seed=4)                                     # another picture is another media
    run(f.image("from another", [saved(tmp_path, "other.png", other)]))
    assert [a for n, a in fake.tools if n == "generate_image"][-1]["from_image"] != uploaded[0]


@needs_pillow
def test_what_a_picture_shows_is_named_the_same_in_any_file_and_not_at_all_for_what_is_no_picture():
    a = big_png(64, 48, seed=1)
    assert vm.picture_key(a) == vm.picture_key(saved_again(a)) and len(vm.picture_key(a)) == 64
    assert vm.picture_key(a) != vm.picture_key(big_png(64, 48, seed=2))
    assert vm.picture_key(a) != vm.picture_key(big_png(48, 64, seed=1))   # the same bytes in another shape
    assert vm.picture_key(b"not a picture") == "" and vm.picture_key(b"") == ""
    assert vm.picture_key(a) != hashlib.sha256(a).hexdigest()


def test_a_file_that_is_no_picture_is_known_by_its_bytes_as_before(tmp_path):
    f, fake, _rows = traced(tmp_path)
    data = png(9)                                                         # eight bytes of a PNG and no picture
    path = saved(tmp_path, "odd.png", data)
    run(f.image("from it", [path]))
    run(f.image("from it again", [path]))
    assert len([m for m, d in fake.files.items() if d == data]) == 1      # uploaded once


# ── sound ─────────────────────────────────────────────────────────────────────────────────────
SOUND = {"default": False, "can_be_set": True}      # what a media server says of a model measured for sound


def knows_sound(fake):
    for row in fake.caps["capabilities"]:
        row["limits"]["sound"] = dict(SOUND)
    return fake


@pytest.mark.parametrize("value,wanted", [("", False), ("0", False), ("no", False), ("off", False), ("2", False),
                                          ("1", True), ("true", True), (" On ", True), ("YES", True)])
def test_sound_is_wanted_only_when_the_setting_says_so(monkeypatch, value, wanted):
    monkeypatch.setenv("VIMAX_SOUND", value)
    assert vm.sound_wanted() is wanted
    monkeypatch.delenv("VIMAX_SOUND")
    assert vm.sound_wanted() is False


def test_a_film_is_silent_unless_sound_is_asked_for_and_says_so_to_a_server_that_takes_the_word(tmp_path):
    """Measured 2026-12-06: told nothing, one video model's clip is silent and another's has sound. So
    the film says which it is to be, and by default that is silent."""
    f, fake = film(tmp_path, knows_sound(Fake()))
    frame = saved(tmp_path, "f.png", png(1))
    run(f.video("shot 0", [frame]))
    run(f.video("an opening with no frame"))
    assert [a["audio"] for a in fake.called("generate_video")] == [False, False]
    assert fake.called("list_capabilities") == [{"seconds": 5.0}, {"seconds": 5.0, "audio": False}]


def test_with_sound_asked_for_every_clip_is_asked_with_it_and_held_against_its_price(tmp_path, monkeypatch):
    monkeypatch.setenv("VIMAX_SOUND", "1")
    notices: list = []
    f, fake = film(tmp_path, knows_sound(Fake()), notices)
    fake.usd_with_sound = 3.0                               # 2.00 a silent clip, 3.00 one with sound
    f.progress("video_clips_start", {"shot_count": 2})
    frame = saved(tmp_path, "f.png", png(1))
    for i in range(2):
        run(f.video(f"shot {i}", [frame]))
    assert [a["audio"] for a in fake.called("generate_video")] == [True, True]
    assert {"seconds": 5.0, "audio": True} in fake.called("list_capabilities") and notices == []
    # nine clips with sound are 27.00 and the session has 25.00: the silent price would have let them start
    g, other = film(tmp_path / "second", knows_sound(Fake()))
    other.usd_with_sound = 3.0
    g.progress("video_clips_start", {"shot_count": 9})
    with pytest.raises(vm.MediaStopped) as e:
        run(g.video("shot 0", [frame]))
    assert "$27.00 at $3.00 a clip" in str(e.value) and other.called("generate_video") == []


@pytest.mark.parametrize("setting", ["", "1"])
def test_a_server_that_does_not_say_sound_is_sent_no_word_about_it(tmp_path, monkeypatch, setting):
    """A media server from before the word refuses a request that carries it, and a model never
    measured for sound is skipped when it is given: so nothing is said, and the film says so once when
    sound was wanted."""
    monkeypatch.setenv("VIMAX_SOUND", setting)
    notices: list = []
    f, fake = film(tmp_path, None, notices)
    frame = saved(tmp_path, "f.png", png(1))
    for i in range(2):
        run(f.video(f"shot {i}", [frame]))
    assert all("audio" not in a for a in fake.called("generate_video"))
    assert fake.called("list_capabilities") == [{"seconds": 5.0}]
    said = [n for n in notices if "Sound was asked for (VIMAX_SOUND)" in n]
    assert len(said) == (1 if setting else 0)


def test_the_word_about_sound_follows_the_model_of_the_clip_being_asked_for(tmp_path):
    """From a first frame the server's model is measured for sound; from text alone it is not."""
    fake = Fake()
    fake.caps["capabilities"][1]["limits"]["sound"] = dict(SOUND)       # image_to_video only
    f, fake = film(tmp_path, fake)
    run(f.video("shot 0", [saved(tmp_path, "f.png", png(1))]))
    run(f.video("an opening with no frame"))
    asked = fake.called("generate_video")
    assert asked[0]["audio"] is False and "audio" not in asked[1]


def test_a_clip_of_another_length_is_priced_at_that_length_and_that_sound(tmp_path, monkeypatch):
    monkeypatch.setenv("VIMAX_SOUND", "1")
    f, fake = film(tmp_path, knows_sound(Fake()))
    for row in fake.caps["capabilities"]:
        row["limits"]["durations_s"] = [6, 10]
    run(f.video("shot 0", [saved(tmp_path, "f.png", png(1))]))
    assert fake.called("list_capabilities") == [{"seconds": 5.0}, {"seconds": 5.0, "audio": True},
                                                {"seconds": 6.0, "audio": True}]
    assert fake.called("generate_video")[0]["seconds"] == 6.0 and fake.called("generate_video")[0]["audio"] is True


# ── a film that has no model for its clips ────────────────────────────────────────────────────
def no_clip_models(fake, *reasons):
    for row in fake.caps["capabilities"]:
        if row["name"] == "image_to_video":
            row.update(available=False, model=None, limits={}, reason=reasons[0],
                       models=[{"model": f"m{i}", "available": False, "reason": r} for i, r in enumerate(reasons)])
    return fake


LINK_ONLY = "m1 fetches its starting picture from a link, and this deployment has no public https address to give it one"


def test_with_no_model_for_the_clips_the_film_stops_before_its_first_picture_is_paid_for(tmp_path):
    f, fake = film(tmp_path, no_clip_models(Fake(), "m0 needs a provider nobody has connected", LINK_ONLY))

    async def portraits():
        return await asyncio.gather(*[f.image(f"portrait {i}") for i in range(4)], return_exceptions=True)
    out = run(portraits())
    assert all(isinstance(o, vm.MediaStopped) for o in out), out
    assert fake.called("generate_image") == [] and fake.called("generate_video") == []
    said = str(out[0])
    assert "The film was not started: no model here can make a clip from a picture." in said
    assert LINK_ONLY in said and "nobody has connected" not in said, "what can be put right is what is said"
    assert said.endswith("No picture or clip was made in this turn."), "the script was written by a model that charges"
    assert "charged" not in said
    assert len(fake.called("list_capabilities")) == 1


def test_with_no_video_provider_at_all_it_says_that_one_is_missing(tmp_path):
    f, fake = film(tmp_path, no_clip_models(Fake(), "m0 needs a provider nobody has connected",
                                            "m1 needs a provider nobody has connected"))
    with pytest.raises(vm.MediaStopped) as e:
        run(f.image("a portrait"))
    assert "No provider that makes video is connected." in str(e.value) and fake.called("generate_image") == []


@pytest.mark.parametrize("answer", ["says nothing", "fails"])
def test_a_server_that_cannot_say_is_taken_to_have_one(tmp_path, answer):
    f, fake = film(tmp_path)
    if answer == "says nothing":
        for row in fake.caps["capabilities"]:
            row.pop("available", None)
    else:
        real = fake._tool
        fake._tool = lambda name, args: (fake._result(error="not now") if name == "list_capabilities" else real(name, args))
    assert run(f.image("a portrait")) and run(f.image("another"))
    assert len(fake.called("generate_image")) == 2


# ── the clips of a film, in one size ─────────────────────────────────────────────────────────
class Clip:
    """What to_size asks of a moviepy clip, and the size that came of it."""

    def __init__(self, size, did=()):
        self.size, self.did = tuple(size), list(did)

    def resized(self, new_size):
        return Clip(new_size, [*self.did, ("resized", tuple(new_size))])

    def cropped(self, x1, y1, width, height):
        assert x1 >= 0 and y1 >= 0 and x1 + width <= self.size[0] and y1 + height <= self.size[1]
        return Clip((width, height), [*self.did, ("cropped", (width, height))])

    def with_background_color(self, size, color, pos):
        assert self.size[0] <= size[0] and self.size[1] <= size[1] and color == (0, 0, 0) and pos == "center"
        return Clip(size, [*self.did, ("on black", tuple(size))])


# what each model gave for one 16:9 picture (2026-12-17)
KLING, WAN, VEO, GROK, SEEDANCE = (1268, 724), (1270, 724), (1280, 720), (720, 416), (854, 480)


@pytest.mark.parametrize("sizes,size", [
    ([GROK, GROK, KLING], GROK), ([GROK, KLING], KLING), ([KLING], KLING), ([WAN, VEO, GROK], VEO),
    ([(721, 405)], (720, 404))])
def test_a_film_has_the_size_most_of_its_clips_have(sizes, size):
    assert vm.film_size(sizes) == size


@pytest.mark.parametrize("a", [KLING, WAN, VEO, GROK, SEEDANCE])
@pytest.mark.parametrize("b", [KLING, WAN, VEO, GROK, SEEDANCE])
def test_a_clip_of_nearly_the_films_shape_fills_it_with_no_bars(a, b):
    out = vm.to_size(Clip(a), *b)
    assert out.size == b and not any(d[0] == "on black" for d in out.did)
    if a == b:
        assert out.did == []


@pytest.mark.parametrize("size", [(720, 1280), (1080, 1080), (1216, 768)])
def test_a_clip_of_another_shape_is_put_whole_on_black_never_stretched(size):
    out = vm.to_size(Clip(size), *VEO)
    assert out.size == VEO and [d[0] for d in out.did] == ["resized", "on black"]
    w, h = out.did[0][1]
    assert abs((w / h) / (size[0] / size[1]) - 1) < 0.01


def test_clips_are_joined_in_one_size_and_clips_of_one_size_are_left_alone():
    got: list = []
    join = vm.in_one_size(lambda clips, *a, **k: got.append((clips, a, k)) or "film")
    same = [Clip(VEO), Clip(VEO)]
    assert join(same, method="chain") == "film" and got[0] == (same, (), {"method": "chain"})
    assert got[0][0][0] is same[0]
    join([Clip(KLING), Clip(GROK), Clip(KLING)])
    assert {c.size for c in got[1][0]} == {KLING}


def test_both_places_where_vimax_joins_clips_are_given_the_one_size_join(monkeypatch):
    import types
    for name in vm.JOINS:
        parent, _, _leaf = name.partition(".")
        if parent not in sys.modules:
            monkeypatch.setitem(sys.modules, parent, types.ModuleType(parent))
        mod = types.ModuleType(name)
        mod.concatenate_videoclips = lambda clips: clips
        monkeypatch.setitem(sys.modules, name, mod)
    vm.join_in_one_size()
    first = [sys.modules[n].concatenate_videoclips for n in vm.JOINS]
    assert all(f.one_size for f in first)
    vm.join_in_one_size()
    assert [sys.modules[n].concatenate_videoclips for n in vm.JOINS] == first, "put in place once"
    del sys.modules[vm.JOINS[1]].concatenate_videoclips
    with pytest.raises(RuntimeError):
        vm.join_in_one_size()


def test_a_film_cut_from_clips_of_two_sizes_shows_each_clip_as_it_is(tmp_path):
    """moviepy itself: a red clip of one size, then a blue one of another. Joined as they come, the second is noise."""
    mp = pytest.importorskip("moviepy", reason="moviepy is installed in ViMax's venv, not here")
    paths = []
    for i, (size, color) in enumerate((((320, 180), (220, 20, 20)), ((200, 116), (20, 20, 220)), ((320, 180), (220, 20, 20)))):
        paths.append(str(tmp_path / f"{i}.mp4"))
        mp.ColorClip(size, color=color, duration=0.5).write_videofile(paths[-1], fps=24, logger=None)
    clips = [mp.VideoFileClip(p) for p in paths]
    out = str(tmp_path / "film.mp4")
    vm.in_one_size(mp.concatenate_videoclips)(clips).write_videofile(out, logger=None)
    with mp.VideoFileClip(out) as made:
        assert tuple(made.size) == (320, 180) and abs(made.duration - 1.5) < 0.1
        for at, blue in ((0.25, False), (0.75, True), (1.25, False)):
            frame = made.get_frame(at)
            for y, x in ((4, 4), (90, 160), (175, 315)):
                r, _g, b = (int(v) for v in frame[y][x])
                assert (b > 150 and r < 80) if blue else (r > 150 and b < 80), (at, y, x, r, b)
