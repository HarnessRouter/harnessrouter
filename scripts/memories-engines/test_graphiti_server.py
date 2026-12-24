"""deploy/memories/graphiti/server.py on the packages its image installs and its real store, in a temporary folder: removing
what Graphiti read never removes a record somebody saved by hand, and a store that fails is never answered as a record that is
gone. Only the models are stand-ins, and no network is used.

Graphiti's remove_episode deletes every entity only that episode mentions, a saved record too, and has a model write a new
summary for one that others still mention. The gateway's tests drive its adapter against a fake server; here the server is the
real one, and the gateway's own adapter calls it. By hand, as .github/workflows/tests.yml does (memories-graphiti):

  sed -n 's/^RUN pip install --no-cache-dir //p' deploy/memories/graphiti/Dockerfile | xargs pip install pytest
  python -c "import ladybug; ladybug.Connection(ladybug.Database(':memory:')).execute('INSTALL FTS')"
  python -m pytest scripts/memories-engines -q"""
import asyncio
import importlib.util
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from graphiti_core.cross_encoder.client import CrossEncoderClient
from graphiti_core.edges import EntityEdge, EpisodicEdge
from graphiti_core.embedder.client import EMBEDDING_DIM, EmbedderClient
from graphiti_core.llm_client import LLMClient, LLMConfig
from graphiti_core.nodes import EntityNode, EpisodeType, EpisodicNode

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "gateway"))
import memory_graphiti as mg  # noqa: E402

SERVER = os.environ.get("GRAPHITI_SERVER_PY") or str(ROOT / "deploy" / "memories" / "graphiti" / "server.py")
G, NOW = "hmem_keep", datetime(2026, 1, 2, tzinfo=timezone.utc)
SAVED = {"hr_stated": "1", "hr_type": "fact", "hr_text": "in Ada's own words", "hr_versions": "[]"}
WRITER = {"kind": "member", "id": "ada@example.com"}


class Llm(LLMClient):
    """Finds nothing in what it reads, and answers REWRITTEN for every summary it is asked for."""
    async def _generate_response(self, messages, response_model=None, max_tokens=0, model_size=None, **kw):
        return {"extracted_entities": [], "edges": [], "summaries": [{"name": n, "summary": "REWRITTEN"} for n in ("drawn", "saved")]}


class Embed(EmbedderClient):
    async def create(self, input_data):
        return [0.1] * EMBEDDING_DIM


class Rank(CrossEncoderClient):
    async def rank(self, query, passages):
        return [(p, 1.0) for p in passages]


@pytest.fixture()
def web(tmp_path, monkeypatch):
    monkeypatch.setenv("GRAPHITI_DATA", str(tmp_path))
    monkeypatch.delenv("GRAPHITI_API_KEY", raising=False)
    spec = importlib.util.spec_from_file_location("graphiti_server_real_store", SERVER)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "_clients", lambda: (Llm(LLMConfig(api_key="none")), Rank(), Embed()))
    with TestClient(mod.app, raise_server_exceptions=False) as c:
        c.mod = mod
        yield c
    sys.modules.pop(spec.name, None)


def mention(c, ep, nodes):
    """The links Graphiti's extraction leaves from an episode to what it found in it."""
    async def go():
        g = await c.mod.ready(G)
        for n in nodes:
            await EpisodicEdge(source_node_uuid=ep, target_node_uuid=n, group_id=G, created_at=NOW).save(g.driver)
    c.portal.call(go)


def episode(c, words, mentions, facts=()):
    """What Graphiti leaves behind after reading `words`: the episode, what it mentions, and the facts it supports."""
    async def go():
        g = await c.mod.ready(G)
        ep = EpisodicNode(uuid=str(uuid.uuid4()), name=words, group_id=G, source=EpisodeType.message, source_description="t",
                          content=words, created_at=NOW, valid_at=NOW, entity_edges=list(facts))
        await ep.save(g.driver)
        for f in facts:
            e = await EntityEdge.get_by_uuid(g.driver, f)
            e.episodes = [*(e.episodes or []), ep.uuid]
            await e.load_fact_embedding(g.driver)
            await e.save(g.driver)
        return ep.uuid
    ep = c.portal.call(go)
    mention(c, ep, mentions)
    return ep


def node(c, name, attributes=None):
    r = c.post("/nodes", json={"group_id": G, "name": name, "summary": f"{name} summary", "attributes": attributes or {}})
    assert r.status_code == 200, r.text
    return r.json()["uuid"]


def standing(c, kind="nodes"):
    r = c.get(f"/groups/{G}/{kind}")
    assert r.status_code == 200, r.text
    return {x["uuid"]: x for x in r.json()}


def erase(c, ep):
    return c.delete(f"/groups/{G}/episodes/{ep}").status_code


def test_these_are_the_packages_the_image_installs():
    pins = dict(re.findall(r"([a-z-]+)==([\d.]+)", (ROOT / "deploy" / "memories" / "graphiti" / "Dockerfile").read_text()))
    assert set(pins) >= {"graphiti-core", "ladybug"} and {k: version(k) for k in pins} == pins


# ── erasing a conversation ─────────────────────────────────────────────────────────────────────────────────────────
def test_a_saved_record_only_this_conversation_mentions_stays_as_it_was(web):
    saved, drawn = node(web, "saved", SAVED), node(web, "drawn")
    ep = episode(web, "about both", [saved, drawn])
    before = standing(web)
    assert before[saved]["episodes"] == [ep] == before[drawn]["episodes"]
    assert erase(web, ep) == 200
    assert standing(web) == {saved: {**before[saved], "episodes": []}}      # what was only drawn from it goes
    assert standing(web, "episodes") == {}


def test_a_saved_record_other_conversations_mention_keeps_its_own_words(web):
    saved, drawn = node(web, "saved", SAVED), node(web, "drawn")
    gone, left = episode(web, "one", [saved, drawn]), episode(web, "two", [saved, drawn])
    before = standing(web)
    assert erase(web, gone) == 200
    after = standing(web)
    assert after[saved] == {**before[saved], "episodes": [left]}
    assert after[drawn]["episodes"] == [left] and after[drawn]["summary"] == "REWRITTEN"


def test_a_fact_only_this_conversation_taught_goes_also_between_saved_records(web):
    a, b = node(web, "saved", SAVED), node(web, "saved too", SAVED)
    one, both = (web.post("/edges", json={"group_id": G, "source": a, "target": b, "name": "KNOWS", "fact": x}).json()["uuid"]
                 for x in ("only one", "two of them"))
    gone, left = episode(web, "one", [a, b], [one, both]), episode(web, "two", [a, b], [both])
    assert erase(web, gone) == 200
    assert set(standing(web, "edges")) == {both} and set(standing(web)) == {a, b} and set(standing(web, "episodes")) == {left}


def test_only_our_own_mark_keeps_a_record(web):
    """Anything else in that field was not written by HarnessRouter."""
    other = node(web, "drawn", {"hr_stated": "yes"})
    assert erase(web, episode(web, "one", [other])) == 200 and standing(web) == {}


def test_nothing_is_removed_when_what_the_conversation_mentions_cannot_be_read(web, monkeypatch):
    """The store fails once, on the read that finds the saved records: going on would remove them."""
    saved = node(web, "saved", SAVED)
    ep = episode(web, "one", [saved])
    real, failed = EpisodicNode.get_by_uuid, []

    async def once(driver, uid):
        if not failed:
            failed.append(uid)
            raise RuntimeError("the store is busy")
        return await real(driver, uid)
    monkeypatch.setattr(EpisodicNode, "get_by_uuid", once)
    assert erase(web, ep) == 500 and failed == [ep]
    assert set(standing(web)) == {saved} and set(standing(web, "episodes")) == {ep}
    assert erase(web, ep) == 200 and set(standing(web)) == {saved}          # asked again, it is done


HERS = "only the first one said this"


def shared(c):
    """An entity two conversations mention, whose summary and attributes have the first one's words, and one only the first
    mentions."""
    both, alone = node(c, "drawn", {"seats": HERS, "hr_note": "ours"}), node(c, HERS)

    async def go():
        g = await c.mod.ready(G)
        n = await EntityNode.get_by_uuid(g.driver, both)
        n.summary = HERS
        await n.save(g.driver)
    c.portal.call(go)
    return both, episode(c, HERS, [both, alone]), episode(c, "two", [both])


def everything(c):
    return "".join(str(standing(c, k)) for k in ("nodes", "edges", "episodes"))


def test_no_word_of_a_conversation_stays_in_a_summary_when_the_model_is_away(web, monkeypatch):
    """Graphiti has a model write a shared entity's summary again. When that fails it keeps the old one and says nothing."""
    both, gone, left = shared(web)
    assert HERS in standing(web)[both]["summary"]

    async def away(self, *a, **k):
        raise RuntimeError("the model is away")
    monkeypatch.setattr(Llm, "_generate_response", away)
    assert erase(web, gone) == 200
    assert HERS not in everything(web)
    assert set(standing(web)) == {both} and standing(web)[both]["name"] == "drawn" and set(standing(web, "episodes")) == {left}


def test_an_attribute_goes_from_the_entity_its_history_and_the_search_and_a_saved_records_stay(web, memory):
    both, gone, _ = shared(web)
    saved = node(web, "saved", {**SAVED, "hr_attributes": '{"seats": "forty"}', "region": "north"})
    mention(web, gone, [saved])
    before = standing(web)
    ask = {"group_id": G, "query": "drawn", "limit": 10}
    assert before[both]["attributes"]["seats"] == HERS and HERS in web.post("/search", json=ask).text

    async def go():
        assert (await memory.erase(G, [mg.EPISODE + gone]))["erased"] == [mg.EPISODE + gone]
        return await memory.get(G, mg.NODE + both), await memory.history(G, mg.NODE + both)
    assert HERS not in str(asyncio.run(go()))
    found = web.post("/search", json=ask)
    assert both in {n["uuid"] for n in found.json()["nodes"]} and HERS not in found.text
    after = standing(web)
    assert after[both]["attributes"] == {"hr_note": "ours"} and after[both]["labels"] == before[both]["labels"]
    assert after[saved]["attributes"] == before[saved]["attributes"] and after[saved]["summary"] == before[saved]["summary"]


def test_a_fact_another_conversation_supports_keeps_its_words(web):
    """Graphiti never writes a fact's sentence again: a conversation that says the same is only added to it."""
    a, b = node(web, "one"), node(web, "two")
    e = web.post("/edges", json={"group_id": G, "source": a, "target": b, "name": "KNOWS", "fact": "one knows two"}).json()["uuid"]
    first = episode(web, "first", [a, b], [e])
    second = episode(web, "second", [a, b], [e])
    assert erase(web, first) == 200
    left = standing(web, "edges")[e]
    assert left["fact"] == "one knows two" and left["episodes"] == [second]


def test_a_removal_cut_at_any_step_leaves_no_word_once_it_is_asked_for_again(web, monkeypatch):
    real, on = web.mod.Store.execute_query, {"left": None}

    async def cut(self, *a, **k):
        if on["left"] is not None:
            on["left"] -= 1
            if on["left"] < 0:
                on["left"] = None
                raise RuntimeError("the store stopped")
        return await real(self, *a, **k)
    monkeypatch.setattr(web.mod.Store, "execute_query", cut)
    answers = []
    for step in range(60):
        both, gone, left = shared(web)
        on["left"] = step
        answers.append(erase(web, gone))
        finished, on["left"] = on["left"] is not None, None
        if answers[-1] != 200:
            assert erase(web, gone) in (200, 404), step                 # 404: the cut came after the episode was gone
        assert HERS not in everything(web), step
        assert both in standing(web) and set(standing(web, "episodes")) == {left}, step
        assert web.delete(f"/groups/{G}").status_code == 200
        if finished:
            break
    assert finished and len(answers) > 10 and answers[0] == 500


# ── the record itself, through the gateway's adapter ───────────────────────────────────────────────────────────────
class ToServer(httpx.AsyncBaseTransport):
    """The adapter's calls, answered by the server above, which runs on a loop of its own."""
    def __init__(self, c):
        self.c = c

    async def handle_async_request(self, request):
        body = await request.aread()
        r = await asyncio.to_thread(self.c.request, request.method, request.url.raw_path.decode(), content=body, headers=dict(request.headers))
        return httpx.Response(r.status_code, content=r.content, headers={"content-type": "application/json"})


@pytest.fixture()
def memory(web, monkeypatch):
    monkeypatch.setattr(mg, "transport", ToServer(web))
    monkeypatch.setattr(mg, "_SERVERS", {})

    async def no_schema(self, mid):
        return {}
    monkeypatch.setattr(mg.Graphiti, "_schema", no_schema)
    return mg.Graphiti("http://graphiti.test")


def late_copy(c, uid, words):
    async def go():
        g = await c.mod.ready(G)
        await EpisodicNode(uuid=str(uuid.uuid4()), name=mg.READ + uid, group_id=G, source=EpisodeType.message, source_description="t",
                           content=words, created_at=NOW, valid_at=NOW, entity_edges=[]).save(g.driver)
    c.portal.call(go)


def said(text):
    return {"type": "fact", "title": "Harbour", "content": [{"type": "text", "text": text}]}


async def read_and_linked(web, g, rid):
    """Graphiti has read the record's copy, and its extraction linked the copy to the record itself."""
    await g._settled(G, "still reading", asyncio.get_running_loop().time() + 30)
    copies = [k for k, x in (await asyncio.to_thread(standing, web, "episodes")).items() if x["name"].endswith(rid.removeprefix(mg.NODE))]
    assert len(copies) == 1
    await asyncio.to_thread(mention, web, copies[0], [rid.removeprefix(mg.NODE)])


def test_a_record_the_gateway_saves_outlives_a_conversation_its_revision_and_its_forgetting_and_goes_when_erased(web, memory):
    async def go():
        rid = (await memory.remember(G, said("the first words"), WRITER))["id"]
        await read_and_linked(web, memory, rid)
        uid = rid.removeprefix(mg.NODE)
        heard = await asyncio.to_thread(episode, web, "a conversation", [uid])
        assert (await memory.erase(G, [mg.EPISODE + heard]))["erased"] == [mg.EPISODE + heard]
        cur = await memory.get(G, rid)
        assert cur["status"] == "active" and cur["content"][0]["text"] == "the first words"

        await memory.revise(G, rid, said("the second words"), WRITER)
        cur = await memory.get(G, rid)
        assert cur["version"] == 2 and cur["content"][0]["text"] == "the second words"
        await read_and_linked(web, memory, rid)
        assert "the first words" not in str(await asyncio.to_thread(standing, web, "episodes"))

        assert (await memory.forget(G, rid, WRITER))["status"] == "forgotten"
        assert (await memory.get(G, rid))["status"] == "forgotten"
        assert await asyncio.to_thread(standing, web, "episodes") == {}

        assert await memory.erase(G, [rid]) == {"erased": [rid], "unreachable": []}
        assert await memory.get(G, rid) is None
        assert await asyncio.to_thread(standing, web) == {}
    asyncio.run(go())


def test_erasing_a_record_still_in_force_takes_it_and_its_copy(web, memory):
    async def go():
        rid = (await memory.remember(G, said("the only words"), WRITER))["id"]
        await read_and_linked(web, memory, rid)
        assert await memory.erase(G, [rid]) == {"erased": [rid], "unreachable": []}
    asyncio.run(go())
    assert standing(web) == {} == standing(web, "episodes")


def test_an_erase_cut_after_the_record_was_gone_takes_the_copy_read_meanwhile_when_asked_again(web, memory, monkeypatch):
    async def go():
        rid = (await memory.remember(G, said("the only words"), WRITER))["id"]
        await memory._settled(G, "still reading", asyncio.get_running_loop().time() + 30)
        real, on = memory._call, {"cut": False}

        async def call(method, path, **kw):
            if on["cut"]:
                raise mg.GraphitiUnavailable("cut")
            r = await real(method, path, **kw)
            if method == "DELETE" and "/nodes/" in path:                # a reading that was on its way lands now
                await asyncio.to_thread(late_copy, web, rid.removeprefix(mg.NODE), "the only words")
                on["cut"] = True
            return r
        with monkeypatch.context() as m:
            m.setattr(memory, "_call", call)
            with pytest.raises(mg.mp.MemoryError):
                await memory.erase(G, [rid])
        assert await memory.get(G, rid) is None and "the only words" in await asyncio.to_thread(everything, web)
        assert await memory.erase(G, [rid]) == {"erased": [rid], "unreachable": []}
        assert "the only words" not in await asyncio.to_thread(everything, web)
        assert await memory.erase(G, [rid]) == {"erased": [], "unreachable": []}
    asyncio.run(go())


# ── gone, or not read just now ─────────────────────────────────────────────────────────────────────────────────────
def fails(monkeypatch, cls, on=lambda: True):
    """The store fails on this kind of lookup while `on()` holds."""
    real = cls.get_by_uuid

    async def get(driver, uid):
        if on():
            raise RuntimeError("the store is busy")
        return await real(driver, uid)
    monkeypatch.setattr(cls, "get_by_uuid", get)


def an_edge(c):
    a, b = node(c, "one"), node(c, "two")
    return c.post("/edges", json={"group_id": G, "source": a, "target": b, "name": "KNOWS", "fact": "one knows two"}).json()["uuid"]


CALLS = [("nodes", "GET", "", None), ("nodes", "PUT", "", {"summary": "s"}), ("nodes", "DELETE", "", None),
         ("edges", "GET", "", None), ("edges", "PUT", "", {"fact": "f"}), ("edges", "POST", "/close", {}), ("edges", "DELETE", "", None),
         ("episodes", "DELETE", "", None)]


@pytest.mark.parametrize("kind,method,tail,body", CALLS, ids=[f"{m} {k}{t}" for k, m, t, _ in CALLS])
def test_what_is_gone_answers_404_and_a_store_that_fails_answers_an_error(web, monkeypatch, kind, method, tail, body):
    uid, cls = {"nodes": lambda: (node(web, "one"), EntityNode), "edges": lambda: (an_edge(web), EntityEdge),
                "episodes": lambda: (episode(web, "one", []), EpisodicNode)}[kind]()
    r = web.request(method, f"/groups/{G}/{kind}/{uuid.uuid4()}{tail}", json=body)
    assert r.status_code == 404 and r.json() == {"detail": f"no such {kind[:-1]}"}
    before = standing(web, kind)
    with monkeypatch.context() as m:
        fails(m, cls)
        assert web.request(method, f"/groups/{G}/{kind}/{uid}{tail}", json=body).status_code == 500
    assert standing(web, kind) == before
    assert web.request(method, f"/groups/{G}/{kind}/{uid}{tail}", json=body).status_code == 200
    if method == "DELETE":
        assert web.request(method, f"/groups/{G}/{kind}/{uid}").status_code == 404     # the second time


def test_a_record_still_there_is_never_reported_erased_when_the_store_fails(web, memory, monkeypatch):
    """A reading under way puts the record back after its deletion, and the read that would show it fails: that is no
    proof it is gone. Asked again, the record goes and is reported erased."""
    async def go():
        rid = (await memory.remember(G, said("still here"), WRITER))["id"]
        uid, deletes = rid.removeprefix(mg.NODE), []
        real = EntityNode.delete

        async def put_back(self, driver):
            await real(self, driver)
            deletes.append(self.uuid)
            if len(deletes) == 1:
                await self.generate_name_embedding(Embed())
                await self.save(driver)
        monkeypatch.setattr(EntityNode, "delete", put_back)
        with monkeypatch.context() as m:
            fails(m, EntityNode, on=lambda: bool(deletes))
            with pytest.raises(mg.mp.MemoryError) as e:
                await memory.erase(G, [rid])
            assert e.value.status == 502 and e.value.code == "memory_unavailable"
        assert set(await asyncio.to_thread(standing, web)) == {uid}
        assert await memory.erase(G, [rid]) == {"erased": [rid], "unreachable": []}
        assert await asyncio.to_thread(standing, web) == {}
    asyncio.run(go())


@pytest.mark.parametrize("prefix", [mg.NODE, mg.EDGE], ids=["record", "fact"])
def test_a_record_that_could_not_be_read_is_an_error_not_no_such_record(web, memory, monkeypatch, prefix):
    uid = node(web, "saved", SAVED) if prefix == mg.NODE else an_edge(web)

    async def go():
        with monkeypatch.context() as m:
            fails(m, EntityNode if prefix == mg.NODE else EntityEdge)
            for asked in (memory.get(G, prefix + uid), memory.erase(G, [prefix + uid])):
                with pytest.raises(mg.mp.MemoryError) as e:
                    await asked
                assert e.value.status == 502 and e.value.code == "memory_unavailable"
        assert await memory.get(G, prefix + str(uuid.uuid4())) is None
        assert (await memory.erase(G, [prefix + uid]))["erased"] == [prefix + uid]
        assert await memory.get(G, prefix + uid) is None
    asyncio.run(go())


@pytest.mark.parametrize("kind", ["edges", "episodes"])
def test_what_something_else_removed_during_an_erase_is_reported_erased(web, memory, monkeypatch, kind):
    uid = an_edge(web) if kind == "edges" else episode(web, "one", [])
    rid = (mg.EDGE if kind == "edges" else mg.EPISODE) + uid
    real, answers = memory._call, []

    async def call(method, path, **kw):
        if method == "DELETE":
            await real(method, path, **kw)                          # the other one is first
        r = await real(method, path, **kw)
        if method == "DELETE":
            answers.append(r.status_code)
        return r
    monkeypatch.setattr(memory, "_call", call)
    assert asyncio.run(memory.erase(G, [rid]))["erased"] == [rid] and answers == [404]
    assert standing(web, kind) == {}


# ── which server it is ─────────────────────────────────────────────────────────────────────────────────────────────
def test_the_server_says_which_one_it_is_and_the_gateway_counts_on_no_newer_one(web):
    assert web.get("/check").json()["server"] == web.get("/healthz").json()["server"] == web.mod.SERVER == mg.SERVER


def test_on_an_older_server_nothing_is_deleted_until_it_is_rebuilt(web, memory, monkeypatch):
    saved = node(web, "saved", SAVED)
    ep = episode(web, "one", [saved])
    before = standing(web), standing(web, "episodes")
    monkeypatch.setattr(web.mod, "SERVER", 1)
    for change in (memory.erase(G, [mg.EPISODE + ep]), memory.erase(G, [mg.NODE + saved]), memory.forget(G, mg.NODE + saved, WRITER),
                   memory.revise(G, mg.NODE + saved, said("others"), WRITER)):
        with pytest.raises(mg.mp.MemoryError) as e:
            asyncio.run(change)
        assert e.value.message == mg.OLDER
    assert (standing(web), standing(web, "episodes")) == before
    monkeypatch.setattr(web.mod, "SERVER", mg.SERVER)
    assert asyncio.run(memory.erase(G, [mg.EPISODE + ep]))["erased"] == [mg.EPISODE + ep] and set(standing(web)) == {saved}
