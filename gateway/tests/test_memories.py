"""Memories (the Harness Memories sub-protocol), driven through the public surface with the fixture
provider behind it: the tree and its grants, the cutoff, the walk in both directions, references
that cross the tree, versions and time, the two ways to write and to remove, recall and its honesty
fields, named and free queries, an extension type, consolidation runs.

Two people act throughout. Ada creates the tree; Ben holds only what he is granted. What Ben may not
read must be absent from every answer he gets, not merely refused when he asks for it."""
from __future__ import annotations

import copy
import os
import time
import sys

import uuid

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app  # noqa: E402
import memory_fixture  # noqa: E402
import memory_plane  # noqa: E402

ORG = "memorg"


def _h(member):
    return {"x-harness-internal": "test-internal-key", "x-harness-org": ORG, "x-harness-member": member}


class Who:
    def __init__(self, c, member):
        self.c, self.h = c, _h(member)

    def __getattr__(self, m):
        def call(path, **kw):
            kw["headers"] = {**self.h, **(kw.get("headers") or {})}
            return getattr(self.c, m)(path, **kw)
        return call


@pytest.fixture(scope="module")
def people():
    # this server keeps no memory of its own: the test connects the fixture provider, as a
    # deployment connects a real one
    memory_plane.PROVIDERS["fixture"] = memory_fixture.FixtureProvider()
    with TestClient(app.app) as c:
        yield Who(c, "ada@example.com"), Who(c, "ben@example.com")


@pytest.fixture(scope="module")
def tree(people):
    """company > sales > acme, and company > ada-private (restricted)."""
    ada, _ = people
    mk = lambda **b: ada.post("/v1/memories", json={"provider": "fixture", **b}).json()   # noqa: E731
    company = mk(name="Company", description="What everyone here should know.")
    sales = mk(name="Sales", description="Accounts and pricing decisions.", parent_id=company["id"])
    acme = mk(name="Acme", description="Everything about the Acme account.", parent_id=sales["id"])
    private = mk(name="Ada private", description="Ada's own notes.", parent_id=company["id"], restricted=True)
    return {"company": company["id"], "sales": sales["id"], "acme": acme["id"], "private": private["id"]}


def _code(r):
    return r.json()["error"]["code"]


def test_the_capability_is_declared_and_a_provider_describes_itself(people):
    ada, _ = people
    assert ada.get("/v1/uhp").json()["capabilities"]["memories"] is True
    caps = ada.get("/v1/memories/providers").json()["data"]
    fx = next(p for p in caps if p["id"] == "fixture")
    assert fx["isolation"] == "container" and fx["recall"]["signals"] == ["query", "text", "filters"]
    assert fx["history"]["content"] == "versions" and fx["consolidate"] == "runs"


def test_a_memory_is_a_node_with_a_parent_and_its_creator_holds_it(people, tree):
    ada, _ = people
    m = ada.get(f"/v1/memories/{tree['acme']}").json()
    assert m["object"] == "memory" and m["parent_id"] == tree["sales"]
    assert m["ancestors"] == [tree["company"], tree["sales"]]
    assert m["privileges"] == ["read", "write", "create", "delete"] and m["restricted"] is False
    # no provider named and none inherited is refused: this server keeps no memory of its own
    r = ada.post("/v1/memories", json={"name": "Nowhere"})
    assert r.status_code == 422 and _code(r) == "memory_invalid"
    # a child takes its parent's provider
    kid = ada.post("/v1/memories", json={"name": "Renewals", "parent_id": tree["acme"]}).json()
    assert kid["provider"] == "fixture"
    assert ada.delete(f"/v1/memories/{kid['id']}").json()["memories"] == [kid["id"]]


@pytest.mark.parametrize("bad", ["false", 0, [], {}])
@pytest.mark.parametrize("method", ["post", "put"])
def test_restricted_requires_a_boolean_without_changing_the_tree(people, tree, method, bad):
    ada, _ = people
    provider = memory_plane.PROVIDERS["fixture"]
    before_memories = set(provider.mem)
    before = ada.get(f"/v1/memories/{tree['company']}").json()
    if method == "post":
        r = ada.post("/v1/memories", json={"provider": "fixture", "name": "Wrong restricted", "restricted": bad})
    else:
        r = ada.put(f"/v1/memories/{tree['company']}", json={"restricted": bad})
    assert r.status_code == 422 and _code(r) == "memory_invalid"
    assert r.json()["error"]["param"] == "restricted"
    assert set(provider.mem) == before_memories
    after = ada.get(f"/v1/memories/{tree['company']}").json()
    assert (after["restricted"], after["updatedAt"]) == (before["restricted"], before["updatedAt"])


def test_restricted_null_on_put_does_not_change_the_memory(people, tree):
    ada, _ = people
    before = ada.get(f"/v1/memories/{tree['private']}").json()
    r = ada.put(f"/v1/memories/{tree['private']}", json={"restricted": None})
    assert r.status_code == 422 and _code(r) == "memory_invalid"
    assert r.json()["error"]["param"] == "restricted"
    after = ada.get(f"/v1/memories/{tree['private']}").json()
    assert (after["restricted"], after["parent_id"], after["updatedAt"]) == (
        before["restricted"], before["parent_id"], before["updatedAt"])


@pytest.mark.parametrize("bad", [False, 0, [], 123])
@pytest.mark.parametrize("method", ["post", "put"])
def test_parent_id_requires_a_string_or_null_without_changing_the_tree(people, tree, method, bad):
    ada, _ = people
    provider = memory_plane.PROVIDERS["fixture"]
    before_memories = set(provider.mem)
    before = ada.get(f"/v1/memories/{tree['acme']}").json()
    if method == "post":
        r = ada.post("/v1/memories", json={
            "provider": "fixture", "name": "Wrong parent", "parent_id": bad})
    else:
        r = ada.put(f"/v1/memories/{tree['acme']}", json={"parent_id": bad})
    assert r.status_code == 422 and _code(r) == "memory_invalid"
    assert r.json()["error"]["param"] == "parent_id"
    assert set(provider.mem) == before_memories
    after = ada.get(f"/v1/memories/{tree['acme']}").json()
    assert (after["parent_id"], after["ancestors"], after["restricted"], after["updatedAt"]) == (
        before["parent_id"], before["ancestors"], before["restricted"], before["updatedAt"])


def test_valid_parent_and_restricted_forms_still_work(people):
    ada, _ = people
    root = ada.post("/v1/memories", json={
        "provider": "fixture", "name": "Validation root", "restricted": None}).json()
    child = ada.post("/v1/memories", json={
        "provider": "fixture", "name": "Validation child", "parent_id": root["id"]}).json()
    assert root["restricted"] is False and child["parent_id"] == root["id"]

    moved = ada.put(f"/v1/memories/{child['id']}", json={"parent_id": None}).json()
    assert moved["parent_id"] is None and moved["ancestors"] == []
    moved = ada.put(f"/v1/memories/{child['id']}", json={"parent_id": root["id"]}).json()
    assert moved["parent_id"] == root["id"] and moved["ancestors"] == [root["id"]]

    assert ada.put(f"/v1/memories/{root['id']}", json={"restricted": True}).json()["restricted"] is True
    assert ada.put(f"/v1/memories/{root['id']}", json={"restricted": False}).json()["restricted"] is False
    assert set(ada.delete(f"/v1/memories/{root['id']}").json()["memories"]) == {root["id"], child["id"]}


def test_what_a_caller_holds_nothing_on_does_not_exist_for_it(people, tree):
    _, ben = people
    for mid in tree.values():
        r = ben.get(f"/v1/memories/{mid}")
        assert r.status_code == 404 and _code(r) == "memory_not_found"
    assert ben.get("/v1/memories").json()["data"] == []
    r = ben.post(f"/v1/memories/{tree['acme']}/recall", json={"query": "anything"})
    assert r.status_code == 404
    # a made-up id answers the same way: unknown and forbidden are one answer
    assert ben.get("/v1/memories/hmem_" + "0" * 32).json() == ben.get(f"/v1/memories/{tree['acme']}").json()


def test_a_grant_flows_down_and_the_caller_enters_where_it_was_granted(people, tree):
    ada, ben = people
    g = ada.post(f"/v1/memories/{tree['sales']}/grants",
                 json={"principal": "member:ben@example.com", "privileges": ["read"]}).json()
    assert g["object"] == "memory.grant" and g["privileges"] == ["read"]
    # Ben enters at Sales: Company, which he holds nothing on, is not a root of his and not an ancestor he sees
    mine = ben.get("/v1/memories").json()["data"]
    assert [m["id"] for m in mine] == [tree["sales"]]
    assert mine[0]["parent_id"] is None and mine[0]["ancestors"] == [] and mine[0]["privileges"] == ["read"]
    # the grant reaches the child
    acme = ben.get(f"/v1/memories/{tree['acme']}").json()
    assert acme["privileges"] == ["read"] and acme["ancestors"] == [tree["sales"]]
    # read is not write
    r = ben.post(f"/v1/memories/{tree['acme']}/records", json={"type": "fact", "content": "x"})
    assert r.status_code == 403 and _code(r) == "memory_forbidden"
    # the grants of a node name where each one sits
    rows = ada.get(f"/v1/memories/{tree['acme']}/grants").json()["data"]
    assert [(x["memory_id"], x["inherited"]) for x in rows] == [(tree["sales"], True)]


def test_what_a_caller_was_given_is_where_it_was_let_in_and_where_it_may_do_something_else(people, tree):
    ada, ben = people
    grant = lambda mid, privs: ada.post(f"/v1/memories/{mid}/grants", json={"principal": "member:ben@example.com", "privileges": privs})  # noqa: E731
    given = lambda who: [(m["id"], m["privileges"]) for m in who.get("/v1/memories?granted=true").json()["data"]]  # noqa: E731
    grant(tree["sales"], ["read"])
    grant(tree["acme"], ["read"])                        # says nothing new: he reads Acme through Sales already
    assert given(ben) == [(tree["sales"], ["read"])]
    grant(tree["acme"], ["read", "write"])
    # he still ENTERS at Sales alone, and the plain listing says only that...
    assert [m["id"] for m in ben.get("/v1/memories").json()["data"]] == [tree["sales"]]
    # ...so where he may write is asked for: highest first, each with what he may do there
    assert given(ben) == [(tree["sales"], ["read"]), (tree["acme"], ["read", "write"])]
    # someone who may do the same everywhere below where they enter was given one place
    assert given(ada) == [(tree["company"], ["read", "write", "create", "delete"])]


def test_who_acts_on_a_memory_is_one_vocabulary(people, tree):
    ada, _ = people
    url = f"/v1/memories/{tree['acme']}/grants"
    # a grant is held by a member (a person or an agent, the same kind) or a group; a server's own kind is x.-prefixed
    for who in ("member:cy@example.com", "member:chrn_1", "group:default", "x.team:blue"):
        g = ada.post(url, json={"principal": who, "privileges": ["read"]})
        assert g.status_code == 200, (who, g.text)
        ada.delete(f"{url}/{g.json()['id']}")
    # a group is a workspace, and a memory is used only in its own
    r = ada.post(url, json={"principal": "group:sales", "privileges": ["read"]})
    assert r.status_code == 422 and _code(r) == "memory_other_workspace"
    # a provider writes but holds no grant, and a kind nobody defined is refused, not stored
    for who in ("provider:mem0", "harness:chrn_1", "user:cy@example.com", "workspace:w1", "key:k1", "nobody"):
        r = ada.post(url, json={"principal": who, "privileges": ["read"]})
        assert r.status_code == 422 and _code(r) == "memory_invalid", who
    # the writer of a record is the same identity a grant would name
    rec = ada.post(f"/v1/memories/{tree['acme']}/records", json={"type": "note", "content": "who wrote this"}).json()
    w = rec["written_by"]
    assert w == {"kind": "member", "id": "ada@example.com", "type": "human"}
    assert ada.post(url, json={"principal": f"{w['kind']}:{w['id']}", "privileges": ["read"]}).status_code == 200
    ada.delete(f"/v1/memories/{tree['acme']}/records/{rec['id']}")


@pytest.mark.parametrize("bad", ["readwrite", True, 3, {}])
def test_grant_privileges_requires_a_list_without_changing_grants(people, tree, bad):
    ada, _ = people
    url = f"/v1/memories/{tree['company']}/grants"
    before = ada.get(url).json()["data"]
    r = ada.post(url, json={"principal": "member:wrong-type@example.com", "privileges": bad})
    assert r.status_code == 422 and _code(r) == "memory_invalid"
    assert r.json()["error"]["param"] == "privileges"
    assert ada.get(url).json()["data"] == before


def test_a_restricted_memory_stops_what_flows_from_above(people, tree):
    ada, ben = people
    g = ada.post(f"/v1/memories/{tree['company']}/grants",
                 json={"principal": "member:ben@example.com", "privileges": ["read", "write"]}).json()
    assert ben.get(f"/v1/memories/{tree['company']}").status_code == 200
    assert ben.get(f"/v1/memories/{tree['private']}").status_code == 404        # the cutoff
    kids = [m["id"] for m in ben.get(f"/v1/memories?parent={tree['company']}").json()["data"]]
    assert kids == [tree["sales"]]
    assert tree["private"] not in [m["id"] for m in ben.get(f"/v1/memories?ancestor={tree['company']}").json()["data"]]
    ada.delete(f"/v1/memories/{tree['company']}/grants/{g['id']}")
    assert ben.get(f"/v1/memories/{tree['company']}").status_code == 404


def test_the_two_ways_to_write_and_a_writer_the_client_cannot_supply(people, tree):
    ada, _ = people
    eps = ada.post(f"/v1/memories/{tree['acme']}/observe", json={"episodes": [
        {"content": "Dana from Acme said they renew in March and want the annual discount kept."},
        {"content": "Acme asked whether SSO is included in the team plan."}]}).json()["data"]
    assert [e["type"] for e in eps] == ["episode", "episode"]
    r = ada.post(f"/v1/memories/{tree['acme']}/records", json={
        "type": "fact", "content": "Acme renews in March.", "attributes": {"account": "acme"},
        "written_by": {"kind": "member", "id": "someone-else"},
        "references": [{"rel": "derived_from", "record_id": eps[0]["id"]}]})
    fact = r.json()
    assert fact["object"] == "memory.record" and fact["version"] == 1 and fact["status"] == "active"
    assert fact["written_by"] == {"kind": "member", "id": "ada@example.com", "type": "human"} and fact["trust"] == "untrusted"
    assert fact["references"] == [{"rel": "derived_from", "record_id": eps[0]["id"],
                                   "memory_id": tree["acme"], "available": True}]
    tree["fact"], tree["episode"] = fact["id"], eps[0]["id"]


@pytest.mark.parametrize("bad", ["false", False, 1, [1]])
def test_observe_attributes_requires_an_object_before_files_are_settled(people, tree, monkeypatch, bad):
    ada, _ = people
    provider = memory_plane.PROVIDERS["fixture"]
    before = list(provider.mem[tree["acme"]])
    settled = False

    async def settle(*_args, **_kwargs):
        nonlocal settled
        settled = True
        raise AssertionError("invalid episode attributes reached file settling")

    monkeypatch.setattr(memory_plane, "settle_files", settle)
    r = ada.post(f"/v1/memories/{tree['acme']}/observe",
                 json={"episodes": [{"content": "must not be kept", "attributes": bad}]})
    assert r.status_code == 422 and _code(r) == "memory_invalid"
    assert r.json()["error"]["param"] == "episodes"
    assert settled is False and provider.mem[tree["acme"]] == before


def test_observe_keeps_when_an_episode_happened(people, tree):
    ada, _ = people
    happened = "2023-05-08T13:56:00Z"
    records = ada.post(f"/v1/memories/{tree['acme']}/observe", json={"episodes": [
        {"content": "This happened in May 2023.", "time": {"valid_from": happened, "valid_to": "2023-05-09"}},
        {"content": "This happened on a date.", "time": {"valid_from": "2023-05-08"}},
        {"content": "This happened on the earliest date.", "time": {"valid_from": "0001-01-01"}},
        {"content": "This happened at the latest time.", "time": {"valid_from": "9999-12-31T23:59:59Z"}},
        {"content": "This episode has no supplied time."},
    ]}).json()["data"]
    assert records[0]["time"]["valid_from"] == happened
    assert records[0]["time"]["valid_to"] is None
    assert records[1]["time"]["valid_from"] == "2023-05-08"
    assert records[2]["time"]["valid_from"] == "0001-01-01"
    assert records[3]["time"]["valid_from"] == "9999-12-31T23:59:59Z"
    assert records[4]["time"]["valid_from"] is None


@pytest.mark.parametrize("bad", [
    "2023", 5, [1], {"valid_from": True}, {"valid_from": [1]}, {"valid_from": 5},
    {"valid_from": "last spring"},
])
def test_observe_time_requires_dates_before_files_are_settled(people, tree, monkeypatch, bad):
    ada, _ = people
    provider = memory_plane.PROVIDERS["fixture"]
    before = list(provider.mem[tree["acme"]])
    settled = False

    async def settle(*_args, **_kwargs):
        nonlocal settled
        settled = True
        raise AssertionError("invalid episode time reached file settling")

    monkeypatch.setattr(memory_plane, "settle_files", settle)
    r = ada.post(f"/v1/memories/{tree['acme']}/observe",
                 json={"episodes": [{"content": "must not be kept", "time": bad}]})
    assert r.status_code == 422 and _code(r) == "memory_invalid"
    assert r.json()["error"]["param"] == "episodes"
    if isinstance(bad, dict):
        assert r.json()["error"]["message"] == "Each episode's `time.valid_from` is an ISO 8601 date or time."
    assert settled is False and provider.mem[tree["acme"]] == before


@pytest.mark.parametrize("bad", ["fact", 3, ["fact", 3]])
def test_recall_types_requires_a_list_of_strings_before_reaching_the_tree(people, tree, monkeypatch, bad):
    ada, _ = people

    async def reached(*_args, **_kwargs):
        raise AssertionError("invalid recall types reached the memory tree")

    monkeypatch.setattr(memory_plane, "reach_below", reached)
    r = ada.post(f"/v1/memories/{tree['acme']}/recall", json={"query": "Acme", "types": bad})
    assert r.status_code == 422 and _code(r) == "memory_invalid"
    assert r.json()["error"]["param"] == "types"


@pytest.mark.parametrize("bad", ["kind=person", [1]])
def test_recall_filters_requires_an_object_before_reaching_the_provider(people, monkeypatch, bad):
    ada, _ = people
    own = _own_memory(ada)
    base = f"/v1/memories/{own}"
    rec = ada.post(base + "/records", json={"type": "fact", "title": "filter shape", "content": "kept"}).json()
    provider = memory_plane.PROVIDERS["fixture"]
    before_record = ada.get(f"{base}/records/{rec['id']}").json()
    before_provider = copy.deepcopy(provider.mem[own])

    async def recall(*_args, **_kwargs):
        raise AssertionError("invalid recall filters reached the provider")

    monkeypatch.setattr(provider, "recall", recall)
    r = ada.post(base + "/recall", json={"filters": bad})
    assert r.status_code == 422 and _code(r) == "memory_invalid"
    assert r.json()["error"]["param"] == "filters"
    assert provider.mem[own] == before_provider
    assert ada.get(f"{base}/records/{rec['id']}").json() == before_record


def test_a_question_searches_the_subtree_and_each_answer_names_where_it_is(people, tree):
    ada, ben = people
    r = ada.post(f"/v1/memories/{tree['acme']}/recall", json={"query": "when does Acme renew?"}).json()
    assert r["results"][0]["record"]["content"][0]["text"].startswith(("Acme renews", "Dana from Acme"))
    assert r["results"][0]["why"] == ["query"] and r["abstain"] is False and r["degraded"] == []
    assert r["results"][0]["memory"] == {"id": tree["acme"], "name": "Acme"}
    assert r["parent"]["id"] == tree["sales"] and r["children"] == []
    # asked two levels up, the same records are found, and each says which memory holds it: the
    # place to walk from
    top = ada.post(f"/v1/memories/{tree['company']}/recall", json={"query": "when does Acme renew?"}).json()
    assert top["abstain"] is False and {x["memory"]["id"] for x in top["results"]} == {tree["acme"]}
    assert {c["id"] for c in top["children"]} == {tree["sales"], tree["private"]}
    # depth bounds how far below: 0 is this memory alone, 1 its children
    alone = ada.post(f"/v1/memories/{tree['company']}/recall", json={"query": "when does Acme renew?", "depth": 0}).json()
    assert alone["results"] == [] and alone["abstain"] is True
    one = ada.post(f"/v1/memories/{tree['company']}/recall", json={"query": "when does Acme renew?", "depth": 1}).json()
    assert one["results"] == []
    assert ada.post(f"/v1/memories/{tree['sales']}/recall", json={"query": "when does Acme renew?", "depth": 1}).json()["results"]
    assert ada.post(f"/v1/memories/{tree['sales']}/recall", json={"query": "x", "depth": -1}).status_code == 422
    # it never looks up: a child does not find what its parent holds
    ada.post(f"/v1/memories/{tree['sales']}/records", json={"type": "fact", "content": "The sales kickoff is in Lisbon."})
    assert ada.post(f"/v1/memories/{tree['acme']}/recall", json={"text": "Lisbon"}).json()["results"] == []
    # Ben reads Sales and below: his walk up ends where his reach does, and looks like a root
    b = ben.post(f"/v1/memories/{tree['sales']}/recall", json={"text": "pricing"}).json()
    assert "parent" not in b and [c["id"] for c in b["children"]] == [tree["acme"]]


def test_a_question_never_searches_what_the_caller_may_not_read(people, tree):
    ada, ben = people
    ada.post(f"/v1/memories/{tree['private']}/records", json={"type": "note", "content": "Zanzibar offsite budget is secret."})
    deep = ada.post("/v1/memories", json={"name": "Shared corner", "parent_id": tree["private"]}).json()
    ada.post(f"/v1/memories/{deep['id']}/records", json={"type": "note", "content": "Zanzibar flights are booked."})
    g = ada.post(f"/v1/memories/{tree['company']}/grants",
                 json={"principal": "member:ben@example.com", "privileges": ["read"]}).json()
    ask = lambda who: who.post(f"/v1/memories/{tree['company']}/recall", json={"text": "Zanzibar"}).json()   # noqa: E731
    assert {x["memory"]["id"] for x in ask(ada)["results"]} == {tree["private"], deep["id"]}
    assert ask(ben)["results"] == []                    # the restricted branch is not searched for him
    # a grant on a node inside the branch: that node is searched, the one between is not and is not named
    g2 = ada.post(f"/v1/memories/{deep['id']}/grants",
                  json={"principal": "member:ben@example.com", "privileges": ["read"]}).json()
    got = ask(ben)["results"]
    assert [x["memory"] for x in got] == [{"id": deep["id"], "name": "Shared corner"}]
    assert tree["private"] not in str(ask(ben))
    ada.delete(f"/v1/memories/{deep['id']}/grants/{g2['id']}")
    ada.delete(f"/v1/memories/{tree['company']}/grants/{g['id']}")
    ada.delete(f"/v1/memories/{deep['id']}")


def test_the_three_signals_and_what_a_provider_did_not_do(people, tree):
    ada, _ = people
    rec = lambda **b: ada.post(f"/v1/memories/{tree['acme']}/recall", json=b).json()   # noqa: E731
    assert [x["record"]["type"] for x in rec(text="sso")["results"]] == ["episode"]
    f = rec(filters={"field": "attributes.account", "op": "eq", "value": "acme"})
    assert [x["record"]["id"] for x in f["results"]] == [tree["fact"]] and f["results"][0]["why"] == ["filters"]
    both = rec(query="when acme renews", text="march", types=["fact"])
    assert [x["record"]["id"] for x in both["results"]] == [tree["fact"]] and both["results"][0]["why"] == ["text", "query"]
    assert rec(query="when acme renews", types=None)["results"]
    assert rec(query="what is the weather on Mars")["abstain"] is True
    assert rec(query="renew", depth=3)["degraded"] == []
    r = ada.post(f"/v1/memories/{tree['acme']}/recall", json={})
    assert r.status_code == 422


def test_entities_and_relationships_are_records_and_references_in_one_graph(people, tree):
    ada, ben = people
    acme = f"/v1/memories/{tree['acme']}"
    mk = lambda url, **b: ada.post(url + "/records", json=b).json()   # noqa: E731
    dana = mk(acme, type="entity", content="Dana Okafor", attributes={"labels": ["person"]})
    quil = mk(acme, type="entity", content="Quillon Freight", attributes={"labels": ["company"]})
    boss = mk(f"/v1/memories/{tree['private']}", type="entity", content="The board member Dana reports to")
    assert dana["type"] == "entity" and dana["content"] == [{"type": "text", "text": "Dana Okafor"}]
    # a relationship with something to say is a fact that names its subject and its object
    job = mk(acme, type="fact", content="Dana Okafor is head of procurement at Quillon Freight.",
             attributes={"predicate": "works_at"},
             references=[{"rel": "subject", "record_id": dana["id"]}, {"rel": "object", "record_id": quil["id"]}])
    mk(acme, type="fact", content="Dana reports to a board member.", attributes={"predicate": "reports_to"},
       references=[{"rel": "subject", "record_id": dana["id"]},
                   {"rel": "object", "memory_id": tree["private"], "record_id": boss["id"]}])
    g = ada.post(acme + "/graph", json={"around": dana["id"], "hops": 1}).json()
    assert g["object"] == "memory.graph" and g["truncated"] is False
    ids = {n["record"]["id"]: n for n in g["nodes"]}
    assert dana["id"] in ids and job["id"] in ids and quil["id"] not in ids          # one hop: the facts about Dana
    assert g["nodes"][0]["record"]["id"] == dana["id"] and ids[job["id"]]["memory"] == {"id": tree["acme"], "name": "Acme"}
    edge = lambda g, rel, to: [e for e in g["edges"] if e.get("rel") == rel and e["to"]["record_id"] == to]   # noqa: E731
    assert edge(g, "subject", dana["id"])[0]["from"] == {"memory_id": tree["acme"], "record_id": job["id"]}
    # two hops reach the other end of each relationship, across memories for one who may read both
    g2 = ada.post(acme + "/graph", json={"around": dana["id"], "hops": 2}).json()
    ids2 = {n["record"]["id"]: n["memory"]["id"] for n in g2["nodes"]}
    assert ids2[quil["id"]] == tree["acme"] and ids2[boss["id"]] == tree["private"]
    assert edge(g2, "object", quil["id"]) and edge(g2, "object", boss["id"])[0]["available"] is True
    assert {n["record"]["type"] for n in ada.post(acme + "/graph", json={"around": dana["id"], "hops": 2, "types": ["entity"]}).json()["nodes"]} == {"entity"}
    # the whole memory, no start: its records and what they point at
    whole = ada.post(acme + "/graph", json={}).json()
    assert {dana["id"], quil["id"], job["id"]} <= {n["record"]["id"] for n in whole["nodes"]}
    # asked two levels up, the graph is the same records: a memory's graph covers what is below it, as a search does
    high = ada.post(f"/v1/memories/{tree['company']}/graph", json={"types": ["entity", "fact"]}).json()
    assert {dana["id"], quil["id"], job["id"]} <= {n["record"]["id"] for n in high["nodes"]}
    assert {n["memory"]["id"] for n in high["nodes"] if n["record"]["id"] == dana["id"]} == {tree["acme"]}
    # Ben reads Sales and below, not the restricted memory: the edge says it leads somewhere he
    # cannot read, and neither the node nor what it is called is there
    ada.post(f"/v1/memories/{tree['sales']}/grants", json={"principal": "member:ben@example.com", "privileges": ["read"]})
    gb = ben.post(acme + "/graph", json={"around": dana["id"], "hops": 2}).json()
    assert boss["id"] not in {n["record"]["id"] for n in gb["nodes"]} and "board member Dana reports to" not in str(gb)
    hidden = [e for e in gb["edges"] if e["to"]["record_id"] == boss["id"]]
    assert hidden == [{"from": hidden[0]["from"], "to": {"record_id": boss["id"]}, "available": False}] and tree["private"] not in str(gb)
    # one subject and one object at most: a second of either is refused, not kept
    two = ada.post(acme + "/records", json={"type": "fact", "title": "Dana and Quillon both", "references": [
        {"rel": "subject", "record_id": dana["id"]}, {"rel": "subject", "record_id": quil["id"]}]})
    assert two.status_code == 422 and _code(two) == "memory_invalid"
    assert ada.post(acme + "/graph", json={"around": "nope"}).status_code == 404
    assert ada.post(acme + "/graph", json={"hops": 9}).status_code == 422
    caps = next(p for p in ada.get("/v1/memories/providers").json()["data"] if p["id"] == "fixture")
    assert caps["graph"] == {"entities": "stated"}


@pytest.mark.parametrize(("route", "bad"), [
    ("recall", "ten"),
    ("recall", [3]),
    ("graph", "ten"),
    ("graph", [3]),
])
def test_recall_and_graph_reject_a_limit_that_is_not_a_whole_number(people, tree, route, bad):
    ada, _ = people
    body = {"limit": bad, **({"query": "x"} if route == "recall" else {})}
    r = ada.post(f"/v1/memories/{tree['acme']}/{route}", json=body)
    assert r.status_code == 422 and _code(r) == "memory_invalid" and r.json()["error"]["param"] == "limit"


@pytest.mark.parametrize("cursor", ("abc", "1.5", "-3", "+1", " 1"))
def test_a_list_cursor_is_the_next_an_earlier_page_returned(people, tree, cursor):
    ada, _ = people
    url = f"/v1/memories/{tree['acme']}/records"
    r = ada.get(url, params={"cursor": cursor})
    assert r.status_code == 422 and _code(r) == "memory_invalid" and r.json()["error"]["param"] == "cursor"
    assert ada.get(url, params={"cursor": "0"}).status_code == 200


def test_a_record_may_carry_a_title_and_it_is_found_and_revised_like_what_it_says(people, tree):
    ada, _ = people
    base = f"/v1/memories/{tree['sales']}/records"
    note = ada.post(base, json={"type": "note", "title": "Zephyrline pilot",
                                "content": "Two warehouses for thirty days, with a weekly written summary."}).json()
    assert note["title"] == "Zephyrline pilot" and note["content"][0]["text"].startswith("Two warehouses")
    # a title alone is a record: a fact is often one sentence
    fact = ada.post(base, json={"type": "fact", "title": "The fiscal year starts on February 1"}).json()
    assert fact["title"].startswith("The fiscal year") and fact["content"] == []
    assert ada.post(base, json={"type": "fact"}).status_code == 422                       # neither title nor content
    assert ada.post(base, json={"type": "note", "title": "two\nlines", "content": "x"}).status_code == 422
    plain = ada.post(base, json={"type": "note", "content": "No title here."}).json()
    assert plain["title"] == ""
    # the title is part of what a search matches
    got = ada.post(f"/v1/memories/{tree['sales']}/recall", json={"text": "Zephyrline", "depth": 0}).json()["results"]
    assert [x["record"]["id"] for x in got] == [note["id"]]
    # and it is revised like anything else: a version, with the earlier title in the history
    v2 = ada.patch(f"{base}/{note['id']}", json={"title": "Zephyrline pilot, phase one"}).json()
    assert v2["version"] == 2 and v2["title"] == "Zephyrline pilot, phase one" and v2["content"] == note["content"]
    hist = ada.get(f"{base}/{note['id']}/history").json()["data"]
    assert [h["title"] for h in hist] == ["Zephyrline pilot", "Zephyrline pilot, phase one"]
    for rid in (note["id"], fact["id"], plain["id"]):
        ada.delete(f"{base}/{rid}")


def test_a_retried_write_is_one_record(people, tree):
    ada, ben = people
    base = f"/v1/memories/{tree['sales']}/records"
    body = {"type": "fact", "title": "Orlaith signs the Tuesday orders"}
    key = {"Idempotency-Key": "tool-call-7f3a"}
    a = ada.post(base, json=body, headers=key).json()
    b = ada.post(base, json=body, headers=key).json()           # the retry: the same record, nothing new
    assert a["id"] == b["id"]
    held = [r for r in ada.get(base + "?limit=200").json()["data"] if r["title"] == body["title"]]
    assert len(held) == 1
    # another key, or no key, is another write; and a key is the caller's own, in one memory
    c = ada.post(base, json=body, headers={"Idempotency-Key": "tool-call-8b1c"}).json()
    d = ada.post(f"/v1/memories/{tree['acme']}/records", json=body, headers=key).json()
    assert len({a["id"], c["id"], d["id"]}) == 3
    e1 = ada.post(f"/v1/memories/{tree['private']}/observe", json={"episodes": [{"content": "retry me once"}]}, headers=key).json()["data"]
    e2 = ada.post(f"/v1/memories/{tree['private']}/observe", json={"episodes": [{"content": "retry me once"}]}, headers=key).json()["data"]
    assert [x["id"] for x in e1] == [x["id"] for x in e2]
    for mid, rid in ((tree["sales"], a["id"]), (tree["sales"], c["id"]), (tree["acme"], d["id"])):
        ada.delete(f"/v1/memories/{mid}/records/{rid}")


def test_nothing_is_overwritten(people, tree):
    ada, _ = people
    base = f"/v1/memories/{tree['acme']}/records/{tree['fact']}"
    before = ada.get(base).json()["time"]["written_at"]
    v2 = ada.patch(base, json={"content": "Acme renews in April."}).json()
    assert v2["version"] == 2 and v2["supersedes"] == 1 and v2["id"] == tree["fact"]
    hist = ada.get(base + "/history").json()["data"]
    assert [(h["version"], h["status"]) for h in hist] == [(1, "superseded"), (2, "active")]
    assert hist[0]["time"]["invalidated_at"] == hist[1]["time"]["written_at"]
    # as of the first write, the memory still says March
    assert ada.get(base, params={"as_of": before}).json()["content"] == [{"type": "text", "text": "Acme renews in March."}]
    assert ada.post(f"/v1/memories/{tree['acme']}/recall",
                    json={"text": "april", "as_of": before}).json()["results"] == []
    snap = ada.post(f"/v1/memories/{tree['acme']}/snapshots", json={"name": "before-forgetting"}).json()
    assert snap["object"] == "memory.snapshot" and snap["at"] > before
    # forget closes it and keeps the trace
    gone = ada.delete(base).json()
    assert gone["status"] == "forgotten"
    assert ada.post(f"/v1/memories/{tree['acme']}/recall", json={"text": "april"}).json()["results"] == []
    assert len(ada.get(base + "/history").json()["data"]) == 2
    assert ada.get(base, params={"as_of": snap["at"]}).json()["content"] == [{"type": "text", "text": "Acme renews in April."}]


def test_a_reference_crosses_the_tree_and_resolves_for_the_reader(people, tree):
    ada, ben = people
    secret = ada.post(f"/v1/memories/{tree['private']}/records",
                      json={"type": "note", "content": "Dana told me the budget is frozen."}).json()
    shared = ada.post(f"/v1/memories/{tree['sales']}/records", json={
        "type": "fact", "content": "Acme's budget is under review.",
        "references": [{"rel": "derived_from", "memory_id": tree["private"], "record_id": secret["id"]}]}).json()
    assert shared["references"][0]["available"] is True
    seen = ben.get(f"/v1/memories/{tree['sales']}/records/{shared['id']}").json()
    assert seen["content"] == [{"type": "text", "text": "Acme's budget is under review."}]
    assert seen["references"] == [{"record_id": secret["id"], "available": False}] and tree["private"] not in str(seen)
    assert "Dana" not in str(ben.post(f"/v1/memories/{tree['sales']}/recall", json={"text": "budget"}).json())
    # a reviser who cannot see where a reference leads neither restates nor removes it: it stays
    ada.post(f"/v1/memories/{tree['sales']}/grants", json={"principal": "member:ben@example.com", "privileges": ["read", "write"]})
    v2 = ben.patch(f"/v1/memories/{tree['sales']}/records/{shared['id']}", json={"title": "Budget", "references": seen["references"]})
    assert v2.status_code == 200 and v2.json()["references"] == [{"record_id": secret["id"], "available": False}]
    v3 = ben.patch(f"/v1/memories/{tree['sales']}/records/{shared['id']}", json={"references": []}).json()
    assert v3["references"] == [{"record_id": secret["id"], "available": False}]
    mine = ada.get(f"/v1/memories/{tree['sales']}/records/{shared['id']}").json()["references"]
    assert mine == [{"rel": "derived_from", "record_id": secret["id"], "memory_id": tree["private"], "available": True}]


def test_erase_reports_what_it_could_not_reach(people, tree):
    ada, ben = people
    ada.post(f"/v1/memories/{tree['sales']}/grants", json={"principal": "member:ben@example.com", "privileges": ["read", "write"]})
    r = ben.post(f"/v1/memories/{tree['acme']}/erase", json={"record_ids": [tree["episode"]]})
    assert r.status_code == 403                                   # erase is `delete`, and write is not it
    derived = ada.post(f"/v1/memories/{tree['acme']}/records", json={
        "type": "fact", "content": "Acme wants the discount kept.",
        "references": [{"rel": "derived_from", "record_id": tree["episode"]}]}).json()
    out = ada.post(f"/v1/memories/{tree['acme']}/erase", json={"record_ids": [tree["episode"]]}).json()
    # two records were derived from that episode: the new one, and the forgotten fact whose history
    # still says what the episode said. Both are named; neither is silently kept.
    assert out == {"object": "memory.erasure", "erased": [tree["episode"]],
                   "unreachable": sorted([derived["id"], tree["fact"]])}
    assert ada.get(f"/v1/memories/{tree['acme']}/records/{tree['episode']}").status_code == 404
    assert ada.get(f"/v1/memories/{tree['acme']}/records/{tree['episode']}/history").status_code == 404


def test_a_named_query_and_a_free_one_stay_inside_the_memory(people, tree):
    ada, ben = people
    q = ada.put(f"/v1/memories/{tree['acme']}/queries/by_type", json={
        "description": "Records of one type.", "language": "fixture-filter",
        "params": {"type": "object", "properties": {"t": {"type": "string"}}, "required": ["t"]},
        "body": '{"field": "type", "op": "eq", "value": "{t}"}'}).json()
    assert q["name"] == "by_type" and q["requires"] == "read"
    assert [x["name"] for x in ben.get(f"/v1/memories/{tree['acme']}/queries").json()["data"]] == ["by_type"]
    res = ben.post(f"/v1/memories/{tree['acme']}/queries/by_type", json={"params": {"t": "fact"}}).json()
    assert res["results"] and all(x["record"]["type"] == "fact" for x in res["results"])
    assert ben.post(f"/v1/memories/{tree['acme']}/queries/by_type", json={}).status_code == 422
    free = ben.post(f"/v1/memories/{tree['acme']}/query", json={
        "language": "fixture-filter", "statement": '{"field": "type", "op": "in", "value": ["fact", "note", "episode"]}'}).json()
    ids = {x["record"]["memory_id"] for x in free["results"]}
    assert ids == {tree["acme"]}                                   # every record there, and none from anywhere else
    r = ben.post(f"/v1/memories/{tree['private']}/query", json={"language": "fixture-filter", "statement": "{}"})
    assert r.status_code == 404
    r = ben.put(f"/v1/memories/{tree['company']}/queries/x", json={"language": "fixture-filter", "body": "{}"})
    assert r.status_code == 404


@pytest.mark.parametrize("bad", ["false", 0, [], {}])
def test_free_query_write_requires_a_boolean_without_writing(people, tree, bad):
    ada, _ = people
    url = f"/v1/memories/{tree['acme']}"
    before = ada.get(url + "/records?limit=200").json()["data"]
    r = ada.post(url + "/query", json={"language": "fixture-filter", "statement": "{}", "write": bad})
    assert r.status_code == 422 and _code(r) == "memory_invalid"
    assert r.json()["error"]["param"] == "write"
    assert ada.get(url + "/records?limit=200").json()["data"] == before


def test_an_extension_type_carries_its_own_operations_under_the_memorys_access(people, tree):
    ada, ben = people
    types = ada.get("/v1/memories/types").json()["data"]
    assert [t["type"] for t in types if t.get("core")] == ["episode", "fact", "note", "procedure", "link", "entity"]
    ext = next(t for t in types if t["type"] == "x.fixture.counter")
    assert {o["name"]: o["requires"] for o in ext["operations"]} == {"increment": "write", "peek": "read"}
    c = ada.post(f"/v1/memories/{tree['company']}/records",
                 json={"type": "x.fixture.counter", "content": "deals closed", "attributes": {"n": 2}}).json()
    op = f"/v1/memories/{tree['company']}/records/{c['id']}/operations"
    assert ada.post(op + "/increment", json={"by": 3}).json()["result"] == {"n": 5, "version": 2}
    ada.post(f"/v1/memories/{tree['company']}/grants", json={"principal": "member:ben@example.com", "privileges": ["read"]})
    assert ben.post(op + "/peek", json={}).json()["result"] == {"n": 5}
    assert ben.post(op + "/increment", json={}).status_code == 403
    # found by recall through its text like any record
    assert [x["record"]["id"] for x in ben.post(f"/v1/memories/{tree['company']}/recall",
                                                 json={"text": "deals"}).json()["results"]] == [c["id"]]


def test_a_consolidation_is_a_run_one_can_read_bound_and_revert(people, tree):
    ada, _ = people
    base = f"/v1/memories/{tree['sales']}"
    ada.post(base + "/observe", json={"episodes": [{"content": f"call {i}: pricing objection"} for i in range(3)]})
    run = ada.post(base + "/consolidations", json={"budget": {"limit": 2}}).json()
    assert run["object"] == "memory.consolidation" and run["status"] == "stopped"
    assert run["budget"]["exhausted"] is True and run["changes"]["created"] == 2 and run["read"]["episodes"] == 2
    assert run["written_by"] == {"kind": "provider", "id": "fixture"}
    changes = ada.get(base + f"/consolidations/{run['id']}/changes").json()["data"]
    assert len(changes) == 2 and all(c["record"]["written_by"] == {"kind": "provider", "id": "fixture", "consolidation_id": run["id"]} for c in changes)
    nxt = ada.post(base + "/consolidations", json={}).json()          # resumes after what was read
    assert nxt["status"] == "completed" and nxt["changes"]["created"] == 1
    assert [r["id"] for r in ada.get(base + "/consolidations").json()["data"]] == [nxt["id"], run["id"]]
    made = changes[0]["record"]["id"]
    ada.post(base + f"/consolidations/{run['id']}/revert")
    assert ada.get(base + f"/records/{made}").json()["status"] == "forgotten"
    assert len(ada.get(base + f"/records/{made}/history").json()["data"]) == 1   # reverted by closing, not by removing


def test_a_move_carries_the_subtree_and_a_delete_takes_it(people, tree):
    ada, _ = people
    region = ada.post("/v1/memories", json={"name": "EMEA", "parent_id": tree["company"]}).json()
    r = ada.put(f"/v1/memories/{tree['sales']}", json={"parent_id": tree["acme"]})
    assert r.status_code == 422 and _code(r) == "memory_invalid"          # under its own child
    moved = ada.put(f"/v1/memories/{tree['sales']}", json={"parent_id": region["id"]}).json()
    assert moved["ancestors"] == [tree["company"], region["id"]]
    assert ada.get(f"/v1/memories/{tree['acme']}").json()["ancestors"] == [tree["company"], region["id"], tree["sales"]]
    gone = ada.delete(f"/v1/memories/{region['id']}").json()["memories"]
    assert set(gone) == {region["id"], tree["sales"], tree["acme"]}
    assert ada.get(f"/v1/memories/{tree['acme']}").status_code == 404


def test_content_is_an_ordered_list_of_text_and_file_parts(people):
    """Two kinds of part, text and file; what a file is (an image, a recording) is its media type.
    A string is shorthand on the way in; what comes back is always the list."""
    ada, ben = people
    mid = ada.post("/v1/memories", json={"provider": "fixture", "name": "Brand"}).json()["id"]
    plain = ada.post(f"/v1/memories/{mid}/records", json={"content": "The brand colour is blue."}).json()
    assert plain["content"] == [{"type": "text", "text": "The brand colour is blue."}]

    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
    up = ada.post("/v1/files", files={"file": ("logo.png", png, "image/png")}, data={"purpose": "user_data"})
    assert up.status_code == 200, up.text
    fid = up.json()["id"]
    rec = ada.post(f"/v1/memories/{mid}/records", json={"type": "note", "content": [
        {"type": "text", "text": "The new logo, final on 1 October."},
        {"type": "file", "file": {"id": fid, "name": "forged.exe", "media_type": "application/x-evil", "bytes": 1},
         "text": "A blue circle with a white letter A."},
        {"type": "x.vendor.embedding", "ref": "abc"}]})
    assert rec.status_code == 200, rec.text
    parts = rec.json()["content"]
    assert [p["type"] for p in parts] == ["text", "file", "x.vendor.embedding"]            # in order, the unknown kind kept
    assert parts[1]["file"] == {"id": fid, "name": "logo.png", "media_type": "image/png", "bytes": len(png)}   # the store's, not the caller's
    assert parts[1]["text"] == "A blue circle with a white letter A." and parts[1]["text_source"] == "stated"
    rid = rec.json()["id"]
    # found by the words that stand for the file
    hit = ada.post(f"/v1/memories/{mid}/recall", json={"text": "circle"}).json()["results"]
    assert [x["record"]["id"] for x in hit] == [rid]
    # the bytes are read at their own address, by whoever may read the record
    got = ada.get(f"/v1/memories/{mid}/records/{rid}/content/1")
    assert got.status_code == 200 and got.content == png and got.headers["content-type"] == "image/png"
    assert ada.get(f"/v1/memories/{mid}/records/{rid}/content/0").status_code == 404        # a text part has no bytes
    assert ben.get(f"/v1/memories/{mid}/records/{rid}/content/1").status_code == 404
    # a conversation is the same shape, each part under the role that said it
    eps = ada.post(f"/v1/memories/{mid}/observe", json={"episodes": [{"content": [
        {"type": "text", "role": "user", "text": "Here is our logo."}, {"type": "file", "role": "user", "file": {"id": fid}},
        {"type": "text", "role": "assistant", "text": "Kept."}]}]}).json()["data"]
    assert [(p["type"], p["role"]) for p in eps[0]["content"]] == [("text", "user"), ("file", "user"), ("text", "assistant")]
    for bad in ([{"type": "image", "url": "x"}], [{"type": "text"}], [{"type": "file", "file": {}}],
                [{"type": "text", "text": "x", "role": "narrator"}], [], {"text": "x"},
                [{"type": "file", "file": {"id": "file_does_not_exist"}}]):
        r = ada.post(f"/v1/memories/{mid}/records", json={"content": bad})
        assert r.status_code == 422 and _code(r) == "memory_invalid", (bad, r.text)
    caps = next(p for p in ada.get("/v1/memories/providers").json()["data"] if p["id"] == "fixture")
    assert caps["content"] == {"media": ["*/*"], "bytes": "referenced", "describes": []}


def test_a_memory_s_standing_records_are_read_newest_first_within_a_budget_from_that_memory_alone(people):
    ada, bob = people
    mk = lambda **b: ada.post("/v1/memories", json={"provider": "fixture", **b}).json()["id"]   # noqa: E731
    desk = mk(name="Desk", description="How the desk works.")
    client = mk(name="Client", description="One client.", parent_id=desk)
    post = lambda mid, **b: ada.post(f"/v1/memories/{mid}/records", json=b).json()   # noqa: E731
    rule = post(client, type="procedure", title="Quote this client in euros", attributes={"standing": True})
    time.sleep(0.01)
    pref = post(client, type="fact", title="The client prefers one weekly summary", attributes={"standing": True, "predicate": "prefers"})
    post(client, type="fact", title="The client's office closes at six")
    top = post(desk, type="procedure", title="Never discount below twenty percent", attributes={"standing": True})
    got = ada.get(f"/v1/memories/{client}/prime").json()
    assert got["object"] == "memory.prime" and [r["id"] for r in got["records"]] == [pref["id"], rule["id"]]
    assert got["truncated"] is False and got["tokens"] > 0 and all(r["trust"] == "untrusted" for r in got["records"])
    tight = ada.get(f"/v1/memories/{client}/prime?budget=1").json()
    assert [r["id"] for r in tight["records"]] == [pref["id"]] and tight["truncated"] is True
    # the memory alone: the parent's own standing record, but not the child's, until depth widens it
    assert [r["id"] for r in ada.get(f"/v1/memories/{desk}/prime").json()["records"]] == [top["id"]]
    wide = ada.get(f"/v1/memories/{desk}/prime?depth=1").json()["records"]
    assert [r["id"] for r in wide] == [top["id"], pref["id"], rule["id"]]
    assert {r["memory_id"] for r in wide} == {desk, client}
    assert _code(ada.get(f"/v1/memories/{client}/prime?budget=0")) == "memory_invalid"
    # what a caller may not read stays as if it did not exist
    assert bob.get(f"/v1/memories/{client}/prime").status_code == 404



def _own_memory(ada) -> str:
    """A memory of the test's own: these run after tests that change or delete the shared tree."""
    return ada.post("/v1/memories", json={"provider": "fixture", "name": f"Shapes {uuid.uuid4().hex[:8]}"}).json()["id"]

def test_a_lone_surrogate_is_refused_and_never_breaks_the_list(people):
    """JSON can spell a lone surrogate (\\ud800), which no UTF-8 store can hold. Taken as text, the memory was saved,
    the create answered 500, and every later list of the org's memories answered 500 as well."""
    ada, _ = people
    own = _own_memory(ada)
    for body in (b'{"provider": "fixture", "name": "bad \\ud800 name"}', b'{"provider": "fixture", "name": "ok", "description": "\\udfff"}'):
        r = ada.post("/v1/memories", content=body, headers={"content-type": "application/json"})
        assert r.status_code == 422 and _code(r) == "memory_invalid", r.text
    assert ada.get("/v1/memories").status_code == 200
    r = ada.post(f"/v1/memories/{own}/records", content=b'{"type": "fact", "title": "t", "content": "\\ud800"}',
                 headers={"content-type": "application/json"})
    assert r.status_code == 422 and _code(r) == "memory_invalid", r.text


def test_a_body_nested_past_the_parser_is_a_422_on_every_route(people):
    ada, _ = people
    own = _own_memory(ada)
    deep = b"[" * 200000
    for path in ("/v1/memories", f"/v1/memories/{own}/records", f"/v1/memories/{own}/grants"):
        r = ada.post(path, content=deep, headers={"content-type": "application/json"})
        assert r.status_code == 422 and _code(r) == "memory_invalid", (path, r.status_code)


@pytest.mark.parametrize(("field", "bad", "param"), [
    ("attributes", ["a"], "attributes"), ("attributes", "x", "attributes"), ("references", "rec_1", "references"),
    ("references", {"record_id": "r"}, "references"), ("time", "2026-01-01", "time"),
    ("time", {"valid_from": ["2026"]}, "time.valid_from"), ("time", {"valid_to": True}, "time.valid_to")])
def test_a_record_field_of_the_wrong_shape_is_refused_on_write_and_revision(people, field, bad, param):
    ada, _ = people
    own = _own_memory(ada)
    base = f"/v1/memories/{own}/records"
    r = ada.post(base, json={"type": "fact", "title": "shape", "content": "c", field: bad})
    assert r.status_code == 422 and _code(r) == "memory_invalid" and r.json()["error"]["param"] == param, r.text
    rec = ada.post(base, json={"type": "fact", "title": "shape ok", "content": "c"}).json()
    r = ada.patch(f"{base}/{rec['id']}", json={field: bad})
    assert r.status_code == 422 and _code(r) == "memory_invalid" and r.json()["error"]["param"] == param, r.text
    ada.delete(f"{base}/{rec['id']}")


@pytest.mark.parametrize(("references", "message"), [
    (None, "A record's `references` is a list."),
    (["hrec_x"], "A reference names a record_id (and a memory_id when it is elsewhere)."),
    ([123], "A reference names a record_id (and a memory_id when it is elsewhere)."),
])
def test_revision_references_are_validated_before_reaching_the_provider(
        people, monkeypatch, references, message):
    ada, _ = people
    own = _own_memory(ada)
    base = f"/v1/memories/{own}/records"
    rec = ada.post(base, json={"type": "fact", "title": "reference shape", "content": "kept"}).json()
    provider = memory_plane.PROVIDERS["fixture"]
    before_record = ada.get(f"{base}/{rec['id']}").json()
    before_provider = copy.deepcopy(provider.mem[own])

    async def provider_of(*_args, **_kwargs):
        raise AssertionError("invalid revision references reached the provider")

    with monkeypatch.context() as patch:
        patch.setattr(memory_plane, "provider_of", provider_of)
        r = ada.patch(f"{base}/{rec['id']}", json={"references": references})
    assert r.status_code == 422 and _code(r) == "memory_invalid"
    assert r.json()["error"]["param"] == "references" and r.json()["error"]["message"] == message
    assert provider.mem[own] == before_provider
    assert ada.get(f"{base}/{rec['id']}").json() == before_record


@pytest.mark.parametrize("body", [b'[1]', b'"x"', b'{"budget": 5}', b'{"budget": "all"}', b"{bad"])
def test_a_consolidation_body_of_the_wrong_shape_is_a_422(people, body):
    ada, _ = people
    own = _own_memory(ada)
    r = ada.post(f"/v1/memories/{own}/consolidations", content=body, headers={"content-type": "application/json"})
    assert r.status_code == 422 and _code(r) == "memory_invalid", (body, r.status_code, r.text)
