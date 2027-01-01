"""The memory control-plane tools against a seam that is not this gateway's plane: what is listed, what is
refused in words, and what the seam is asked. memory_control.py is served by any gateway, so nothing here
may depend on where memories are kept."""
from __future__ import annotations

import ast
import asyncio
import json
import os
import pathlib
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import memory_control as mc  # noqa: E402


class Fake:
    """A seam that keeps nothing and records what it was asked."""

    def __init__(self, answers=None, refuse=None, errors=None):
        self.answers = answers or {}
        self.refuse = refuse or {}
        self.errors = errors or {}
        self.asked = []

    async def _answer(self, what, *args):
        self.asked.append((what, *args))
        if what in self.refuse:
            raise mc.Refused(*self.refuse[what])
        if what in self.errors:
            raise self.errors[what]
        return self.answers.get(what, {"object": what})

    async def memories(self, query):
        return await self._answer("memories", query)

    async def memory(self, mid):
        return await self._answer("memory", mid)

    async def providers(self):
        return await self._answer("providers")

    async def types(self):
        return await self._answer("types")

    async def schema(self, mid):
        return await self._answer("schema", mid)

    async def grants(self, mid):
        return await self._answer("grants", mid)

    async def harness_memories(self, hid):
        return await self._answer("harness_memories", hid)


def call(fake, name, args):
    return asyncio.run(mc.run(fake, name, args))


def test_every_tool_is_a_read_and_is_annotated_as_one():
    listed = mc.tools()
    names = [t["name"] for t in listed]
    assert len(names) == len(set(names)) and listed
    for t in listed:
        assert t["annotations"] == {"readOnlyHint": True, "destructiveHint": False}
        assert t["inputSchema"]["type"] == "object" and t["inputSchema"].get("additionalProperties") is False
        assert t["description"]


def test_an_unknown_tool_is_refused_and_every_listed_one_is_served():
    fake = Fake()
    text, err = call(fake, "memory_delete", {"id": "m1"})
    assert err and "No tool named" in text and fake.asked == []
    for t in mc.tools():
        args = {"id": "m1"} if "id" in t["inputSchema"].get("properties", {}) else (
            {"harness": "h1"} if "harness" in t["inputSchema"].get("properties", {}) else {})
        _, err = call(fake, t["name"], args)
        assert not err, t["name"]


def test_memory_list_sends_only_the_filters_given():
    fake = Fake(answers={"memories": {"object": "list", "data": [{"id": "m1", "name": "Team"}]}})
    text, err = call(fake, "memory_list", {})
    assert not err and fake.asked == [("memories", {})]
    assert json.loads(text)["data"][0]["id"] == "m1"
    call(fake, "memory_list", {"parent": "m1", "q": "team", "sort": "recent", "granted": True, "counts": False})
    assert fake.asked[-1] == ("memories", {"parent": "m1", "q": "team", "sort": "recent", "granted": True,
                                          "counts": False})


def test_a_bad_filter_is_refused_before_the_seam_is_asked():
    fake = Fake()
    assert call(fake, "memory_list", {"sort": "oldest"})[1]
    assert call(fake, "memory_list", {"granted": "yes"})[1]
    for bad in ({"parent": 123}, {"ancestor": []}, {"q": ["x"]}, {"parent": ""}, {"q": "  "}):
        text, err = call(fake, "memory_list", bad)
        assert err and "do not make a call" in text, bad
    assert fake.asked == []


def test_a_seams_own_error_is_one_neutral_line_and_carries_none_of_its_words():
    fake = Fake(errors={"memory": ValueError("engine said: bad page token")})
    text, err = call(fake, "memory_get", {"id": "m1"})
    assert err and text == "The memory service could not answer the call."
    assert "engine said" not in text and "page token" not in text


def test_the_id_tools_ask_the_matching_route_with_the_id():
    fake = Fake()
    for tool, key in (("memory_get", "id"), ("memory_schema_get", "id"), ("memory_grants_list", "id"),
                      ("harness_memories_list", "harness")):
        text, err = call(fake, tool, {key: " x1 "})
        assert not err and fake.asked[-1] == ({"memory_get": "memory", "memory_schema_get": "schema",
                                              "memory_grants_list": "grants",
                                              "harness_memories_list": "harness_memories"}[tool], "x1")
        assert call(fake, tool, {})[1] and call(fake, tool, {key: ""})[1]


def test_the_engine_and_type_lists_ask_their_routes():
    fake = Fake()
    assert not call(fake, "memory_providers", {})[1]
    assert not call(fake, "memory_types", {})[1]
    assert fake.asked == [("providers",), ("types",)]


def test_not_found_and_not_permitted_read_the_same():
    for code in ("memory_not_found", "memory_forbidden"):
        fake = Fake(refuse={"memory": (code, "Memory m1 is elsewhere.")})
        text, err = call(fake, "memory_get", {"id": "m1"})
        assert err and text == "There is no such memory within your reach."


def test_another_refusal_says_its_own_words():
    fake = Fake(refuse={"schema": ("memory_unsupported", "This memory's provider keeps no schema.")})
    text, err = call(fake, "memory_schema_get", {"id": "m1"})
    assert err and text == "This memory's provider keeps no schema."


def test_a_long_answer_is_cut_with_a_marker_that_says_so():
    long = {"object": "list", "data": [{"id": f"m{i}", "name": "x" * 200} for i in range(400)]}
    text, err = call(Fake(answers={"memories": long}), "memory_list", {})
    assert not err and len(text) <= mc.TEXT_CAP + 40 and text.endswith("… (cut: narrow the listing)")


def test_arguments_that_are_not_an_object_are_refused():
    fake = Fake()
    assert call(fake, "memory_get", [1, 2])[1]
    assert call(fake, "memory_get", "not json")[1]
    assert call(fake, "memory_get", "{\"id\": \"m1\"}") == (json.dumps({"object": "memory"}, indent=1), False)


def test_the_module_imports_nothing_of_the_gateway():
    """It is taken whole by any gateway: nothing in it may reach this one's plane or routes."""
    tree = ast.parse(pathlib.Path(mc.__file__).read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= {"__future__", "json", "logging", "typing"}, imported


def test_a_seam_failure_is_logged_by_type_and_never_by_its_words(caplog):
    class Broken:
        async def providers(self):
            raise RuntimeError("engine said: canary-words")
    text, is_error = asyncio.run(mc.run(Broken(), "memory_providers", {}))
    assert is_error and "canary-words" not in text
    assert "memory_providers" in caplog.text and "RuntimeError" in caplog.text and "canary-words" not in caplog.text
