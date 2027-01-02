"""Opt-in cross-venv test. Run explicitly with HR_TEST_RUNNER_PYTHON and HR_BROWSER_USE_PYTHON.

The gateway's existing fake registry, vendor and page stand in for external services.
Only the origin changes between the gateway's generated plugs entry and the runner.
"""
import asyncio
import csv
import hashlib
import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_browser as browser  # noqa: E402
from test_browser import client, world  # noqa: E402,F401

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runner"))
from browser_use_history import NOTICE  # noqa: E402

gw = browser.gw
URL = "https://example.com/"
SECOND = "https://www.iana.org/domains/example"


def csv_action(index, messages, url):
    """Script only the local model. Derive the export from observations delivered to it."""
    if index == 1:
        return "browser_navigate", {"url": url}
    if index == 2:
        return "browser_extract_text", {}
    if index != 3:
        return None
    observations = [json.loads(m["content"])["text"] for m in messages if m["role"] == "tool"]
    tables = [list(csv.reader(io.StringIO(text), delimiter="\t"))
              for text in observations if text.startswith("id\t")]
    rows = tables[0]
    previous = ""
    if url == SECOND:
        regions = dict(tables[1])
        rows = [row + [regions[row[0]]] for row in rows]
        previous, = [m[1] for text in observations if (m := re.fullmatch(r"Saved items\.csv SHA256 ([0-9a-f]{64})", text))]
    return "write_csv", {"filename": "items.csv", "rows_json": json.dumps(rows), "previous_sha256": previous}


class LocalTransport(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        s = self.server
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        auth = self.headers.get("Authorization", "")
        if self.path == "/v1/mcp/plugs":
            # Forward exactly the relay's credential. Never add test administrator headers.
            response = s.client.post(self.path, json=data, headers={"authorization": auth})
            s.rpc.append((data, response.status_code))
            return self.reply(response.status_code, response.content)
        if self.path != "/v1/chat/completions" or auth != "Bearer " + s.key:
            return self.reply(403, b"{}")
        s.requests.append(data)
        action = None
        if s.export:
            action = csv_action(len(s.requests), data["messages"], s.page)
        elif len(s.requests) == 1:
            action = "browser_navigate", {"url": URL}
        elif len(s.requests) <= 1 + len(s.interactions):
            action = s.interactions[len(s.requests) - 2]
        message = {"role": "assistant", "content": "done"}
        if action:
            if s.revoke:
                # Revoke after discovery, before the driver can act.
                s.registry.record = browser._record("disabled", version=2)
            message.update(content=None, tool_calls=[{
                "id": "call_" + secrets.token_hex(8), "type": "function",
                "function": {"name": action[0], "arguments": json.dumps(action[1])}}])
        self.reply(200, json.dumps({
            "id": "local", "object": "chat.completion", "created": 1, "model": data["model"],
            "choices": [{"index": 0, "finish_reason": "tool_calls" if action else "stop", "message": message}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9},
        }).encode())

    def reply(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run_fixture(workspace, payload, *args):
    env = dict(HOME=str(workspace), HARNESS_WORKSPACE=str(workspace / "sessions"),
               HARNESS_SPOOL_DIR=str(workspace / "spool"), HR_WS_MARKER_DIR=str(workspace / "markers"),
               TMPDIR=str(workspace), PATH="/usr/bin:/bin", LANG="C.UTF-8",
               HR_BROWSER_USE_PYTHON=os.environ["HR_BROWSER_USE_PYTHON"])
    proc = subprocess.run([os.environ["HR_TEST_RUNNER_PYTHON"], "-IB",
                           str(ROOT / "runner/tests/browser_use_managed.py"), *args],
                          cwd=workspace, env=env, input=payload, stdout=subprocess.PIPE, timeout=100)
    if proc.returncode:
        raise AssertionError(f"Runner {args[0] if args else 'turn'} exited {proc.returncode}")
    return proc.stdout.decode()


def runner_roundtrip(s, job, workspace):
    plugs, = [entry for entry in job["mcp_servers"] if entry["name"] == "plugs"]
    path = urlsplit(plugs["url"]).path
    if path != "/v1/mcp/plugs" or not plugs.get("auth"):
        raise AssertionError("Expected a gateway-issued plugs capability")
    assert job["tools_disabled"] == (["browser_snapshot"] if s.export else ["browser_snapshot", "write_csv"])
    origin = f"http://127.0.0.1:{s.server_port}"
    if job["auth"]["base_url"] != origin + "/v1" or job["auth"]["api_key"] != s.key:
        raise AssertionError("Unexpected model route")
    job = dict(job, mcp_servers=[dict(plugs, url=origin + path)])
    s.rpc, s.requests = [], []
    output = run_fixture(workspace, json.dumps(job).encode())
    transcript = json.dumps(s.requests) + output
    if any(secret in transcript for secret in (plugs["auth"], browser.VENDOR_KEY, browser.CDP, s.key)):
        raise AssertionError("A credential or CDP address escaped")
    assert len(s.requests) == (4 if s.export else 2 + len(s.interactions))
    assert all(code in (200, 202) for _, code in s.rpc)
    assert any(msg["method"] == "tools/list" for msg, _ in s.rpc)
    calls = [{"name": "browser_navigate", "arguments": {"url": s.page}}]
    names = ["browser_navigate", "write_text"]
    if s.export:
        calls.append({"name": "browser_extract_text", "arguments": {}})
        names += ["browser_extract_text", "write_csv"]
    else:
        names += ["browser_type", "browser_click", "browser_press_key", "browser_scroll"]
        calls.extend({"name": name, "arguments": args} for name, args in s.interactions)
    assert [msg["params"] for msg, _ in s.rpc if msg["method"] == "tools/call"] == calls
    for req in s.requests:
        assert sorted(t["function"]["name"] for t in req["tools"]) == sorted(names)
    return json.loads(output.splitlines()[-1])


async def dispatch(s, hid, sid, resume, workspace, patch, vendor):
    """Use a fresh runner root each turn. The fixture holds the runner archive between turns."""
    workspace.mkdir(mode=0o700)
    (workspace / "sessions").mkdir(mode=0o700)
    vertex = await gw._harness_vertex(hid)
    backend = gw._backend_of_harness(vertex)
    gw._require_installed(backend)
    origin = f"http://127.0.0.1:{s.server_port}"
    endpoint = {"provider": "custom", "name": "local",
                "config": {"base_url": origin + "/v1", "api_format": "openai", "api_key": s.key},
                "models": [{"canonical": "local-chat", "provider_id": "local-chat"}]}
    patch.setattr(gw, "_integrations_doc", AsyncMock(return_value=[endpoint]))
    patch.setattr(gw, "_effective_model_map", AsyncMock(return_value={"local-chat": "local"}))
    # Test the local owner configuration with an ephemeral fixture key.
    patch.setattr(gw, "SANDBOX_TRUST", "owner")
    model = await gw._resolve_model_policy("local-chat", vertex, backend, browser.ORG)
    events, phases = [], []
    stopped = len(vendor.stopped)
    reply = None

    async def transport(path, session, method="POST", *, body=None, **kwargs):
        nonlocal reply
        assert session == sid
        if path == "/turn":
            assert method == "POST" and reply is None
            assert body["backend"] == "browser-use" and body["provider"] == "openai-api"
            assert body["model"] == model and body["resume_session_id"] == resume
            # Match _sandbox_json: check cancellation and session ownership before each start.
            await kwargs["before"]()
            reply = await asyncio.to_thread(runner_roundtrip, s, body, workspace)
            return reply["start"]
        assert method == "GET" and path == "/turn/" + reply["start"]["turn_id"]
        assert kwargs["params"]["since"] == 0
        assert len(vendor.stopped) == stopped
        assert (sid in browser.browser_plane.sessions()) == (not s.revoke)
        phases.append("terminal poll")
        return reply["poll"]

    async def hydrate(session, rec):
        assert session == sid
        if resume:
            archive, digest = s.saved
            await asyncio.to_thread(run_fixture, workspace, archive, "restore", resume, digest)
            print("checkpoint: restored into new workspace")
        phases.append("hydrate")

    async def checkpoint(session, rec, *, response_id):
        if failures:
            raise failures[0]
        assert session == sid and phases == ["hydrate", "terminal poll"]
        assert sid not in browser.browser_plane.sessions()
        assert len(vendor.stopped) == stopped + int(not s.revoke)
        output = await asyncio.to_thread(run_fixture, workspace, b"", "checkpoint", rec["cli_session_id"])
        archive = (workspace / "checkpoint.tgz").read_bytes()
        digest = output.splitlines()[-1]
        assert hashlib.sha256(archive).hexdigest() == digest
        s.saved = archive, digest
        print("checkpoint: archived with history outside Git")
        phases.append("checkpoint")

    async def emit(event):
        events.append(event)

    # The gateway normally catches transport errors for failover. Keep fixture errors visible.
    failures = []

    async def checked_transport(*args, **kwargs):
        try:
            return await transport(*args, **kwargs)
        except Exception as exc:
            failures.append(exc)
            raise

    patch.setattr(gw, "_sandbox_json", checked_transport)
    patch.setattr(gw, "_hydrate", hydrate)
    if s.export:
        async def sandbox(path, session, method):
            assert session == sid
            mode = {("/produced", "GET"): "produced", ("/produced/ack", "POST"): "ack"}[path, method]
            raw = await asyncio.to_thread(run_fixture, workspace, b"", mode, session)
            return httpx.Response(200, json=json.loads(raw.splitlines()[-1]))

        async def sandbox_file(session, path, limit):
            assert session == sid and path == "items.csv"
            target = workspace / "sessions" / "managed-browser-fixture" / path
            assert target.is_file() and not target.is_symlink() and target.stat().st_size <= limit
            data = target.read_bytes()
            return 200, data, "text/csv", len(data)

        patch.setattr(gw, "_sandbox", sandbox)
        patch.setattr(gw, "_sandbox_file", sandbox_file)
    else:
        patch.setattr(gw, "_collect_produced", AsyncMock(return_value=[]))
    patch.setattr(gw, "_step_checkpoint_maybe", lambda *args: None)
    patch.setattr(gw, "_checkpoint", checkpoint)
    translator = gw._RespTranslator("resp_" + secrets.token_hex(16), model, None, True, time.time(), sid=sid)
    prompt = "Open the example page."
    if s.export:
        prompt = ("Append region by id to items.csv from " if resume else "Save the table to items.csv from ") + s.page
    status, produced, rec = await gw._resp_execute(
        translator, org=browser.ORG, member="m@browser", sid=sid, backend=backend,
        chain=[], prompt=prompt, files_in=[], resume=resume, emit=emit,
        model_req=model, harness_id=hid, hv=vertex, max_step=6, timeout_s=60)
    if failures:
        raise failures[0]
    assert status == "completed" and rec["status"] == "done"
    if s.export:
        artifact, = [item for item in produced if item.get("filename") == "items.csv"]
        data = await gw._blob_get(f"containers/{sid}/{artifact['file_id']}", kb=gw.RESP_BLOB_KB)
        assert data and len(data) == artifact["bytes"]
        s.exports.append(list(csv.reader(io.StringIO(data.decode("utf-8")), strict=True)))
    assert phases == ["hydrate", "terminal poll", "checkpoint"]
    assert events and gw._translator_answer(translator).count(NOTICE) == int(bool(resume))
    assert rec["cli_session_id"] == reply["poll"]["session_id"]
    return rec["cli_session_id"]


def test_managed_browser_across_runner_restarts(client, world, monkeypatch, tmp_path):  # noqa: F811
    reg, vendor, _ = world
    reg.record = browser._record()
    monkeypatch.setenv("HR_BACKENDS_INSTALLED", "browser-use")
    hid = browser._harness(client, base="browser-use", ask_user=False, disabled_tools=["browser_snapshot", "write_csv"])
    # Exclude extract_text at the gateway, snapshot on the harness. Allow all four interactions.
    include = browser._post(client, f"/v1/harnesses/{hid}/servers/plugs",
                            {"plugs": ["browser"], "tools": {"browser": [
                                "navigate", "snapshot", "click", "type", "press_key", "scroll"]}})
    assert include.status_code == 200
    sid = browser._session_of(hid)
    invalid = browser._rpc(client, "invalid", "tools/list")
    assert invalid.status_code == 401 and not vendor.created
    marker = secrets.token_hex(16)
    monkeypatch.setitem(browser.SITES[URL], "title", marker)
    with ThreadingHTTPServer(("127.0.0.1", 0), LocalTransport) as s:
        s.client, s.registry, s.key = client, reg, secrets.token_hex(24)
        s.export, s.page = False, URL
        thread = threading.Thread(target=s.serve_forever, daemon=True)
        thread.start()
        resume = None
        try:
            for n in range(3):
                s.revoke = n == 2
                s.interactions = [
                    [("browser_type", {"selector": "input#q", "text": "example", "submit": False}),
                     ("browser_press_key", {"key": "Escape"})],
                    [("browser_scroll", {"direction": "down", "pixels": 300}),
                     ("browser_click", {"selector": "a.more"})],
                    [],
                ][n]
                with monkeypatch.context() as patch:
                    resume = asyncio.run(dispatch(s, hid, sid, resume, tmp_path / f"turn-{n}", patch, vendor))
                messages = s.requests[0]["messages"]
                if n:
                    assert NOTICE in str(messages[-1]["content"])
                    assert any(m["role"] == "tool" and marker in str(m["content"]) for m in messages)
                else:
                    assert marker not in str(messages)
                for reply, expected in zip(s.requests[2:], (("Typed 7 characters.", "Pressed Escape."),
                                                            ("Scrolled down 300 pixels.", "Clicked."), ())[n],
                                           strict=True):
                    result = [m for m in reply["messages"] if m["role"] == "tool"][-1]
                    assert expected in str(result["content"])
                results = [m for m in s.requests[1]["messages"] if m["role"] == "tool"]
                assert ("turned off" if s.revoke else marker) in str(results[-1]["content"])
                assert len(vendor.created) == min(n + 1, 2)
                if s.revoke:
                    assert browser._rows(hid)[-1]["outcome"] == "refused"
                else:
                    assert vendor.created[-1]["metadata"] == {"harness": hid, "session": sid}
                assert sid not in browser.browser_plane.sessions()
                assert vendor.stopped == ["bu_1", "bu_2"][:n + 1]
                if not s.revoke:
                    assert browser.browsers[-1].closed
                    stops = [r for r in browser._rows(hid) if r["tool"] == "session"]
                    assert len(stops) == n + 1
                    assert all(json.loads(r["detail"])["reason"] == "turn_end" for r in stops)
                print("managed browser:", ("navigation", "fresh browser and history", "revocation")[n], "passed")
        finally:
            s.shutdown()
            thread.join()


def test_two_page_csv(client, world, monkeypatch, tmp_path):  # noqa: F811
    reg, vendor, _ = world
    reg.record = browser._record()
    monkeypatch.setenv("HR_BACKENDS_INSTALLED", "browser-use")
    hid = browser._harness(client, base="browser-use", ask_user=False, disabled_tools=["browser_snapshot"])
    include = browser._post(client, f"/v1/harnesses/{hid}/servers/plugs",
                            {"plugs": ["browser"], "tools": {"browser": ["navigate", "extract_text", "snapshot"]}})
    assert include.status_code == 200
    sid = browser._session_of(hid)
    label = "Caf\u00e9 " + secrets.token_hex(5)
    first = [["id", "name"], ["A03", 'Aster, "North"'], ["A01", "Pine"], ["A02", label]]
    second = [["id", "region"], ["A02", "East"], ["A03", "West, Coast"], ["A01", "South"]]
    for page, rows in ((URL, first), (SECOND, second)):
        monkeypatch.setitem(browser.SITES[page], "text", "\n".join("\t".join(row) for row in rows))
    with ThreadingHTTPServer(("127.0.0.1", 0), LocalTransport) as s:
        s.client, s.registry, s.key = client, reg, secrets.token_hex(24)
        s.export, s.revoke, s.exports = True, False, []
        thread = threading.Thread(target=s.serve_forever, daemon=True)
        thread.start()
        resume = None
        try:
            for n, page in enumerate((URL, SECOND)):
                s.page = page
                with monkeypatch.context() as patch:
                    resume = asyncio.run(dispatch(s, hid, sid, resume, tmp_path / f"csv-{n}", patch, vendor))
                assert sid not in browser.browser_plane.sessions()
                assert len(vendor.created) == len(vendor.stopped) == n + 1
        finally:
            s.shutdown()
            thread.join()
    expected = [row + [region] for row, region in zip(first, ("region", "West, Coast", "South", "East"), strict=True)]
    assert s.exports == [first, expected]
    print("CSV: two gateway artifacts verified across restore")
