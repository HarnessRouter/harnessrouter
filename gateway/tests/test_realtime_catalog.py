"""The realtime base: what the catalog promises is what the router and the runner can run.

A realtime speech model is reached over a WebSocket and answers no chat call, so its id lives in
the one vendor table whose provider serves it (gpt-realtime-2.1 on Azure OpenAI, gemini-3.8-live on
Google AI Studio), and only the realtime base lists it.
The base has one tool built in, run_command (a shell command in the task's sandbox), which runs with the
setup's environment. Skills reach it as a list and a tool that loads one. Its
connection's key stays on the runner's relay, which the broker cannot stand in for, so a brokered
connection is refused in words.
"""
import asyncio
import os
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("HR_BACKING", "local")
import app as gw  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "runner"))
import realtime_backend  # noqa: E402

MODEL = "gpt-realtime-2.1"
GEMINI = "gemini-3.8-live"


@pytest.fixture(autouse=True)
def _no_skills_of_the_image(tmp_path, monkeypatch):
    """The image's own skills are whatever the machine has in its folder. Here it has none, wherever the tests run."""
    monkeypatch.setattr(gw, "_BUILTIN_SKILLS_DIR", str(tmp_path / "no-built-in-skills"))
    read = gw._builtin_skills           # some tests put their own in its place
    read.cache_clear()
    yield
    read.cache_clear()


def test_each_model_is_on_the_one_provider_that_serves_it_and_nowhere_else():
    for model, vendor, runner_name in ((MODEL, "azure-foundry", "azure"), (GEMINI, "google", "google")):
        assert gw._VENDOR_MODELS[vendor][model] == model
        assert gw._provider_model_id(vendor, model) == model
        assert gw._provider_model_id(runner_name, model) == model     # the runner's name for the same vendor
        for other, table in gw._VENDOR_MODELS.items():
            if other != vendor:
                assert model not in table, f"{other} lists a realtime model nothing reaches through it"


def test_only_the_realtime_base_offers_them_and_it_offers_nothing_else():
    # gpt-realtime-2.1 stays the default; Gemini Live is offered beside it, and GPT-Live where an instance serves it
    # (listed only then: test_gpt_live)
    assert gw._MODEL_CATALOG["realtime"] == {"default": MODEL, "models": [MODEL, GEMINI, gw.realtime_plane.LIVE_MODEL]}
    for backend, cat in gw._MODEL_CATALOG.items():
        if backend != "realtime":
            for model in (MODEL, GEMINI):
                assert model not in cat.get("models", []), f"{backend} offers a model that answers no chat call"
    # still qualifying: this instance's own provider column has not run
    assert "realtime" in gw._STILL_QUALIFYING


def test_the_gateway_and_the_runner_name_the_same_default_and_the_same_providers():
    assert gw._MODEL_CATALOG["realtime"]["default"] == realtime_backend.DEFAULT_MODEL
    wired = {k[0]: v for k, v in gw._INTEGRATION_WIRING.items() if k[1] == "realtime"}
    assert wired == {"azure-foundry": "azure", "google": "google"}
    # what the runner is told the provider is, for every wiring row, is a provider it builds a turn for. The
    # turn carries the wiring's value AS IT IS (the turn body's conn["provider"]): _RUNNER_VENDOR maps names only
    # for model-table lookups. This test once mapped it through _RUNNER_VENDOR, which the live path does not, and
    # passed while every realtime turn on a live instance failed with "unknown realtime provider 'azure'"
    # (sslip, 2026-11-29).
    for wire in wired.values():
        assert wire in realtime_backend.PROVIDERS
    # and every provider the runner builds for has a row, so none is unreachable
    assert set(wired.values()) == realtime_backend.PROVIDERS


def test_an_azure_or_a_google_connection_drives_the_base_and_no_other_provider_claims_to():
    assert gw._integration_serves_backend({"provider": "azure-foundry"}, "realtime")
    assert gw._integration_serves_backend({"provider": "google"}, "realtime")
    for provider in ("openai", "openrouter", "tokenrouter", "vercel", "llmtr", "anthropic",
                     "harnessrouter", "typesafe", "qoder"):
        assert not gw._integration_serves_backend({"provider": provider}, "realtime"), provider
    # no custom format speaks the realtime socket
    for fmt in gw._CUSTOM_FORMAT_BACKENDS:
        assert "realtime" not in gw._CUSTOM_FORMAT_BACKENDS[fmt]
        assert not gw._integration_serves_backend({"provider": "custom", "config": {"api_format": fmt}}, "realtime")


def test_the_base_is_in_the_catalog_with_one_tool_built_in_its_shell():
    b = gw._BASE_CATALOG["realtime"]
    assert b["backend"] == "realtime" and b["status"] == "ready" and b["label"] == "Realtime Harness"
    # run_command, one command in the task's sandbox (runner/realtime_shell.py), which a setup can disable; the rest
    # of its tools are its MCP servers'
    assert b["tools"] == [("run_command", "Shell")]
    assert b["tool_enforcement"] == "hard"      # a disabled tool is left out of the session's tool list
    assert b["system_prompt"].strip()
    assert gw._backend_of_builtin("realtime") == "realtime"
    assert "realtime" in gw._SUPPORTED_BASES
    assert not b.get("remote")                  # one process per turn on this box


def test_the_base_takes_skills_and_a_turn_is_sent_them(monkeypatch):
    # which of them it can use is the driver's to say (runner/realtime_skills.py), where the files are
    assert "skills" not in gw._BASE_CATALOG["realtime"] and gw._base_takes_skills("realtime")
    monkeypatch.setattr(gw, "_builtin_skills", lambda: {"pdf": {"title": "PDF", "description": "", "default_enabled": True,
                                                                  "origin": "image", "files": [{"path": "SKILL.md", "content": "x"}]}})
    _, skills, _, _, _ = asyncio.run(gw._harness_plugins("realtime", "local", None, hv=None))
    assert [s.get("name") for s in skills] == ["pdf"]


def test_a_skill_the_base_could_not_offer_is_said_on_the_reply_with_its_reason(monkeypatch):
    monkeypatch.setattr(gw, "_builtin_skills", lambda: {})
    def note(skills):
        out = gw._blocks_from_canonical({"type": "system", "subtype": "skills_unavailable", "skills": skills})
        return out[0][1] if out else ""
    one = note([{"name": "pdf", "reason": "it runs scripts, and no commands can be run on this reply"}])
    assert 'the skill was not offered on this reply: "pdf" (it runs scripts, and no commands can be run on this reply)' in one
    two = note([{"name": "a", "reason": "r"}, {"name": "b"}])
    assert 'the skills were not offered on this reply: "a" (r); "b"' in two
    many = note([{"name": f"s{i}", "reason": "r" * 400} for i in range(15)])           # every skill, each reason whole
    assert all(f'"s{i}" ({"r" * 400})' in many for i in range(15)) and "more" not in many
    assert note([]) == "" and note([{"reason": "no name"}]) == ""


def test_the_images_own_default_skills_left_out_are_not_said_on_every_reply(monkeypatch):
    """Every harness carries the image's default skills, and on this base the ones that run scripts are always left
    out (docs/realtime.md). Named on every reply they were a paragraph in front of each answer, which an API client
    reads as part of it (sslip, 2026-11-29). A skill the person gave the harness is still named."""
    monkeypatch.setattr(gw, "_builtin_skills", lambda: {
        "pdf": {"default_enabled": True}, "imagegen": {"default_enabled": True}, "extra": {"default_enabled": False}})
    def note(skills):
        out = gw._blocks_from_canonical({"type": "system", "subtype": "skills_unavailable", "skills": skills})
        return out[0][1] if out else ""
    why = "it runs scripts, and no commands can be run on this reply"
    assert note([{"name": "pdf", "reason": why}, {"name": "imagegen", "reason": why}]) == ""
    mine = note([{"name": "pdf", "reason": why}, {"name": "refunds", "reason": why}, {"name": "extra", "reason": why}])
    assert '"refunds"' in mine and '"extra"' in mine and '"pdf"' not in mine


def test_the_base_takes_an_environment_for_run_command(monkeypatch):
    """run_command is this base's shell, and an environment is files and packages for a shell: a typed turn on a
    Realtime setup that names one is run with it rather than refused, and the console offers one rather than warning
    that every task would be refused. A remote runtime (qoder) still takes none."""
    assert gw._BASE_CATALOG["realtime"].get("environments", True) is True
    assert gw._backend_takes_environments("realtime")
    assert gw._backend_takes_environments("codex") and not gw._backend_takes_environments("qoder")

    # and the console is told so, with the rest of what the base takes
    async def org_member(_request):
        return "local", "owner"

    async def servable(_org, _backend):
        return set()

    monkeypatch.setattr(gw, "_pub_org_member", org_member)
    monkeypatch.setattr(gw, "_servable_models", servable)
    base = {b["id"]: b for b in asyncio.run(gw.list_bases(None))["bases"]}["realtime"]
    assert base["takesEnvironments"] is True and base["takesSkills"] is True
    assert base["tools"] == [{"name": "run_command", "label": "Shell", "enforcement": "hard"}]
    assert base["builtinSkills"] == []


def test_a_brokered_connection_is_refused_rather_than_dialled_at_the_broker(monkeypatch):
    """The driver mints a client secret through the runner's relay and opens the provider's socket
    itself. The broker carries neither, and the base a brokered turn is handed is the broker's
    address, where no realtime socket answers. So the turn's connection is refused before a
    process starts: with a key in owner trust it is handed over; brokered (an Entra sign-in, or
    any connection outside owner trust) it is not built at all."""
    assert "realtime" in gw._NATIVE_ONLY_BACKENDS
    key = {"name": "az", "backend": "realtime", "provider": "azure-foundry", "api_key": "k-0123456789",
           "base_url": "https://res.openai.azure.com"}
    monkeypatch.setattr(gw, "SANDBOX_TRUST", "owner")
    out = gw._auth_from_conn(key, "sess_1")
    assert out["api_key"] == "k-0123456789"
    assert out["base_url"] == "https://res.openai.azure.com/openai/v1"      # the base the socket is derived from
    assert realtime_backend.socket_url(out["base_url"], MODEL) == \
        "wss://res.openai.azure.com/openai/v1/realtime?model=gpt-realtime-2.1"
    entra = {"name": "az", "backend": "realtime", "provider": "azure-foundry", "auth": "entra",
             "tenant_id": "t", "client_id": "c", "client_secret": "s", "base_url": "https://res.openai.azure.com"}
    assert gw._auth_from_conn(entra, "sess_1") is None
    monkeypatch.setattr(gw, "SANDBOX_TRUST", "")
    assert gw._auth_from_conn(key, "sess_1") is None


def test_a_deployment_named_otherwise_is_reached_by_the_connections_own_row(monkeypatch):
    """On Azure the id on the wire is the deployment's name, which whoever made the resource chose.
    The table sends the model id itself; a connection whose deployment has another name says so in
    a model row, and that name is what the turn is given and what the socket asks for."""
    integ = {"name": "az", "provider": "azure-foundry", "rows_v": 2,
             "config": {"api_key": "k-0123456789", "base_url": "https://res.openai.azure.com"},
             "models": [{"canonical": MODEL, "provider_id": "gpt-realtime-2-1"}]}

    async def docs(*_a, **_k):
        return [integ]

    async def model_map():
        return {MODEL: "az"}

    monkeypatch.setattr(gw, "_integrations_doc", docs)
    monkeypatch.setattr(gw, "_effective_model_map", model_map)
    monkeypatch.setattr(gw, "SANDBOX_TRUST", "owner")
    conn = asyncio.run(gw._mapped_integration_conn("realtime", MODEL))
    assert conn["provider"] == "azure" and conn["model"] == "gpt-realtime-2-1" and conn["_model_resolved"] is True
    base = gw._auth_from_conn(conn, "sess_1")["base_url"]
    assert realtime_backend.socket_url(base, conn["model"]) ==         "wss://res.openai.azure.com/openai/v1/realtime?model=gpt-realtime-2-1"
    # without a row, the model id is the deployment's name
    integ["models"] = []
    assert asyncio.run(gw._mapped_integration_conn("realtime", MODEL))["model"] == MODEL


def test_a_gemini_live_turn_is_routed_to_the_google_connection_with_its_key_and_its_own_address(monkeypatch):
    """A setup on gemini-3.8-live is a turn on the instance's Google AI Studio connection: the runner is told the
    provider `google`, Google's own id, the key and the connection's base, from which it derives the token mint
    and the Live API's address. The key reaches the runner's relay only in owner trust, as for Azure."""
    integ = {"name": "Gemini Live (test)", "provider": "google", "rows_v": 2,
             "config": {"api_key": "AQ.k-0123456789", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai"},
             "models": []}

    async def docs(*_a, **_k):
        return [integ]

    async def model_map():
        return {GEMINI: "Gemini Live (test)"}

    monkeypatch.setattr(gw, "_integrations_doc", docs)
    monkeypatch.setattr(gw, "_effective_model_map", model_map)
    monkeypatch.setattr(gw, "SANDBOX_TRUST", "owner")
    conn = asyncio.run(gw._mapped_integration_conn("realtime", GEMINI))
    assert conn["provider"] == "google" and conn["model"] == GEMINI
    auth = gw._auth_from_conn(conn, "sess_1")
    assert auth["api_key"] == "AQ.k-0123456789"
    assert realtime_backend.gemini_mint_base(auth["base_url"]) == "https://generativelanguage.googleapis.com/v1beta"
    assert realtime_backend.gemini_socket_url(auth["base_url"]) == (
        "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService."
        "BidiGenerateContentConstrained")
    monkeypatch.setattr(gw, "SANDBOX_TRUST", "")
    assert gw._auth_from_conn(conn, "sess_1") is None         # brokered: refused, as for Azure


def test_setup_never_picks_it_automatically(monkeypatch):
    """Auto builds a coding agent, with a shell and a workspace; this base has neither."""
    async def servable(_org, _backend):
        return None

    monkeypatch.setattr(gw, "_servable_models", servable)
    bases = asyncio.run(gw._setup_bases("local"))
    if "realtime" in bases:                     # absent where the instance did not install it
        assert bases["realtime"]["auto"] is False and bases["realtime"]["skills"] is True
        assert bases["realtime"]["default"] == MODEL
    assert "realtime" in gw._SETUP_NOT_AUTO      # it takes skills, and Auto still never picks it


def test_a_reply_without_run_command_for_a_reason_says_why():
    """The driver says it as a notice (runner/realtime_driver.py), which the reply renders as its own note."""
    import realtime_shell
    text = f"the run_command tool was not offered on this reply: {realtime_shell.NO_CONFINEMENT}."
    out = gw._blocks_from_canonical({"type": "system", "subtype": "notice", "text": text,
                                     "tools_unavailable": [{"name": "run_command", "reason": realtime_shell.NO_CONFINEMENT}]})
    assert out == [("text", "\n\n_Note: the run_command tool was not offered on this reply: commands are not run "
                            "here, because they could not be kept off the network._\n")]


def test_a_built_in_skill_goes_to_a_turn_with_the_name_a_person_sees(monkeypatch):
    """A typed turn on the base lists its skills as a call does (runner/realtime_skills.py): the image's built-in
    under the title Settings shows, which the gateway alone knows, so it travels with the skill."""
    monkeypatch.setattr(gw, "_builtin_skills", lambda: {"officecli": {
        "title": "Word, Excel and PowerPoint", "description": "", "default_enabled": True, "origin": "image",
        "files": [{"path": "SKILL.md", "content": "x"}]}})
    _, skills, _, _, _ = asyncio.run(gw._harness_plugins("realtime", "local", None, hv=None))
    assert [(s["name"], s.get("title")) for s in skills] == [("officecli", "Word, Excel and PowerPoint")]
    # switched on by an entry of the setup's own that carries no files: the image's, with its title
    hv = {"id": "chrn_x", "org": "local", "skills": __import__("json").dumps([{"name": "officecli", "enabled": True}])}
    monkeypatch.setattr(gw, "_mcp_migrate", lambda org, hid, v: asyncio.sleep(0, result=v))
    _, skills, _, _, _ = asyncio.run(gw._harness_plugins("chrn_x", "local", None, hv=hv))
    assert [(s["name"], s.get("title")) for s in skills] == [("officecli", "Word, Excel and PowerPoint")]
