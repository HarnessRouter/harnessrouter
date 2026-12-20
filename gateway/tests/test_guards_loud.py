"""The resource guards that stay beside content handed on whole: high ceilings that are refused loudly, naming the
number and the size asked, retention that keeps the newest, and answers that start at a row and say where the next
starts. None of them cuts what is kept or shown in silence.

A record's history keeps its newest 500 versions. A standing record placed in the instructions keeps a 300-character
cap and says where the rest is. An observe call holds at most 256 KB of text. A recall answers a page of at most 100,
says when a larger limit was capped, and `next_offset` reads on until every record has been read once. An agent's
SELECT answers every row and starts at `offset`. A graph answers the caller's limit and says `truncated` past it. A
failed turn's reason is kept whole and scrubbed whole.
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import sys
import time

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as gw  # noqa: E402  (environment: conftest.py)
import memory_fixture  # noqa: E402
import memory_hindsight as hindsight  # noqa: E402
import memory_plane  # noqa: E402
import memory_routes  # noqa: E402
import memory_tools as mt  # noqa: E402

ORG = "org.guards"


def _h(member="ada@example.com"):
    return {"x-harness-internal": "test-internal-key", "x-harness-org": ORG, "x-harness-member": member}


@pytest.fixture(scope="module")
def client():
    memory_plane.PROVIDERS["fixture"] = memory_fixture.FixtureProvider()
    with TestClient(gw.app) as c:
        yield c


@pytest.fixture(autouse=True)
def _fresh_platform_secrets():
    gw._PLATFORM_SECRETS.clear()
    yield
    gw._PLATFORM_SECRETS.clear()


# ── a record's history: its newest 500 versions ─────────────────────────────────────────────────
def test_a_records_history_keeps_its_newest_500_versions_each_whole():
    kept = [{"v": i, "title": f"version {i}"} for i in range(1, 81)]
    meta = hindsight.Hindsight._meta({"type": "fact", "content": "now"}, {"kind": "member", "id": "m"}, 81, kept)
    assert json.loads(meta["hr_versions"]) == kept                            # 80: all of them, past the old 50
    many = [{"v": i, "title": "t" * 200} for i in range(1, 701)]
    meta = hindsight.Hindsight._meta({"type": "fact", "content": "now"}, {"kind": "member", "id": "m"}, 701, many)
    assert hindsight.MAX_KEPT_VERSIONS == 500 and json.loads(meta["hr_versions"]) == many[-500:]


# ── a standing record in the instructions: 300 characters, and says where the rest is ───────────
def test_a_long_standing_line_is_held_to_its_cap_and_says_so_and_a_short_one_is_whole():
    words = "Always answer in French and " + "keep every figure in euros " * 40
    person = {"kind": "member", "type": "person", "id": "ada@example.com"}
    line = mt._standing_line({"title": words, "written_by": person})
    flat = " ".join(words.split())
    assert mt.STANDING_CAP == 300 and line.endswith(" … (longer: recall it to read it whole)")
    assert flat[:300].rstrip() in line and flat not in line
    short = "Always answer in French."
    assert mt._standing_line({"title": short, "written_by": person}).endswith(short)
    noted = mt._noted_line({"title": words, "content": [{"type": "text", "text": words}],
                            "written_by": {"kind": "agent", "id": "a1"}})
    assert noted.endswith(mt.STANDING_MORE)


# ── a recall: pages of at most 100, `next_offset` reads on, every record once ───────────────────
class TiesShuffled(memory_fixture.FixtureProvider):
    """An engine that orders records it scores alike differently on every call: by how many it was asked for."""
    id = "fixture"

    async def recall(self, mid, req):
        res = await super().recall(mid, {**req, "limit": 10_000})
        got = res["results"]
        random.Random(int(req.get("limit") or 8)).shuffle(got)
        got.sort(key=lambda x: -x["score"])                      # by score, ties in the shuffled order
        return {**res, "results": got[: int(req.get("limit") or 8)]}


def _many(client, name, n, provider="fixture", words=lambda i: f"pelican fact number {i}"):
    mid = client.post("/v1/memories", headers=_h(), json={"provider": provider, "name": name}).json()["id"]
    ids = set()
    for i in range(n):
        r = client.post(f"/v1/memories/{mid}/records", headers=_h(), json={"type": "fact", "content": words(i)})
        assert r.status_code in (200, 201), r.text
        ids.add(r.json()["id"])
    return mid, ids


def _pages(ask, first: dict) -> tuple[list[str], list[dict]]:
    """Every page from `first` on, following next_offset: (the ids in the order read, each page's answer)."""
    seen, answers, body = [], [], dict(first)
    while True:
        got = ask(body)
        answers.append(got)
        seen += [x["record"]["id"] for x in got["results"]]
        if "next_offset" not in got:
            return seen, answers
        assert got["next_offset"] == body.get("offset", 0) + len(got["results"])
        body = {**first, "offset": got["next_offset"]}


def test_a_recall_past_100_is_answered_with_100_said_and_next_offset_reaches_every_record_once(client):
    mid, ids = _many(client, "Many", 250)

    def ask(body):
        r = client.post(f"/v1/memories/{mid}/recall", headers=_h(), json=body)
        assert r.status_code == 200, r.text[:300]
        return r.json()
    first = ask({"text": "pelican", "limit": 250})
    assert len(first["results"]) == 100 and first["next_offset"] == 100
    assert "limit:capped_at_100" in first["degraded"]
    seen, answers = _pages(ask, {"text": "pelican", "limit": 250})
    assert [len(a["results"]) for a in answers] == [100, 100, 50]
    assert len(seen) == len(set(seen)) == 250 and set(seen) == ids      # every record, once
    assert all("limit:capped_at_100" in a["degraded"] for a in answers)


def test_a_recall_of_100_or_fewer_answers_as_before_and_says_more_follow(client):
    mid, ids = _many(client, "Some", 40)

    def ask(body):
        return client.post(f"/v1/memories/{mid}/recall", headers=_h(), json=body).json()
    got = ask({"text": "pelican", "limit": 100})
    assert len(got["results"]) == 40 and "next_offset" not in got and got["degraded"] == []
    got = ask({"text": "pelican"})
    assert len(got["results"]) == 8 and got["next_offset"] == 8 and "limit:capped_at_100" not in got["degraded"]
    seen, _ = _pages(ask, {"text": "pelican", "limit": 15})
    assert len(seen) == len(set(seen)) == 40 and set(seen) == ids
    bad = client.post(f"/v1/memories/{mid}/recall", headers=_h(), json={"text": "pelican", "offset": -1})
    assert bad.status_code == 422 and bad.json()["error"]["param"] == "offset"


def test_records_an_engine_scores_alike_and_orders_differently_each_call_are_each_read_once(client, monkeypatch):
    monkeypatch.setitem(memory_plane.PROVIDERS, "fixture", TiesShuffled())
    mid, ids = _many(client, "Tied", 230, words=lambda i: f"heron {'grey' if i % 3 else 'blue'} number {i}")

    def ask(body):
        r = client.post(f"/v1/memories/{mid}/recall", headers=_h(), json=body)
        assert r.status_code == 200, r.text[:300]
        return r.json()
    for first in ({"text": "heron", "limit": 100}, {"query": "heron grey", "limit": 37},
                  {"filters": {"field": "type", "op": "eq", "value": "fact"}, "limit": 64}):
        seen, _ = _pages(ask, first)
        assert len(seen) == len(set(seen)) == 230 and set(seen) == ids, first


def test_the_agents_memory_recall_pages_the_same_way(client):
    mid, ids = _many(client, "Agent", 210)
    m = asyncio.run(memory_plane._load(ORG, mid))

    class PlaneSeam:
        async def entries(self):
            return [{"memory": {"id": mid, "name": "Agent", "description": ""}, "write": True, "default": True}]

        async def offers(self):
            return {"files": False, "queries": False, "operations": False, "languages": []}

        async def recall(self, at, body):
            return await memory_plane.recall(ORG, [m], body)

    def ask(body):
        text, err = asyncio.run(mt.call(PlaneSeam(), "memory_recall", {"memory": mid, **body}))
        assert not err, text
        return json.loads(text)
    first = ask({"text": "pelican", "limit": 250})
    assert len(first["results"]) == 100 and first["next_offset"] == 100 and "limit:capped_at_100" in first["degraded"]
    seen, answers = _pages(ask, {"text": "pelican", "limit": 250})
    assert [len(a["results"]) for a in answers] == [100, 100, 10]
    assert len(seen) == len(set(seen)) == 210 and set(seen) == ids
    small = ask({"text": "pelican", "limit": 5})
    assert len(small["results"]) == 5 and small["next_offset"] == 5 and "limit:capped_at_100" not in small["degraded"]
    tool = next(t for t in mt._TOOLS if t["name"] == "memory_recall")
    assert "next_offset" in tool["description"] and tool["inputSchema"]["properties"]["offset"]["minimum"] == 0


# ── an observe call: at most 256 KB of text, refused naming both ────────────────────────────────
def test_an_observe_call_past_256_kb_of_text_is_refused_naming_its_size_and_the_most(client):
    mid = client.post("/v1/memories", headers=_h(), json={"provider": "fixture", "name": "Observed"}).json()["id"]
    half = "y" * (128 * 1024)
    over = {"episodes": [{"content": [{"type": "text", "role": "user", "text": half}]},
                         {"content": [{"type": "text", "role": "user", "text": half + "z"}]}]}
    r = client.post(f"/v1/memories/{mid}/observe", headers=_h(), json=over)
    assert r.status_code == 413 and r.json()["error"]["code"] == "memory_too_large"
    said = r.json()["error"]["message"]
    assert f"{256 * 1024 + 1:,} bytes" in said and f"{memory_routes.OBSERVE_TEXT_MAX:,}" in said
    within = {"episodes": [{"content": [{"type": "text", "role": "user", "text": half}]}]}
    assert client.post(f"/v1/memories/{mid}/observe", headers=_h(), json=within).status_code == 200


# ── an agent's SELECT: every row, `offset` starts at a row, `next_offset` only for a cut answer ──
def test_an_agents_select_answers_every_row_and_offset_only_adds():
    rows = [[i] for i in range(5_000)]
    page = gw._db_agent_page({"columns": ["n"], "rows": rows, "row_count": len(rows), "truncated": False}, 0)
    assert page["rows"] == rows and "next_offset" not in page
    later = gw._db_agent_page({"columns": ["n"], "rows": rows, "row_count": len(rows), "truncated": False}, 4_000)
    assert later["rows"] == rows[4_000:] and later["offset"] == 4_000 and later["row_count"] == 1_000
    cut = gw._db_agent_page({"columns": ["n"], "rows": rows[:10], "row_count": 10, "truncated": True}, 0)
    assert cut["next_offset"] == 10 and "offset 10" in cut["note"]
    query = next(t for t in gw._DB_MCP_TOOLS if t["name"] == "query")
    assert query["inputSchema"]["properties"]["offset"]["minimum"] == 0


# ── a failed turn's reason: whole, and scrubbed whole ───────────────────────────────────────────
KEY = "Zq9vLr3TmK8wPx2Yh7Nc4Bd6Fg1Jk5WsTt"            # the connection's own key, of no known shape
TURN_SECRET = "deskEnvSecret0123456789abc"           # a secret value the turn carries
OWN = "pfXq7Lm2Vn9Rt4Ws8Yb3Kd6Hj"                     # this instance's own credential
CODE = "482915"                                      # a secret answer the person gave, six digits
HDR = "teamHeaderValue7Qx2Lp"                        # a value the request's declared header passed in
RAW = ("Error: 401 from provider. " + "context line " * 4_000
       + f"request echoed: Authorization: {KEY} DESK_TOKEN={TURN_SECRET} own={OWN} code={CODE} team={HDR} "
       + f"and a slice {KEY[3:30]} end")


def _a_turn_the_runner_failed(monkeypatch):
    async def sandbox_json(path, sid, method="POST", body=None, **kw):
        if path == "/turn":
            return {"turn_id": "t1", "status": "running"}
        if path == "/turn/t1":
            return {"status": "failed", "done": True, "error": RAW, "events": [], "n_total": 0,
                    "error_detail": {"tool": "bash", "exception": f"raised with {KEY}"}}
        return {}

    async def nothing(*a, **kw):
        return None

    async def get_connection(org, name):
        return ({"provider": "anthropic", "base_url": "https://proxy.example/v1", "api_key": KEY}, "tenant-1")

    async def harness_plugins(*a, **kw):
        return ([], [], [], [], [])

    async def harness_env(*a, **kw):
        return ({"DESK_TOKEN": TURN_SECRET, "TEAM": HDR}, ["DESK_TOKEN"])

    async def false(*a, **kw):
        return False

    async def empty(*a, **kw):
        return []

    for name, fn in (("_sandbox_json", sandbox_json), ("_vertex_get", nothing), ("_vertex_upsert", nothing),
                     ("_hydrate", nothing), ("_harness_plugins", harness_plugins), ("_harness_env", harness_env),
                     ("_image_auth", nothing), ("_get_connection", get_connection),
                     ("_auth_from_conn", lambda *a, **k: {"api_key": KEY, "base_url": "https://proxy.example/v1"}),
                     ("_turn_cancelled", false), ("_turn_relay_refusal", nothing), ("_collect_produced", empty),
                     ("_blob_put", nothing), ("_checkpoint", nothing), ("_trace_finalize", nothing),
                     ("_browser_close", nothing), ("_recover_trace_cursor", nothing), ("_trace_flush", nothing)):
        monkeypatch.setattr(gw, name, fn)
    monkeypatch.setattr(gw, "RESP_POLL_S", 0)
    monkeypatch.setattr(gw.control_store, "enabled", lambda: False)
    monkeypatch.setenv("HR_TEST_VENDOR_API_KEY", OWN)
    tr = gw._RespTranslator("resp_guard", "m", None, True, time.time())
    status, _produced, rec = asyncio.run(gw._resp_execute(
        tr, org=ORG, member="me@local", sid="sess_guard", backend="claude", chain=["anthropic"],
        prompt="hi", files_in=[], resume=None, emit=lambda ev: asyncio.sleep(0),
        hdr_vals={"x-team": HDR}, extra_env={"HR_INPUT_REQ_1": CODE}, extra_secret=["HR_INPUT_REQ_1"]))
    return status, rec


def test_a_failed_turns_reason_is_kept_whole_and_scrubbed_whole_of_the_key_the_turns_values_and_the_platforms(
        monkeypatch, capsys):
    status, rec = _a_turn_the_runner_failed(monkeypatch)
    assert status == "failed"
    kept = rec["tried"][-1]["error"]
    for secret in (KEY, KEY[3:30], TURN_SECRET, OWN, CODE, HDR):
        assert secret not in kept, secret
    assert "code=[redacted]" in kept and "team=…" in kept
    assert kept.startswith("Error: 401 from provider.") and kept.endswith(" end") and len(kept) > 50_000
    said = gw._turn_failure_message(rec)
    assert KEY not in said and TURN_SECRET not in said and OWN not in said and "and a slice … end." in said
    assert "own=[redacted]" in kept                                          # the platform's own, by its name
    assert KEY not in json.dumps(rec["error_detail"]) and rec["error_detail"]["tool"] == "bash"
    out = capsys.readouterr().out
    assert KEY not in out and TURN_SECRET not in out and OWN not in out


def test_a_turns_short_secret_answer_and_its_header_values_are_secrets_of_the_turn_too():
    body = {"env": {"HR_INPUT_REQ_1": "4829", "SHORT": "abc"}, "env_secret": ["HR_INPUT_REQ_1", "SHORT"]}
    got = gw._turn_body_secrets(body, {"x-team": "teamHeaderValue7Qx2Lp"})
    assert "4829" in got and "teamHeaderValue7Qx2Lp" in got and "abc" not in got
    assert gw._error_words("code 4829 and team teamHeaderValue7Qx2Lp", *got) == "code [redacted] and team …"


# ── a graph: the caller's limit, `truncated` past it, the read bounded by its scan ──────────────
def test_a_graph_answers_the_callers_limit_and_says_truncated_past_it(client):
    mid = client.post("/v1/memories", headers=_h(), json={"provider": "fixture", "name": "Graphed"}).json()["id"]
    for i in range(30):
        client.post(f"/v1/memories/{mid}/records", headers=_h(), json={"type": "fact", "content": f"node {i}"})
    some = client.post(f"/v1/memories/{mid}/graph", headers=_h(), json={"limit": 10}).json()
    assert len(some["nodes"]) == 10 and some["truncated"] is True
    every = client.post(f"/v1/memories/{mid}/graph", headers=_h(), json={"limit": 600}).json()
    assert len(every["nodes"]) == 30 and every["truncated"] is False
    assert memory_plane.GRAPH_SCAN == 2000
