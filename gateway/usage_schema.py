"""The daily usage summary: every field it can hold, and the check that refuses anything else.

This file is the whole list. The gateway builds a summary from it, the receiver (usage-receiver/) checks what
arrives against it, and docs/usage-data.md explains it. A summary with a field, a name or a value that is not
listed here is refused whole, never trimmed and kept.

Standard library only: the receiver's image carries this file and usage_names.json, and nothing else of the gateway.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import uuid

SCHEMA = 1
MAX_BYTES = 16 * 1024
MAX_COUNT = 1_000_000
OTHER = "other"
CUSTOM = "custom"

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "usage_names.json"), encoding="utf-8") as _f:
    _NAMES = json.load(_f)
HARNESSES = frozenset(_NAMES["harnesses"])
MODELS = frozenset(_NAMES["models"])
PROVIDERS = frozenset(_NAMES["providers"])

STATUSES = ("completed", "failed", "cancelled", "incomplete")
ARCHES = ("amd64", "arm64", OTHER)
DEPLOYMENTS = ("docker", "cloudron", OTHER)
SIZES = ("0", "1", "2-5", "6+")
OFTEN = ("1", "2-5", "6-20", "21+")
FEATURES = ("memories", "mcp", "skills", "starter_kits", "realtime")
DURATIONS = ("under_10s", "10s_to_60s", "1m_to_10m", "over_10m")
TOKENS = ("under_10k", "10k_to_100k", "100k_to_1m", "over_1m")

# The three journey fields are one block: a summary may leave all three out, and never some of them.
JOURNEY = ("page_steps", "actions", "flows")
PAGES = ("start", "studio", "new_harness", "harness", "shop", "kit", "extensions", "memories", "memory",
         "providers", "api_keys", "settings", "letter", OTHER)
ACTIONS = ("create_harness", "duplicate_harness", "run_task", "stop_task", "answer_question", "start_kit",
           "connect_provider", "add_plugin", "add_tool_server", "add_skill", "create_memory", "create_api_key",
           "copy_agents_guide", "share_task", "start_voice_call", "upload_to_cloud")
FLOWS: dict[str, tuple[str, ...]] = {
    "first_setup": ("console_opened", "provider_connected", "harness_created", "task_started", "task_completed"),
    "new_harness": ("page_opened", "build_started", "saved"),
    "starter_kit": ("kit_opened", "start_pressed", "set_up"),
    "connect_provider": ("form_opened", "key_submitted", "key_accepted"),
    "build_api": ("keys_page_opened", "key_created", "api_task_completed"),
}
# An install goes through these two once, so each of their steps is counted once in its life.
ONCE = ("first_setup", "build_api")

FIELDS = ("schema", "install_id", "day", "version", "os", "arch", "deployment", "tasks", "api_tasks_completed",
          "by_harness", "by_model", "providers", "harnesses", "api_keys", "workspaces", "features", "duration",
          "tokens", *JOURNEY)

_VERSION_RE = re.compile(r"dev|\d{1,4}\.\d{1,4}\.\d{1,4}(-rc\.?\d{1,4})?")


def size(n: int) -> str:
    return "0" if n <= 0 else "1" if n == 1 else "2-5" if n <= 5 else "6+"


def often(n: int) -> str:
    return "1" if n <= 1 else "2-5" if n <= 5 else "6-20" if n <= 20 else "21+"


def duration(seconds: float) -> str:
    return DURATIONS[0 if seconds < 10 else 1 if seconds < 60 else 2 if seconds <= 600 else 3]


def tokens(n: int) -> str:
    return TOKENS[0 if n < 10_000 else 1 if n < 100_000 else 2 if n <= 1_000_000 else 3]


def version(v: str) -> str:
    """A released version as it is named, and "dev" for anything else (a build of one's own may be named after
    its owner)."""
    v = str(v or "").strip().removeprefix("v")
    return v if _VERSION_RE.fullmatch(v) else "dev"


class Refused(ValueError):
    """What is wrong with a summary: the field's name, never the value that came."""


def _count(v, field: str) -> None:
    if type(v) is not int or not 0 <= v <= MAX_COUNT:
        raise Refused(field)


def _counts(v, names, field: str) -> None:
    if not isinstance(v, dict) or any(k not in names for k in v):
        raise Refused(field)
    for n in v.values():
        _count(n, field)


def _choices(v, names, field: str) -> None:
    """A list of names from `names`, each once."""
    if not isinstance(v, list) or any(not isinstance(x, str) or x not in names for x in v) or len(set(v)) != len(v):
        raise Refused(field)


def _one_of(v, names, field: str) -> None:
    if not isinstance(v, str) or v not in names:
        raise Refused(field)


def check(doc) -> None:
    """Raises Refused unless `doc` is exactly a summary."""
    if not isinstance(doc, dict):
        raise Refused("summary")
    has = [k for k in JOURNEY if k in doc]
    if has and len(has) != len(JOURNEY):
        raise Refused("journey")
    want = set(FIELDS) if has else set(FIELDS) - set(JOURNEY)
    if set(doc) != want:
        raise Refused("fields")
    if type(doc["schema"]) is not int or doc["schema"] != SCHEMA:
        raise Refused("schema")
    try:
        ok = isinstance(doc["install_id"], str) and str(uuid.UUID(doc["install_id"], version=4)) == doc["install_id"]
    except ValueError:
        ok = False
    if not ok:
        raise Refused("install_id")
    try:
        ok = isinstance(doc["day"], str) and datetime.date.fromisoformat(doc["day"]).isoformat() == doc["day"]
    except ValueError:
        ok = False
    if not ok:
        raise Refused("day")
    if not isinstance(doc["version"], str) or not _VERSION_RE.fullmatch(doc["version"]):
        raise Refused("version")
    _one_of(doc["os"], ("linux", OTHER), "os")
    _one_of(doc["arch"], ARCHES, "arch")
    _one_of(doc["deployment"], DEPLOYMENTS, "deployment")
    _counts(doc["tasks"], STATUSES, "tasks")
    _count(doc["api_tasks_completed"], "api_tasks_completed")
    if not isinstance(doc["by_harness"], dict) or any(k not in HARNESSES and k != OTHER for k in doc["by_harness"]):
        raise Refused("by_harness")
    for v in doc["by_harness"].values():
        _counts(v, STATUSES, "by_harness")
    _counts(doc["by_model"], MODELS | {OTHER}, "by_model")
    _choices(doc["providers"], PROVIDERS | {CUSTOM}, "providers")
    for k in ("harnesses", "api_keys", "workspaces"):
        _one_of(doc[k], SIZES, k)
    _choices(doc["features"], FEATURES, "features")
    _counts(doc["duration"], DURATIONS, "duration")
    _counts(doc["tokens"], TOKENS, "tokens")
    if not has:
        return
    steps = doc["page_steps"]
    if not isinstance(steps, dict) or any(a not in PAGES for a in steps):
        raise Refused("page_steps")
    for to in steps.values():
        if not isinstance(to, dict) or any(b not in PAGES for b in to):
            raise Refused("page_steps")
        for n in to.values():
            _one_of(n, OFTEN, "page_steps")
    if not isinstance(doc["actions"], dict) or any(k not in ACTIONS for k in doc["actions"]):
        raise Refused("actions")
    for n in doc["actions"].values():
        _one_of(n, OFTEN, "actions")
    if not isinstance(doc["flows"], dict) or any(k not in FLOWS for k in doc["flows"]):
        raise Refused("flows")
    for k, v in doc["flows"].items():
        _counts(v, FLOWS[k], "flows")
