"""Usage data: one summary of counts a day, with no names and no content (docs/usage-data.md).

Nothing is counted and nothing is sent before a signed-in admin has answered the console's notice, and both stop the
moment it is switched off. What a summary can hold is usage_schema.py, all of it; this module keeps the day's counters,
the answer, and the sender.

Counting only adds to counters in memory: it never waits, never raises into its caller, and never sees text. Writing
the file and sending run on their own (a thread, a background loop), so neither can slow a task down or stop one.
"""
from __future__ import annotations

import asyncio
import collections
import copy
import datetime
import json
import os
import platform
import random
import tempfile
import threading
import time
import uuid

import httpx

import usage_schema as schema

URL = "https://usage.harnessrouter.ai/v1/summary"      # the only address, and no setting changes it
FIRST_AFTER_S = 24 * 3600         # the first summary leaves at least this long after the notice was answered
TRIES, TRY_EVERY_S = 3, 3600
KEEP_DAYS = 3                     # a day that could not be sent by then is dropped
TICK_S, FLUSH_S = 600, 60
REPORTS_PER_MIN, REPORT_MAX = 30, 200
_OFF_WORDS = ("off", "0", "false", "no")


def controls(env) -> tuple[str, str]:
    """(mode, the variable that sets it): mode "off" or "preview", or ("", "") when the switch in the console decides.
    No value turns sending on: one that is not known counts as off."""
    if str(env.get("DO_NOT_TRACK") or "").strip().lower() not in ("", "0", "false"):
        return "off", "DO_NOT_TRACK"
    v = str(env.get("HR_USAGE_DATA") or "").strip().lower()
    if not v:
        return "", ""
    return ("preview" if v == "preview" else "off"), "HR_USAGE_DATA"


def _day(at: float) -> str:
    return datetime.datetime.fromtimestamp(at, datetime.timezone.utc).date().isoformat()


def _blank() -> dict:
    return {"tasks": {}, "api": 0, "by_harness": {}, "by_model": {}, "features": [], "duration": {}, "tokens": {},
            "page_steps": {}, "actions": {}, "flows": {}, "tries": 0, "tried_at": 0}


def _add(d: dict, key: str, n: int = 1) -> None:
    d[key] = min(schema.MAX_COUNT, int(d.get(key) or 0) + n)


async def post(doc: dict) -> bool:
    """Sends one summary. Only the status is read, never the answer's content, and no redirect is followed."""
    async with httpx.AsyncClient(timeout=10, follow_redirects=False, headers={"user-agent": "harnessrouter-usage"}) as c:
        async with c.stream("POST", URL, json=doc) as r:
            return 200 <= r.status_code < 300


class Refused(ValueError):
    """A report the console may not make. Nothing of it was counted."""


class UsageData:
    """`facts` reads what is connected and how many there are of each ({"providers": [...], "harnesses": n, ...})."""

    def __init__(self, path: str, facts, *, env=os.environ, send=post, now=time.time, journey: bool = True):
        self._path, self._facts, self._send, self._now, self._journey = path, facts, send, now, journey
        self._env = env
        self.mode, self.controlled_by = controls(env)
        self._write_lock, self._written, self._version = threading.Lock(), 0, 0
        self._answering = asyncio.Lock()
        self._dirty = False
        self._recent: collections.deque = collections.deque(maxlen=512)     # turns counted by this process, once each
        self._reports: collections.deque = collections.deque(maxlen=REPORTS_PER_MIN)
        self._jitter = random.uniform(0, 4 * 3600)           # installs don't all send at midnight
        self.unreadable = False
        self._s = {"choice": "", "days": {}}
        if self.mode == "preview":        # counted in memory to be looked at; the file is neither read nor written
            self._s = {"choice": "on", "install_id": str(uuid.uuid4()), "at": now(), "days": {}, "seen": []}
        elif self.mode != "off":
            self._s = self._read()
        self.on = self._s["choice"] == "on"
        self._off_unsaved = False

    # ── the file ─────────────────────────────────────────────────────────────────────────────
    def _read(self) -> dict:
        none = {"choice": "", "days": {}}
        try:
            with open(self._path, encoding="utf-8") as f:
                s = json.load(f)
            if s["choice"] == "off":
                return {"choice": "off", "days": {}}
            if s["choice"] != "on" or str(uuid.UUID(s["install_id"], version=4)) != s["install_id"]:
                raise ValueError("choice")
            days = {str(k): {**_blank(), **v} for k, v in s["days"].items()}
            return {"choice": "on", "install_id": s["install_id"], "at": float(s["at"]), "days": days,
                    "seen": [str(x) for x in s["seen"]], "last": s.get("last")}
        except FileNotFoundError:
            return none
        except Exception as e:  # noqa: BLE001 - what can't be read is off, until an admin decides again
            self.unreadable = True
            print(f"[usage] the usage data setting could not be read ({type(e).__name__}); it is off", flush=True)
            return none

    def _write(self, version: int, body: str) -> None:
        with self._write_lock:
            if version <= self._written:       # a later state is already on disk
                return
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self._path) or ".", prefix=".usage-")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(body)
                os.replace(tmp, self._path)
            except BaseException:
                os.unlink(tmp)
                raise
            self._written = version

    async def _save(self) -> None:
        if self.mode:
            return
        self._version += 1
        self._dirty = False
        await asyncio.to_thread(self._write, self._version, json.dumps(self._s))

    # ── the answer ───────────────────────────────────────────────────────────────────────────
    async def answer(self, on: bool) -> None:
        """The admin's answer, from the notice or the switch. Raises when it could not be kept: off stays off here."""
        if self.mode:
            raise Refused(self.controlled_by)
        async with self._answering:
            if on == self.on and self._s["choice"] and not self._off_unsaved:
                return
            if not on:
                self.on = False
                self._s = {"choice": "off", "days": {}}
                self._off_unsaved = True               # the file may still say on: owed until it is written
                await self._save_off()
                return
            have = await self._facts()
            # an install that was set up before it was asked never goes through these again
            seen = [f"{flow}.{step}" for flow, had in (("first_setup", have["harnesses"]), ("build_api", have["api_keys"])) if had
                    for step in schema.FLOWS[flow]]
            was, self._s = self._s, {"choice": "on", "install_id": str(uuid.uuid4()), "at": self._now(),
                                     "days": {_day(self._now()): _blank()}, "seen": seen, "last": None}
            try:
                await self._save()
            except Exception:
                self._s = was
                raise
            self.on, self.unreadable, self._off_unsaved = True, False, False

    async def _save_off(self) -> None:
        await self._save()
        self.unreadable = self._off_unsaved = False

    # ── counting ─────────────────────────────────────────────────────────────────────────────
    def _today(self) -> dict:
        self._dirty = True
        return self._s["days"].setdefault(_day(self._now()), _blank())

    def _step(self, flow: str, step: str, n: int = 1) -> None:
        if flow in schema.ONCE:
            if f"{flow}.{step}" in self._s["seen"]:
                return
            self._s["seen"].append(f"{flow}.{step}")
            n = 1
        _add(self._today()["flows"].setdefault(flow, {}), step, n)

    def task_started(self) -> None:
        if self.on:
            self._step("first_setup", "task_started")

    def task_ended(self, rid: str, status: str, *, harness: str, model: str, seconds: float | None, tokens: int | None,
                   api: bool = False, features=()) -> None:
        """One turn's end, counted once. Everything it is told becomes a listed name or a bucket here."""
        if not self.on or status not in schema.STATUSES or rid in self._recent:
            return
        self._recent.append(rid)
        d = self._today()
        _add(d["tasks"], status)
        _add(d["by_harness"].setdefault(harness if harness in schema.HARNESSES else schema.OTHER, {}), status)
        _add(d["by_model"], model if model in schema.MODELS else schema.OTHER)
        if seconds is not None and seconds >= 0:
            _add(d["duration"], schema.duration(seconds))
        if tokens:
            _add(d["tokens"], schema.tokens(tokens))
        for f in features:
            if f in schema.FEATURES and f not in d["features"]:
                d["features"].append(f)
        if status == "completed":
            self._step("first_setup", "task_completed")
            if api:
                d["api"] = min(schema.MAX_COUNT, d["api"] + 1)
                self._step("build_api", "api_task_completed")

    def report(self, doc) -> None:
        """The console's own counts since its last report: pages, actions and flow steps, by listed name. Refused
        whole when anything in it is not listed."""
        if not self.on or not self._journey:
            return
        now = self._now()
        if len(self._reports) == REPORTS_PER_MIN and now - self._reports[0] < 60:
            raise Refused("too many reports")
        if not isinstance(doc, dict) or set(doc) - set(schema.JOURNEY):
            raise Refused("fields")
        todo = []

        def names(v, allowed, field):
            if not isinstance(v, dict) or any(k not in allowed for k in v):
                raise Refused(field)
            return v.items()

        def count(n, field):
            if type(n) is not int or not 1 <= n <= REPORT_MAX:
                raise Refused(field)
            return n
        for a, to in names(doc.get("page_steps", {}), schema.PAGES, "page_steps"):
            todo += [("page_steps", a, b, count(n, "page_steps")) for b, n in names(to, schema.PAGES, "page_steps")]
        todo += [("actions", "", k, count(n, "actions")) for k, n in names(doc.get("actions", {}), schema.ACTIONS, "actions")]
        for flow, steps in names(doc.get("flows", {}), schema.FLOWS, "flows"):
            todo += [("flows", flow, s, count(n, "flows")) for s, n in names(steps, schema.FLOWS[flow], "flows")]
        self._reports.append(now)
        for kind, a, b, n in todo:
            if kind == "page_steps":
                _add(self._today()["page_steps"].setdefault(a, {}), b, n)
            elif kind == "actions":
                _add(self._today()["actions"], b, n)
            else:
                self._step(a, b, n)

    # ── the summary ──────────────────────────────────────────────────────────────────────────
    async def summary(self, day: str) -> dict:
        """What is sent for `day`, exactly. `install_id` is empty until there is one (then it is only shown)."""
        d = copy.deepcopy(self._s["days"].get(day) or _blank())
        iid = self._s.get("install_id") or ""
        have = await self._facts()
        machine = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}
        doc = {
            "schema": schema.SCHEMA, "install_id": iid, "day": day, "version": schema.version(self._env.get("HR_VERSION") or ""),
            "os": "linux" if platform.system() == "Linux" else schema.OTHER,
            "arch": machine.get(platform.machine().lower(), schema.OTHER),
            "deployment": "cloudron" if self._env.get("CLOUDRON") else "docker" if self._env.get("HR_KITS_DIR") else schema.OTHER,
            "tasks": {s: d["tasks"].get(s, 0) for s in schema.STATUSES}, "api_tasks_completed": d["api"],
            "by_harness": d["by_harness"], "by_model": d["by_model"],
            "providers": sorted({p if p in schema.PROVIDERS else schema.CUSTOM for p in have["providers"]}),
            **{k: schema.size(have[k]) for k in ("harnesses", "api_keys", "workspaces")},
            "features": sorted(d["features"]), "duration": d["duration"], "tokens": d["tokens"],
        }
        if self._journey:
            doc["page_steps"] = {a: {b: schema.often(n) for b, n in to.items()} for a, to in d["page_steps"].items()}
            doc["actions"] = {k: schema.often(n) for k, n in d["actions"].items()}
            doc["flows"] = d["flows"]
        return doc

    async def view(self) -> dict:
        """What the console shows: the state, who decides it, the next summary and the last one sent."""
        return {"state": "on" if self.on else "off" if self.mode or self.unreadable or self._s["choice"] else "ask",
                "controlled_by": self.controlled_by, "preview": self.mode == "preview",
                "install_id": self._s.get("install_id") or "", "next": await self.summary(_day(self._now())),
                "last": self._s.get("last")}

    # ── sending ──────────────────────────────────────────────────────────────────────────────
    async def tick(self) -> None:
        """Sends each finished day that is due, one at a time; keeps what was counted on disk."""
        if not self.on:
            return
        now, today = self._now(), _day(self._now())
        self._today()                                        # an install that ran nothing today still says so
        oldest = _day(now - KEEP_DAYS * 86400)
        for day in sorted(d for d in self._s["days"] if d < today):
            state = self._s
            rec = state["days"][day]
            if day < oldest or rec["tries"] >= TRIES:
                del state["days"][day]
                continue
            midnight = datetime.datetime.fromisoformat(today + "T00:00:00+00:00").timestamp()
            if self.mode != "preview" and (now < state["at"] + FIRST_AFTER_S or now < midnight + self._jitter
                                           or now - rec["tried_at"] < TRY_EVERY_S):
                continue
            doc = await self.summary(day)
            schema.check(doc)
            if self._s is not state or not self.on:           # switched off while it was put together
                return
            if self.mode == "preview":
                print(f"[usage] preview, nothing is sent: {json.dumps(doc)}", flush=True)
                del state["days"][day]
                continue
            rec["tries"], rec["tried_at"] = rec["tries"] + 1, now
            await self._save()                                # a restart does not start the tries over
            try:
                sent = await self._send(doc)
            except Exception:  # noqa: BLE001 - an address that can't be reached is a try that failed
                sent = False
            if self._s is not state:                          # switched off meanwhile: nothing of it is kept
                return
            if sent:
                state["last"] = {"at": now, "summary": doc}
                del state["days"][day]
        await self._save()

    async def flush(self) -> None:
        async with self._answering:
            if self._off_unsaved:
                await self._save_off()
        if self._dirty and self.on:
            await self._save()

    async def run(self) -> None:
        if self.controlled_by:
            print(f"[usage] usage data is {self.mode if self.mode == 'preview' else 'off'} ({self.controlled_by})", flush=True)
        if self.mode == "preview":
            await asyncio.sleep(5)
            try:
                print(f"[usage] preview, nothing is sent: {json.dumps(await self.summary(_day(self._now())))}", flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"[usage] the preview could not be made ({type(e).__name__})", flush=True)
        since = TICK_S
        while True:
            try:
                if since >= TICK_S:
                    since = 0
                    await self.tick()
                await self.flush()
            except Exception as e:  # noqa: BLE001 - usage data is never a reason for anything else to stop
                print(f"[usage] not counted or sent just now ({type(e).__name__})", flush=True)
            await asyncio.sleep(FLUSH_S)
            since += FLUSH_S
