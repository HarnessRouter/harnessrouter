"""The list of memories (GET /v1/memories: memory_plane.roots, and children for `parent=`; given, a harness's own list)
is answered from one read of the organization's memories and one of its grants. Each check used to walk the store on its
own: every ancestor and parent read again for each memory, one memory after another. On the hosted service an
organization of 131 memories took 38-40 s to list (12-03), and the same walk is here.

(a) the number of store reads a list makes is the same for 50 memories as for 100, with grants read on every check
    (HR_MEMORY_GRANTS_TTL_S=0) or kept for a moment (the default);
(b) the answer is exactly the old one, memory for memory and field for field (privileges, ancestors, `yours`, order),
    for a mixed organization and every kind of caller, the refusals included.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import time

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as gw  # noqa: E402
import memory_fixture  # noqa: E402
import memory_plane as mp  # noqa: E402

run = asyncio.run
RES, OPS = "research", "ops"


@pytest.fixture(scope="module")
def client():
    mp.PROVIDERS.setdefault("fixture", memory_fixture.FixtureProvider())
    with TestClient(gw.app) as c:
        yield c


_n = [0]


@pytest.fixture()
def A(client):
    """An organization of this test's own, so nothing another test wrote is in its lists."""
    _n[0] += 1
    return f"listorg{_n[0]}.{int(time.time() * 1000) % 100000}"


# ── the lists as they were before, kept here to compare answers ────────────────────────────────────────────────────
async def _roots_as_it_was(org, principals, count=True):
    everything = await mp.GRAPH.find("Memory", {"org": org})
    pairs = []
    for m in everything:
        if str(m.get("deleted") or "0") == "1":
            continue
        privs = await mp.effective(org, m, principals)
        if not privs:
            continue
        pid = str(m.get("parent_id") or "")
        if pid:
            p = await mp._load(org, pid)
            if p and await mp.effective(org, p, principals):
                continue
        pairs.append((m, privs))
    return await mp._outs(org, pairs, principals, everything, count)


async def _children_as_it_was(org, mid, principals, count=True):
    m, _ = await mp.need(org, mid, principals, "read")
    everything = await mp.GRAPH.find("Memory", {"org": org})
    pairs = []
    for k in everything:
        if str(k.get("parent_id") or "") != str(m["id"]) or str(k.get("deleted") or "0") == "1":
            continue
        kp = await mp.effective(org, k, principals)
        if kp:
            pairs.append((k, kp))
    return await mp._outs(org, pairs, principals, everything, count)


async def _given_as_it_was(org, principals):
    res = []
    for m in await mp.GRAPH.find("Memory", {"org": org}):
        if str(m.get("deleted") or "0") == "1":
            continue
        privs = await mp.effective(org, m, principals)
        if not privs:
            continue
        p = await mp._load(org, str(m.get("parent_id") or "")) if m.get("parent_id") else None
        above = await mp.effective(org, p, principals) if p else []
        if sorted(above) != sorted(privs):
            res.append((len(await mp._chain(org, m)), str(m.get("name") or "").casefold(), str(m["id"]),
                        await mp.out(org, m, principals, privs)))
    return [o for *_, o in sorted(res, key=lambda x: x[:3])]


# ── an organization written straight into the store ───────────────────────────────────────────────────────────────
def mid_of(org, name):
    return "hmem_" + hashlib.sha256(f"{org}/{name}".encode()).hexdigest()[:32]


def mk(org, name, parent=None, *, by="ann@a.example", ws=RES, restricted=False, deleted=False, **extra):
    mid = mid_of(org, name)
    anc = (mp._anc(parent) + [str(parent["id"])]) if parent else []
    row = {"org": org, "workspace": ws, "name": name, "description": f"about {name}",
           "parent_id": str(parent["id"]) if parent else "", "anc": ",".join(anc), "restricted": "1" if restricted else "0",
           "provider": "fixture", "created_by": by, "created_at": "1700000000000", "updated_at": "1700000000000",
           "deleted": "1" if deleted else "0", **extra}
    run(mp.GRAPH.upsert("Memory", mid, row))
    return {"id": mid, **row}


def give(org, m, principal, privs):
    run(mp._put_grant(org, m["id"], principal, privs, "test"))


def person_node(org, agent_mem, member, name):
    """A person's own memory under an agent's, as end_user_node makes it: restricted, its maker the agent memory's, read
    and write for the person principal a task for them acts as."""
    n = mk(org, name, agent_mem, by=agent_mem["created_by"], restricted=True, end_user=member,
           end_user_hash=mp.end_user_hash(member), end_user_of=agent_mem["id"])
    give(org, n, mp.end_user_principal(agent_mem["id"], member), ["read", "write"])
    return n


@pytest.fixture()
def org(A):
    """Owned, shared with the workspace, granted on a parent (inherited below), restricted below a grant, another member's,
    deleted, another workspace's, another organization's, a memory below a deleted one, one given below one not seen, a
    key's own, and people's own memories: ann's (yours), ben's, and one an operator was given."""
    w = {}
    w["mine"] = mk(A, "Mine")
    w["mine_kid"] = mk(A, "Mine kid", w["mine"])
    w["mine_shut"] = mk(A, "Mine shut", w["mine"], by="carl@a.example", restricted=True)
    w["shared"] = mk(A, "Shared", by="carl@a.example")
    give(A, w["shared"], "group:ws.open", ["read"])
    w["team"] = mk(A, "Team", by="carl@a.example")
    give(A, w["team"], "member:ann@a.example", ["read", "write"])
    give(A, w["team"], "member:chrn_res", ["read"])
    w["team_sub"] = mk(A, "Team sub", w["team"], by="carl@a.example")
    w["team_leaf"] = mk(A, "Team leaf", w["team_sub"], by="carl@a.example")
    give(A, w["team_leaf"], "member:ann@a.example", ["read", "write", "delete"])
    w["team_private"] = mk(A, "Team private", w["team"], by="carl@a.example", restricted=True)
    w["carls"] = mk(A, "Carl's", by="carl@a.example")
    w["carls_given"] = mk(A, "Carl's given", w["carls"], by="carl@a.example")
    give(A, w["carls_given"], "member:ann@a.example", ["read"])
    w["gone"] = mk(A, "Gone", deleted=True)
    w["under_gone"] = mk(A, "Under gone", w["gone"])
    w["ops"] = mk(A, "Ops runbook", ws=OPS)
    w["theirs"] = mk(A + ".other", "Theirs", by="bob@b.example")
    w["keys"] = mk(A, "Key's own", by="key:k123")
    w["agent"] = mk(A, "Support agent")
    w["p_ann"] = person_node(A, w["agent"], "ann@a.example", "ann@a.example")
    w["p_ben"] = person_node(A, w["agent"], "ben@a.example", "ben@a.example")
    w["p_cy"] = person_node(A, w["agent"], "cy@a.example", "cy@a.example")
    give(A, w["p_cy"], "member:dee@a.example", ["read", "delete"])
    w["p_cy_notes"] = mk(A, "Cy notes", w["p_cy"], by="ann@a.example")
    return w


def CALLERS(A):
    agent = mid_of(A, "Support agent")
    return {
        "console": mp.placed(["member:ann@a.example", "group:ws.open"], RES),
        "agent": mp.placed(["member:chrn_res"], RES),
        "key_default": mp.placed(["member:ann@a.example"], ""),
        "key_own": mp.placed(["key:k123"], RES),
        "ops": mp.placed(["member:ann@a.example", "group:ws.ops"], OPS),
        "ben_task": mp.placed(["member:chrn_res"], RES) + [mp.end_user_principal(agent, "ben@a.example")],
        "operator_dee": mp.placed(["member:dee@a.example"], RES),
        "no_workspace": ["member:ann@a.example"],
        "nobody": mp.placed(["member:eve@a.example"], RES),
    }


WHO = ["console", "agent", "key_default", "key_own", "ops", "ben_task", "operator_dee", "no_workspace", "nobody"]


def _either(coro):
    try:
        return ("ok", run(coro))
    except mp.MemoryError as e:
        return ("refused", e.status, e.code)


def _clean():
    """Nothing of a listing outlives it (and on code from before listings, there is nothing to outlive)."""
    for name in ("_LOADED", "_GRANT_IX"):
        var = getattr(mp, name, None)
        assert var is None or var.get() is None, name


# ── (b) the same answer ───────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who", WHO)
@pytest.mark.parametrize("count", [False, True])
def test_roots_answer_exactly_as_before(A, org, who, count):
    prs = CALLERS(A)[who]
    before = run(_roots_as_it_was(A, prs, count))
    assert run(mp.roots(A, prs, count)) == before
    _clean()


@pytest.mark.parametrize("who", WHO)
def test_children_answer_exactly_as_before_for_every_memory(A, org, who):
    prs = CALLERS(A)[who]
    for name, m in org.items():
        for count in (False, True):
            before = _either(_children_as_it_was(A, m["id"], prs, count))
            assert _either(mp.children(A, m["id"], prs, count)) == before, (who, name, count)
    for bad in ("hmem_" + "0" * 32, "not-an-id", ""):
        assert _either(mp.children(A, bad, prs, False)) == _either(_children_as_it_was(A, bad, prs, False))
    _clean()


@pytest.mark.parametrize("who", WHO)
def test_given_answers_exactly_as_before(A, org, who):
    prs = CALLERS(A)[who]
    assert run(mp.given(A, prs)) == run(_given_as_it_was(A, prs))
    _clean()


def test_what_the_console_person_sees_is_what_access_allows(A, org):
    """The mixed organization, named: nothing hidden before is shown now, and privileges and `yours` are as before."""
    prs = CALLERS(A)["console"]
    top = {o["id"]: o for o in run(mp.roots(A, prs, False))}
    assert set(top) == {org[k]["id"] for k in ("mine", "shared", "team", "carls_given", "agent", "under_gone")}
    assert top[org["mine"]["id"]]["privileges"] == list(mp.PRIVILEGES)
    assert top[org["team"]["id"]]["privileges"] == ["read", "write"]
    assert top[org["shared"]["id"]]["privileges"] == ["read"]
    team = {o["id"] for o in run(mp.children(A, org["team"]["id"], prs, False))}
    assert team == {org["team_sub"]["id"]}                                  # never the restricted one beside it
    for hidden in ("mine_shut", "team_private", "carls", "gone", "ops", "theirs", "keys"):
        assert _either(mp.children(A, org[hidden]["id"], prs, False)) == ("refused", 404, "memory_not_found"), hidden


def test_a_store_that_fails_mid_list_refuses_the_list_as_before(A, org, monkeypatch):
    real = mp.GRAPH.find

    async def find(label, flt=None, *a, **k):
        if label == "MemoryGrant":
            raise RuntimeError("the store is away")
        return await real(label, flt, *a, **k)
    monkeypatch.setattr(mp, "GRANTS_TTL_S", 0.0)
    monkeypatch.setattr(mp.GRAPH, "find", find)
    prs = CALLERS(A)["agent"]                       # holds grants only: every check needs them
    with pytest.raises(RuntimeError):
        run(mp.roots(A, prs, False))
    with pytest.raises(RuntimeError):
        run(_roots_as_it_was(A, prs, False))
    _clean()


# ── (a) store reads that do not grow with the number of memories ─────────────────────────────────────────────────────
def _counting(monkeypatch):
    calls = []
    for name in ("get", "find"):
        real = getattr(mp.GRAPH, name)

        def wrap(real=real, name=name):
            async def f(*a, **k):
                calls.append((name, a[0] if a else None))
                return await real(*a, **k)
            return f
        monkeypatch.setattr(mp.GRAPH, name, wrap())
    return calls


def _flat_org(A, n, kids_per_top, shape="owned"):
    """n memories: tops, each with kids_per_top memories below it. `owned`: ann made them all (she holds all four);
    `granted`: carl made them and ann holds a grant on each top (every check reads the grants)."""
    by = "ann@a.example" if shape == "owned" else "carl@a.example"
    made, tops = 0, []
    while made < n:
        top = mk(A, f"Top {made}", by=by)
        if shape == "granted":
            give(A, top, "member:ann@a.example", ["read", "write"])
        tops.append(top)
        made += 1
        for j in range(min(kids_per_top, n - made)):
            mk(A, f"Top {top['name']} kid {j}", top, by=by)
            made += 1
    return tops


@pytest.mark.parametrize("ttl", [0.0, 3.0])
@pytest.mark.parametrize("shape", ["owned", "granted"])
@pytest.mark.parametrize("n", [50, 100])
def test_roots_reads_the_store_a_fixed_number_of_times(A, monkeypatch, n, shape, ttl):
    monkeypatch.setattr(mp, "GRANTS_TTL_S", ttl)
    mp.grants_changed(A)
    tops = _flat_org(A, n, 9, shape)
    prs = mp.placed(["member:ann@a.example"], RES)
    calls = _counting(monkeypatch)
    got = run(mp.roots(A, prs, False))
    assert {o["id"] for o in got} == {t["id"] for t in tops}
    # one read of the memories and one of the grants, however many memories (it was several for each memory)
    assert len(calls) <= 2, (n, len(calls), calls[:8])
    assert [c for c in calls if c[0] == "get"] == []


@pytest.mark.parametrize("shape", ["owned", "granted"])
@pytest.mark.parametrize("n", [50, 100])
def test_children_reads_the_store_a_fixed_number_of_times(A, monkeypatch, n, shape):
    monkeypatch.setattr(mp, "GRANTS_TTL_S", 0.0)
    top = _flat_org(A, n, n, shape)[0]
    prs = mp.placed(["member:ann@a.example"], RES)
    calls = _counting(monkeypatch)
    got = run(mp.children(A, top["id"], prs, False))
    assert len(got) == n - 1
    assert len(calls) <= 2, (n, len(calls), calls[:8])


def test_given_reads_each_ancestor_from_its_one_read(A, monkeypatch):
    monkeypatch.setattr(mp, "GRANTS_TTL_S", 0.0)
    _flat_org(A, 60, 9, "granted")
    prs = mp.placed(["member:ann@a.example"], RES)
    calls = _counting(monkeypatch)
    got = run(mp.given(A, prs))
    assert len(got) == 6
    assert [c for c in calls if c[0] == "get"] == []                         # every ancestor from the one read


def test_a_slow_store_lists_a_hundred_memories_in_a_few_round_trips(A, monkeypatch):
    """Every store read takes 10 ms: a hundred memories in a few round trips, where one after another took seconds."""
    monkeypatch.setattr(mp, "GRANTS_TTL_S", 0.0)
    _flat_org(A, 100, 9, "granted")
    for name in ("get", "find"):
        real = getattr(mp.GRAPH, name)

        def wrap(real=real):
            async def f(*a, **k):
                await asyncio.sleep(0.01)
                return await real(*a, **k)
            return f
        monkeypatch.setattr(mp.GRAPH, name, wrap())
    prs = mp.placed(["member:ann@a.example"], RES)
    t = time.perf_counter()
    got = run(mp.roots(A, prs, False))
    took = time.perf_counter() - t
    assert len(got) == 10 and took < 0.25, (len(got), took)


def test_the_route_answers_as_before(A, org, client, monkeypatch):
    h = {"x-harness-internal": "test-internal-key", "x-harness-org": A, "x-harness-member": "ann@a.example",
         "x-harness-workspace": RES}
    now = client.get("/v1/memories", headers=h, params={"counts": "false"})
    kids_now = client.get("/v1/memories", headers=h, params={"counts": "false", "parent": org["team"]["id"]})
    monkeypatch.setattr(mp, "roots", _roots_as_it_was)
    monkeypatch.setattr(mp, "children", _children_as_it_was)
    before = client.get("/v1/memories", headers=h, params={"counts": "false"})
    kids_before = client.get("/v1/memories", headers=h, params={"counts": "false", "parent": org["team"]["id"]})
    assert now.status_code == before.status_code == 200, now.text
    assert now.json() == before.json() and kids_now.json() == kids_before.json()
    assert {o["name"] for o in now.json()["data"]} >= {"Mine", "Team"}
