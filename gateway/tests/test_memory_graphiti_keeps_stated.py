"""Revising or forgetting a record on Graphiti never deletes the record.

Graphiti reads a copy of each stated record as an episode, and its extraction can link the record's own node to that
copy. Graphiti's remove_episode deletes a node only the removed episode mentions, so replacing a record's copy (a
revision) or dropping it (forget) deleted the record once the copy had been read: the PATCH answered 200 and the
record was gone (UHP conformance ME-05 and ME-06, measured on a live instance).

Our Graphiti server cuts those links before it removes an episode, and says which server it is on /check (`server`). On one
older than the gateway counts on, or that doesn't say, a change that deletes is refused before anything is touched, and the
same words are shown where the memory is opened. Driven against a fake server here; the
server's own change is read from its source, as test_memory_old_engine_servers does, since its graphiti-core is not
installed in this suite; scripts/memories-engines drives the server itself on its real packages and store."""
from __future__ import annotations

import ast
import asyncio
import json
import os
import sys

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import memory_graphiti as mg  # noqa: E402

run = asyncio.run
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MID, U, EP = "hmem_keep", "0b6a0d5e-1111-4222-8333-444455556666", "ep-copy-1"
WRITER = {"kind": "member", "id": "ada@example.com"}


class _Now(list):
    """What the server says, as it changes."""


def _node(text: str) -> dict:
    return {"uuid": U, "name": text[:120], "summary": text, "labels": ["Entity"], "group_id": MID,
            "created_at": "2026-11-15T08:00:00Z", "episodes": [EP],
            "attributes": {"hr_stated": "1", "hr_type": "fact", "hr_version": 1, "hr_written_at": "2026-11-15T08:00:00Z",
                           "hr_text": text, "hr_attributes": "{}", "hr_refs": "[]",
                           "hr_writer": json.dumps(WRITER)}}


CURRENT = {"ok": True, "server": mg.SERVER}
OLD = [{"ok": True}, {"ok": True, "server": mg.SERVER - 1}, {"ok": True, "server": "2"}, {"ok": True, "server": True}, [], 404]
UNREAD = [500, "no answer", "not json"]


def _engine(monkeypatch, says=CURRENT) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []
    state = {"node": _node("Quillon Freight renews its contract every March.")}

    def handle(req: httpx.Request) -> httpx.Response:
        path, m = req.url.path, req.method
        calls.append((m, path))
        if path == "/check":
            now = says[0] if isinstance(says, _Now) else says
            if now == "no answer":
                raise httpx.ConnectError("refused")
            if now == "not json":
                return httpx.Response(200, text="<html>")
            return httpx.Response(now, json={}) if type(now) is int else httpx.Response(200, json=now)
        if path.endswith(f"/groups/{MID}/pending"):
            return httpx.Response(200, json={"pending": 0})      # nothing left to read in the background
        if path.endswith(f"/groups/{MID}/episodes") and m == "GET":
            return httpx.Response(200, json=[{"uuid": EP, "name": mg.READ + U, "content": "Quillon Freight renews its contract every March.",
                                              "created_at": "2026-11-15T08:00:01Z", "group_id": MID}])
        if path.endswith(f"/groups/{MID}/nodes/{U}"):
            if m == "DELETE":
                state["gone"] = True
                return httpx.Response(200, json={"deleted": U})
            if state.get("gone"):
                return httpx.Response(404, json={"detail": "no such node"})     # a deleted node reads gone, as on our server
            if m == "PUT":
                b = json.loads(req.content)
                state["node"] = {**state["node"], "name": b.get("name"), "summary": b.get("summary"), "attributes": b.get("attributes")}
            return httpx.Response(200, json=state["node"])
        return httpx.Response(200, json={"uuid": "ep-new", "deleted": True, "ok": True})

    monkeypatch.setattr(mg, "transport", httpx.MockTransport(handle))
    mg._SERVERS.clear()
    return calls


def _copy_calls(calls) -> list[tuple[str, str]]:
    return [(m, p) for m, p in calls if f"/episodes/{EP}" in p]


def _text(words: str) -> dict:
    return {"content": [{"type": "text", "text": words}]}


def _g() -> mg.Graphiti:
    return mg.Graphiti("http://graphiti.test", "k")


CHANGES = {"revise": lambda g: g.revise(MID, mg.NODE + U, _text("Quillon Freight renews its contract every April."), WRITER),
           "forget": lambda g: g.forget(MID, mg.NODE + U, WRITER),
           "erase a record": lambda g: g.erase(MID, [mg.NODE + U]),
           "erase a conversation": lambda g: g.erase(MID, [mg.EPISODE + EP])}


def test_a_revision_and_a_forgetting_drop_the_copy_and_keep_the_record(monkeypatch):
    for change in ("revise", "forget"):
        calls = _engine(monkeypatch)
        out = run(CHANGES[change](_g()))
        assert out["id"] == mg.NODE + U and (out["version"] == 2 if change == "revise" else out["status"] == "forgotten")
        assert _copy_calls(calls) == [("DELETE", f"/groups/{MID}/episodes/{EP}")]           # what it taught goes with it
        assert not any(m == "DELETE" and "/nodes/" in p for m, p in calls)


@pytest.mark.parametrize("server", [mg.SERVER, mg.SERVER + 1])       # a newer one does what this version counts on too
def test_an_erase_takes_the_record_and_its_copy(monkeypatch, server):
    calls = _engine(monkeypatch, {"ok": True, "server": server})
    assert run(CHANGES["erase a record"](_g()))["erased"] == [mg.NODE + U]
    assert ("DELETE", f"/groups/{MID}/episodes/{EP}") in calls and ("DELETE", f"/groups/{MID}/nodes/{U}") in calls


# ── a server older than this version ───────────────────────────────────────────────────────────────────────────────
OLDER = "This memory's server is older than this version. Rebuild its image, then try again."
UNREACHED = "This memory's server couldn't be reached, so nothing was changed. Try again in a moment."
RECONNECT = "Graphiti refused this workspace's key: reconnect it."


@pytest.mark.parametrize("says, told", [*((x, OLDER) for x in OLD), *((x, UNREACHED) for x in UNREAD), (401, RECONNECT)], ids=str)
@pytest.mark.parametrize("change", CHANGES)
def test_a_change_that_deletes_is_refused_with_nothing_changed(monkeypatch, change, says, told):
    calls = _engine(monkeypatch, says)
    with pytest.raises(mg.mp.MemoryError) as e:
        run(CHANGES[change](_g()))
    assert (e.value.status, e.value.code) == (503, "memory_unavailable")
    assert e.value.message == told
    assert {m for m, _ in calls} == {"GET"}


def test_what_deletes_nothing_still_works_on_an_older_server(monkeypatch):
    calls = _engine(monkeypatch, {"ok": True})
    g = _g()
    assert run(g.get(MID, mg.NODE + U))["status"] == "active"
    assert run(g.revise(MID, mg.NODE + U, {"attributes": {"team": "a"}}, WRITER))["version"] == 2
    run(g.drop(MID))
    assert [x for x in calls if x[0] == "DELETE"] == [("DELETE", f"/groups/{MID}")]


def _asked(calls) -> int:
    return sum(1 for _, p in calls if p == "/check")


@pytest.mark.parametrize("change", CHANGES)
def test_every_change_that_deletes_asks_and_one_put_back_to_an_older_image_is_refused_at_once(monkeypatch, change):
    says = _Now([CURRENT])
    calls = _engine(monkeypatch, says)
    assert run(_g().server_notice()) == ""                                  # an answer the notice keeps is no answer for a change
    says[0] = {"ok": True}
    for n in (2, 3):
        with pytest.raises(mg.mp.MemoryError) as e:
            run(CHANGES[change](_g()))
        assert e.value.message == OLDER and _asked(calls) == n
    says[0] = CURRENT                                                       # and rebuilt again
    run(CHANGES[change](_g()))
    assert _asked(calls) == 4


def test_a_server_that_goes_down_before_the_change_begins_is_said_to_be_unreached(monkeypatch):
    for change in CHANGES:
        monkeypatch.setattr(mg, "transport", httpx.MockTransport(lambda req: httpx.Response(502)))
        with pytest.raises(mg.mp.MemoryError) as e:
            run(CHANGES[change](_g()))
        assert (e.value.status, e.value.message) == (503, UNREACHED)


def test_the_notice_asks_once_in_a_while_and_sees_a_rebuilt_server_soon(monkeypatch):
    now, says = [1000.0], _Now([{"ok": True}])
    monkeypatch.setattr(mg.time, "monotonic", lambda: now[0])
    calls = _engine(monkeypatch, says)
    assert [run(_g().server_notice()) for _ in range(3)] == [OLDER] * 3 and _asked(calls) == 1
    says[0] = CURRENT                                                       # its image is rebuilt
    now[0] += mg.OLDER_S
    assert [run(_g().server_notice()) for _ in range(3)] == [""] * 3 and _asked(calls) == 2
    now[0] += mg.CURRENT_S - 1
    assert run(_g().server_notice()) == "" and _asked(calls) == 2
    says[0] = {"ok": True}                                                  # an older image is started again
    now[0] += 1
    assert run(_g().server_notice()) == OLDER and _asked(calls) == 3
    assert run(mg.Graphiti("http://another.test").server_notice()) == OLDER and _asked(calls) == 4      # each server for itself


def test_a_server_that_could_not_be_asked_is_asked_again_at_once(monkeypatch):
    says = _Now(["no answer"])
    calls = _engine(monkeypatch, says)
    assert run(_g().server_notice()) == ""
    says[0] = {"ok": True}
    assert run(_g().server_notice()) == OLDER and _asked(calls) == 2


@pytest.mark.parametrize("says, told", [(CURRENT, ""), ({"ok": True, "server": mg.SERVER + 1}, ""), ({"ok": True}, mg.OLDER),
                                        (500, ""), (401, ""), ("no answer", "")], ids=str)
def test_the_engines_list_says_it_before_anything_is_refused(monkeypatch, says, told):
    """The memory's page and the choice of an engine show this `notice`. One that doesn't answer isn't called older."""
    import memory_routes as routes
    _engine(monkeypatch, says)

    async def who(request):
        return "org", None, "default", None

    class Off(mg.mp.Provider):
        id = "off"

        async def bind(self, org, workspace):
            raise mg.mp.MemoryError(503, "memory_unavailable", "not connected")

    class On(mg.Graphiti):
        async def bind(self, org, workspace):
            return _g()

    class Worded(mg.mp.Provider):
        id, notice = "worded", "It matches words only."
    monkeypatch.setattr(routes, "_who", who)
    monkeypatch.setattr(mg.mp, "PROVIDERS", {"graphiti": On(), "off": Off(), "worded": Worded()})
    got = {x["id"]: x.get("notice") for x in run(routes.providers(None))["data"]}
    assert got == {"graphiti": told or None, "off": None, "worded": "It matches words only."}


def test_our_server_cuts_a_stated_records_links_before_it_removes_an_episode():
    src = open(os.path.join(ROOT, "deploy", "memories", "graphiti", "server.py")).read()
    tree = ast.parse(src)
    fns = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)}
    body = ast.get_source_segment(src, fns["del_episode"])
    assert body.index("before_removal(g, uid)") < body.index("remove_episode(uid)")
    keep = ast.get_source_segment(src, fns["before_removal"])
    assert "hr_stated" in keep and "MENTIONS" in keep and "DELETE r" in keep
    # which server it is, where the gateway asks, and what a gateway from before that was answered reads
    consts = {t.id: n.value.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant) for t in n.targets}
    assert consts["SERVER"] == mg.SERVER
    assert all('"server": SERVER' in ast.get_source_segment(src, fns[x]) for x in ("check", "healthz"))
    assert '"keeps_stated_records": True' in ast.get_source_segment(src, fns["healthz"])


# ── a field of our own is never something extraction fills ──────────────────────────────────────────────────────────
import memory_plane as mp  # noqa: E402


@pytest.mark.parametrize("schema", [
    {"types": [{"name": "Account", "properties": [{"name": "hr_stated", "type": "text"}]}]},
    {"types": [{"name": "Account", "properties": [{"name": "HR_text", "type": "text"}]}]},
    {"types": [{"name": "hr_Account", "properties": []}]},
])
def test_a_schema_never_names_one_of_our_own_fields(schema):
    with pytest.raises(mp.MemoryError) as e:
        mp.schema_clean(schema)
    assert e.value.status == 422 and "reserved for HarnessRouter's own fields" in e.value.message
    ok = mp.schema_clean({"types": [{"name": "Account", "properties": [{"name": "region", "type": "text"}]}]})
    assert ok["types"][0]["properties"][0]["name"] == "region"


def test_our_server_never_extracts_into_one_of_our_fields_and_keeps_only_records_we_stated():
    src = open(os.path.join(ROOT, "deploy", "memories", "graphiti", "server.py")).read()
    tree = ast.parse(src)
    fns = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    assert 'fname.lower().startswith("hr_")' in ast.get_source_segment(src, fns["models_of"])   # a schema stored before
    assert '.get("hr_stated") == "1"' in ast.get_source_segment(src, fns["before_removal"])


@pytest.mark.parametrize("cleared_title", ["", None])
def test_revising_with_empty_title_clears_hr_title(monkeypatch, cleared_title):
    import asyncio
    import json
    import httpx
    import memory_graphiti as mg

    mid, uid, ep = "hmem_keep", "0b6a0d5e-1111-4222-8333-444455556666", "ep-copy-1"
    writer = {"kind": "member", "id": "ada@example.com"}
    state = {
        "node": {
            "uuid": uid,
            "name": "Initial Title",
            "summary": "Body text",
            "labels": ["Entity"],
            "group_id": mid,
            "created_at": "2026-11-15T08:00:00Z",
            "episodes": [ep],
            "attributes": {
                "hr_stated": "1",
                "hr_type": "fact",
                "hr_version": 1,
                "hr_written_at": "2026-11-15T08:00:00Z",
                "hr_title": "Initial Title",
                "hr_text": "Body text",
                "hr_attributes": "{}",
                "hr_refs": "[]",
                "hr_writer": json.dumps(writer),
            },
        }
    }
    requests = []

    def handle(req: httpx.Request) -> httpx.Response:
        requests.append((req.method, req.url.path))
        path, method = req.url.path, req.method
        if path == "/check":
            return httpx.Response(200, json={"ok": True, "server": mg.SERVER})
        if path.endswith(f"/groups/{mid}/pending"):
            return httpx.Response(200, json={"pending": 0})
        if path.endswith(f"/groups/{mid}/episodes") and method == "GET":
            return httpx.Response(200, json=[{"uuid": ep, "name": mg.READ + uid}])
        if path.endswith(f"/groups/{mid}/nodes/{uid}"):
            if method == "PUT":
                body = json.loads(req.content)
                state["node"] = {
                    **state["node"],
                    "name": body.get("name"),
                    "summary": body.get("summary"),
                    "attributes": body.get("attributes"),
                }
            return httpx.Response(200, json=state["node"])
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(mg, "transport", httpx.MockTransport(handle))
    monkeypatch.setattr(mg, "_SERVERS", {})

    async def scenario():
        store = mg.Graphiti("http://graphiti.test", "k")
        revised = await store.revise(mid, mg.NODE + uid, {"title": cleared_title}, writer)
        fetched = await store.get(mid, mg.NODE + uid)
        return revised, fetched

    revised, fetched = asyncio.run(scenario())
    assert revised["title"] == ""
    assert fetched is not None
    assert fetched["title"] == ""
    assert "hr_title" not in state["node"]["attributes"]
    assert ("DELETE", f"/groups/{mid}/episodes/{ep}") in requests


def test_history_keeps_empty_past_attributes(monkeypatch):
    import asyncio
    import json
    import httpx
    import memory_graphiti as mg
    import memory_hindsight as mh

    mid = "hmem_hist"
    uid = "1" * 32
    rid_g, rid_h = mg.NODE + uid, mh.PREFIX + uid
    writer = {"kind": "member", "id": "ada@example.com"}

    def make_kept(include_attrs: bool) -> str:
        snap = {
            "v": 1,
            "title": "t",
            "content": [{"type": "text", "text": "v1"}],
            "at": "2026-01-01T00:00:00.000Z",
            "by": writer,
            "world": {"valid_from": None, "valid_to": None},
        }
        if include_attrs:
            snap["attributes"] = {}
        return json.dumps([snap])

    # Snapshot with explicit empty attributes ({}) keeps {} instead of head["attributes"]
    kept_empty = make_kept(include_attrs=True)
    monkeypatch.setattr(mg, "transport", httpx.MockTransport(
        lambda req: httpx.Response(200, json=[]) if req.url.path.endswith("/episodes")
        else httpx.Response(200, json={
            "uuid": uid, "name": "t", "summary": "v2",
            "attributes": {
                "hr_stated": "1", "hr_type": "fact", "hr_version": 2,
                "hr_written_at": "2026-01-02T00:00:00.000Z",
                "hr_attributes": json.dumps({"team": "infra"}),
                "hr_versions": kept_empty,
            },
        })
    ))
    monkeypatch.setattr(mh, "transport", httpx.MockTransport(
        lambda req: httpx.Response(200, json={
            "id": rid_h, "tags": ["t:fact"], "original_text": "v2",
            "updated_at": "2026-01-02T00:00:00.000Z",
            "document_metadata": {
                "hr_stated": "1", "hr_type": "fact", "hr_version": "2",
                "hr_attributes": json.dumps({"team": "infra"}),
                "hr_versions": kept_empty,
            },
        })
    ))

    gp, hp = mg.Graphiti("http://graphiti.test", "k"), mh.Hindsight("http://hindsight.test", "k")
    g_hist = asyncio.run(gp.history(mid, rid_g))
    h_hist = asyncio.run(hp.history(mid, rid_h))
    h_as_of = asyncio.run(hp.get(mid, rid_h, as_of="2026-01-01T12:00:00.000Z"))

    assert [(v["version"], v["attributes"]) for v in g_hist] == [(1, {}), (2, {"team": "infra"})]
    assert [(v["version"], v["attributes"]) for v in h_hist] == [(1, {}), (2, {"team": "infra"})]
    assert h_as_of is not None and h_as_of["attributes"] == {}

    # Older snapshot omitting "attributes" still falls back to head["attributes"]
    kept_missing = make_kept(include_attrs=False)
    monkeypatch.setattr(mg, "transport", httpx.MockTransport(
        lambda req: httpx.Response(200, json=[]) if req.url.path.endswith("/episodes")
        else httpx.Response(200, json={
            "uuid": uid, "name": "t", "summary": "v2",
            "attributes": {
                "hr_stated": "1", "hr_type": "fact", "hr_version": 2,
                "hr_written_at": "2026-01-02T00:00:00.000Z",
                "hr_attributes": json.dumps({"team": "infra"}),
                "hr_versions": kept_missing,
            },
        })
    ))
    monkeypatch.setattr(mh, "transport", httpx.MockTransport(
        lambda req: httpx.Response(200, json={
            "id": rid_h, "tags": ["t:fact"], "original_text": "v2",
            "updated_at": "2026-01-02T00:00:00.000Z",
            "document_metadata": {
                "hr_stated": "1", "hr_type": "fact", "hr_version": "2",
                "hr_attributes": json.dumps({"team": "infra"}),
                "hr_versions": kept_missing,
            },
        })
    ))
    assert asyncio.run(gp.history(mid, rid_g))[0]["attributes"] == {"team": "infra"}
    assert asyncio.run(hp.history(mid, rid_h))[0]["attributes"] == {"team": "infra"}
