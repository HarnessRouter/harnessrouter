"""A turn names the provider whose key it ran through (`ran_on`), also when that is not the key it was meant for."""
import asyncio
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402


@pytest.fixture
def drive(monkeypatch):
    """A whole turn, the model routed to a Vercel key and an OpenRouter one behind it. `fails`: the providers whose turn fails."""
    async def nothing(*_a, **_k): return None
    async def empty(*_a, **_k): return []
    async def yes(*_a, **_k): return True
    async def no(*_a, **_k): return False
    async def plugins(*_a, **_k): return ([], [], [], [], [])
    async def env(*_a, **_k): return ({}, [])
    async def mapped(*_a, **_k):
        return {"name": "integration:Acme prod", "backend": "pi", "provider": "tokenrouter", "_vendor": "vercel", "model": "m",
                "base_url": "https://a.example/v1", "api_key": "k", "_model_resolved": True}
    async def chained(_org, _name): return {"name": "spare", "provider": "openrouter", "base_url": "https://b.example/v1", "api_key": "k"}, "t"
    for name, fn in {"_vertex_get": nothing, "_vertex_upsert": nothing, "_hydrate": nothing, "_harness_plugins": plugins, "_harness_env": env,
                     "_image_auth": nothing, "_get_connection": chained, "_turn_cancelled": no, "_collect_produced": empty,
                     "_blob_put": nothing, "_checkpoint": nothing, "_trace_finalize": nothing, "_browser_close": nothing,
                     "_recover_trace_cursor": nothing, "_trace_flush": yes, "_mapped_integration_conn": mapped,
                     "_auth_from_conn": lambda conn, *_a, **_k: {"token": conn["base_url"], "base_url": conn["base_url"]}}.items():
        monkeypatch.setattr(gw, name, fn)
    monkeypatch.setattr(gw, "RESP_POLL_S", 0)
    monkeypatch.setattr(gw.control_store, "enabled", lambda: False)

    def run(fails=()):
        started = []

        async def runner(path, sid, method="POST", body=None, **_k):
            if path == "/turn":
                started.append("vercel" if "a.example" in str(body) else "openrouter")
                return {"turn_id": f"t{len(started)}", "status": "running"}
            if path.startswith("/turn/") and started[-1] in fails:
                return {"done": True, "status": "failed", "error": "upstream 502", "events": [], "n_total": 0}
            if path.startswith("/turn/"):
                return {"done": True, "status": "done", "n_total": 1,
                        "events": [{"type": "assistant", "message": {"content": [{"type": "text", "text": "hello"}]}}]}
            return {}
        monkeypatch.setattr(gw, "_sandbox_json", runner)
        tr = gw._RespTranslator("resp_ran", "m", None, True, time.time(), sid="s")
        status, _files, _rec = asyncio.run(gw._resp_execute(tr, org="o", member="me", sid="s", backend="pi", chain=["spare"], prompt="hi",
                                                            files_in=[], resume=None, emit=lambda _ev: asyncio.sleep(0)))
        return status, started, tr._response_obj(status).get("ran_on")
    return run


def test_the_key_it_was_meant_for(drive):
    assert drive() == ("completed", ["vercel"], {"provider": "vercel"})


def test_a_first_key_that_fails_and_a_second_that_answers_names_the_second(drive):
    assert drive(fails=("vercel",)) == ("completed", ["vercel", "openrouter"], {"provider": "openrouter"})


def test_a_key_is_named_by_its_provider_never_by_what_the_operator_called_it():
    assert gw._key_provider({"name": "integration:Acme prod", "provider": "tokenrouter", "_vendor": "Vercel"}) == "vercel"
    assert gw._key_provider({"name": "Acme prod", "provider": "openrouter"}) == "openrouter"
    assert gw._key_provider(None) == gw._key_provider({"name": "Acme prod"}) == ""
    tr = gw._RespTranslator("resp_none", "m", None, True, time.time(), sid="s")
    assert "ran_on" not in tr._response_obj("completed")                     # not known: not said
