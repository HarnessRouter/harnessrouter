"""The browser plug on the hosted gateway: a workspace connects it once (a Plug record of type
browser, platform auth, its site lists), a harness includes it like any plug, and the agent gets a
cloud browser over CDP as typed tools on the plugs server.

Every request goes through the real app with local backing; the plug registry and the vendor are
httpx MockTransports and the browser is a fake that answers the shapes the tools read and routes
every request through the same gate a real context would. What is asserted is what a caller
receives, what the vendor was sent, what was written down, and what was metered. The vendor key
and the CDP address are sentinels: the last test asserts they appear in no response the agent
could read.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import subprocess
import sys
import time
import types
import urllib.parse
import zlib
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402
import browser_plane  # noqa: E402
import plugs_plane  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

ORG = "browserorg"
WS = "browserorg__hrws1"
HEADERS = {"x-harness-internal": "test-internal-key", "x-harness-org": ORG,
           "x-harness-member": "m@browser", "x-harness-workspace": WS}
VENDOR_KEY = "bu_SENTINEL_never_returned_5e5e"
CDP = "wss://cdp.example/SENTINEL_never_returned_9d9d"
PLUGIN_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
TENANT = "browserorg-1a2b3c4d"
_seen: list[str] = []


def _png(w: int = 2, h: int = 2) -> bytes:
    """A real PNG, the smallest that verifies: the screenshot the fake page takes."""
    raw = b"".join(b"\x00" + b"\x10\x20\x30" * w for _ in range(h))

    def chunk(t: bytes, d: bytes) -> bytes:
        return len(d).to_bytes(4, "big") + t + d + zlib.crc32(t + d).to_bytes(4, "big")
    ihdr = w.to_bytes(4, "big") + h.to_bytes(4, "big") + b"\x08\x02\x00\x00\x00"
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def _record(status: str = "connected", allow=None, deny=None, version: int = 1) -> dict:
    """The engine's record for a workspace's browser plug: platform auth, nothing in the vault."""
    return {"id": "plug.browser1", "org_id": ORG, "workspace": WS, "type": "browser", "status": status,
            "effective_status": status, "source": "platform", "vault_tenant": TENANT, "key_refs": [],
            "config": {"allow_domains": allow or [], "deny_domains": deny or [], "proxy": False},
            "version": version, "expires_at": ""}


class Registry:
    """The engine's read door: the workspace's browser record, or 404."""

    def __init__(self):
        self.record: dict | None = None
        self.reads = 0
        self.any_workspace = False

    def handle(self, r: httpx.Request) -> httpx.Response:
        assert r.url.path == "/v1/plugs/by" and r.method == "GET", r.url
        assert r.headers.get("X-Internal-Key") == "test-internal-key"
        self.reads += 1
        if self.record and (self.any_workspace or r.url.params.get("workspace") == WS) and r.url.params.get("type") == "browser":
            ws = r.url.params.get("workspace")
            return httpx.Response(200, json={**self.record, "workspace": ws, "org_id": ws.split("__")[0]})
        return httpx.Response(404, json={"detail": "no such plug"})


class Vendor:
    """Browser Use Cloud's v4 browsers API: create, stop, read."""

    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.created: list[dict] = []
        self.stopped: list[str] = []
        self.refuse: int | None = None          # 402 or 429 on the next create
        self.cost = 0.000667                     # what a stopped session reports

    def handle(self, r: httpx.Request) -> httpx.Response:
        self.calls.append(r)
        assert r.headers.get("X-Browser-Use-API-Key") == VENDOR_KEY, "the vendor key, never anything else"
        if r.url.path == "/api/v4/browsers" and r.method == "POST":
            if self.refuse:
                code, self.refuse = self.refuse, None
                return httpx.Response(code, json={"detail": "no"})
            body = json.loads(r.content)
            self.created.append(body)
            bid = f"bu_{len(self.created)}"
            return httpx.Response(201, json={"id": bid, "cdpUrl": f"{CDP}/{bid}", "liveUrl": "https://live.example/x",
                                             "status": "active", "timeoutAt": "2026-09-24T22:00:00Z"})
        if r.url.path.startswith("/api/v4/browsers/") and r.method == "PATCH":
            bid = r.url.path.rsplit("/", 1)[1]
            assert json.loads(r.content) == {"action": "stop"}
            self.stopped.append(bid)
            return httpx.Response(200, json={"id": bid, "status": "stopped", "browserCost": self.cost,
                                             "proxyCost": 0, "proxyUsedMb": 0})
        return httpx.Response(404, json={"detail": f"no mock for {r.method} {r.url.path}"})


class Route:
    def __init__(self):
        self.aborted = None

    async def abort(self, why):
        self.aborted = why

    async def continue_(self):
        self.aborted = None


class Req:
    def __init__(self, url):
        self.url = url


class Locator:
    async def bounding_box(self):
        return {"x": 100.0, "y": 200.0, "width": 50.0, "height": 20.0}

    def __init__(self, page, sel):
        self.page, self.sel, self.first = page, sel, self

    async def click(self, timeout=None):
        if self.sel not in self.page.dom:
            raise RuntimeError(f"Timeout 15000ms exceeded waiting for {self.sel}")
        target = self.page.dom[self.sel].get("href")
        self.page.clicks.append(self.sel)
        if target:
            await self.page.goto(target)

    async def fill(self, text, timeout=None):
        if self.sel not in self.page.dom:
            raise RuntimeError(f"Timeout 15000ms exceeded waiting for {self.sel}")
        self.page.dom[self.sel]["value"] = text

    async def press(self, key):
        self.page.pressed.append(key)

    async def inner_text(self):
        if self.sel == "body":
            return self.page.text
        if self.sel not in self.page.dom:
            raise RuntimeError(f"Timeout 30000ms exceeded waiting for {self.sel}")
        return self.page.dom[self.sel].get("name", "")

    async def wait_for(self, timeout=None):
        if self.sel != "body" and self.sel not in self.page.dom:
            raise RuntimeError("Timeout")


class Keyboard:
    def __init__(self, page):
        self.page = page

    async def press(self, key):
        self.page.pressed.append(key)


class Mouse:
    def __init__(self):
        self.wheels = []

    async def wheel(self, dx, dy):
        self.wheels.append((dx, dy))


class Page:
    """A page whose DOM is a dict of selector -> element; navigation goes through the context's
    route handler exactly as Chromium would put every request through it."""

    def __init__(self, ctx):
        self.ctx, self.url, self.dom, self.text = ctx, "about:blank", {}, ""
        self.clicks, self.pressed, self.history, self.screenshots = [], [], [], []
        self.keyboard, self.mouse = Keyboard(self), Mouse()
        self.slow = 0.0

    def set_default_timeout(self, ms):
        pass

    async def goto(self, url, wait_until=None):
        if self.slow:
            await asyncio.sleep(self.slow)
        u = urllib.parse.urlsplit(url)
        url = urllib.parse.urlunsplit(u._replace(path=u.path or "/"))    # Chromium's own normalisation
        route = Route()
        await self.ctx.handler(route, Req(url))
        if route.aborted:
            raise RuntimeError(f"net::ERR_BLOCKED_BY_CLIENT at {url}")
        self.history.append(self.url)
        self.url = url
        self.dom = {selector: dict(element) for selector, element in SITES.get(url, {}).get("dom", {}).items()}
        self.text = SITES.get(url, {}).get("text", "")

    async def go_back(self, wait_until=None):
        if not self.history:
            raise RuntimeError("no history")
        await self.goto(self.history.pop())

    async def title(self):
        return SITES.get(self.url, {}).get("title", "")

    async def evaluate(self, js, arg=None):
        rows = []
        for n, (sel, el) in enumerate(self.dom.items(), start=1):
            if arg and n > arg:                          # 0: every element, as _SNAPSHOT_JS reads it
                rows.append({"truncated": True})
                break
            rows.append({"ref": f"e{n}", "role": el.get("role", "link"), "name": el.get("name", ""),
                         **({"href": el["href"]} if el.get("href") else {}),
                         **({"value": el["value"]} if "value" in el else {})})
            el["ref"] = f"e{n}"
        return rows

    def locator(self, sel):
        ref = sel[len('[data-hr-ref="'):-2] if sel.startswith('[data-hr-ref="') else ""
        if ref:
            sel = next((s for s, el in self.dom.items() if el.get("ref") == ref), sel)
        return Locator(self, sel)

    def get_by_text(self, text):
        return Locator(self, "body" if text in self.text else "__absent__")

    async def wait_for_load_state(self, state):
        pass

    async def screenshot(self, type="png", full_page=False):
        self.screenshots.append(full_page)
        return _png()


class Context:
    def __init__(self, browser, **kw):
        self.browser, self.kw, self.pages, self.handler, self.closed = browser, kw, [], None, False

    async def route(self, pattern, handler):
        self.handler = handler

    async def new_page(self):
        p = Page(self)
        self.pages.append(p)
        return p

    async def close(self):
        self.closed = True


class Browser:
    def __init__(self, cdp):
        self.cdp, self.contexts, self.closed = cdp, [], False

    async def new_context(self, **kw):
        c = Context(self, **kw)
        self.contexts.append(c)
        return c

    async def close(self):
        self.closed = True


SITES = {
    "https://example.com/": {"title": "Example Domain", "text": "Example Domain\nThis domain is for examples.\nMore information...",
                             "dom": {"a.more": {"role": "link", "name": "More information...", "href": "https://www.iana.org/domains/example"},
                                     "input#q": {"role": "textbox", "name": "Search", "value": ""}}},
    "https://www.iana.org/domains/example": {"title": "Example Domains", "text": "Example Domains\nAs described in RFC 2606.",
                                             "dom": {"a.home": {"role": "link", "name": "Home", "href": "https://www.iana.org/"}}},
    "https://public.example/leak": {"title": "Leak", "text": "", "dom": {"img": {"role": "img", "name": "", "href": "http://10.0.0.5/secret.png"}}},
}
browsers: list[Browser] = []


async def _connect(cdp):
    """The vendor's one browser at that address: a second connection (another replica) reaches the
    same contexts and pages, and a disconnect leaves them as they are."""
    for b in browsers:
        if b.cdp == cdp:
            b.closed = False
            return b
    b = Browser(cdp)
    browsers.append(b)
    return b


@pytest.fixture(scope="module")
def client():
    with TestClient(gw.app) as c:
        yield c


@pytest.fixture
def world(monkeypatch):
    reg, ven, posted = Registry(), Vendor(), []
    rc = httpx.AsyncClient(transport=httpx.MockTransport(reg.handle))
    monkeypatch.setattr(gw, "PLUGS_REGISTRY_URL", "https://registry.example")
    monkeypatch.setattr(gw, "_client", lambda: rc)
    monkeypatch.setattr(browser_plane, "API_KEY", VENDOR_KEY)
    monkeypatch.setattr(browser_plane, "transport", httpx.MockTransport(ven.handle))
    monkeypatch.setattr(browser_plane, "connector", _connect)
    # names resolve without the network: one internal name, the rest public
    monkeypatch.setattr(browser_plane, "resolves_private", _resolves)
    monkeypatch.setattr(gw, "_report_usage", lambda org, metric, amount, **kw: posted.append((org, metric, amount, kw)))
    browsers.clear()
    for s in list(browser_plane.sessions().values()):
        s.closed = True
    browser_plane.sessions().clear()
    browser_plane.registry = browser_plane.LocalRegistry()
    gw._browser_open_locks.clear()
    gw._plug_trace_handles.clear()
    yield reg, ven, posted
    asyncio.run(rc.aclose())


async def _resolves(host: str) -> bool:
    return host in ("intranet.example",) or browser_plane._ip_private(host)


def _post(client, path, body=None, headers=None):
    r = client.post(path, json=body, headers={**HEADERS, **(headers or {})})
    _seen.append(r.text)
    return r


def _get(client, path, headers=None):
    r = client.get(path, headers={**HEADERS, **(headers or {})})
    _seen.append(r.text)
    return r


def _harness(client, headers=None, **extra) -> str:
    return _post(client, "/v1/harnesses", {"name": "Browsing", "base": "claude-code", **extra}, headers).json()["id"]


def _key(hid: str) -> str:
    return gw._hosted_secret_key(hid, "mcp.plugs")


def _include(client, hid: str, plugs=("browser",)) -> dict:
    r = _post(client, f"/v1/harnesses/{hid}/servers/plugs", {"plugs": list(plugs)})
    assert r.status_code == 200, r.text
    return r.json()


def _rpc(client, tok: str, method: str, params: dict | None = None, rid=1):
    r = client.post("/v1/mcp/plugs", headers={"authorization": f"Bearer {tok}"},
                    json={"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
    _seen.append(r.text)
    return r.json().get("result") if r.status_code == 200 else r


def _call(client, tok, name, **args):
    return _rpc(client, tok, "tools/call", {"name": f"browser_{name}", "arguments": args})


def _rows(hid: str) -> list[dict]:
    rows = [r for r in asyncio.run(gw.BACKING.graph.find("PlugCall", {"harness": hid})) if r.get("plug") == "browser"]
    # by end time; on a same-millisecond tie the row that STARTED first (the session's) sorts last
    return sorted(rows, key=lambda r: (int(r["finished"]), -int(r["started"])))


def _session_of(hid: str, org: str = ORG) -> str:
    sid = "sess_" + os.urandom(6).hex()
    asyncio.run(gw._vg_upsert("HarnessSession", sid, {"tenant": org, "status": "idle", "turn_status": "idle", "harness_id": hid}))
    return sid


# ── the include and the workspace's record ───────────────────────────────────────────────────
def test_a_harness_includes_the_browser_like_any_plug_and_the_workspace_must_have_connected_it(client, world):
    reg, ven, _ = world
    hid = _harness(client)
    # no include: the plugs server lists nothing of the browser's
    other = _harness(client)
    _include(client, other, ("github",))
    tok_other = gw._mint_hosted_cred(other, "sess0", _key(other))
    assert not [t for t in _rpc(client, tok_other, "tools/list")["tools"] if t["name"].startswith("browser.")]
    # the include, with the workspace not yet connected: attached, status missing, a call refused
    d = _include(client, hid)
    assert d["plugs"] == ["browser"] and d["status"] == {"browser": "missing"}
    assert d["workspace"] == WS and d["id"] == "mcp.plugs"
    assert _get(client, f"/v1/harnesses/{hid}/servers/mcp.plugs").json()["status"] == {"browser": "missing"}
    tok = gw._mint_hosted_cred(hid, _session_of(hid), _key(hid))
    tools = _rpc(client, tok, "tools/list")["tools"]
    assert [t["name"] for t in tools] == ["browser_navigate", "browser_get_url", "browser_snapshot", "browser_extract_text",
                                          "browser_click", "browser_type", "browser_press_key", "browser_scroll", "browser_wait_for",
                                          "browser_screenshot", "browser_back", "browser_list_tabs", "browser_switch_tab"]
    assert next(t for t in tools if t["name"] == "browser_snapshot")["annotations"] == {"readOnlyHint": True, "destructiveHint": False}
    assert next(t for t in tools if t["name"] == "browser_click")["annotations"] == {"readOnlyHint": False, "destructiveHint": False}
    assert next(t for t in tools if t["name"] == "browser_navigate")["description"].startswith("[Browser, write]")
    out = _call(client, tok, "navigate", url="https://example.com/")
    assert out["isError"] and out["content"][0]["text"].startswith("The workspace has no Browser plugin connected")
    assert ven.created == [] and _rows(hid)[-1]["outcome"] == "refused" and _rows(hid)[-1]["error"] == "missing"
    # connected, then turned off by the workspace
    reg.record = _record()
    assert _get(client, f"/v1/harnesses/{hid}/servers/mcp.plugs").json()["status"] == {"browser": "connected"}
    reg.record = _record("disabled")
    out = _call(client, tok, "navigate", url="https://example.com/")
    assert out["isError"] and "turned off" in out["content"][0]["text"] and ven.created == []
    # a narrowed include lists only the named tools
    r = _post(client, f"/v1/harnesses/{hid}/servers/plugs", {"plugs": ["browser"], "tools": {"browser": ["navigate", "extract_text"]}})
    assert r.status_code == 200 and r.json()["tools"] == {"browser": ["navigate", "extract_text"]}
    assert [t["name"] for t in _rpc(client, tok, "tools/list")["tools"]] == ["browser_navigate", "browser_extract_text"]
    r = _post(client, f"/v1/harnesses/{hid}/servers/plugs", {"plugs": ["browser"], "tools": {"browser": ["evaluate"]}})
    assert r.status_code == 400 and "evaluate" in r.text


# ── the agent's session, priced, metered, stopped ────────────────────────────────────────────
def test_a_turn_browses_and_the_session_is_priced_metered_and_stopped(client, world):
    reg, ven, posted = world
    reg.record = _record()
    hid = _harness(client)
    _include(client, hid)
    sid = _session_of(hid)
    tok = gw._mint_hosted_cred(hid, sid, _key(hid))
    assert _rpc(client, tok, "initialize")["serverInfo"]["name"] == "plugs"

    # the first call opens the browser: the vendor is asked for a bare session, the estimate is reserved
    out = _call(client, tok, "navigate", url="example.com")
    assert out["isError"] is False, out
    text = out["content"][0]["text"]
    assert text.startswith("Opened https://example.com/ (Example Domain)") and 'e1 link "More information..." href=https://www.iana.org/domains/example' in text
    assert ven.created == [{"timeout": 20, "proxyCountryCode": None, "solveCaptchas": False, "enableRecording": False,
                            "metadata": {"harness": hid, "session": sid}}]
    assert browsers[-1].cdp == f"{CDP}/bu_1" and browsers[-1].contexts[0].kw == {"accept_downloads": False, "viewport": {"width": 1280, "height": 800}}

    assert _call(client, tok, "get_url")["content"][0]["text"] == "https://example.com/ (Example Domain)"
    snap = _call(client, tok, "snapshot")["content"][0]["text"]
    assert 'e2 textbox "Search" value=""' in snap
    out = _call(client, tok, "type", ref="e2", text="hello")
    assert out["content"][0]["text"] == "Typed 5 characters."
    assert 'value="hello"' in _call(client, tok, "snapshot")["content"][0]["text"]
    out = _call(client, tok, "click", ref="e1")
    assert out["content"][0]["text"] == "Clicked. Now at https://www.iana.org/domains/example (Example Domains)"
    assert _call(client, tok, "extract_text")["content"][0]["text"] == "Example Domains\nAs described in RFC 2606."
    assert _call(client, tok, "extract_text", max_chars=200, selector="a.home")["content"][0]["text"] == "Home"
    assert _call(client, tok, "back")["content"][0]["text"] == "Back at https://example.com/ (Example Domain)"
    assert _call(client, tok, "scroll", pixels=300)["content"][0]["text"] == "Scrolled down 300 pixels."
    assert _call(client, tok, "press_key", key="Escape")["content"][0]["text"].startswith("Pressed Escape.")
    assert _call(client, tok, "wait_for", text="examples")["content"][0]["text"] == '"examples" is on the page.'
    assert _call(client, tok, "wait_for", ms=10)["content"][0]["text"] == "Waited 10 ms."
    assert _call(client, tok, "list_tabs")["content"][0]["text"] == "0 * https://example.com/ (Example Domain)"
    out = _call(client, tok, "switch_tab", index=3)
    assert out["isError"] and "no tab 3" in out["content"][0]["text"]
    out = _call(client, tok, "click", selector="button.absent")
    assert out["isError"] and out["content"][0]["text"].startswith("The click did not land")

    # a screenshot: shown to the agent and kept as the session's media, served by the bytes route
    out = _call(client, tok, "screenshot")
    assert out["isError"] is False and out["content"][0]["type"] == "image" and out["content"][0]["mimeType"] == "image/png"
    assert base64.b64decode(out["content"][0]["data"]) == _png()
    note = out["content"][1]["text"]
    assert note.startswith("Screenshot of https://example.com/") and "/servers/mcp.plugs/sessions/" in note
    path = note.split("as ", 1)[1].strip()
    r = client.get(path, headers=HEADERS)
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/png") and r.content == _png()
    # the same bytes are not served through a media entry that is not on this harness
    assert client.get(path.replace("mcp.plugs", "mcp.media"), headers=HEADERS).status_code == 404

    # every call is written down as a plug call; the money has not been metered yet (the session runs)
    rows = _rows(hid)
    assert rows[0]["tool"] == "open" and rows[0]["unit"] == "call" and json.loads(rows[0]["detail"])["estimate_usd"] == 0.006667
    assert [r["tool"] for r in rows[1:6]] == ["navigate", "get_url", "snapshot", "type", "snapshot"]
    assert all(r["session"] == sid and r["org"] == ORG and r["workspace"] == WS and r["plug"] == "browser" for r in rows)
    shot = next(r for r in rows if r["tool"] == "screenshot")
    assert shot["unit"] == "screenshot" and shot["usd"] == "0.0" and shot["outcome"] == "ok"
    bad = next(r for r in rows if r["tool"] == "click" and r["outcome"] == "error")
    assert bad["error"].startswith("The click did not land")
    assert [p[1] for p in posted] == ["plug.call"] * 18 and ven.stopped == []

    # the turn ends: the vendor is told to stop, the session row carries its minutes and the
    # vendor's dollars, and that is what the meter posts
    asyncio.run(gw._browser_close(sid, "turn_end"))
    assert ven.stopped == ["bu_1"] and browsers[-1].closed and browsers[-1].contexts[0].closed
    end = _rows(hid)[-1]
    assert end["tool"] == "session" and end["unit"] == "browser.usd" and end["usd"] == "0.000667" and end["outcome"] == "ok"
    detail = json.loads(end["detail"])
    assert detail["reason"] == "turn_end" and detail["minutes"] == 1 and detail["usd_source"] == "vendor" and detail["calls"] == 17
    assert detail["vendor_session"] == "bu_1"
    # the estimate and what the vendor did not charge are on the row, for the record
    assert detail["reserved_usd"] == 0.006667 and detail["released_usd"] == 0.006
    assert posted[-1] == (ORG, "browser.usd", 0.000667, {"workspace": WS, "task_id": sid, "harness_id": hid, "title": "Browser", "harness_name": "Browser"})
    assert sid not in browser_plane.sessions()
    # closing again is nothing; a later call opens a new browser
    asyncio.run(gw._browser_close(sid, "turn_end"))
    assert len(ven.stopped) == 1
    assert _call(client, tok, "get_url")["isError"] is False and len(ven.created) == 2
    asyncio.run(gw._browser_close(sid, "turn_end"))


@pytest.mark.parametrize("during", ["delete", "context_close", "vendor_stop"])
def test_cancelled_close_still_stops_and_meters_once(client, world, monkeypatch, during):
    reg, ven, posted = world
    reg.record = _record()
    hid = _harness(client)
    _include(client, hid)
    sid = _session_of(hid)

    async def run():
        session = await browser_plane.open_session(sid, hid, ORG, WS, [], [])
        entered, resume = asyncio.Event(), asyncio.Event()
        obj, name = {"delete": (browser_plane.registry, "delete"),
                     "context_close": (session.context, "close"),
                     "vendor_stop": (browser_plane, "vendor_stop")}[during]
        original = getattr(obj, name)

        async def pause(*args):
            # A remote delete can commit before its reply reaches the gateway.
            if during == "delete":
                deleted = await original(*args)
            entered.set()
            await resume.wait()
            return deleted if during == "delete" else await original(*args)

        monkeypatch.setattr(obj, name, pause)
        closing = asyncio.create_task(gw._browser_close(sid, "turn_end"))
        await asyncio.wait_for(entered.wait(), 2)
        assert await browser_plane.registry.get(sid) is None
        closing.cancel()
        resume.set()
        with pytest.raises(asyncio.CancelledError):
            await closing
        await gw._browser_close(sid, "turn_end")
        assert ven.stopped == ["bu_1"]
        assert session.context.closed and session.browser.closed

    asyncio.run(run())
    assert len([r for r in _rows(hid) if r["tool"] == "session"]) == 1
    assert [p[2] for p in posted if p[1] == "browser.usd"] == [ven.cost]


@pytest.mark.parametrize("asked, opened", [
    ("example.com/login?next=https://example.com/home", "https://example.com/login?next=https://example.com/home"),
    ("example.com", "https://example.com"),
    ("http://example.com/?u=https://a.example", "http://example.com/?u=https://a.example"),
    ("HTTPS://example.com/", "HTTPS://example.com/"),
])
def test_an_address_without_a_scheme_may_hold_another_address(monkeypatch, asked, opened):
    """The :// of an address in the query was read as the address's own scheme, and the page was refused as "a non-web
    address"."""
    went = []

    class Tab:
        url = "https://example.com/"

        async def goto(self, url, wait_until=None):
            went.append(url)

        async def title(self):
            return ""

        async def evaluate(self, js, arg=None):
            return []

    async def quiet(*a, **k):
        return None

    async def public(host):
        return False
    monkeypatch.setattr(browser_plane.registry, "bump", quiet)
    monkeypatch.setattr(browser_plane, "resolves_private", public)
    s = types.SimpleNamespace(sid="s1", page=Tab(), pointer=None, vendor_id="bu_1", allow=[], deny=[], host_cache={})
    asyncio.run(browser_plane.call(s, "navigate", {"url": asked}))
    assert went == [opened]


def test_another_scheme_is_still_refused(monkeypatch):
    async def quiet(*a, **k):
        return None
    monkeypatch.setattr(browser_plane.registry, "bump", quiet)
    s = types.SimpleNamespace(sid="s1", page=None, pointer=None, vendor_id="bu_1", allow=[], deny=[], host_cache={})
    with pytest.raises(browser_plane.BrowserToolError, match="a file address"):
        asyncio.run(browser_plane.call(s, "navigate", {"url": "file:///etc/passwd"}))


def test_whole_number_tool_arguments_are_validated_before_the_browser_acts(client, world):
    reg, _, _ = world
    reg.record = _record()
    hid = _harness(client)
    _include(client, hid)
    sid = _session_of(hid)
    tok = gw._mint_hosted_cred(hid, sid, _key(hid))
    assert _call(client, tok, "navigate", url="https://example.com/")["isError"] is False
    context = browsers[-1].contexts[0]
    page = context.pages[0]
    other = asyncio.run(context.new_page())
    asyncio.run(other.goto("https://www.iana.org/domains/example"))

    def error(tool, message, **args):
        out = _call(client, tok, tool, **args)
        assert out["isError"] and out["content"][0]["text"] == message

    for index in (True, 1.9, "abc"):
        error("switch_tab", "index must be a whole number", index=index)
        tabs = _call(client, tok, "list_tabs")["content"][0]["text"]
        assert tabs.splitlines()[0] == "0 * https://example.com/ (Example Domain)"

    for pixels in ("abc", [300], True):
        error("scroll", "pixels must be a whole number", pixels=pixels)
    for pixels in ("300", 300.0):
        assert _call(client, tok, "scroll", pixels=pixels)["content"][0]["text"] == "Scrolled down 300 pixels."
    assert _call(client, tok, "scroll", pixels="0")["content"][0]["text"] == "Scrolled down 50 pixels."
    assert _call(client, tok, "scroll", pixels=0)["content"][0]["text"] == "Scrolled down 600 pixels."
    assert _call(client, tok, "scroll")["content"][0]["text"] == "Scrolled down 600 pixels."
    assert page.mouse.wheels == [(0, 300), (0, 300), (0, 50), (0, 600), (0, 600)]

    for ms in ("soon", 1.5):
        error("wait_for", "ms must be a whole number", ms=ms)
    assert _call(client, tok, "wait_for", ms="10")["content"][0]["text"] == "Waited 10 ms."
    # ms is read only when there is no text or selector to wait for
    assert _call(client, tok, "wait_for", text="examples", ms=1.5)["content"][0]["text"] == '"examples" is on the page.'

    error("extract_text", "max_chars must be a whole number", max_chars="lots")
    error("snapshot", "max_elements must be a whole number", max_elements="all")
    snapshot = _call(client, tok, "snapshot", max_elements="5")
    assert snapshot["isError"] is False and snapshot["content"][0]["text"].startswith("https://example.com/")
    # 0, "0" or no value: every element; a number asks for fewer
    assert "\ne2 " in _call(client, tok, "snapshot", max_elements="0")["content"][0]["text"]
    assert "\ne2 " in _call(client, tok, "snapshot", max_elements=0)["content"][0]["text"]
    assert "\ne2 " in _call(client, tok, "snapshot")["content"][0]["text"]
    assert "\ne2 " not in _call(client, tok, "snapshot", max_elements=1)["content"][0]["text"]

    assert browser_plane._whole({"n": ""}, "n", 11) == 11
    assert browser_plane._whole({"n": "   "}, "n", 11) == 11
    assert browser_plane._whole({"n": None}, "n", 11) == 11
    assert browser_plane._whole({"n": "+7"}, "n", 11) == 7
    assert browser_plane._whole({"n": " 7 "}, "n", 11) == 7
    assert browser_plane._whole({"n": "0"}, "n", 11) == 0
    assert browser_plane._whole({"n": 0}, "n", 11) == 11
    assert browser_plane._whole({"n": 0.0}, "n", 11) == 11
    asyncio.run(gw._browser_close(sid, "turn_end"))


@pytest.mark.parametrize("tool,value,expected", [
    ("type", False, False),
    ("type", True, True),
    ("type", "false", False),
    ("type", "FALSE ", False),
    ("type", "true", True),
    ("type", "junk", None),
    ("type", 0, False),
    ("type", 1, True),
    ("type", 2, None),
    ("type", "", False),
    ("screenshot", False, False),
    ("screenshot", True, True),
    ("screenshot", 0, False),
    ("screenshot", 1, True),
    ("screenshot", "", False),
    ("screenshot", "false", False),
    ("screenshot", "FALSE ", False),
    ("screenshot", "true", True),
    ("screenshot", "junk", None),
    ("screenshot", 2, None),
])
def test_boolean_tool_arguments_are_parsed_before_the_browser_acts(client, world, tool, value, expected):
    reg, _, _ = world
    reg.record = _record()
    hid = _harness(client)
    _include(client, hid)
    sid = _session_of(hid)
    tok = gw._mint_hosted_cred(hid, sid, _key(hid))
    assert _call(client, tok, "navigate", url="https://example.com/")["isError"] is False
    page = browsers[-1].contexts[0].pages[0]

    if tool == "type":
        page.dom["input#q"]["value"] = ""
        page.pressed.clear()
        out = _call(client, tok, tool, selector="input#q", text="hello", submit=value)
        if expected is None:
            assert out["isError"] and out["content"][0]["text"] == "submit must be true or false"
            assert page.dom["input#q"]["value"] == "" and page.pressed == []
        else:
            assert out["isError"] is False
            assert page.dom["input#q"]["value"] == "hello"
            assert page.pressed == (["Enter"] if expected else [])
    else:
        out = _call(client, tok, tool, full_page=value)
        if expected is None:
            assert out["isError"] and out["content"][0]["text"] == "full_page must be true or false"
            assert page.screenshots == []
        else:
            assert out["isError"] is False and page.screenshots == [expected]


def test_the_vendor_figure_missing_bills_the_table(client, world):
    reg, ven, posted = world
    reg.record = _record()
    ven.cost = None
    hid = _harness(client)
    _include(client, hid)
    sid = _session_of(hid)
    tok = gw._mint_hosted_cred(hid, sid, _key(hid))
    assert _call(client, tok, "navigate", url="https://example.com/")["isError"] is False
    asyncio.run(gw._browser_close(sid, "turn_end"))
    end = _rows(hid)[-1]
    assert end["unit"] == "browser.usd" and end["usd"] == "0.000333" and json.loads(end["detail"])["usd_source"] == "table"
    assert posted[-1][1:3] == ("browser.usd", 0.000333)


# ── the guards ───────────────────────────────────────────────────────────────────────────────
def test_private_and_disallowed_addresses_are_refused_for_pages_and_their_requests(client, world):
    reg, ven, _ = world
    reg.record = _record(deny=["iana.org"])
    hid = _harness(client)
    _include(client, hid)
    sid = _session_of(hid)
    tok = gw._mint_hosted_cred(hid, sid, _key(hid))
    for url, why in [("http://127.0.0.1:8080/admin", "private or local"), ("http://169.254.169.254/latest/meta-data", "private or local"),
                     ("http://10.0.0.5/", "private or local"), ("http://localhost/", "private or local"),
                     ("http://vault.internal/", "private or local"), ("http://intranet.example/", "private or local"),
                     ("http://[::1]/", "private or local"), ("ftp://example.com/", "ftp address"),
                     ("https://www.iana.org/", "not allowed to visit")]:
        out = _call(client, tok, "navigate", url=url)
        assert out["isError"] and why in out["content"][0]["text"], (url, out)
    assert len(ven.created) == 1     # one browser opened, then every refusal happened here, before any request
    # a page's own request to a private address is aborted by the context gate
    assert _call(client, tok, "navigate", url="https://public.example/leak")["isError"] is False
    out = _call(client, tok, "click", ref="e1")           # the "image" link into 10.0.0.5
    assert out["isError"] and "ERR_BLOCKED_BY_CLIENT" in out["content"][0]["text"]
    ctx = browsers[-1].contexts[0]
    route = Route()
    asyncio.run(ctx.handler(route, Req("http://10.0.0.5/secret.png")))
    assert route.aborted == "blockedbyclient"
    route = Route()
    asyncio.run(ctx.handler(route, Req("https://cdn.public.example/a.css")))
    assert route.aborted is None
    # the workspace changes its lists: the next call sees them, on the same browser
    reg.record = _record(allow=["example.com"], version=2)
    out = _call(client, tok, "navigate", url="https://public.example/leak")
    assert out["isError"] and "outside the ones" in out["content"][0]["text"]
    assert _call(client, tok, "navigate", url="https://example.com/")["isError"] is False and len(ven.created) == 1
    asyncio.run(gw._browser_close(sid, "turn_end"))
    assert json.loads(_rows(hid)[-1]["detail"])["blocked"] == ["10.0.0.5"]


def test_caps_and_the_vendor_saying_no(client, world, monkeypatch):
    reg, ven, _ = world
    reg.record = _record()
    hid = _harness(client)
    _include(client, hid)
    sid = _session_of(hid)
    tok = gw._mint_hosted_cred(hid, sid, _key(hid))
    # the vendor's wallet and its concurrency, in the agent's words
    ven.refuse = 402
    out = _call(client, tok, "navigate", url="https://example.com/")
    assert out["isError"] and "no credit left" in out["content"][0]["text"]
    ven.refuse = 429
    out = _call(client, tok, "navigate", url="https://example.com/")
    assert out["isError"] and "Every browser is in use" in out["content"][0]["text"]
    assert [r["error"] for r in _rows(hid)[-2:]] == ["vendor_credits", "vendor_busy"]
    # the per-call cap
    monkeypatch.setattr(browser_plane, "CALL_CAP_S", 0.2)
    assert _call(client, tok, "navigate", url="https://example.com/")["isError"] is False
    browsers[-1].contexts[0].pages[0].slow = 1.0
    out = _call(client, tok, "navigate", url="https://example.com/")
    assert out["isError"] and "longer than" in out["content"][0]["text"]
    assert _rows(hid)[-1]["error"] == "timeout"
    monkeypatch.setattr(browser_plane, "CALL_CAP_S", 60.0)
    # idle and the session cap are found by the reaper, and each stop is in the trail
    rec = asyncio.run(browser_plane.registry.get(sid))
    rec["last_used"] -= browser_plane.IDLE_S + 1
    assert [(x["sid"], why) for x, why in asyncio.run(browser_plane.expired_sessions())] == [(sid, "idle")]
    asyncio.run(gw._browser_close(sid, "idle"))
    assert ven.stopped == ["bu_1"] and json.loads(_rows(hid)[-1]["detail"])["reason"] == "idle"
    assert _call(client, tok, "navigate", url="https://example.com/")["isError"] is False
    rec = asyncio.run(browser_plane.registry.get(sid))
    rec["created"] -= browser_plane.SESSION_CAP_MIN * 60 + 1
    assert [why for _, why in asyncio.run(browser_plane.expired_sessions())] == ["session_cap"]
    asyncio.run(gw._browser_close(sid, "session_cap"))
    assert ven.stopped == ["bu_1", "bu_2"] and json.loads(_rows(hid)[-1]["detail"])["minutes"] == 21


def test_not_configured_a_stolen_credential_and_a_package_that_requires_plugs(client, world, monkeypatch):
    reg, ven, _ = world
    reg.record = _record()
    hid = _harness(client)
    _include(client, hid)
    sid = _session_of(hid)
    tok = gw._mint_hosted_cred(hid, sid, _key(hid))
    monkeypatch.setattr(browser_plane, "API_KEY", "")
    out = _call(client, tok, "navigate", url="https://example.com/")
    assert out["isError"] and "not set up on this deployment" in out["content"][0]["text"]
    monkeypatch.setattr(browser_plane, "API_KEY", VENDOR_KEY)
    # another harness's credential over this harness's record key
    thief = _harness(client)
    _include(client, thief)
    stolen = gw._mint_hosted_cred(thief, "sessX", _key(hid))
    out = _call(client, stolen, "navigate", url="https://example.com/")
    assert out["isError"] and "No plugins are connected" in out["content"][0]["text"] and ven.created == []
    # every plug is open to every org: each connects its own account with its own credential
    sid2 = _session_of(thief)
    tok2 = gw._mint_hosted_cred(thief, sid2, _key(thief))
    out = _call(client, tok2, "navigate", url="https://example.com/")
    assert out["isError"] is False and len(ven.created) == 1
    asyncio.run(gw._browser_close(sid2, "turn_end"))
    assert _post(client, f"/v1/harnesses/{thief}/servers/plugs", {"plugs": ["browser", "github"]}).status_code == 200
    assert _post(client, f"/v1/harnesses/{thief}/servers/plugs", {"plugs": ["browser"]}).status_code == 200
    # a package that requires both gets the open one now and the held one when the org is let in
    manifest = {"$schema": PLUGIN_SCHEMA, "name": "needs-both", "version": "1.0.0", "requires": {"plugs": ["browser", "github"]}}
    r = _post(client, "/v1/harnesses", {"name": "Both", "base": "claude-code",
                                        "plugins": [{"files": [{"path": "plugin.json", "content": json.dumps(manifest)}]}]})
    assert r.status_code == 200 and _get(client, f"/v1/harnesses/{r.json()['id']}/servers/mcp.plugs").json()["plugs"] == ["browser", "github"]


def test_a_package_that_requires_the_browser_includes_it_and_the_count_reads_the_bindings(client, world):
    reg, _, _ = world
    reg.record = _record()
    manifest = {"$schema": PLUGIN_SCHEMA, "name": "needs-browser", "version": "1.0.0", "requires": {"plugs": ["browser"]}}
    r = _post(client, "/v1/harnesses", {"name": "Packaged", "base": "claude-code",
                                        "plugins": [{"files": [{"path": "plugin.json", "content": json.dumps(manifest)}]}]})
    assert r.status_code == 200, r.text
    hid = r.json()["id"]
    assert [e["id"] for e in r.json()["mcpServers"]] == ["mcp.plugs"]
    assert _get(client, f"/v1/harnesses/{hid}/servers/mcp.plugs").json() == {
        "id": "mcp.plugs", "name": "plugs", "enabled": True, "workspace": WS, "plugs": ["browser"], "status": {"browser": "connected"}}


def test_fair_share_of_the_vendors_concurrency(client, world, monkeypatch):
    reg, ven, _ = world
    reg.record = _record(); reg.any_workspace = True
    monkeypatch.setattr(browser_plane, "ORG_SESSIONS", 2)
    monkeypatch.setattr(browser_plane, "MAX_SESSIONS", 3)
    hid = _harness(client)
    _include(client, hid)
    toks = [(sid := _session_of(hid), gw._mint_hosted_cred(hid, sid, _key(hid))) for _ in range(3)]
    assert _call(client, toks[0][1], "get_url")["isError"] is False
    assert _call(client, toks[1][1], "get_url")["isError"] is False
    out = _call(client, toks[2][1], "get_url")
    assert out["isError"] and "already has 2 browsers open" in out["content"][0]["text"] and len(ven.created) == 2
    assert _rows(hid)[-1]["error"] == "org_busy"
    # another org takes the third and last seat; its second is the ceiling
    other = {**HEADERS, "x-harness-org": "otherorg", "x-harness-workspace": "otherorg__hrws"}
    oh = _post(client, "/v1/harnesses", {"name": "Other", "base": "claude-code"}, other).json()["id"]
    assert client.post(f"/v1/harnesses/{oh}/servers/plugs", json={"plugs": ["browser"]}, headers=other).status_code == 200
    s1, s2 = _session_of(oh, "otherorg"), _session_of(oh, "otherorg")
    out = _call(client, gw._mint_hosted_cred(oh, s1, _key(oh)), "get_url")
    assert out["isError"] is False, out
    out = _call(client, gw._mint_hosted_cred(oh, s2, _key(oh)), "get_url")
    assert out["isError"] and "Every browser is in use" in out["content"][0]["text"] and len(ven.created) == 3
    # a stop frees the seat
    asyncio.run(gw._browser_close(toks[0][0], "turn_end"))
    assert _call(client, toks[2][1], "get_url")["isError"] is False
    for sid_, _t in toks:
        asyncio.run(gw._browser_close(sid_, "turn_end"))
    asyncio.run(gw._browser_close(s1, "turn_end"))


def test_the_key_is_read_from_the_mounted_file_at_every_use(client, world, monkeypatch, tmp_path):
    reg, ven, _ = world
    reg.record = _record()
    f = tmp_path / "browser-use-api-key"
    monkeypatch.setattr(browser_plane, "API_KEY", "")
    monkeypatch.setattr(browser_plane, "API_KEY_FILE", str(f))
    assert browser_plane.configured() is False
    f.write_text(VENDOR_KEY + "\n")
    assert browser_plane.configured() is True
    hid = _harness(client)
    _include(client, hid)
    sid = _session_of(hid)
    tok = gw._mint_hosted_cred(hid, sid, _key(hid))
    assert _call(client, tok, "get_url")["isError"] is False and ven.calls[-1].headers["X-Browser-Use-API-Key"] == VENDOR_KEY
    asyncio.run(gw._browser_close(sid, "turn_end"))


def test_the_page_reads_the_price_and_the_tools_from_here(client, world):
    hdr = {"x-harness-internal": "test-internal-key"}
    r = client.get("/internal/plugs/pricing", params={"type": "browser"}, headers=hdr)
    assert r.status_code == 200 and r.json() == {"type": "browser", "unit": "browser hour", "usd_per_unit": 0.02, "markup": 0.0,
                                                 "source": "vendor list price", "vendor": "browser-use", "billed_as": "browser.usd",
                                                 "rounding": "up to the minute, one-minute minimum", "session_cap_minutes": 20,
                                                 "session_estimate_usd": 0.006667}
    rows = client.get("/internal/plugs/pricing", headers=hdr).json()["pricing"]
    assert [x["type"] for x in rows] == ["browser", "github", "vercel", "insforge", "microsoft365", "telem"] and rows[1]["usd_per_unit"] == 0.0
    r = client.get("/internal/plugs/tools", params={"type": "browser"}, headers=hdr)
    assert r.status_code == 200 and r.json()["label"] == "Browser" and len(r.json()["tools"]) == 13
    assert r.json()["tools"][0] == {"name": "navigate", "description": "Open a web address in the current tab and read what is on the page.", "risk": "write"}
    assert client.get("/internal/plugs/tools", params={"type": "printer"}, headers=hdr).status_code == 404
    assert client.get("/internal/plugs/pricing").status_code == 401


def test_no_secret_ever_reached_a_caller():
    """Every response body every test above received: the vendor key and the browser address are
    in none of them."""
    assert _seen
    for body in _seen:
        assert VENDOR_KEY not in body and CDP not in body and "SENTINEL" not in body


@pytest.mark.parametrize("reattach", [False, True])
def test_two_first_calls_at_once_open_one_browser(client, world, monkeypatch, reattach):
    """A CLI that issues tool calls in parallel (pi) sent navigate and screenshot together as a
    task's first browser calls; both found no session and both opened a browser at the vendor,
    and only the one registered last was ever stopped (hr-test, 2026-09-25: two open rows, one
    session row, one vendor session left running). The open is one per session now."""
    reg, ven, posted = world
    reg.record = _record()
    hid = _harness(client)
    _include(client, hid)
    sid = _session_of(hid)
    cfg = {"allow_domains": [], "deny_domains": []}
    connections = 0

    async def both():
        if reattach:  # a replica with a record but no local attachment
            session = await browser_plane.open_session(sid, hid, ORG, WS, [], [])
            await browser_plane.detach(session)

        connecting, second_started = asyncio.Event(), asyncio.Event()
        real = browser_plane.connector

        async def slow_connect(cdp):
            nonlocal connections
            connections += 1
            connecting.set()
            await asyncio.wait_for(second_started.wait(), 2)
            return await real(cdp)

        async def screenshot():
            await asyncio.wait_for(connecting.wait(), 2)
            second_started.set()  # the record exists, but the connection is still in progress
            return await gw._browser_plug_call(
                2, hid, sid, ORG, WS, "screenshot", plugs_plane.find("browser", "screenshot"), {}, cfg, time.time())

        monkeypatch.setattr(browser_plane, "connector", slow_connect)
        return await asyncio.gather(
            gw._browser_plug_call(1, hid, sid, ORG, WS, "navigate", plugs_plane.find("browser", "navigate"), {"url": "example.com"}, cfg, time.time()),
            screenshot())
    a, b = asyncio.run(both())
    assert json.loads(a.body)["result"]["isError"] is False and json.loads(b.body)["result"]["isError"] is False
    assert len(ven.created) == 1, ven.created          # one browser at the vendor, not two
    opens = [r for r in _rows(hid) if r["tool"] == "open"]
    assert len(opens) == (0 if reattach else 1)
    assert connections == 1  # one local page and one action lock for both calls
    asyncio.run(gw._browser_close(sid, "turn_end"))
    stops = [r for r in _rows(hid) if r["tool"] == "session"]
    assert len(stops) == 1 and json.loads(stops[0]["detail"])["vendor_session"] == "bu_1"
    assert sid not in gw._browser_open_locks


def _open_waiter_queued(sid: str) -> bool:
    entry = gw._browser_open_locks.get(sid)
    return isinstance(entry, list) and entry[1] == 2


async def _wait_until(pred) -> None:
    while not pred():
        await asyncio.sleep(0)


def test_failed_browser_open_does_not_leak_open_lock(client, world, monkeypatch):
    """A refused or failing open must not leave an entry in _browser_open_locks."""
    reg, ven, _ = world
    reg.record = _record()
    hid = _harness(client)
    _include(client, hid)
    sid1, sid2 = _session_of(hid), _session_of(hid)
    cfg = {"allow_domains": [], "deny_domains": []}

    async def go():
        ven.refuse = 402
        r_refused = await gw._browser_plug_call(
            1, hid, sid1, ORG, WS, "navigate", plugs_plane.find("browser", "navigate"),
            {"url": "example.com"}, cfg, time.time(),
        )
        assert json.loads(r_refused.body)["result"]["isError"] is True
        assert sid1 not in gw._browser_open_locks
        await gw._browser_close(sid1, "turn_end")
        assert sid1 not in gw._browser_open_locks

        r_retry = await gw._browser_plug_call(
            2, hid, sid1, ORG, WS, "navigate", plugs_plane.find("browser", "navigate"),
            {"url": "example.com"}, cfg, time.time(),
        )
        assert json.loads(r_retry.body)["result"]["isError"] is False
        assert len(ven.created) == 1
        assert sid1 not in gw._browser_open_locks
        await gw._browser_close(sid1, "turn_end")

        async def boom(*a, **kw):
            raise RuntimeError("boom")

        monkeypatch.setattr(browser_plane, "open_session", boom)
        r_err = await gw._browser_plug_call(
            3, hid, sid2, ORG, WS, "navigate", plugs_plane.find("browser", "navigate"),
            {"url": "example.com"}, cfg, time.time(),
        )
        assert json.loads(r_err.body)["result"]["isError"] is True
        assert sid2 not in gw._browser_open_locks
        await gw._browser_close(sid2, "turn_end")
        assert sid2 not in gw._browser_open_locks

    asyncio.run(go())


def test_browser_open_lock_is_not_leaked_when_another_replica_closes(client, world):
    """If another replica deletes the browser record first, closing here still leaves no lock behind."""
    reg, _, _ = world
    reg.record = _record()
    hid = _harness(client)
    _include(client, hid)
    sid = _session_of(hid)
    cfg = {"allow_domains": [], "deny_domains": []}

    async def go():
        r = await gw._browser_plug_call(
            1, hid, sid, ORG, WS, "navigate", plugs_plane.find("browser", "navigate"),
            {"url": "example.com"}, cfg, time.time(),
        )
        assert json.loads(r.body)["result"]["isError"] is False
        assert await browser_plane.registry.delete(sid) is True
        await gw._browser_close(sid, "turn_end")
        assert sid not in gw._browser_open_locks
        assert sid not in browser_plane.sessions()

    asyncio.run(go())


def test_cancelled_browser_open_waiter_and_holder_clean_up_lock(client, world, monkeypatch):
    """Cancelling either a queued waiter or the lock holder cleans up _browser_open_locks cleanly."""
    reg, ven, _ = world
    reg.record = _record()
    hid = _harness(client)
    _include(client, hid)
    sid1, sid2 = _session_of(hid), _session_of(hid)
    cfg = {"allow_domains": [], "deny_domains": []}
    real = browser_plane.vendor_create

    async def go():
        entered1, release1, gated1 = asyncio.Event(), asyncio.Event(), False

        async def slow_vendor_1(*a, **kw):
            nonlocal gated1
            if not gated1:
                gated1 = True
                entered1.set()
                await asyncio.wait_for(release1.wait(), timeout=1.0)
            return await real(*a, **kw)

        monkeypatch.setattr(browser_plane, "vendor_create", slow_vendor_1)
        t1 = asyncio.create_task(gw._browser_plug_call(
            1, hid, sid1, ORG, WS, "navigate", plugs_plane.find("browser", "navigate"),
            {"url": "example.com"}, cfg, time.time(),
        ))
        await asyncio.wait_for(entered1.wait(), timeout=1.0)
        t2 = asyncio.create_task(gw._browser_plug_call(
            2, hid, sid1, ORG, WS, "screenshot", plugs_plane.find("browser", "screenshot"),
            {}, cfg, time.time(),
        ))
        await asyncio.wait_for(_wait_until(lambda: _open_waiter_queued(sid1)), timeout=1.0)
        t2.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(t2, timeout=1.0)
        release1.set()
        res1 = await asyncio.wait_for(t1, timeout=1.0)
        assert json.loads(res1.body)["result"]["isError"] is False
        assert len(ven.created) == 1
        assert gw._browser_open_locks == {}
        await gw._browser_close(sid1, "turn_end")

        created_before = len(ven.created)
        entered2, release2, gated2 = asyncio.Event(), asyncio.Event(), False

        async def slow_vendor_2(*a, **kw):
            nonlocal gated2
            if not gated2:
                gated2 = True
                entered2.set()
                await asyncio.wait_for(release2.wait(), timeout=1.0)
            return await real(*a, **kw)

        monkeypatch.setattr(browser_plane, "vendor_create", slow_vendor_2)
        h1 = asyncio.create_task(gw._browser_plug_call(
            3, hid, sid2, ORG, WS, "navigate", plugs_plane.find("browser", "navigate"),
            {"url": "example.com"}, cfg, time.time(),
        ))
        await asyncio.wait_for(entered2.wait(), timeout=1.0)
        h2 = asyncio.create_task(gw._browser_plug_call(
            4, hid, sid2, ORG, WS, "screenshot", plugs_plane.find("browser", "screenshot"),
            {}, cfg, time.time(),
        ))
        await asyncio.wait_for(_wait_until(lambda: _open_waiter_queued(sid2)), timeout=1.0)
        h1.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(h1, timeout=1.0)
        res2 = await asyncio.wait_for(h2, timeout=1.0)
        assert json.loads(res2.body)["result"]["isError"] is False
        assert len(ven.created) - created_before == 1
        assert gw._browser_open_locks == {}
        await gw._browser_close(sid2, "turn_end")

    asyncio.run(go())


def test_browser_open_lock_handoff_serializes_same_tick_callers():
    """Same-tick arrival during lock release must keep the queued waiter first and preserve mutual exclusion."""
    async def go():
        gw._browser_open_locks.clear()
        events: list[tuple[str, str]] = []
        a_in = asyncio.Event()
        release_a = asyncio.Event()

        async def hold_a():
            async with gw._browser_open_lock("s"):
                events.append(("enter", "a"))
                a_in.set()
                await asyncio.wait_for(release_a.wait(), timeout=1.0)
                events.append(("exit", "a"))

        async def run(tag: str):
            async with gw._browser_open_lock("s"):
                events.append(("enter", tag))
                await asyncio.sleep(0)
                events.append(("exit", tag))

        ta = asyncio.create_task(hold_a())
        await asyncio.wait_for(a_in.wait(), timeout=1.0)
        tb = asyncio.create_task(run("b"))
        await asyncio.wait_for(
            _wait_until(lambda: gw._browser_open_locks.get("s", [None, 0])[1] == 2),
            timeout=1.0,
        )
        release_a.set()
        tc = asyncio.create_task(run("c"))
        await asyncio.wait_for(asyncio.gather(ta, tb, tc), timeout=1.0)
        assert events == [("enter", "a"), ("exit", "a"),
                          ("enter", "b"), ("exit", "b"),
                          ("enter", "c"), ("exit", "c")]
        assert gw._browser_open_locks == {}

        a2_in, release_a2 = asyncio.Event(), asyncio.Event()

        async def hold_stale():
            async with gw._browser_open_lock("s2"):
                a2_in.set()
                await asyncio.wait_for(release_a2.wait(), timeout=1.0)

        t_stale = asyncio.create_task(hold_stale())
        await asyncio.wait_for(a2_in.wait(), timeout=1.0)
        gw._browser_open_locks.clear()
        t_new_in, release_new = asyncio.Event(), asyncio.Event()

        async def hold_new():
            async with gw._browser_open_lock("s2"):
                t_new_in.set()
                await asyncio.wait_for(release_new.wait(), timeout=1.0)

        t_new = asyncio.create_task(hold_new())
        await asyncio.wait_for(t_new_in.wait(), timeout=1.0)
        release_a2.set()
        await asyncio.wait_for(t_stale, timeout=1.0)
        assert "s2" in gw._browser_open_locks
        release_new.set()
        await asyncio.wait_for(t_new, timeout=1.0)
        assert gw._browser_open_locks == {}

        m_events: list[tuple[str, str]] = []
        m0_in, release_m0 = asyncio.Event(), asyncio.Event()

        async def hold_m0():
            async with gw._browser_open_lock("s3"):
                m_events.append(("enter", "m0"))
                m0_in.set()
                await asyncio.wait_for(release_m0.wait(), timeout=1.0)
                m_events.append(("exit", "m0"))

        async def m_waiter(tag: str):
            async with gw._browser_open_lock("s3"):
                m_events.append(("enter", tag))
                await asyncio.sleep(0)
                m_events.append(("exit", tag))

        m0 = asyncio.create_task(hold_m0())
        await asyncio.wait_for(m0_in.wait(), timeout=1.0)
        w1 = asyncio.create_task(m_waiter("w1"))
        w2 = asyncio.create_task(m_waiter("w2"))
        w3 = asyncio.create_task(m_waiter("w3"))
        await asyncio.wait_for(
            _wait_until(lambda: gw._browser_open_locks.get("s3", [None, 0])[1] == 4),
            timeout=1.0,
        )
        w2.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(w2, timeout=1.0)
        release_m0.set()
        await asyncio.wait_for(asyncio.gather(m0, w1, w3), timeout=1.0)
        assert m_events == [("enter", "m0"), ("exit", "m0"),
                            ("enter", "w1"), ("exit", "w1"),
                            ("enter", "w3"), ("exit", "w3")]
        assert gw._browser_open_locks == {}

    try:
        asyncio.run(go())
    finally:
        gw._browser_open_locks.clear()


def test_a_call_that_lands_on_another_replica_reaches_the_same_browser(client, world):
    """The sandbox's tool calls are load-balanced over every gateway replica on the hosted service.
    The record of a session's browser is one for all of them; a replica that has never seen the
    session attaches to the recorded browser and finds the page the agent opened, instead of
    opening its own (four browsers for one turn on 2026-09-25, the agent's screenshot of
    about:blank among them). A self-hosted instance is one process, and the same code runs it."""
    reg, ven, posted = world
    reg.record = _record()
    hid = _harness(client)
    _include(client, hid)
    sid = _session_of(hid)
    tok = gw._mint_hosted_cred(hid, sid, _key(hid))
    assert _call(client, tok, "navigate", url="example.com")["isError"] is False
    first = browser_plane.sessions()[sid]
    # another replica: no attachment, no open lock, the same records
    browser_plane.sessions().clear()
    gw._browser_open_locks.clear()
    out = _call(client, tok, "get_url")
    assert out["content"][0]["text"] == "https://example.com/ (Example Domain)", out     # the page the first replica opened
    assert len(ven.created) == 1 and len(browsers) == 1                                # one browser at the vendor
    second = browser_plane.sessions()[sid]
    assert second is not first and second.vendor_id == first.vendor_id == "bu_1"
    assert second.context is first.context and second.page is first.page                # the browser's own context and tab
    rec = asyncio.run(browser_plane.registry.get(sid))
    assert rec["calls"] == 2 and rec["vendor_id"] == "bu_1"                             # the counters are the record's
    opens = [r for r in _rows(hid) if r["tool"] == "open"]
    assert len(opens) == 1
    # the lists changed on the workspace: the attachment and the record both follow
    reg.record = _record(deny=["example.com"])
    out = _call(client, tok, "navigate", url="https://example.com/")
    assert out["isError"] and "not allowed to visit" in out["content"][0]["text"], out
    assert asyncio.run(browser_plane.registry.get(sid))["deny"] == ["example.com"]


def test_the_replica_that_removes_the_record_stops_the_browser_and_writes_its_row(client, world):
    """A stop can come from any replica (the turn's owner at its end, any reaper at idle or the
    cap). Whoever removes the record stops the browser at the vendor and writes the session row,
    once; a replica that finds the record gone only drops its attachment and writes nothing."""
    reg, ven, posted = world
    reg.record = _record()
    hid = _harness(client)
    _include(client, hid)
    sid = _session_of(hid)
    tok = gw._mint_hosted_cred(hid, sid, _key(hid))
    assert _call(client, tok, "navigate", url="example.com")["isError"] is False
    mine = browser_plane.sessions()[sid]
    # another replica's reaper found it idle and stopped it (its record went with it)
    rec = asyncio.run(browser_plane.registry.get(sid))
    assert asyncio.run(browser_plane.registry.delete(sid)) is True
    asyncio.run(browser_plane.close_session_browser(rec, None))
    assert ven.stopped == ["bu_1"]
    # this replica's turn end: nothing to stop, nothing to write, the attachment goes
    before = len(_rows(hid))
    asyncio.run(gw._browser_close(sid, "turn_end"))
    assert len(_rows(hid)) == before and mine.closed and sid not in browser_plane.sessions()
    assert ven.stopped == ["bu_1"]
    # the reaper's sweep does the same for an attachment whose record is gone
    assert _call(client, tok, "navigate", url="example.com")["isError"] is False       # a new browser, recorded
    assert len(ven.created) == 2
    assert asyncio.run(browser_plane.registry.delete(sid)) is True
    asyncio.run(browser_plane.sweep_attachments())
    assert sid not in browser_plane.sessions()
    # no record, no row: the session rows on the harness are the one the closer wrote
    assert [r for r in _rows(hid) if r["tool"] == "session"] == []


def test_a_row_served_off_the_owning_replica_still_lands_in_the_trace(client, world):
    """The trace is written by the process running the turn. A plug call served without that
    handle (another replica on the hosted service; here, a reaper's stop after the turn) goes into
    the same trace under the session's own prefix, which the session vertex names; the hosted trace
    held 4 of a turn's 16 rows before this (2026-09-25)."""
    reg, ven, posted = world
    reg.record = _record()
    hid = _harness(client)
    _include(client, hid)
    sid = _session_of(hid)
    prefix = f"{ORG}/000_{sid}"
    asyncio.run(gw._vg_upsert("HarnessSession", sid, {"trace_blob": prefix}))
    assert sid not in gw._session_trace                                   # not the owner of any turn here
    tok = gw._mint_hosted_cred(hid, sid, _key(hid))
    assert _call(client, tok, "navigate", url="example.com")["isError"] is False
    chunks = asyncio.run(gw._blob_list_all(f"{prefix}/events/", kb=gw.TRACE_KB))
    events = []
    for c in sorted(it["file_id"] for it in chunks):
        body = asyncio.run(gw._blob_get(c, kb=gw.TRACE_KB)) or b""
        events += [json.loads(line) for line in body.decode().splitlines() if line.strip()]
    assert [(e["type"], e["tool"], e["outcome"]) for e in events] == [("plug", "open", "ok"), ("plug", "navigate", "ok")]
    assert all(gw._TRACE_NONCE in it["file_id"] for it in chunks)        # this process's chunks, unique beside the owner's


def test_the_person_takes_the_browser_over_and_the_agent_waits(client, world):
    """The console's live view: a click hands the browser to the person, the agent's calls are held
    and told so, the session's route says who has it (and carries the live URL, nowhere else), and
    a hand-back lets the agent go on. The feed carries the notices without the URL."""
    reg, ven, posted = world
    reg.record = _record()
    hid = _harness(client)
    _include(client, hid)
    sid = _session_of(hid)
    tok = gw._mint_hosted_cred(hid, sid, _key(hid))
    published: list[dict] = []
    orig = gw._bus_publish
    gw._bus_publish = lambda org, h, member, s_, rid, ev: published.append({"harness": h, "sid": s_, "ev": ev})
    try:
        # no browser yet: the route says so, and nothing can be handed over
        assert client.get(f"/v1/sessions/{sid}/browser", headers=HEADERS).json() == {"session_id": sid, "open": False}
        assert client.post(f"/v1/sessions/{sid}/browser/control", json={"control": "user"}, headers=HEADERS).status_code == 404
        # the first call opens the browser: the feed learns it, the route carries the live URL
        assert _call(client, tok, "navigate", url="example.com")["isError"] is False
        kinds = [p["ev"]["type"] for p in published]
        assert kinds == ["browser.opened", "browser.call"], kinds
        assert all(p["harness"] == hid and p["sid"] == sid and "live_url" not in p["ev"] for p in published)
        info = client.get(f"/v1/sessions/{sid}/browser", headers=HEADERS).json()
        assert info["open"] is True and info["control"] == "agent" and info["last_tool"] == "navigate"
        assert info["viewport"] == {"w": 1280, "h": 800}                  # the screen's shape, for the card's frame
        assert info["live_url"].startswith("http") and info["session_minutes"] == gw.browser_plane.SESSION_CAP_MIN
        # the person takes over: the agent's next call waits for the hand-back, and past the wait's
        # bound answers (not as an error) that the person still has the browser; the record says who has it
        gw.BROWSER_HOLD_SLICE_S = 0.6
        assert client.post(f"/v1/sessions/{sid}/browser/control", json={"control": "user"}, headers=HEADERS).json()["control"] == "user"
        t0 = time.time()
        out = _call(client, tok, "get_url")
        assert out["isError"] is False and "still has the browser" in out["content"][0]["text"], out
        assert 0.5 <= time.time() - t0 < 5, "the call waited for the slice before answering"
        assert client.get(f"/v1/sessions/{sid}/browser", headers=HEADERS).json()["control"] == "user"
        assert [p["ev"]["type"] for p in published][-2:] == ["browser.control", "browser.held"]
        held_rows = [r for r in _rows(hid) if r["outcome"] == "held"]
        assert held_rows and held_rows[-1]["tool"] == "get_url" and json.loads(held_rows[-1]["detail"])["waited_s"] >= 0.5
        # an invalid hand is refused; a hand-back lets the agent go on
        assert client.post(f"/v1/sessions/{sid}/browser/control", json={"control": "nobody"}, headers=HEADERS).status_code == 400
        assert client.post(f"/v1/sessions/{sid}/browser/control", json={"control": "agent"}, headers=HEADERS).json()["control"] == "agent"
        assert _call(client, tok, "get_url")["content"][0]["text"] == "https://example.com/ (Example Domain)"
        assert [p["ev"]["type"] for p in published][-2:] == ["browser.control", "browser.call"]
        # another org cannot read the live URL or take the browser
        other = {**HEADERS, "x-harness-org": "someoneelse"}
        assert client.get(f"/v1/sessions/{sid}/browser", headers=other).status_code in (403, 404)
        assert client.post(f"/v1/sessions/{sid}/browser/control", json={"control": "user"}, headers=other).status_code in (403, 404)
    finally:
        gw._bus_publish = orig



def test_a_takeover_keeps_the_browser_alive_but_not_past_the_session_cap(client, world):
    """The reaper's idle clock counts the person's takeover, not only the agent's calls. A person
    who takes the browser over from the console's live view and browses without the agent calling
    kept the agent's `last_used` from moving, so the reaper stopped their live session under them
    at IDLE_S. The takeover is handed over through the real route, which is what writes
    `control_at`. Still reaped when BOTH clocks are old, and the session cap still fires whatever
    either clock says."""
    reg, ven, _ = world
    reg.record = _record()
    hid = _harness(client)
    _include(client, hid)
    sid = _session_of(hid)
    tok = gw._mint_hosted_cred(hid, sid, _key(hid))
    assert _call(client, tok, "navigate", url="example.com")["isError"] is False
    assert client.post(f"/v1/sessions/{sid}/browser/control", json={"control": "user"},
                       headers=HEADERS).json()["control"] == "user"
    rec = asyncio.run(browser_plane.registry.get(sid))
    assert float(rec["control_at"]) > 0, "the route writes the person's clock"
    # the agent has not called for longer than the idle bound, but the person has the browser
    rec["last_used"] -= browser_plane.IDLE_S + 1
    assert asyncio.run(browser_plane.expired_sessions()) == []
    # the person browsing moves neither clock (their browsing is in the vendor's live view): while they
    # hold it, it is not idle however old both clocks are
    rec["control_at"] -= browser_plane.IDLE_S + 1
    assert asyncio.run(browser_plane.expired_sessions()) == []
    # handed back to the agent with both clocks old: idle, as before
    assert client.post(f"/v1/sessions/{sid}/browser/control", json={"control": "agent"},
                       headers=HEADERS).json()["control"] == "agent"
    rec = asyncio.run(browser_plane.registry.get(sid))
    rec["last_used"] = rec["control_at"] = time.time() - browser_plane.IDLE_S - 1
    assert [(x["sid"], why) for x, why in asyncio.run(browser_plane.expired_sessions())] == [(sid, "idle")]
    rec["control"] = "user"
    # the cap is on the session's whole length and fires however fresh either clock is, held or not
    rec["last_used"] = rec["control_at"] = time.time()
    assert asyncio.run(browser_plane.expired_sessions()) == []
    rec["created"] -= browser_plane.SESSION_CAP_MIN * 60 + 1
    assert [why for _, why in asyncio.run(browser_plane.expired_sessions())] == ["session_cap"]


def test_a_harness_with_the_browser_tells_its_agent_to_use_it():
    """The agent's doc gets a Browser section when the harness includes the plugin, after its own
    instructions, and nothing when it does not (Codex opened a page with curl while the card
    stayed empty, hr-test 2026-09-27)."""
    assert gw._agent_doc_with_plugs("", []) == ""
    assert gw._agent_doc_with_plugs("Be brief.", ["a-plug-with-no-section"]) == "Be brief."   # github has its own since 2026-10-04
    doc = gw._agent_doc_with_plugs("Be brief.\n", ["browser"])
    assert doc.startswith("Be brief.\n\n## Browser\n") and "browser_navigate" in doc and "curl" in doc
    assert gw._agent_doc_with_plugs("", ["browser"]) == gw._BROWSER_GUIDE


# ── the operator's own browser ───────────────────────────────────────────────────────────────
def test_the_operators_own_browser_takes_the_vendors_place_whole(client, world, monkeypatch):
    """HR_BROWSER_CDP_URL: no vendor session, no charge, a context per harness session on the one
    browser, and the private-address rule lifted (a customer's crawler behind a headful Chrome on
    its own network, 2026-09-30)."""
    reg, ven, posted = world
    monkeypatch.setattr(browser_plane, "API_KEY", "")
    monkeypatch.setattr(browser_plane, "CDP_URL", "ws://chrome.lan:9222/devtools/browser/own")
    assert browser_plane.configured() and browser_plane.own_browser()
    assert browser_plane.pricing()["usd_per_unit"] == 0.0 and browser_plane.session_estimate_usd() == 0.0
    reg.record = _record()
    hid = _harness(client)
    _include(client, hid)
    sid1, sid2 = _session_of(hid), _session_of(hid)
    tok1, tok2 = gw._mint_hosted_cred(hid, sid1, _key(hid)), gw._mint_hosted_cred(hid, sid2, _key(hid))
    out = _call(client, tok1, "navigate", url="https://example.com/")
    assert out["isError"] is False, out
    assert ven.created == [] and ven.calls == []                      # the vendor was never asked
    own = browsers[-1]
    assert own.cdp == "ws://chrome.lan:9222/devtools/browser/own" and len(own.contexts) == 1
    # a private address is the operator's own network, not a page's trick: a resolved one, a
    # loopback literal and a .local name alike (the name rules refused the last two first)
    for url in ("http://intranet.example/", "http://127.0.0.1:3000/", "http://console.local/"):
        out = _call(client, tok1, "navigate", url=url)
        assert out["isError"] is False, (url, out)
    assert browser_plane.host_policy("127.0.0.1", [], ["127.0.0.1"], private_ok=True) == "a site this agent is not allowed to visit"
    assert browser_plane.host_policy("127.0.0.1", [], []) == "a private or local address"
    # the second session gets its own context on the same browser
    out = _call(client, tok2, "navigate", url="https://example.com/")
    assert out["isError"] is False and len(own.contexts) == 2
    rec = asyncio.run(browser_plane.registry.get(sid1))
    assert rec["vendor_id"] == "" and rec["live_url"] == ""
    figures = asyncio.run(browser_plane.close_session_browser(rec, browser_plane.sessions().get(sid1)))
    assert figures["usd"] == 0.0 and figures["usd_source"] == "own" and ven.stopped == []


def test_a_long_page_and_a_wide_snapshot_come_back_whole(monkeypatch):
    """A page's text past the old 20,000 characters, and a snapshot past the old 150 elements with long names and
    addresses, reach the agent whole; max_chars still asks for less, and says so. A failure's whole sentence too."""
    import types
    long = "word " * 30_000
    rows = [{"ref": f"e{i}", "role": "link", "name": "n" * 300, "href": "https://x.example/" + "p" * 500}
            for i in range(1, 401)]
    asked = []

    class Loc:
        first = property(lambda self: self)

        async def inner_text(self):
            return long

        async def click(self, timeout=None):
            raise RuntimeError("first line\n" + "detail " * 100)

        async def bounding_box(self):
            return None

    class Page:
        url = "https://example.com/"

        def locator(self, sel):
            return Loc()

        async def evaluate(self, js, arg=None):
            asked.append(arg)
            return rows if not arg else rows[:arg] + [{"truncated": True}]

        async def title(self):
            return "T"

    async def bump(*a, **k):
        return None
    monkeypatch.setattr(browser_plane.registry, "bump", bump)
    s = types.SimpleNamespace(sid="s1", page=Page(), pointer=None)
    assert asyncio.run(browser_plane.call(s, "extract_text", {})) == long.strip()
    cut = asyncio.run(browser_plane.call(s, "extract_text", {"max_chars": 500}))
    assert cut.startswith(long[:500]) and "leave max_chars out to read all of it" in cut
    snap = asyncio.run(browser_plane.call(s, "snapshot", {}))
    assert asked[-1] == 0 and snap.count(" link ") == 400 and "more elements" not in snap
    assert f'"{"n" * 300}" href=https://x.example/{"p" * 500}' in snap
    assert ".slice(0" not in browser_plane._SNAPSHOT_JS               # no name, address or value cut in the page
    with pytest.raises(browser_plane.BrowserToolError) as e:
        asyncio.run(browser_plane.call(s, "click", {"ref": "e1"}))
    assert str(e.value) == "The click did not land: first line\n" + "detail " * 100


_DOM_JS = r"""
const fs = require('fs');
const snapshot = eval(fs.readFileSync(0, 'utf8'));
const button = (name) => { const at = {}; return {tagName: 'BUTTON', innerText: name, hidden: false,
  getAttribute: (k) => (k in at ? at[k] : null), setAttribute: (k, v) => { at[k] = v; }, removeAttribute: (k) => { delete at[k]; },
  getBoundingClientRect() { return this.hidden ? {width: 0, height: 0} : {width: 80, height: 20}; }}; };
const all = ['Menu item', 'Save', 'Delete'].map(button);
global.getComputedStyle = () => ({visibility: 'visible', display: 'block'});
global.document = {querySelectorAll: (sel) => (sel === '[data-hr-ref]' ? all.filter((el) => el.getAttribute('data-hr-ref') !== null) : all)};
const holders = () => { const out = {}; for (const el of all) { const r = el.getAttribute('data-hr-ref'); if (r) (out[r] = out[r] || []).push(el.innerText); } return out; };
snapshot(0); const open = holders();
all[0].hidden = true; snapshot(0); const closed = holders();
all[0].hidden = false; snapshot(1); const first = holders();
console.log(JSON.stringify({open, closed, first}));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="node is not here")
def test_a_ref_stands_on_one_element_after_another_snapshot():
    """An element that was hidden by the second snapshot kept its ref from the first, so e1 was both the closed menu's
    item and the first button on the page, and a click on e1 went to the menu's item."""
    r = subprocess.run(["node", "-e", _DOM_JS], input=browser_plane._SNAPSHOT_JS, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert got["open"] == {"e1": ["Menu item"], "e2": ["Save"], "e3": ["Delete"]}
    assert got["closed"] == {"e1": ["Save"], "e2": ["Delete"]}
    assert got["first"] == {"e1": ["Menu item"]}              # max_elements=1: nothing past it keeps an old ref
