"""Built-in skill manifests, resource snapshots and executable documentation checks."""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import re
import sys

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import app as gw
import mcp_skills as skills
from mcp_dispatch import InvalidParams

EXAMPLE = '''---
name: greet
description: >-
  Say hello
  by name.
metadata:
  author: HarnessRouter
  tags: [example, greeting]
---
Call the greeting tool:

```mcp-tool-call
{"name":"greet_user","arguments":{"name":"Ada"}}
```
'''
TOOL = {"name": "greet_user", "inputSchema": {"type": "object", "required": ["name"],
                                               "properties": {"name": {"type": "string"}}}}


def check_examples(markdown, tools):
    """Each mcp-tool-call fence holds one tools/call params object, never executed here."""
    schemas = {tool["name"]: tool["inputSchema"] for tool in tools}
    examples = re.findall(r"^```mcp-tool-call[ \t]*\r?\n(.*?)^```[ \t]*\r?$", markdown, re.MULTILINE | re.DOTALL)
    assert examples, "missing mcp-tool-call example"
    for example in examples:
        call = json.loads(example)
        json.dumps(call, allow_nan=False)  # Reject non-finite numbers before validating the schema.
        name = call["name"]
        assert name in schemas, f"unknown tool: {name}"
        Draft202012Validator(schemas[name], registry=Registry()).validate(call.get("arguments", {}))


def check_catalog(root, tools):
    for path in root.rglob("*.md"):
        markdown = path.read_text(encoding="utf-8")
        if path.name == "SKILL.md" or "```mcp-tool-call" in markdown:
            check_examples(markdown, tools)


def test_built_in_examples_match_registered_tools():
    check_catalog(skills.BUILTIN_ROOT, gw._PUBLIC_MCP.tools())


def test_examples_in_supporting_files_are_also_checked(directory):
    refs = directory / "greet" / "references"
    refs.mkdir()
    (refs / "intro.md").write_text("No examples here.", encoding="utf-8")
    check_catalog(directory, [TOOL])
    (refs / "usage.md").write_text(EXAMPLE.replace("greet_user", "old_name"), encoding="utf-8")
    with pytest.raises(AssertionError, match="unknown tool: old_name"):
        check_catalog(directory, [TOOL])


def test_check_examples_uses_the_supplied_tool_list():
    from jsonschema import ValidationError

    check_examples(EXAMPLE, [TOOL])
    with pytest.raises(AssertionError, match="unknown tool: greet_user"):
        check_examples(EXAMPLE, [])
    with pytest.raises(ValidationError):
        check_examples(EXAMPLE.replace('"Ada"', '42'), [TOOL])
    with pytest.raises(AssertionError, match="missing mcp-tool-call"):
        check_examples("Just prose.", [TOOL])
    with pytest.raises(ValueError):
        check_examples(EXAMPLE.replace('"Ada"', 'NaN'), [TOOL])


@pytest.fixture
def directory(tmp_path):
    root = tmp_path / "skills"
    folder = root / "greet"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_bytes(EXAMPLE.encode())
    return root


def test_manifest_and_reads_use_the_same_original_bytes(directory):
    folder = directory / "greet"
    (folder / "references").mkdir()
    note = folder / "references" / "中文 #1.md"
    note.write_bytes("你好\r\n".encode())
    (folder / "data.bin").write_bytes(b"\xff\x00\x01")
    index = skills.SkillIndex.from_directory(directory)
    note.write_text("replaced", encoding="utf-8")
    (folder / "SKILL.md").unlink()
    (folder / "new.txt").write_text("not indexed", encoding="utf-8")

    skill, = index.list_skills({})["skills"]
    assert skill["uri"] == "skill://greet/SKILL.md"
    assert skill["frontmatter"] == {"name": "greet", "description": "Say hello by name.",
                                    "metadata": {"author": "HarnessRouter", "tags": ["example", "greeting"]}}
    expected = {skill["uri"]: EXAMPLE.encode(), "skill://greet/data.bin": b"\xff\x00\x01",
                "skill://greet/references/%E4%B8%AD%E6%96%87%20%231.md": "你好\r\n".encode()}
    assert len(skill["resources"]) == len(expected)
    assert {r["uri"] for r in skill["resources"]} == set(expected)
    for item in skill["resources"]:
        uri = item["uri"]
        raw = expected[uri]
        assert item["size"] == len(raw)
        assert item["digest"] == "sha256:" + hashlib.sha256(raw).hexdigest()
        content, = index.read_resource({"uri": uri})["contents"]
        assert content["uri"] == uri
        if uri.endswith(".md"):
            assert content["mimeType"] == "text/markdown" and content["text"].encode() == raw
        else:
            assert base64.b64decode(content["blob"], validate=True) == raw
    with pytest.raises(InvalidParams):
        index.read_resource({"uri": "skill://greet/new.txt"})


def test_list_and_get_do_not_share_mutable_results(directory):
    index = skills.SkillIndex.from_directory(directory)
    entry, = index.list_skills({})["skills"]
    params = {"uri": entry["uri"]}
    other = index.get_skill(params)["skill"]
    assert entry == other
    entry["frontmatter"]["metadata"].clear()
    other["resources"].clear()
    fresh = index.get_skill(params)["skill"]
    assert fresh["frontmatter"]["metadata"]["author"] == "HarnessRouter"
    assert len(fresh["resources"]) == 1


def test_empty_catalog(tmp_path):
    index = skills.SkillIndex.from_directory(tmp_path / "absent")
    assert index.list_skills({}) == {"skills": [], "ttlMs": 0, "cacheScope": "private"}
    assert index.list_resources({}) == {"resources": []}


def test_paginated_lists_are_stable_and_do_not_split_manifests(directory, monkeypatch):
    monkeypatch.setattr(skills, "_PAGE_SIZE", 1)
    (directory / "greet" / "extra.txt").write_bytes(b"extra")
    (directory / "another").mkdir()
    (directory / "another" / "SKILL.md").write_bytes(EXAMPLE.replace("name: greet", "name: another").encode())
    index = skills.SkillIndex.from_directory(directory)
    first = index.list_skills({})
    second = index.list_skills({"cursor": first["nextCursor"]})
    assert first["skills"][0]["uri"] == "skill://another/SKILL.md"
    assert second["skills"][0]["uri"] == "skill://greet/SKILL.md"
    assert len(second["skills"][0]["resources"]) == 2 and "nextCursor" not in second
    resources = index.list_resources({})
    assert len(resources["resources"]) == 1
    assert index.list_resources({"cursor": resources["nextCursor"]})["resources"][0]["uri"] == "skill://greet/SKILL.md"
    for cursor in [None, [], 1, "", "skills:0", "skills:2", "bad", resources["nextCursor"]]:
        with pytest.raises(InvalidParams):
            index.list_skills({"cursor": cursor})


@pytest.mark.parametrize("uri", [None, [], {}, "greet", "/etc/passwd", "file:///etc/passwd", "skill://greet/",
                                 "skill://greet/../SKILL.md", "skill://greet/%2e%2e/SKILL.md",
                                 "skill://greet/./SKILL.md", "skill://greet/SKILL.md?query"])
def test_only_exact_uris_are_accepted(directory, uri):
    index = skills.SkillIndex.from_directory(directory)
    for method in (index.get_skill, index.read_resource):
        with pytest.raises(InvalidParams):
            method({"uri": uri})


@pytest.mark.parametrize("raw", [None, b"no metadata", b"\xff", b"---\n[\n---\n", b"---\nname: greet\n---\n",
                                 b"---\nname: other\ndescription: hi\n---\n",
                                 b"---\nname: greet\ndescription: hi\nmetadata: .nan\n---\n"])
def test_missing_or_invalid_entry_fails_at_startup(directory, raw):
    entry = directory / "greet" / "SKILL.md"
    if raw is None:
        entry.unlink()
    else:
        entry.write_bytes(raw)
    with pytest.raises(ValueError):
        skills.SkillIndex.from_directory(directory)


@pytest.mark.parametrize("target", ["file", "folder", "skill", "root"])
def test_never_follows_links(directory, target):
    outside = directory.parent / "outside"
    outside.mkdir()
    (outside / "hidden").write_bytes(b"not a resource")
    if target == "root":
        link = directory.parent / "link"
        link.symlink_to(directory)
        directory = link
    else:
        parent = directory if target == "skill" else directory / "greet"
        (parent / "link").symlink_to(outside / "hidden" if target == "file" else outside)
    with pytest.raises(ValueError):
        skills.SkillIndex.from_directory(directory)


def test_count_and_size_limits_apply_to_the_whole_skill(directory, monkeypatch):
    (directory / "greet" / "extra").write_bytes(b"x")
    monkeypatch.setattr(skills, "_MAX_BYTES", len(EXAMPLE.encode()))
    with pytest.raises(ValueError, match="limit"):
        skills.SkillIndex.from_directory(directory)
    monkeypatch.setattr(skills, "_MAX_BYTES", 10000)
    monkeypatch.setattr(skills, "_MAX_FILES", 1)
    with pytest.raises(ValueError, match="limit"):
        skills.SkillIndex.from_directory(directory)
