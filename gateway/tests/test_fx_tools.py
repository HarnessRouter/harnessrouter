"""fx's catalog must offer exactly the tools a turn declares, and nothing it cannot withhold.

A tool id in the catalog that matches nothing in the runtime is dropped on the way through and
disables nothing while the console reports it as off — the overstatement UHP section 4.3 forbids,
and the whole of what `tool_enforcement: "hard"` claims here.

The list on both sides is MEASURED: read off the request a real turn on fx 0.0.20 sent to a
recording OpenAI-compatible stand-in (2026-12-09) with nothing switched off — eleven function
declarations — and again with a policy, where a denied tool was either removed from that list
entirely (`shell`) or refused at the call (`web_fetch`). It is NOT `fx permissions --json`'s own
list, and it is not the model's narration of its own tools.

`toolbox` is a DOOR rather than a tool of its own: skills, MCP servers and fx's deferred tools
(`install_skill`, `vision`) are all reached through it, so a person switching it off is switching
all of those off — and a judge reading tool NAMES sees `toolbox` before every `mcp_<server>_<tool>`
row.

Two tools fx documents are deliberately NOT offered, each for a measured reason:

  * `web_search` is not declared on a custom connection at all — it is the gateway provider's own
    search — so a switch for it would be a switch for a tool the agent never has.
  * `install_skill` and `vision` are not declared either: they live behind `toolbox`.

And one that IS offered where other bases withhold it: `ask_user_question`. fx refuses it by itself
on a noninteractive run ("(ask_user_question is only available in the interactive shell; ask the
user freeform instead)") and the turn carries on, while withholding anything on this base moves the
turn to fx's `auto` mode, where every shell call pays a separate safety-review model request. Our
refusal would cost that; fx's own costs nothing.
"""
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "runner"))
os.environ.setdefault("HR_BACKING", "local")
import app as A  # noqa: E402
from server import ALL_FX_TOOLS, FX_PROVIDERS  # noqa: E402


def _offered(base: str) -> set:
    return {tid for tid, _label in A._BASE_CATALOG[base]["tools"]}


def test_the_catalog_offers_exactly_the_runners_measured_list():
    offered = _offered("fx")
    want = set(ALL_FX_TOOLS)
    assert offered == want, (
        f"only in catalog: {offered - want}, only in the runner: {want - offered}")


def test_every_offered_tool_has_a_label_a_person_can_read():
    for tid, label in A._BASE_CATALOG["fx"]["tools"]:
        assert label and label != tid, tid


def test_the_claim_is_hard_because_the_policy_really_withholds():
    # Measured on 0.0.20: `permission_mode: "auto"` with `{"shell": "deny"}` removed `shell` from
    # the declared list (eleven tools became ten), and a deny on a tool fx still declares refused
    # the call at the gate — `{"error":{"type":"tool_permission_denied","reason":"policy_denied"}}`,
    # nothing run. The runner moves a withholding turn to that mode precisely because
    # `--full-access` ignores the same rule (runner/tests/test_fx_backend.py replays the capture).
    assert A._BASE_CATALOG["fx"]["tool_enforcement"] == "hard"


def test_the_search_a_custom_connection_never_declares_is_not_offered():
    offered = _offered("fx")
    assert "web_search" not in offered
    assert not {"install_skill", "vision"} & offered


def test_the_one_door_to_skills_and_mcp_is_offered_as_itself():
    assert "toolbox" in _offered("fx")


def test_every_provider_the_runner_accepts_can_be_wired_to_this_base():
    wired = {runner for (_integration, base), runner in A._INTEGRATION_WIRING.items()
             if base == "fx"}
    assert wired, "no integration can drive this base"
    assert wired <= FX_PROVIDERS, wired - FX_PROVIDERS


def test_the_base_is_a_chat_completions_client_so_a_responses_only_id_is_not_offered():
    # fx's connection protocol here is always `openai-chat-completions`: its Anthropic and
    # Responses protocols exist and no turn of this product's has run on either.
    assert "fx" in A.CHAT_ONLY_BACKENDS
    assert "fx" in A._CUSTOM_FORMAT_BACKENDS["openai"]
    assert "fx" not in A._CUSTOM_FORMAT_BACKENDS["anthropic"]
    assert "fx" not in A._CUSTOM_FORMAT_BACKENDS["responses"]


def test_the_base_is_ready_with_a_default_a_connection_can_serve():
    entry = A._BASE_CATALOG["fx"]
    assert entry["backend"] == "fx" and entry["status"] == "ready"
    catalog = A._MODEL_CATALOG["fx"]
    assert catalog["default"] == A._CHAT_BASE_DEFAULT, "a chat-completions base's own default"
    assert catalog["default"] in catalog["models"], "a default nothing can serve is not one"
