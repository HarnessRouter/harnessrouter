"""Built-in control-plane skills (SEP-2640), not a harness's own or a voice call's skills.

Only the startup loader sees the filesystem. A read returns the exact bytes that
were hashed for the manifest, even if the directory changes under a running gateway.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from copy import deepcopy
from pathlib import Path
from urllib.parse import quote, unquote

import yaml
from mcp_control import MCPRegistry
from mcp_dispatch import InvalidParams

BUILTIN_ROOT = Path(__file__).with_name("control_skills")
EXTENSION = "io.modelcontextprotocol/skills"
_PAGE_SIZE = 50
_MAX_FILES = 512
_MAX_BYTES = 16 * 1024 * 1024
_CACHE = {"ttlMs": 0, "cacheScope": "private"}
_FRONTMATTER = re.compile(r"^\ufeff?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", re.DOTALL)


class _FrontmatterLoader(yaml.SafeLoader):
    # JSON object keys are strings. In particular, do not let YAML 1.1 collapse
    # keys such as `on` and `yes` into the same boolean before we see them.
    def construct_mapping(self, node, deep=False):
        fields = {}
        for key, value in node.value:
            if not isinstance(key, yaml.ScalarNode) or key.value in fields:
                raise ValueError("expected unique scalar frontmatter keys")
            fields[key.value] = self.construct_object(value, deep=deep)
        return fields


def _frontmatter(name: str, raw: bytes) -> dict:
    match = _FRONTMATTER.match(raw.decode("utf-8"))
    if not match:
        raise ValueError(f"{name}: missing SKILL.md frontmatter")
    try:
        fields = yaml.load(match[1], Loader=_FrontmatterLoader)
        # Reject non-JSON YAML values at startup, not while serializing a client response.
        json.dumps(fields, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except (yaml.YAMLError, TypeError, ValueError) as exc:
        raise ValueError(f"{name}: invalid SKILL.md frontmatter") from exc
    if not isinstance(fields, dict) or fields.get("name") != name:
        raise ValueError(f"{name}: SKILL.md name must match its directory")
    description = fields.get("description")
    if not isinstance(description, str) or not description.strip() or len(description) > 1024:
        raise ValueError(f"{name}: invalid SKILL.md description")
    return fields


def _files(directory: Path):
    for path in sorted(directory.iterdir()):
        if path.is_symlink():
            raise ValueError(f"symbolic link in skill: {path}")
        if path.is_dir():
            yield from _files(path)
        elif path.is_file():
            yield path
        else:
            raise ValueError(f"not a regular skill file: {path}")


def _lookup(index: dict, params: dict):
    uri = params.get("uri")
    if not isinstance(uri, str) or uri not in index:
        raise InvalidParams
    return index[uri]


def _page(key: str, entries: list[dict], params: dict) -> dict:
    start = 0
    if "cursor" in params:
        cursor = params["cursor"]
        # Accept only page boundaries that this listing can actually issue.
        for i in range(_PAGE_SIZE, len(entries), _PAGE_SIZE):
            if cursor == f"{key}:{i}":
                start = i
                break
        else:
            raise InvalidParams
    end = start + _PAGE_SIZE
    result = {key: deepcopy(entries[start:end])}
    if end < len(entries):
        result["nextCursor"] = f"{key}:{end}"
    return result


class SkillIndex:
    def __init__(self, skills: dict[str, dict], files: dict[str, bytes]):
        self._skills = skills
        self._files = files
        self._listing = list(skills.values())
        self._resources = [{"uri": uri, "name": unquote(uri.rsplit("/", 1)[-1]), "size": len(raw)}
                           for uri, raw in files.items()]

    @classmethod
    def from_directory(cls, root: Path) -> SkillIndex:
        skills, files = {}, {}
        if root.is_symlink():
            raise ValueError(f"symbolic link at skills root: {root}")
        if not root.exists():  # The first built-ins ship with the tools they describe.
            return cls(skills, files)
        for directory in sorted(root.iterdir()):
            name = directory.name
            if directory.is_symlink() or not directory.is_dir():
                raise ValueError(f"expected a skill directory: {directory}")
            if len(name) > 64 or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
                raise ValueError(f"invalid skill name: {name}")
            base = f"skill://{name}/"
            entry = base + "SKILL.md"
            resources = []
            remaining = _MAX_BYTES
            for path in _files(directory):
                if len(resources) >= _MAX_FILES or path.stat().st_size > remaining:
                    raise ValueError(f"{name}: exceeds the skill file count or size limit")
                uri = base + quote(path.relative_to(directory).as_posix())
                raw = path.read_bytes()
                remaining -= len(raw)
                files[uri] = raw
                resources.append({"uri": uri, "digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
                                  "size": len(raw)})
            if entry not in files:
                raise ValueError(f"{name}: missing SKILL.md")
            skills[entry] = {"uri": entry, "frontmatter": _frontmatter(name, files[entry]),
                             "resources": resources}
        return cls(skills, files)

    def list_skills(self, params: dict) -> dict:
        return {**_CACHE, **_page("skills", self._listing, params)}

    def get_skill(self, params: dict) -> dict:
        return {**_CACHE, "skill": deepcopy(_lookup(self._skills, params))}

    def list_resources(self, params: dict) -> dict:
        return _page("resources", self._resources, params)

    def read_resource(self, params: dict) -> dict:
        raw = _lookup(self._files, params)
        uri = params["uri"]
        content = {"uri": uri}
        if uri.endswith(".md"):
            content["mimeType"] = "text/markdown"
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        if text is None or "\x00" in text:
            content["blob"] = base64.b64encode(raw).decode("ascii")
        else:
            content["text"] = text
        return {"contents": [content]}


def register(registry: MCPRegistry, index: SkillIndex) -> None:
    """Adapt the built-in, caller-independent catalog to the shared request handlers."""
    def handler(method):
        async def invoke(request, params):
            return method(params)
        return invoke

    registry.register_extension(EXTENSION, {}, {"skills/list": handler(index.list_skills),
                                                "skills/get": handler(index.get_skill)})
    registry.register_resource("skill", handler(index.read_resource), lister=handler(index.list_resources))
