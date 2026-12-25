"""Which models a harness may put a picture before. Agent Zero hands its model a picture only where the model is known to
take one, each with the page that says so (_TAKES_PICTURES); a model nobody looked up counts as one that takes none. The
other bases that read the runner's `vision` keep the measured list of refusals (_TEXT_ONLY_INPUT)."""
import asyncio
import os
import pathlib
import sys
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("HR_BACKING", "local")
import app as gw  # noqa: E402

# Text in only: read from the providers' own model lists.
TEXT_ONLY = {
    "deepseek-v4-pro": "https://api-docs.deepseek.com/quick_start/pricing",
    "deepseek-v4-flash": "https://docs.byteplus.com/en/docs/modelark/model-list",
    "qwen3.8-2.4t-a95b": "https://huggingface.co/Qwen/Qwen3.8-2.4T-A95B",
    "qwen3.7-max": "https://www.alibabacloud.com/help/en/model-studio/qwen3-7-max",
    "llama-3.3-70b": "https://huggingface.co/meta-llama/Llama-3.3-70B-Instruct",
    "glm-5.3": "https://docs.z.ai/guides/llm/glm-5.3",
    "nemotron-3.5-lightning": "https://huggingface.co/nvidia/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-BF16",
    "nemotron-3-super": "https://huggingface.co/nvidia/NVIDIA-Nemotron-3-Super-120B-A12B-BF16",
}
OTHERS = ("pi", "dsh", "omp", "fast-agent")
_EXECUTE = gw._resp_execute


class _AtTheRunnersDoor(Exception):
    pass


def _turn(monkeypatch, backend: str, model: str) -> dict:
    """What the runner is asked: the real execution of a turn up to the sandbox's /turn, with everything it reads
    outside the gateway stood in for."""
    seen: list[dict] = []

    async def sandbox_json(path, sid, method="POST", body=None, **_k):
        if path == "/turn":
            seen.append(body)
            raise _AtTheRunnersDoor()
        return {}

    async def conn(_org, name):
        return ({"name": name, "backend": backend, "provider": "azure-foundry", "model": model, "_model_resolved": True,
                 "api_key": "k", "base_url": "https://proxy.example/v1"}, gw.GLOBAL_TENANT)

    def gives(value):
        async def fake(*_a, **_k):
            return value
        return fake
    for name, fake in (("_sandbox_json", sandbox_json), ("_get_connection", conn), ("_hydrate", gives(None)),
                       ("_trace_flush", gives(None)), ("_write_running_card", gives(None)), ("_harness_plugins", gives(([], [], [], [], []))),
                       ("_harness_env", gives(({}, ""))), ("_harness_plug_types", gives([])), ("_memory_for_turn", gives((None, ""))),
                       ("_remote_section", gives("")), ("_mapped_integration_conn", gives(None)), ("_image_auth", gives(None)),
                       ("_vision_auth", gives(None)), ("_policy_for", gives({})), ("_turn_cancelled", gives(False)),
                       ("_vertex_get", gives(None)), ("_vertex_upsert", gives(None)), ("_env_layer_relay", gives(None)),
                       ("_auth_from_conn", gives({"token": "t", "base_url": "https://proxy.example/v1"})),
                       ("_collect_produced", gives([])), ("_checkpoint", gives(None)), ("_trace_finalize", gives(None))):
        if hasattr(gw, name):
            monkeypatch.setattr(gw, name, fake)
    if hasattr(gw, "_conn_serves"):
        monkeypatch.setattr(gw, "_conn_serves", lambda *a, **k: True)
    sid = "hsesspic" + "".join(c for c in backend + model if c.isalnum())
    tr = gw._RespTranslator("resp_" + sid, model, None, True, time.time(), sid=sid)
    base = {b["backend"]: k for k, b in gw._BASE_CATALOG.items()}[backend]
    try:
        asyncio.run(_EXECUTE(tr, org="org-pictures", member="m", sid=sid, backend=backend, chain=["c1"], prompt="go", files_in=[],
                             resume=None, emit=None, user_text="go", model_req=model, hv={"id": "chrn_x", "base": base}))
    except _AtTheRunnersDoor:
        pass
    finally:
        gw._session_trace.pop(sid, None)
    assert len(seen) == 1 and seen[0]["backend"] == backend
    return seen[0]


@pytest.mark.parametrize("model,pictures", [("claude-sonnet-5.5", True), ("claude-sonnet-5-5", True), (" Gpt-6.2-Sol ", True), ("deepseek-v4-pro", False),
                                            ("glm-5.3", False), ("a-model-nobody-looked-up", False)])
def test_agentzero_is_told_yes_only_for_a_model_known_to_take_pictures(monkeypatch, model, pictures):
    assert _turn(monkeypatch, "agentzero", model)["vision"] is pictures


@pytest.mark.parametrize("backend", OTHERS)
@pytest.mark.parametrize("model", ["claude-sonnet-5.5", "deepseek-v4-pro", "a-model-nobody-looked-up", *sorted(gw._TEXT_ONLY_INPUT)])
def test_the_other_bases_keep_the_list_of_refusals(monkeypatch, backend, model):
    assert _turn(monkeypatch, backend, model)["vision"] is (model not in gw._TEXT_ONLY_INPUT)


def test_every_model_that_takes_pictures_names_the_page_that_says_so():
    assert gw._TAKES_PICTURES["claude-fable-5.2"] == "https://platform.claude.com/docs/en/models/fable-5-2/overview"
    assert gw._TAKES_PICTURES["gpt-6.2-sol"] == "https://developers.openai.com/api/docs/models/gpt-6.2-sol"
    for model, page in gw._TAKES_PICTURES.items():
        assert model == model.strip().lower() and page.startswith("https://") and not set("{} ") & set(page), model


def test_a_model_whose_page_says_text_only_is_not_among_them():
    assert not set(TEXT_ONLY) & set(gw._TAKES_PICTURES)
    assert not gw._TEXT_ONLY_INPUT & set(gw._TAKES_PICTURES)


def test_every_model_agentzero_offers_was_looked_up():
    """A model added to its list is looked up too: until then an Agent Zero turn on it is given no picture."""
    offered = set(gw._MODEL_CATALOG["agentzero"]["models"]) | {gw._MODEL_CATALOG["agentzero"]["default"]}
    assert offered - set(gw._TAKES_PICTURES) - set(TEXT_ONLY) == set()
