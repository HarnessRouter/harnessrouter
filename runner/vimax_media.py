"""ViMax's pictures and clips, made by the gateway's media server.

ViMax builds two generators inside its render tool, from two module functions, and calls them with
a prompt and the paths of the pictures to work from. This module is those two generators. They hold
no provider key and call no provider: every picture and clip is a tool call on the media server the
harness has connected (generate_image, generate_video, check_jobs), on the turn's own credential, so
it is metered, capped and routed there like any other agent's.

What the media server works in is ids, and what ViMax works in is files. Three things join them:

  The bytes behind an id are fetched from the server's file route and handed to ViMax, which saves
  them where its pipeline expects them.

  A picture ViMax names as a reference is found by its content. Every picture this module fetched
  or uploaded is written down by its sha256 with its media id (a small file in the session's own
  folder, so a later turn finds it too); a picture that is not there, such as a frame ViMax cut out
  of a clip, is uploaded first.

  One call at a time. The media server counts what overlapping calls of one session buy together
  and refuses beyond that count, and ViMax starts many at once, so every tool call here waits its
  turn. A clip still renders while the next is submitted: the wait is for the call, not the render.

When the session's media budget is reached, the film stops: the first refusal is remembered and
every later request is refused here, with no call made. Before the first clip, the storyboard's
shot count is held against what the session has left, and a film that cannot be finished is not
started.

An operator can also cap how many clips one turn may start (HR_VIMAX_MAX_CLIPS, no cap when it is
unset): a clip is the expensive thing, its count is the model's choice when it writes the storyboard,
and the session budget is held against measured prices only. At the cap the film stops the same way.

Left out, and said in the turn when it happens: a clip is started from its first frame only (the
media server takes one picture for a clip), and a still takes at most six reference pictures.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import pathlib
import re
import time
import urllib.error
import urllib.parse
import urllib.request

MAX_REFERENCES = 6                      # generate_image's from_images takes this many
BUDGET_MARK = "limit for one session"   # the media server's own words when the session budget is reached
CLIP_SECONDS = 5.0
ASPECT = "16:9"                         # ViMax draws its frames in this shape
IMAGE_WAIT_S = 300.0
VIDEO_WAIT_S = 900.0
IMAGE_POLL_S = 3.0
VIDEO_POLL_S = 10.0
_SIZE_RE = re.compile(r"[0-9]{3,5}x[0-9]{3,5}")
_MEDIA_PATH = "/mcp/media"
PLATFORM = "media"                      # what the gateway writes on the entry of the media server it hosts
_FILE_TAIL = re.compile(r"/files(/med_[0-9a-f]{16})?")


class MediaStopped(RuntimeError):
    """The film was stopped: nothing more is asked of the media server in this turn."""


def is_media_server(s) -> bool:
    """Whether one entry of a harness's MCP servers is the gateway's media server. The gateway says so
    on the entry (`platform: "media"`), which is the only thing left to go by once the runner has
    given the server a relay address; an entry as the gateway sent it also says so by its address."""
    if not isinstance(s, dict):
        return False
    if str(s.get("platform") or "") == PLATFORM:
        return True
    url = str(s.get("url") or "").strip()
    try:
        return bool(url) and urllib.parse.urlsplit(url).path.rstrip("/").endswith(_MEDIA_PATH)
    except ValueError:
        return False


def file_route(tail: str, method: str) -> str:
    """For the runner's MCP relay: what follows the media server's own address for a request to one of
    its two file routes, "" for anything else. `tail` is what the session asked for after its relay
    address (`/files` or `/files/med_…`).

    The relay passes a session's MCP calls and nothing else of a server. These two routes are the
    exception, for the media server only, and only in the two forms the server itself has: a GET of
    one media id, and a POST of one file."""
    m = _FILE_TAIL.fullmatch(tail or "")
    if not m:
        return ""
    if m.group(1):
        return tail if method == "GET" else ""
    return tail if method == "POST" else ""


def find_server(mcp_servers: list | None) -> dict | None:
    """The gateway's media server among a harness's MCP servers, as {"url", "headers"}. None when the
    harness has none, or has it switched off."""
    for s in mcp_servers or []:
        if not is_media_server(s) or s.get("enabled", True) is False:
            continue
        url = str(s.get("url") or "").strip()
        if not url:
            continue
        headers: dict[str, str] = {}
        auth = s.get("auth")
        if auth:
            headers["Authorization"] = auth if str(auth).lower().startswith("bearer ") else f"Bearer {auth}"
        headers.update({str(k): str(v) for k, v in (s.get("headers") or {}).items() if k and v is not None})
        return {"url": url.rstrip("/"), "headers": headers}
    return None


def _send(method: str, url: str, headers: dict, body: bytes | None, timeout: float) -> tuple[int, dict, bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, e.read()


class MediaServer:
    """The three things asked of the media server. `send` is the one place a request leaves from,
    injectable for tests: (method, url, headers, body, timeout) -> (status, headers, body)."""

    def __init__(self, url: str, headers: dict, send=_send):
        self.url, self.headers, self._send = url, dict(headers), send

    def _request(self, method: str, url: str, headers: dict, body: bytes | None, timeout: float):
        """One request, asked again when the server says to come back (429), at most twice."""
        for _ in range(3):
            status, got, data = self._send(method, url, {**self.headers, **headers}, body, timeout)
            if status != 429:
                break
            try:
                wait = min(max(float(got.get("retry-after") or 5), 1.0), 65.0)
            except ValueError:
                wait = 5.0
            time.sleep(wait)
        return status, got, data

    def tool(self, name: str, args: dict, timeout: float = 320.0) -> dict:
        """One tool call -> what it answered, as an object. A refusal raises with the server's sentence."""
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": name, "arguments": args}}).encode()
        status, _h, data = self._request("POST", self.url, {"content-type": "application/json"}, body, timeout)
        try:
            doc = json.loads(data or b"{}")
        except ValueError:
            doc = {}
        result = doc.get("result") if isinstance(doc, dict) else None
        if status != 200 or not isinstance(result, dict):
            raise RuntimeError(f"The media server did not answer {name} (HTTP {status}).")
        parts = result.get("content") or []
        text = str(parts[0].get("text") or "") if parts and isinstance(parts[0], dict) else ""
        if result.get("isError"):
            raise RuntimeError(text or f"The media server refused {name}.")
        try:
            out = json.loads(text)
        except ValueError:
            out = None
        if not isinstance(out, dict):
            raise RuntimeError(f"The media server answered {name} with something this cannot read.")
        return out

    def fetch(self, media_id: str) -> bytes:
        status, _h, data = self._request("GET", f"{self.url}/files/{media_id}", {}, None, 300.0)
        if status != 200 or not data:
            raise RuntimeError(f"The file behind {media_id} could not be fetched from the media server (HTTP {status}).")
        return data

    def upload(self, data: bytes) -> str:
        status, _h, body = self._request("POST", f"{self.url}/files",
                                         {"content-type": "application/octet-stream"}, data, 300.0)
        try:
            doc = json.loads(body or b"{}")
        except ValueError:
            doc = {}
        med = str(doc.get("media_id") or "") if isinstance(doc, dict) else ""
        if status != 200 or not med:
            said = ((doc.get("error") or {}).get("message") if isinstance(doc, dict) and isinstance(doc.get("error"), dict)
                    else "") or f"HTTP {status}"
            raise RuntimeError(f"A reference picture could not be given to the media server: {said}")
        return med


def clip_seconds(limits: dict, wanted: float = CLIP_SECONDS) -> float:
    """The length to ask for, from what the model that would run says it renders: the shortest it
    offers that is at least `wanted`, else its longest; inside its range when it gives one."""
    allowed = sorted(float(a) for a in (limits.get("durations_s") or []) if isinstance(a, (int, float)))
    if allowed:
        return next((a for a in allowed if a >= wanted), allowed[-1])
    lo, hi = limits.get("duration_min_s"), limits.get("duration_max_s")
    secs = wanted
    if isinstance(lo, (int, float)):
        secs = max(secs, float(lo))
    if isinstance(hi, (int, float)):
        secs = min(secs, float(hi))
    return secs


class Film:
    """One turn's dealings with the media server: the ledger of what is already there, the one-at-a-time
    rule, and the stop."""

    def __init__(self, server: MediaServer, ledger_path: pathlib.Path, notice=None, sleep=asyncio.sleep):
        self.server, self.ledger_path = server, pathlib.Path(ledger_path)
        self.notice = notice or (lambda text: None)
        self.sleep = sleep
        self.stopped = ""               # why, once the film was stopped
        self.shots: int | None = None   # clips still to render, as ViMax's pipeline counted them
        self.made = {"images": 0, "clips": 0}
        self.started_clips = 0          # clips asked of the media server in this turn, landed or not
        self.max_clips = max_clips()
        self._said: set[str] = set()
        self._caps: dict | None = None
        self._checked = False
        self._check_lock: asyncio.Lock | None = None
        self._lock: asyncio.Lock | None = None
        # A clip that was let through the operator's cap is still asked for after the cap stops the
        # film: it was counted as one of the clips the turn may start. Not so after the budget.
        self._capped_only = False
        self.ledger: dict[str, str] = {}
        try:
            raw = json.loads(self.ledger_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self.ledger = {str(k): str(v) for k, v in raw.items()
                               if re.fullmatch(r"[0-9a-f]{64}", str(k)) and re.fullmatch(r"med_[0-9a-f]{16}", str(v))}
        except (OSError, ValueError):
            pass

    # ── what ViMax's pipeline said about the film ──
    def progress(self, stage: str, metadata: dict) -> None:
        """ViMax's own progress, read for two things: how many clips the storyboard has, and which of
        them are already on disk from an earlier turn."""
        if stage == "video_clips_start":
            try:
                self.shots = max(0, int(metadata.get("shot_count")))
            except (TypeError, ValueError):
                self.shots = None
        elif stage == "video_clip_exists" and self.shots:
            self.shots -= 1

    def _say(self, text: str) -> None:
        if text not in self._said:
            self._said.add(text)
            self.notice(text)

    def _remember(self, data: bytes, media_id: str) -> None:
        self.ledger[hashlib.sha256(data).hexdigest()] = media_id
        try:
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.ledger_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.ledger), encoding="utf-8")
            os.replace(tmp, self.ledger_path)
        except OSError:
            pass                        # the next turn uploads the picture again; nothing is lost

    async def _call(self, name: str, args: dict, after_stop: bool = False, admitted: bool = False) -> dict:
        """One tool call, after the one before it has answered. A budget refusal stops the film.
        `after_stop` is for asking after a job that was already started: what was paid for is still
        collected once the film has stopped. `admitted` is a clip the operator's cap counted in: it is
        still asked for when the cap, and nothing else, has stopped the film since. Looked at when the
        call's turn comes, not when it joined the queue."""
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self.stopped and not (after_stop or (admitted and self._capped_only)):
                raise MediaStopped(f"Not sent. {self.stopped}")
            try:
                return await asyncio.to_thread(self.server.tool, name, args)
            except RuntimeError as e:
                if BUDGET_MARK in str(e):
                    self._capped_only = False
                    self.stopped = (f"The session's media budget was reached, so the film was stopped: {e} "
                                    f"Made in this turn before that: {self.made['images']} pictures and "
                                    f"{self.made['clips']} clips, which are kept.")
                    raise MediaStopped(self.stopped) from None
                raise

    async def _capabilities(self) -> dict:
        if self._caps is None:
            self._caps = await self._call("list_capabilities", {})
        return self._caps

    async def _media_id(self, path: str) -> str:
        data = await asyncio.to_thread(pathlib.Path(path).read_bytes)
        known = self.ledger.get(hashlib.sha256(data).hexdigest())
        if known:
            return known
        if self.stopped:
            raise MediaStopped(f"Not sent. {self.stopped}")
        med = await asyncio.to_thread(self.server.upload, data)
        self._remember(data, med)
        return med

    async def _wait(self, job: dict, every: float, limit: float, what: str, progress=None) -> str:
        """The media id of a job, asked for until it lands."""
        if job.get("media_id"):
            return str(job["media_id"])
        jid = str(job.get("job_id") or "")
        if not jid:
            raise RuntimeError(f"The media server started no job for {what}.")
        waited = 0.0
        while waited < limit:
            await self.sleep(every)
            waited += every
            rows = (await self._call("check_jobs", {"job_ids": [jid]}, after_stop=True)).get("jobs") or []
            row = rows[0] if rows and isinstance(rows[0], dict) else {}
            status = str(row.get("status") or "")
            if progress is not None:
                progress("video_status", f"The media server reports the clip as {status or 'unknown'}",
                         {"job_id": jid, "status": status})
            if status == "succeeded" and row.get("media_id"):
                return str(row["media_id"])
            if status == "failed":
                raise RuntimeError(f"The media server could not make {what}: {row.get('error') or 'the render failed'}")
        raise RuntimeError(f"{what.capitalize()} was not ready after {int(limit)} s (job {jid}); it may still land.")

    # ── a still ──
    async def image(self, prompt: str, reference_image_paths: list | None = None, size: str | None = None) -> bytes:
        refs = [str(p) for p in (reference_image_paths or []) if p]
        if len(refs) > MAX_REFERENCES:
            raise RuntimeError(f"ViMax chose {len(refs)} reference pictures for this still and the media server "
                               f"takes {MAX_REFERENCES}. It was not made with fewer.")
        args: dict = {"prompt": str(prompt or "")}
        if size and _SIZE_RE.fullmatch(str(size)):
            args["size"] = str(size)
        ids = [await self._media_id(p) for p in refs]
        if len(ids) == 1:
            args["from_image"] = ids[0]
        elif ids:
            args["from_images"] = ids
        job = await self._call("generate_image", args)
        med = await self._wait(job, IMAGE_POLL_S, IMAGE_WAIT_S, "this still")
        data = await asyncio.to_thread(self.server.fetch, med)
        self._remember(data, med)
        self.made["images"] += 1
        return data

    # ── a clip ──
    async def _can_finish(self) -> None:
        """Before the first clip: the storyboard's clips against what the session has left. Checked once,
        and only when both the price of a clip and the session's limit are known."""
        # ViMax starts its clips together. Every one of them waits here for the one answer, so none is
        # asked of the media server while the film is still being held against the budget.
        if self._check_lock is None:
            self._check_lock = asyncio.Lock()
        async with self._check_lock:
            if self._checked:
                return
            await self._hold_against_budget()
            self._checked = True

    async def _hold_against_budget(self) -> None:
        # ViMax hands its progress on every tenth of a second, and it counts its clips in the moment
        # before it starts them: long enough for that count to have arrived before it is read.
        await self.sleep(0.3)
        caps = await self._capabilities()
        row = next((c for c in caps.get("capabilities") or []
                    if isinstance(c, dict) and c.get("name") == "image_to_video"), {})
        unit, session = row.get("estimated_usd_per_unit"), caps.get("session")
        if not self.shots or not isinstance(unit, (int, float)) or unit <= 0 or not isinstance(session, dict):
            return
        try:
            budget, spent = float(session["budget_usd"]), float(session["spent_usd"])
        except (KeyError, TypeError, ValueError):
            return
        left, need = max(0.0, budget - spent), self.shots * float(unit)
        if need > left:
            fit = int(left // float(unit))
            self.stopped = (f"The film was not started. Its storyboard has {self.shots} clips still to render, about "
                            f"${need:.2f} at ${float(unit):.2f} a clip, and this session has ${left:.2f} of its "
                            f"${budget:.2f} media budget left, which covers {fit}. No clip was rendered. "
                            f"A storyboard of {fit} clips or fewer would fit.")
            self._checked = True
            raise MediaStopped(self.stopped)

    async def video(self, prompt: str, reference_image_paths: list | None = None, progress=None) -> bytes:
        refs = [str(p) for p in (reference_image_paths or []) if p]
        if self.stopped:
            raise MediaStopped(f"Not sent. {self.stopped}")
        await self._can_finish()
        caps = await self._capabilities()
        cap = "image_to_video" if refs else "text_to_video"
        row = next((c for c in caps.get("capabilities") or [] if isinstance(c, dict) and c.get("name") == cap), {})
        limits = row.get("limits") if isinstance(row.get("limits"), dict) else {}
        args: dict = {"prompt": str(prompt or ""), "seconds": clip_seconds(limits)}
        # A shape is asked for only of a model that says it can be told one. The media server refuses a
        # shape nothing it has can honour rather than return another, and the models that start a clip
        # from a picture take the picture's shape and no word about it (hr-verify run
        # 2026-12-02-vimax-film-2: every clip was refused with "No model is available for image_to_video").
        if ASPECT in [str(a) for a in (limits.get("aspects") or [])]:
            args["aspect"] = ASPECT
        if refs:
            args["from_image"] = await self._media_id(refs[0])
        if len(refs) > 1:
            self._say("Clips are started from their first frame only: the media server takes one picture for a "
                      "clip, so the last frame ViMax drew for a shot is not sent.")
        # counted where it is asked for, with nothing awaited between the look and the count, so clips
        # ViMax starts together cannot each see room for one more
        if self.max_clips is not None and self.started_clips >= self.max_clips:
            if not self.stopped:
                self._capped_only = True
                self.stopped = (f"This instance lets one turn start {self.max_clips} clip{'' if self.max_clips == 1 else 's'} "
                                f"(HR_VIMAX_MAX_CLIPS), and the film needs more, so it was stopped. The "
                                f"{self.max_clips} already started are collected and kept.")
            raise MediaStopped(self.stopped)
        self.started_clips += 1
        if progress is not None:
            progress("video_create", "Asking the media server for the clip", {"seconds": args["seconds"]})
        job = await self._call("generate_video", args, admitted=True)
        med = await self._wait(job, VIDEO_POLL_S, _video_wait(), "this clip", progress)
        data = await asyncio.to_thread(self.server.fetch, med)
        self.made["clips"] += 1
        return data


def max_clips() -> int | None:
    """The operator's cap on the clips one turn may start, or None for no cap. A value that is not a
    whole number of zero or more is no cap, said nowhere: a typo must not stop every film."""
    raw = (os.environ.get("HR_VIMAX_MAX_CLIPS") or "").strip()
    return int(raw) if raw.isdigit() else None


def _video_wait() -> float:
    try:
        return max(30.0, float(os.environ.get("VIMAX_VIDEO_QUERY_TIMEOUT_SECONDS") or VIDEO_WAIT_S))
    except ValueError:
        return VIDEO_WAIT_S


def connect(adapters, film: Film, image_output, video_output) -> None:
    """Replace the two functions ViMax's render tool builds its generators from with ones that return
    these. `image_output` and `video_output` are ViMax's own result classes."""

    class ImageGenerator:
        model = "media-server"          # ViMax writes the generator's model into what it caches a still by

        async def generate_single_image(self, prompt: str = "", reference_image_paths: list | None = None, **kwargs):
            data = await film.image(prompt, reference_image_paths, kwargs.get("size"))
            return image_output(fmt="b64", ext="png", data=base64.b64encode(data).decode())

    class VideoGenerator:
        model = "media-server"

        async def generate_single_video(self, prompt: str = "", reference_image_paths: list | None = None, **kwargs):
            data = await film.video(prompt, reference_image_paths, kwargs.get("progress"))
            return video_output(fmt="bytes", ext="mp4", data=data)

    for name, made in (("_build_image_generator", ImageGenerator), ("_build_video_generator", VideoGenerator)):
        if not callable(getattr(adapters, name, None)):
            raise RuntimeError(f"ViMax's adapter module has no {name}: this driver was written for another version")
        setattr(adapters, name, lambda made=made: made())
