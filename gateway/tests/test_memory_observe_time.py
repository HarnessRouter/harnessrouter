"""Observed episode times reach providers that store metadata/frontmatter."""
from __future__ import annotations

import asyncio
import json
import os
import sys

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import memory_mem0  # noqa: E402
import memory_plane  # noqa: E402
import memory_reme  # noqa: E402


run = asyncio.run
VALID_FROM = "2023-04-05T06:07:08+00:00"
VALID_TO = "2023-04-06T06:07:08+00:00"
WRITER = {"kind": "member", "id": "ada@example.com"}
EPISODES = [
    {"content": [{"type": "text", "role": "user", "text": "timed"}],
     "time": {"valid_from": VALID_FROM, "valid_to": VALID_TO}},
    {"content": [{"type": "text", "role": "user", "text": "untimed"}]},
]


def _sent(monkeypatch, module, answer):
    calls = []

    def handle(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else None
        calls.append((req.url.path, body))
        return httpx.Response(200, json=answer(req.url.path, body))

    monkeypatch.setattr(module, "transport", httpx.MockTransport(handle))
    return calls


def test_mem0_platform_observe_passes_only_an_episodes_valid_from(monkeypatch):
    calls = _sent(monkeypatch, memory_mem0, lambda path, body: {"event_id": str(len(calls))})
    run(memory_mem0.Mem0("key").observe("hmem_a", EPISODES, WRITER))

    metadata = [body["metadata"] for path, body in calls if path == "/v3/memories/add/"]
    valid_from = memory_mem0._RESERVED + "valid_from"
    valid_to = memory_mem0._RESERVED + "valid_to"
    assert metadata[0][valid_from] == VALID_FROM
    assert valid_from not in metadata[1]
    assert all(valid_to not in item for item in metadata)


def test_mem0_server_observe_passes_only_an_episodes_valid_from(monkeypatch):
    calls = _sent(monkeypatch, memory_mem0, lambda path, body: {"results": []})
    run(memory_mem0.Mem0Server("key", "http://mem0.test").observe("hmem_a", EPISODES, WRITER))

    metadata = [body["metadata"] for path, body in calls if path == "/memories"]
    valid_from = memory_mem0._RESERVED + "valid_from"
    valid_to = memory_mem0._RESERVED + "valid_to"
    assert metadata[0][valid_from] == VALID_FROM
    assert valid_from not in metadata[1]
    assert all(valid_to not in item for item in metadata)


def test_reme_observe_reads_back_only_an_episodes_valid_from(monkeypatch):
    files = {}

    def frontmatter(raw):
        head = raw.split("---\n", 1)[1].split("\n---", 1)[0]
        return {key: json.loads(value) for key, value in (line.split(": ", 1) for line in head.splitlines())}

    def answer(path, body):
        if path == "/save":
            files[body["path"]] = body["content"]
            return {"success": True}
        if path == "/auto_memory":
            made = f"daily/note-{len(files)}.md"
            files[made] = '---\nname: "Derived note"\n---\n\nRemembered.'
            return {"success": True, "metadata": {"path": made}}
        if path == "/move":
            files[body["dst_path"]] = files.pop(body["src_path"])
            return {"success": True}
        if path == "/frontmatter_update":
            raw = files[body["path"]]
            files[body["path"]] = memory_reme.ReMe._text(
                {**frontmatter(raw), **body["metadata"]}, memory_reme.ReMe._body(raw))
            return {"success": True}
        if path == "/list":
            return {"success": True, "metadata": {"items": list(files)}}
        if path == "/stat":
            raw = files.get(body["path"])
            return {"success": True, "metadata": {"exists": raw is not None,
                                                     "frontmatter": frontmatter(raw) if raw is not None else {}}}
        if path == "/load":
            return {"success": True, "answer": files[body["path"]]}
        return {"success": False, "metadata": {}}

    _sent(monkeypatch, memory_reme, answer)
    reme = memory_reme.ReMe("http://reme.test")
    observed = run(reme.observe("hmem_a", EPISODES, WRITER))
    records = [run(reme.get("hmem_a", item["id"])) for item in observed["records"]]

    assert records[0]["time"]["valid_from"] == VALID_FROM
    assert records[0]["time"]["valid_to"] is None
    assert records[1]["references"] == [{"rel": "derived_from", "memory_id": "hmem_a",
                                          "record_id": records[0]["id"]}]
    assert records[1]["time"]["valid_from"] == VALID_FROM
    assert records[1]["time"]["valid_to"] is None
    assert records[2]["time"]["valid_from"] is None
    assert records[2]["time"]["valid_to"] is None
    assert records[3]["references"] == [{"rel": "derived_from", "memory_id": "hmem_a",
                                          "record_id": records[2]["id"]}]
    assert records[3]["time"]["valid_from"] is None
    assert records[3]["time"]["valid_to"] is None
    saved = [raw for path, raw in files.items() if "/episodes/" in path]
    assert "hr_valid_to" not in "\n".join(saved)


def test_fact_times_without_a_zone_compare_as_utc():
    midnight = memory_plane._instant("2026-01-01T00:00:00Z")
    assert memory_plane._instant("2026-01-01") == midnight
    assert memory_plane._instant("2026-01-01T00:00:00") == midnight
    assert memory_plane._instant("2026-01-01T05:30:00+05:30") == midnight
    assert memory_plane._instant("0001-01-01") == memory_plane._instant("0001-01-01T00:00:00Z")
