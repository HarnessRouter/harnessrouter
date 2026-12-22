"""Every catalog model must be drivable by the agent loop.

A harness runs a conversation with tools: it sends text, reads text back, and calls functions.
A model that generates images or video, or that cannot call tools, is not a candidate however
impressive it is — selecting one produces a task that fails at the first tool call, or returns
something the transcript cannot render.

Nothing enforced this when the catalog was written by hand; models were picked by vendor family
and happened to be chat models. This checks it instead of hoping.

Capabilities are OpenRouter's own, which publishes input/output modalities and supported parameters
for the same models. The build reads them as recorded in data/openrouter-models.json, so a model the
provider withdraws never turns an unrelated pull request red; adding a model that isn't recorded
does, until the record is read again:

    python gateway/tests/test_model_catalog_capabilities.py --record

.github/workflows/provider-lists.yml reads the live list every day (HR_LIVE_MODEL_LISTS=1) and
fails when it can't be read or no longer carries what the catalog offers.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import sys
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")
_OPENROUTER = "https://openrouter.ai/api/v1/models"
_RECORD = pathlib.Path(__file__).with_name("data") / "openrouter-models.json"


def _live() -> dict[str, dict]:
    """The provider's list now, cut to what the tests read."""
    with urllib.request.urlopen(_OPENROUTER, timeout=30) as r:
        rows = json.load(r)["data"]
    return {m["id"]: {"in": sorted((m.get("architecture") or {}).get("input_modalities") or []),
                      "out": sorted((m.get("architecture") or {}).get("output_modalities") or []),
                      "tools": "tools" in (m.get("supported_parameters") or [])} for m in rows}


def _vendor_models() -> dict[str, dict[str, str]]:
    """The vendor table, read from source without importing the app (which wants env + network)."""
    src = open(_SRC).read()
    m = re.search(r"_VENDOR_MODELS: dict\[str, dict\[str, str\]\] = (\{.*?\n\})\n", src, re.S)
    assert m, "_VENDOR_MODELS not found in app.py"
    tables = eval(m.group(1), {"__builtins__": {}}, {})  # noqa: S307 — our own literal
    shared = dict(tables["openrouter"])   # the slug TokenRouter serves; the others derive from it
    # Vercel takes the shared table under its own vendor prefixes, as app.py does at import.
    v = re.search(r"_VERCEL_RESLUG = (\{.*?\n\})\n", src, re.S)
    if v:
        vreslug = eval(v.group(1), {"__builtins__": {}}, {})  # noqa: S307
        tables["vercel"] = {c: vreslug.get(c, s) for c, s in shared.items()}
        vn = re.search(r"_VERCEL_NO_CHANNEL = (\{.*?\})\n", src, re.S)
        if vn:
            vgone = eval(vn.group(1), {"__builtins__": {}}, {})  # noqa: S307
            tables["vercel"] = {c: v for c, v in tables["vercel"].items() if c not in vgone}
    # OpenRouter's own renames are applied at import in app.py, after TokenRouter takes its copy
    # of the shared table; mirror that so this reads what OpenRouter is actually asked for.
    r = re.search(r"_OPENROUTER_RESLUG = (\{.*?\n\})\n", src, re.S)
    if r:
        reslug = eval(r.group(1), {"__builtins__": {}}, {})  # noqa: S307
        tables["openrouter"] = {c: reslug.get(c, v) for c, v in tables["openrouter"].items()}
    # ... and the ids OpenRouter has no channel for come off its table at import, like TokenRouter's.
    n = re.search(r"_OPENROUTER_NO_CHANNEL = (\{.*?\})\n", src, re.S)
    if n:
        gone = eval(n.group(1), {"__builtins__": {}}, {})  # noqa: S307
        tables["openrouter"] = {c: v for c, v in tables["openrouter"].items() if c not in gone}
    return tables


def _catalog() -> dict[str, dict]:
    src = open(_SRC).read()
    m = re.search(r"^_MODEL_CATALOG: dict\[str, dict\] = (\{.*?^\})", src, re.S | re.M)
    assert m, "_MODEL_CATALOG not found in app.py"
    return eval(m.group(1), {"__builtins__": {}}, {})  # noqa: S307


@pytest.fixture(scope="module")
def openrouter() -> dict[str, dict]:
    models = _live() if os.environ.get("HR_LIVE_MODEL_LISTS") == "1" else json.loads(_RECORD.read_text())
    assert len(models) > 100, f"only {len(models)} models: not the provider's whole list"
    return models


def test_every_catalog_model_is_a_chat_llm(openrouter):
    """Text in, text out, and able to call tools. Anything else cannot drive an agent turn."""
    slugs = _vendor_models()["openrouter"]
    unusable = []
    for canonical, slug in slugs.items():
        meta = openrouter.get(slug)
        if meta is None:
            continue                      # covered by the slug test below
        why = []
        if "text" not in meta["in"]:
            why.append(f"input={meta['in']}")
        if "text" not in meta["out"]:
            why.append(f"output={meta['out']}")
        if not meta["tools"]:
            why.append("no tool calling")
        if why:
            unusable.append(f"{canonical} ({slug}): {', '.join(why)}")
    assert not unusable, (
        "these catalog models cannot drive an agent turn:\n  " + "\n  ".join(unusable))


def test_every_aggregator_slug_exists(openrouter):
    """A slug we cannot address is worse than an absent model: it is offered and then rejected."""
    missing = [f"{c} -> {s}" for c, s in _vendor_models()["openrouter"].items()
               if s not in openrouter]
    assert not missing, "aggregator slugs not present on OpenRouter:\n  " + "\n  ".join(missing)


def test_catalog_and_vendor_tables_agree():
    """Every model a backend offers must be servable by at least one vendor — offline check."""
    vendors = _vendor_models()
    servable = set().union(*(set(t) for t in vendors.values()))
    orphans = sorted({m for c in _catalog().values() for m in c["models"]} - servable)
    assert not orphans, f"catalog models no vendor serves: {orphans}"


if __name__ == "__main__":
    if sys.argv[1:] != ["--record"]:
        sys.exit("usage: test_model_catalog_capabilities.py --record")
    rows = _live()
    _RECORD.parent.mkdir(exist_ok=True)
    _RECORD.write_text("{\n" + ",\n".join(f"{json.dumps(k)}: {json.dumps(rows[k])}" for k in sorted(rows)) + "\n}\n")
    print(f"{len(rows)} models recorded")
