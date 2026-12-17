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
started. ViMax renders a film of several scenes one scene after another and counts each scene's
shots as it reaches it, so each scene is held against what is left when its turn comes.

ViMax also renders video that is not a clip of the film: where one camera follows another's shot it
makes a transition video and cuts a frame out of it to draw from. It is asked of the media server
like a clip and paid for like one, so the operator's cap counts it, and it is counted apart from the
clips in what the turn says it made. The storyboard's count does not include it: how many a film
needs is known only as its cameras are worked through.

An operator can also cap how many clips one turn may start (HR_VIMAX_MAX_CLIPS, no cap when it is
unset): a clip is the expensive thing, its count is the model's choice when it writes the storyboard,
and the session budget is held against measured prices only. At the cap the film stops the same way.

A render is one tool call of ViMax's loop and takes minutes, so every picture and clip asked of the
media server is shown in the turn as a tool call of its own, named as the media server's tool is
named for any other base (`mcp__media__generate_image`, `mcp__media__generate_video`): opened when
the request is sent, closed with what the server answered when the file has landed or with the
sentence it failed with. Asking after a job is not shown. When the turn ends it says how many it
asked for and what the media server estimated for them.

Left out, and said in the turn when it happens: a clip is started from its first frame only (the
media server takes one picture for a clip), and a still takes at most six reference pictures.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import math
import os
import pathlib
import re
import time
import urllib.error
import urllib.parse
import urllib.request

MAX_REFERENCES = 6                      # generate_image's from_images takes this many
# The media server's refusal when no image_to_image model can take this many references right now: the two
# that take several are both standing down after a failure (the gateway quarantines a model that billed and
# returned nothing, for HR_MEDIA_QUARANTINE_S), and every other candidate takes one. Its own words
# (gateway/media_plane.py refusal() and can_serve()); a reworded refusal fails test_vimax_media, not a film.
NO_MODEL_MARK = "No model is available for image_to_image right now"
NOT_CHARGED_MARK = "Nothing was generated and nothing was charged"
_TAKES_ONE = re.compile(r"takes 1 input image and (\d+) were sent")
FIRST_REFERENCE_ONLY = ("A picture was drawn from its first reference only: no model that takes several references "
                        "was available just then, so what the other references carried may look different in it.")


def one_reference_would_do(error: str, sent: int) -> bool:
    """Whether a refusal of a picture asked with `sent` references is the one a single reference gets past:
    nothing ran and nothing was charged, and a candidate was skipped only for taking one input image where
    `sent` were sent. Measured 2026-12-15 (0.46.0 film matrix): with gemini-2.5-flash-image and
    gemini-3.1-flash-lite-image standing down for 30 minutes, every frame of every film on the instance that
    named three references was refused, and the films stopped there."""
    said = " ".join(str(error).split())
    return (sent > 1 and NO_MODEL_MARK in said and NOT_CHARGED_MARK in said
            and any(int(n) == sent for n in _TAKES_ONE.findall(said)))
BUDGET_MARK = "limit for one session"   # the media server's own words when the session budget is reached
CLIP_SECONDS = 5.0
ASPECT = "16:9"                         # ViMax draws its frames in this shape
SHOWN_AS = "mcp__media__"               # how the runner names the media server's tools in any base's trace
TRANSITION = "transition_video"         # ViMax's own word, in a call's scope, for video that is not a clip of the film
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


def scope_of(progress) -> dict:
    """What ViMax's pipeline says a call is for. It hands a generator a progress function it has
    scoped (`_scoped_progress(progress, scene_idx=…, shot_idx=…, artifact=…)`), one scope wrapped in
    another, and the scope is the only place the call's scene and kind are written. Read here, at the
    call, because the same facts arrive as progress events only a tenth of a second later. {} for
    anything that is not such a function; the nearest scope wins where two name one thing."""
    out: dict = {}
    fn = progress
    for _ in range(8):
        code, cells = getattr(fn, "__code__", None), getattr(fn, "__closure__", None)
        if code is None or not cells:
            break
        held = dict(zip(code.co_freevars, cells))
        try:
            scope = held["scope"].cell_contents if "scope" in held else None
            fn = held["progress"].cell_contents if "progress" in held else None
        except ValueError:              # an empty cell
            break
        if isinstance(scope, dict):
            for k, v in scope.items():
                out.setdefault(str(k), v)
    return out


def no_clip_model(row: dict) -> str:
    """Why no model can make a clip, from the media server's own answer: one sentence for each reason."""
    said = [str(m.get("reason") or "") for m in row.get("models") or [] if isinstance(m, dict)]
    said = [s for s in said if s] or [str(row.get("reason") or "")]
    unconnected = [s for s in said if "nobody has connected" in s]
    if unconnected and len(unconnected) == len(said):
        return "No provider that makes video is connected. "
    said = list(dict.fromkeys(s.rstrip(".") for s in said if s and s not in unconnected))
    return f"What each one that is connected answered: {'; '.join(said[:4])}. " if said else ""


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


class Row:
    """One request to the media server as the turn shows it: a tool call, opened when the request is
    sent and closed once, with what came of it."""

    def __init__(self, film: "Film", tool: str, shown: dict):
        self.film, self.tool, self.shown, self.id = film, tool, shown, ""

    def open(self) -> None:
        film = self.film
        film._rows += 1
        self.id = f"media_{film._rows}"
        film.open_rows.append(self.id)
        film.trace({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": self.id, "name": SHOWN_AS + self.tool, "input": self.shown}]}})

    def close(self, said, failed: bool = False) -> None:
        if not self.id or self.id not in self.film.open_rows:
            return                      # never sent, or already closed
        self.film.open_rows.remove(self.id)
        text = said if isinstance(said, str) else json.dumps(said, ensure_ascii=False)
        self.film.trace({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": self.id, "is_error": failed, "content": text}]}})


class Film:
    """One turn's dealings with the media server: the ledger of what is already there, the one-at-a-time
    rule, the stop, and what the turn shows of it."""

    def __init__(self, server: MediaServer, ledger_path: pathlib.Path, notice=None, sleep=asyncio.sleep, trace=None):
        self.server, self.ledger_path = server, pathlib.Path(ledger_path)
        self.notice = notice or (lambda text: None)
        self.trace = trace or (lambda event: None)
        self._rows = 0
        self.open_rows: list[str] = []  # requests shown as sent and not yet as answered
        self.asked = {"generate_image": 0, "generate_video": 0}    # requests the media server took
        self.failed = {"generate_image": 0, "generate_video": 0}   # requests it answered with an error
        self.first_error = ""           # the words of the first of them, for the turn's account
        self.estimate = 0.0             # what it said they would cost, where it said
        self.unpriced = 0               # those it gave no estimate for
        self.sleep = sleep
        self.stopped = ""               # why, once the film was stopped
        self.shots: int | None = None   # clips still to render, as ViMax's pipeline counted them
        self.made = {"images": 0, "clips": 0, "transitions": 0}
        self.started_clips = 0          # clips asked of the media server in this turn, landed or not
        self.max_clips = max_clips()
        self.sound = sound_wanted()     # whether the film's clips are to have sound (VIMAX_SOUND)
        self._said: set[str] = set()
        self._caps: dict[tuple, dict] = {}
        self._clip_model_checked = False    # whether a model for the clips was looked for, before the first picture
        self._checked = False
        self._checked_scene = None      # the scene the budget was last held against (None: a film of one)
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

    def _remember(self, data: bytes, media_id: str, shown: str = "") -> None:
        """`data` is the media `media_id`, and so is any file that shows the picture `shown` names."""
        self.ledger[hashlib.sha256(data).hexdigest()] = media_id
        if shown:
            self.ledger[shown] = media_id
        try:
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.ledger_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.ledger), encoding="utf-8")
            os.replace(tmp, self.ledger_path)
        except OSError:
            pass                        # the next turn uploads the picture again; nothing is lost

    async def _call(self, name: str, args: dict, after_stop: bool = False, admitted: bool = False,
                    row: Row | None = None) -> dict:
        """One tool call, after the one before it has answered. A budget refusal stops the film. `row`
        is opened when the call's turn has come and it is sent, never for one that is not sent.
        `after_stop` is for asking after a job that was already started: what was paid for is still
        collected once the film has stopped. `admitted` is a clip the operator's cap counted in: it is
        still asked for when the cap, and nothing else, has stopped the film since. Looked at when the
        call's turn comes, not when it joined the queue."""
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self.stopped and not (after_stop or (admitted and self._capped_only)):
                raise MediaStopped(f"Not sent. {self.stopped}")
            if row is not None:
                row.open()
            try:
                out = await asyncio.to_thread(self.server.tool, name, args)
                if name in self.asked:
                    self.asked[name] += 1
                    usd = out.get("estimated_usd")
                    if isinstance(usd, (int, float)) and not isinstance(usd, bool):
                        self.estimate += float(usd)
                    else:
                        self.unpriced += 1
                return out
            except RuntimeError as e:
                if name in self.failed:
                    self.failed[name] += 1          # sent, and answered with a refusal or a failure
                    if BUDGET_MARK not in str(e):   # the budget's stop is said in its own words, once
                        self.first_error = self.first_error or " ".join(str(e).split())
                if BUDGET_MARK in str(e):
                    self._capped_only = False
                    self.stopped = (f"The session's media budget was reached, so the film was stopped: {e} "
                                    f"Made in this turn before that: {self.made_words()}, which are kept.")
                    raise MediaStopped(self.stopped) from None
                raise

    def made_words(self) -> str:
        said = f"{self.made['images']} pictures and {self.made['clips']} clips"
        n = self.made["transitions"]
        return said + (f", and {n} transition video{'' if n == 1 else 's'} ViMax drew a frame from" if n else "")

    async def _capabilities(self, seconds: float = CLIP_SECONDS, audio: bool | None = None) -> dict:
        """What the media server can make, asked about a clip of `seconds`: the model it names, that
        model's limits and the price are all for that length (a video is priced by its length, and
        asked about no length the server answers for one of its own choosing). With `audio`, for a clip
        with sound or without: the model and the price can be other ones."""
        key = (seconds, audio)
        if key not in self._caps:
            self._caps[key] = await self._call("list_capabilities", {
                "seconds": seconds, **({} if audio is None else {"audio": audio})})
        return self._caps[key]

    async def _clip_offer(self, cap: str) -> tuple[dict, dict, float, bool | None]:
        """(what the server said, the capability's row, the length to ask for, what to say about sound).
        Asked again at that length when it is not the one first asked about, so the price is the price
        of this clip.

        Sound is said (true or false, as the film is to be) only to a media server whose model for the
        clip says what its clip has by itself (`limits.sound`): that is a server that takes the word and
        a model measured for it. The models differ, one silent and one with sound when told nothing, so
        the film says which it is to be wherever it can. To any other server nothing is said, as before:
        one that does not know the word refuses a request that carries it."""
        def row_of(caps: dict) -> tuple[dict, dict]:
            row = next((c for c in caps.get("capabilities") or [] if isinstance(c, dict) and c.get("name") == cap), {})
            return row, row.get("limits") if isinstance(row.get("limits"), dict) else {}

        caps = await self._capabilities()
        audio = self.sound if isinstance(row_of(caps)[1].get("sound"), dict) else None
        if audio is None and self.sound:
            self._say("Sound was asked for (VIMAX_SOUND), and the media server's model for a clip is not one "
                      "measured for sound. The clips are asked for with no word about sound and may have none.")
        if audio is not None:
            caps = await self._capabilities(CLIP_SECONDS, audio)
        for _ in range(2):
            row, limits = row_of(caps)
            secs = clip_seconds(limits)
            if self._caps.get((secs, audio)) is caps:
                break
            caps = await self._capabilities(secs, audio)
        return caps, row, secs, audio

    async def _media_id(self, path: str) -> str:
        data = await asyncio.to_thread(pathlib.Path(path).read_bytes)
        known = self.ledger.get(hashlib.sha256(data).hexdigest())
        if known:
            return known
        # Not a file the driver handed over or uploaded. It may still be a picture it handed over, saved
        # again by ViMax: then it is the media server's own that is passed on, and nothing is uploaded.
        shown = await asyncio.to_thread(picture_key, data)
        known = self.ledger.get(shown) if shown else None
        if known:
            self._remember(data, known)
            return known
        if self.stopped:
            raise MediaStopped(f"Not sent. {self.stopped}")
        med = await asyncio.to_thread(self.server.upload, data)
        self._remember(data, med, shown)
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

    async def _has_a_clip_model(self) -> None:
        """Before a turn's first picture: whether any model here can make a clip from one. A film is its
        clips, and one that had none to make them paid for every picture first and then stopped at the
        first clip (measured 2026-12-17: 11 pictures, then "No model is available for image_to_video").
        A server that says nothing of it, or cannot be asked now, is taken to have one."""
        if self._check_lock is None:
            self._check_lock = asyncio.Lock()
        async with self._check_lock:
            if self.stopped:
                raise MediaStopped(f"Not sent. {self.stopped}")
            if self._clip_model_checked:
                return
            try:
                _caps, row, _secs, audio = await self._clip_offer("image_to_video")
            except MediaStopped:
                raise
            except Exception:  # noqa: BLE001 — the picture is asked for, and says what is wrong if it is
                self._clip_model_checked = True
                return
            self._clip_model_checked = True
            if row.get("available") is False:
                why = no_clip_model(row)
                self.stopped = (f"The film was not started: no model here can make a clip from a picture"
                                f"{' with sound' if audio else ''}. {why}Nothing was generated and nothing was charged.")
                raise MediaStopped(self.stopped)

    # ── a still ──
    async def image(self, prompt: str, reference_image_paths: list | None = None, size: str | None = None) -> bytes:
        refs = [str(p) for p in (reference_image_paths or []) if p]
        if len(refs) > MAX_REFERENCES:
            raise RuntimeError(f"ViMax chose {len(refs)} reference pictures for this still and the media server "
                               f"takes {MAX_REFERENCES}. It was not made with fewer.")
        await self._has_a_clip_model()
        args: dict = {"prompt": str(prompt or "")}
        if size and _SIZE_RE.fullmatch(str(size)):
            args["size"] = str(size)
        ids = [await self._media_id(p) for p in refs]
        if len(ids) == 1:
            args["from_image"] = ids[0]
        elif ids:
            args["from_images"] = ids
        tries = [args]
        for n, asked in enumerate(tries):
            row = Row(self, "generate_image", dict(asked))
            try:
                job = await self._call("generate_image", asked, row=row)
                med = await self._wait(job, IMAGE_POLL_S, IMAGE_WAIT_S, "this still")
                data = await asyncio.to_thread(self.server.fetch, med)
            except Exception as e:  # noqa: BLE001 — said on the row, and raised as it was
                row.close(str(e), failed=True)
                # Asked ONCE more with the first reference alone (ViMax's own first: its reference selector
                # ranks them), only when the refusal says nothing ran and a single-input model would have taken
                # it. Any other failure (a render that billed, the budget, another refusal) is raised as it was.
                if n == 0 and not isinstance(e, MediaStopped) and one_reference_would_do(str(e), len(ids)):
                    tries.append({**{k: v for k, v in asked.items() if k != "from_images"}, "from_image": ids[0]})
                    self._say(FIRST_REFERENCE_ONLY)
                    continue
                raise
            row.close({**job, "status": "succeeded", "media_id": med})
            break
        # What ViMax keeps is the fitted picture, and it is that file's hash the ledger knows the media
        # by: passed on as a reference or a first frame, it is the media server's own that is used.
        data = await asyncio.to_thread(fit_picture, data)
        self._remember(data, med, await asyncio.to_thread(picture_key, data))
        self.made["images"] += 1
        return data

    # ── a clip ──
    async def _can_finish(self, scene=None) -> None:
        """Before a scene's first video: its storyboard's clips against what the session has left. Checked
        once for a scene, and only when both the price of a clip and the session's limit are known."""
        # ViMax starts its clips together. Every one of them waits here for the one answer, so none is
        # asked of the media server while the film is still being held against the budget.
        if self._check_lock is None:
            self._check_lock = asyncio.Lock()
        async with self._check_lock:
            if self.stopped:
                raise MediaStopped(f"Not sent. {self.stopped}")
            if self._checked and scene == self._checked_scene:
                return
            self._checked = False
            await self._hold_against_budget()
            self._checked, self._checked_scene = True, scene

    async def _hold_against_budget(self) -> None:
        # ViMax hands its progress on every tenth of a second, and it counts its clips in the moment
        # before it starts them: long enough for that count to have arrived before it is read.
        await self.sleep(0.3)
        self._caps.clear()              # what the session has spent is read now, not as an earlier scene found it
        caps, row, _secs, _audio = await self._clip_offer("image_to_video")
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
                            f"${budget:.2f} media budget left, which covers {fit}. "
                            + ("No clip was rendered. " if not self.made["clips"] else
                               f"The {self.made['clips']} clip{'' if self.made['clips'] == 1 else 's'} of the "
                               f"scenes before it are kept. ")
                            + f"A storyboard of {fit} clips or fewer would fit: change it with vimax_narrative_planning "
                              "(a revision_target naming that scene's storyboard.json, and a revision_instruction), never by "
                              "editing the plan's files, which leaves them disagreeing with each other.")
            raise MediaStopped(self.stopped)

    async def video(self, prompt: str, reference_image_paths: list | None = None, progress=None) -> bytes:
        refs = [str(p) for p in (reference_image_paths or []) if p]
        if self.stopped:
            raise MediaStopped(f"Not sent. {self.stopped}")
        scope = scope_of(progress)
        transition = scope.get("artifact") == TRANSITION
        await self._can_finish(scope.get("scene_idx"))
        _caps, row, secs, audio = await self._clip_offer("image_to_video" if refs else "text_to_video")
        limits = row.get("limits") if isinstance(row.get("limits"), dict) else {}
        args: dict = {"prompt": str(prompt or ""), "seconds": secs}
        if audio is not None:
            args["audio"] = audio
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
        # what ViMax says the video is for (its scene, its shot, a clip or a transition), beside what was sent
        what = {k: scope[k] for k in ("scene_idx", "shot_idx", "parent_shot_idx", "artifact") if k in scope}
        row = Row(self, "generate_video", {**args, **({"for": what} if what else {})})
        try:
            job = await self._call("generate_video", args, admitted=True, row=row)
            med = await self._wait(job, VIDEO_POLL_S, _video_wait(), "this clip", progress)
            data = await asyncio.to_thread(self.server.fetch, med)
        except Exception as e:  # noqa: BLE001 — said on the row, and raised as it was
            row.close(str(e), failed=True)
            raise
        row.close({**job, "status": "succeeded", "media_id": med})
        self.made["transitions" if transition else "clips"] += 1
        return data

    def close_open(self, said: str = "cancelled") -> None:
        """A turn that was stopped: every request shown as sent is shown as ended."""
        for rid in list(self.open_rows):
            self.open_rows.remove(rid)
            self.trace({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": rid, "is_error": True, "content": said}]}})

    def account(self) -> str:
        """What the turn asked of the media server, in a sentence. "" when it asked for nothing."""
        images, videos = self.asked["generate_image"], self.asked["generate_video"]
        no_image, no_video = self.failed["generate_image"], self.failed["generate_video"]
        if not images + videos + no_image + no_video:
            return ""
        said = (f"This turn asked the media server for {images + no_image} picture{'' if images + no_image == 1 else 's'} and "
                f"{videos + no_video} video{'' if videos + no_video == 1 else 's'}")
        if no_image or no_video:
            # Said with the count: a trace shows a row for every request, and a count of the ones that
            # were answered alone read as fewer requests than the rows (measured 2026-12-05: 9 rows, "3 pictures").
            lost = [f"{n} of the {what}s" for n, what in ((no_image, "picture"), (no_video, "video")) if n]
            said += f", and it answered {' and '.join(lost)} with an error"
            if self.first_error:
                # ViMax goes on without a portrait it could not get, so nothing else of the turn says why.
                cut = self.first_error if len(self.first_error) <= ERROR_SHOWN else self.first_error[:ERROR_SHOWN] + "..."
                said += f' (the first: "{cut}")'
            if not images and not videos:
                return said + "."
        n = self.made["transitions"]
        if n:
            said += f" ({n} of the videos {'was a transition' if n == 1 else 'were transitions'} ViMax drew a frame from)"
        priced = images + videos - self.unpriced
        if not priced:
            return said + (". The media server gave no estimate of their cost." if not (no_image or no_video)
                           else ". It gave no estimate of the cost of the ones it made.")
        whom = "them" if not (self.unpriced or no_image or no_video) else f"{priced} of them"
        said += f". The media server's estimate for {whom} is ${self.estimate:.2f}"
        return said + (f"; it gave none for the other {self.unpriced}." if self.unpriced else ".")


# ── a picture, as ViMax keeps it ──────────────────────────────────────────────────────────────
# ViMax writes a picture to its tree as it was handed over, and later puts the files it chooses among
# into one request to its model, base64: up to eight references and the candidates of a frame. A
# provider refuses a request that large in words that name something else (measured 2026-12-06 through
# TokenRouter: 2.9 MB of pictures in a request answered, 4.4 MB refused as "missing or empty model in
# request"; pictures were 0.8 to 1.7 MB each, PNG, and a film stopped at its first frame). So a picture
# over PICTURE_MAX_BYTES is handed to ViMax as a JPEG of the same width and height. The media server
# keeps what it made: a picture ViMax passes on as a reference or as a clip's first frame is sent by
# its media id (the ledger), so what a model draws from is never the smaller copy. That holds for a
# file ViMax saved again too (picture_key): the frame it chooses is one.
PICTURE_MAX_BYTES_DEFAULT = 200_000     # ten pictures of this size are 2.7 MB as base64, under what was seen to answer
_JPEG_QUALITIES = (90, 80, 70, 60)


def picture_max_bytes() -> int:
    """HR_VIMAX_PICTURE_MAX_BYTES: the size over which a picture is handed to ViMax as a JPEG. 0 hands
    every picture over as the media server made it. Not a number, or a negative one: the default."""
    raw = os.environ.get("HR_VIMAX_PICTURE_MAX_BYTES", "").strip()
    try:
        n = int(raw) if raw else PICTURE_MAX_BYTES_DEFAULT
    except ValueError:
        return PICTURE_MAX_BYTES_DEFAULT
    return n if n >= 0 else PICTURE_MAX_BYTES_DEFAULT


def picture_key(data: bytes) -> str:
    """A name for what a picture shows, whatever file it is in: the same for a file and for that file
    opened and saved again without loss. "" for what cannot be read as one still picture.

    ViMax does that to the candidate it chooses for a frame: it opens the file it was handed and saves
    the picture as `first_frame.png`, a new file with other bytes (measured 2026-12-06: candidates of
    171 KB as handed over, the chosen one 1.09 MB as ViMax saved it). By its bytes the driver did not
    know that file, uploaded it, and the clip's first frame was the copy and not what the media server
    made. By this it is known."""
    try:
        import io

        from PIL import Image
        with Image.open(io.BytesIO(data)) as opened:
            if getattr(opened, "is_animated", False):
                return ""
            still = opened.convert("RGB")
        h = hashlib.sha256(b"picture:%dx%d:" % still.size)
        h.update(still.tobytes())
        return h.hexdigest()
    except Exception:  # noqa: BLE001 - not a picture, or no Pillow: it is known by its bytes alone
        return ""


def fit_picture(data: bytes, limit: int | None = None) -> bytes:
    """`data` as it is when it is no larger than the limit, else a JPEG of the same picture that is: the
    same width and height at a lower quality first, a smaller picture only when no quality fits.
    Whatever cannot be read as one still picture (or Pillow is not there) is returned as it came: a
    film is never failed for this."""
    limit = picture_max_bytes() if limit is None else limit
    if limit <= 0 or len(data) <= limit:
        return data
    try:
        import io

        from PIL import Image
        with Image.open(io.BytesIO(data)) as opened:
            if getattr(opened, "is_animated", False):
                return data
            opened.load()
            if opened.mode in ("RGBA", "LA", "PA") or "transparency" in opened.info:
                rgba = opened.convert("RGBA")
                still = Image.new("RGB", rgba.size, (255, 255, 255))       # JPEG has no transparency: on white
                still.paste(rgba, mask=rgba.getchannel("A"))
            else:
                still = opened.convert("RGB")
        best = data
        for _ in range(6):                                              # at most five halvings of the area
            for quality in _JPEG_QUALITIES:
                out = io.BytesIO()
                still.save(out, format="JPEG", quality=quality, optimize=True)
                made = out.getvalue()
                if len(made) < len(best):
                    best = made
                if len(made) <= limit:
                    return made
            w, h = still.size
            if min(w, h) <= 64:
                break
            still = still.resize((max(1, int(w * 0.7071)), max(1, int(h * 0.7071))), Image.LANCZOS)
        return best
    except Exception:  # noqa: BLE001 - an unreadable picture is ViMax's to refuse, in its own words
        return data


ERROR_SHOWN = 240       # characters of the first error the account quotes


def max_clips() -> int | None:
    """The operator's cap on the clips one turn may start, or None for no cap. A value that is not a
    whole number of zero or more is no cap, said nowhere: a typo must not stop every film."""
    raw = (os.environ.get("HR_VIMAX_MAX_CLIPS") or "").strip()
    return int(raw) if raw.isdigit() else None


def sound_wanted() -> bool:
    """Whether the film's clips are to have sound: VIMAX_SOUND set to 1, true, on or yes. Anything else,
    and unset, is no: a clip with sound can cost more (Kling's is 1.5 times its silent one), so it is
    asked for and never assumed.

    Not an HR_ name, so that a setup can set it among its own environment variables (the runner keeps
    HR_ names to itself). The instance's own environment wins over a setup's, so an operator who sets
    it for the instance has decided it for every setup."""
    return (os.environ.get("VIMAX_SOUND") or "").strip().lower() in ("1", "true", "on", "yes")


def _video_wait() -> float:
    try:
        return max(30.0, float(os.environ.get("VIMAX_VIDEO_QUERY_TIMEOUT_SECONDS") or VIDEO_WAIT_S))
    except ValueError:
        return VIDEO_WAIT_S


# ── the clips of a film, in one size ─────────────────────────────────────────────────────────
# The models of a film do not give one size: asked for 16:9 from one picture, Kling gave 1268x724, Wan
# 1270x724, Veo 1280x720 and Grok 720x416 (measured 2026-12-17). ViMax joins its clips with moviepy's
# "chain", which hands each frame on as it is to one encoder set to one size, so a film cut from two
# models came out as noise from the first clip of the other size. Every clip is brought to the film's
# size before they are joined.
_CROP_WITHIN = 0.06         # a shape this close to the film's is cropped to it; a farther one is put on black


def film_size(sizes: list[tuple[int, int]]) -> tuple[int, int]:
    """The size most of the clips have, the larger one where as many have each, in even numbers (H.264)."""
    seen: dict[tuple[int, int], int] = {}
    for w, h in sizes:
        seen[(int(w), int(h))] = seen.get((int(w), int(h)), 0) + 1
    w, h = max(seen, key=lambda s: (seen[s], s[0] * s[1]))
    return max(2, w - w % 2), max(2, h - h % 2)


def to_size(clip, w: int, h: int):
    """A moviepy clip at exactly w x h: never stretched."""
    cw, ch = (int(v) for v in clip.size)
    if (cw, ch) == (w, h):
        return clip
    near = abs((cw / ch) / (w / h) - 1) <= _CROP_WITHIN
    k = (max if near else min)(w / cw, h / ch)
    grow = math.ceil if near else math.floor
    nw, nh = max(1, grow(round(cw * k, 3))), max(1, grow(round(ch * k, 3)))
    out = clip.resized(new_size=(nw, nh))
    if near:
        x, y = (nw - w) // 2, (nh - h) // 2
        return out if (nw, nh) == (w, h) else out.cropped(x1=x, y1=y, width=w, height=h)
    return out.with_background_color(size=(w, h), color=(0, 0, 0), pos="center")


def in_one_size(concatenate):
    """moviepy's concatenate_videoclips, given clips of one size."""
    def joined(clips, *args, **kwargs):
        clips = list(clips)
        if len({tuple(c.size) for c in clips}) > 1:
            w, h = film_size([tuple(c.size) for c in clips])
            clips = [to_size(c, w, h) for c in clips]
        return concatenate(clips, *args, **kwargs)
    joined.one_size = True
    return joined


# where ViMax joins clips: a scene from its shots, and a film from its scenes
JOINS = ("pipelines.script2video_pipeline", "utils.video")


def join_in_one_size() -> None:
    import importlib
    for name in JOINS:
        module = importlib.import_module(name)
        known = getattr(module, "concatenate_videoclips", None)
        if not callable(known):
            raise RuntimeError(f"ViMax's {name} has no concatenate_videoclips: this driver was written for another version")
        if not getattr(known, "one_size", False):
            module.concatenate_videoclips = in_one_size(known)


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
    # Put in place when a render builds its clip generator, and not on every turn: it loads moviepy.
    def video_generator():
        join_in_one_size()
        return VideoGenerator()
    adapters._build_video_generator = video_generator
