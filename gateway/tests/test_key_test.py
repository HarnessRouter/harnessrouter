"""A key is tried once, with a tiny real call to its vendor, before it is saved.

A key typed now, and a model routed to a key now, is tried with the vendor's smallest request. Only a clear answer stops
the save: the key refused, the account with no credit or quota left, or a model routed to a key that was already saved
refused for it. A new key is never refused for a model (the next model is tried). A timeout, a rate limit, an unreadable
answer, or a connection that cannot be tried saves as before, and the answer says it was not tried. The key is in no
message and no log line."""
import asyncio
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402  (environment: conftest.py)

KEY = "sk-own-0123456789abcdefghijklmnop"
SLICES = {KEY[i:i + 8] for i in range(len(KEY) - 7)}


class _Resp:
    def __init__(self, status: int, text: str):
        self.status_code, self.text = status, text


class _Vendor:
    """Every vendor at once: `answer(method, url, body)` gives (status, text) or raises; each call is remembered."""

    def __init__(self, answer=None):
        self.answer = answer or (lambda method, url, body: (200, '{"choices":[]}'))
        self.calls: list[dict] = []

    async def post(self, url, headers=None, json=None):
        self.calls.append({"method": "POST", "url": url, "headers": headers or {}, "json": json or {}})
        return _Resp(*self.answer("POST", url, json or {}))

    async def get(self, url, headers=None):
        self.calls.append({"method": "GET", "url": url, "headers": headers or {}, "json": {}})
        return _Resp(*self.answer("GET", url, {}))


@pytest.fixture
def world(monkeypatch):
    store: dict = {}

    async def vget(tenant, name):
        return store.get((tenant, name))

    async def vput(tenant, name, value):
        store[(tenant, name)] = value
        return True

    async def allow(request):
        return None

    vendor = _Vendor()
    monkeypatch.setattr(gw, "_vault_get", vget)
    monkeypatch.setattr(gw, "_vault_put", vput)
    monkeypatch.setattr(gw, "_require_integrations_admin", allow)
    monkeypatch.setattr(gw, "_org_endpoint_problem", lambda url: None)
    monkeypatch.setattr(gw, "_pool_is_local", lambda: False)
    monkeypatch.setattr(gw, "_relay_checked_client", lambda fresh=False: vendor)
    monkeypatch.setattr(gw, "_relay_client", lambda: vendor)
    monkeypatch.setattr(gw, "_KEY_TEST_OFF", False)
    monkeypatch.setattr(gw, "_key_test_mem", {})                         # each test starts with no tries counted
    monkeypatch.setattr(gw, "REDIS_URL", "")
    return TestClient(gw.app), vendor, store


def _key(name="mine", provider="openai", key=KEY, **cfg):
    return {"name": name, "provider": provider, "config": {"api_key": key, **cfg}, "models": []}


def _put(client, *integs, model_map=None):
    return client.put("/v1/admin/integrations", json={"integrations": list(integs), "model_map": model_map or {}})


def _stored(store):
    return json.loads(store[(gw.GLOBAL_TENANT, gw._INTEGRATIONS_KEY)])


def _tried(vendor):
    return [c["json"].get("model") for c in vendor.calls]


def _no_key(text: str) -> bool:
    return not any(s in text for s in SLICES)


# ── what the vendor's answer means ───────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("status,said,want", [
    (200, "", "ok"),
    (401, "invalid_api_key: Incorrect API key provided", "refused"),
    (403, "Forbidden.", "refused"),
    (402, "payment required", "quota"),
    (403, "insufficient_user_quota: user quota is not enough", "quota"),
    (429, "insufficient_quota: You exceeded your current quota", "quota"),
    (400, "invalid_request_error: Your credit balance is too low to access the Anthropic API", "quota"),
    (404, "model_not_found: The model `gpt-5.4-mini` does not exist or you do not have access to it.", "model"),
    # nothing a save can stand on
    (429, "rate_limit_exceeded: Rate limit reached, try again in 20s", ""),
    (401, "You have insufficient permissions for this operation. Missing scopes: model.request", ""),
    (500, "internal error", ""),
    (400, "max_tokens is too small", ""),
    # each vendor's own answer to a made-up key (Google refuses a key with a 400, Bedrock with a 403)
    (400, "400: API key not valid. Please pass a valid API key.", "refused"),
    (400, "400: Please pass a valid API key", "refused"),
    (400, "400: Invalid Auth key.", "refused"),
    (403, "Invalid API Key format: Base64 decoding failed", "refused"),
    (403, "The security token included in the request is invalid.", "refused"),
    (401, "TOKEN_INVALID: invalid pt-token", "refused"),
    (401, "Cannot authenticate with the server. Please check your API key and try again.", "refused"),
    # the key taken, the model not given to it: the model's
    (403, "You don't have access to the model with the specified model ID.", "model"),
    (400, "The provided model identifier is invalid.", ""),
])
def test_the_answer_is_read_as_a_refused_model_call_is(status, said, want):
    assert gw._key_test_verdict(status, said) == want


# ── a new key ────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_key_the_vendor_refuses_is_not_saved_and_says_to_check_it_and_the_credit(world):
    client, vendor, store = world
    vendor.answer = lambda m, u, b: (401, json.dumps({"error": {"message": f"Incorrect API key provided: {KEY}",
                                                                 "code": "invalid_api_key"}}))
    r = _put(client, _key())
    assert r.status_code == 400, r.text
    d = r.json()["detail"]
    assert d.startswith("integration 'mine': your OpenAI key didn't work when we tried it: invalid_api_key: ")
    assert "Check that the key is complete and still active with OpenAI" in d and "account has credit" in d
    assert _no_key(d)                                                    # the vendor echoed the key; it is not repeated
    assert (gw.GLOBAL_TENANT, gw._INTEGRATIONS_KEY) not in store         # nothing was written
    assert len(vendor.calls) == 1 and vendor.calls[0]["url"] == "https://api.openai.com/v1/chat/completions"


def test_a_key_with_no_credit_left_says_add_credit(world):
    client, vendor, store = world
    vendor.answer = lambda m, u, b: (403, '{"error":{"message":"user quota is not enough","code":"insufficient_user_quota"}}')
    r = _put(client, _key(provider="tokenrouter"))
    assert r.status_code == 400, r.text
    d = r.json()["detail"]
    assert "your TokenRouter key was accepted, but your TokenRouter account has no credit or quota left" in d
    assert d.endswith("Add credit with TokenRouter, then save the key again.")
    assert vendor.calls[0]["url"] == "https://api.tokenrouter.com/v1/chat/completions"


def test_a_key_that_works_is_saved_and_the_answer_says_it_was_tried(world):
    client, vendor, store = world
    r = _put(client, _key())
    assert r.status_code == 200, r.text
    assert r.json()["key_tests"] == [{"connection": "mine", "provider": "OpenAI", "result": "ok", "model": "gpt-5.4-mini",
                                      "refused_models": []}]
    (c,) = vendor.calls
    assert c["headers"] == {"authorization": f"Bearer {KEY}"}
    assert c["json"]["model"] == gw._vendor_models("openai")["gpt-5.4-mini"] and c["json"]["max_completion_tokens"] == 16
    assert _stored(store)[0]["config"]["api_key"] == KEY


def test_each_vendor_is_tried_in_the_shape_it_answers(world):
    client, vendor, store = world
    assert _put(client, _key(name="a", provider="anthropic")).status_code == 200
    c = vendor.calls[-1]
    assert c["url"] == "https://api.anthropic.com/v1/messages" and c["headers"]["x-api-key"] == KEY
    assert c["json"] == {"model": gw._vendor_models("anthropic")["claude-haiku-4.5"], "max_tokens": 1,
                         "messages": [{"role": "user", "content": "ok"}]}
    assert _put(client, _key(name="a", provider="anthropic"), _key(name="g", provider="google")).status_code == 200
    c = vendor.calls[-1]
    assert c["url"] == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert c["json"]["model"] == gw._vendor_models("google")["gemini-3.5-flash-lite"]


def test_a_custom_endpoint_is_tried_in_openai_format_with_its_own_headers(world):
    client, vendor, store = world
    custom = {"name": "local", "provider": "custom", "models": ["my-model"],
              "config": {"api_key": KEY, "base_url": "https://llm.example/v1", "api_format": "openai",
                         "headers": {"X-Project": "p1"}}}
    r = _put(client, custom)
    assert r.status_code == 200, r.text
    (c,) = vendor.calls
    assert c["url"] == "https://llm.example/v1/chat/completions" and c["json"]["model"] == "my-model"
    assert c["headers"] == {"X-Project": "p1", "authorization": f"Bearer {KEY}"}
    assert r.json()["key_tests"][0]["provider"] == "local"                # called by its own name, not "custom"
    vendor.answer = lambda m, u, b: (401, '{"error":{"message":"bad key"}}')
    r = _put(client, {**custom, "config": {**custom["config"], "api_key": "sk-own-zzzzzzzzzzzzzzzzzzzz"}})
    assert r.status_code == 400 and r.json()["detail"].startswith("integration 'local': your local key didn't work")


def test_a_custom_endpoint_in_anthropic_format_saves_untested(world):
    client, vendor, store = world
    r = _put(client, {"name": "local", "provider": "custom", "models": ["my-model"],
                      "config": {"api_key": KEY, "base_url": "https://llm.example", "api_format": "anthropic"}})
    assert r.status_code == 200 and r.json()["key_tests"][0]["result"] == "untested" and vendor.calls == []


def test_a_model_the_account_lacks_is_no_refusal_of_a_new_key_the_next_is_tried(world):
    client, vendor, store = world
    first = gw._vendor_models("openai")["gpt-5.4-mini"]
    vendor.answer = lambda m, u, b: ((404, '{"error":{"code":"model_not_found","message":"The model does not exist or '
                                           'you do not have access to it."}}') if b.get("model") == first else (200, "{}"))
    r = _put(client, _key())
    assert r.status_code == 200, r.text
    assert r.json()["key_tests"][0]["result"] == "ok" and r.json()["key_tests"][0]["model"] == "gpt-6-luna"
    assert _tried(vendor) == [first, gw._vendor_models("openai")["gpt-6-luna"]]


@pytest.mark.parametrize("answer", [
    lambda m, u, b: (_ for _ in ()).throw(TimeoutError()),
    lambda m, u, b: (429, '{"error":{"code":"rate_limit_exceeded","message":"Rate limit reached"}}'),
    lambda m, u, b: (503, "upstream unavailable"),
])
def test_a_vendor_that_does_not_answer_clearly_leaves_the_key_saved_and_untested(world, answer):
    client, vendor, store = world
    vendor.answer = answer
    r = _put(client, _key())
    assert r.status_code == 200, r.text
    assert r.json()["key_tests"][0]["result"] == "untested"
    assert len(vendor.calls) == 1                                        # no second try after no clear answer


def test_an_unchanged_key_is_not_tried_again(world):
    client, vendor, store = world
    assert _put(client, _key()).status_code == 200
    n = len(vendor.calls)
    shown = client.get("/v1/admin/integrations").json()["model_map"]
    r = _put(client, _key(key=gw._SECRET_SENTINEL), model_map=shown)
    assert r.status_code == 200 and r.json()["key_tests"] == [] and len(vendor.calls) == n


def test_a_key_typed_again_is_tried_again(world):
    client, vendor, store = world
    assert _put(client, _key()).status_code == 200
    vendor.answer = lambda m, u, b: (401, '{"error":{"code":"invalid_api_key","message":"Incorrect API key provided"}}')
    r = _put(client, _key(key="sk-own-a-different-key-entirely-9999"))
    assert r.status_code == 400 and "didn't work" in r.json()["detail"]
    assert _stored(store)[0]["config"]["api_key"] == KEY                 # the key that worked is still the one kept


# ── a model routed to a key ──────────────────────────────────────────────────────────────────────────────────────────

def test_a_model_routed_to_a_working_key_is_tried_and_refused_if_the_vendor_refuses_it(world):
    client, vendor, store = world
    assert _put(client, _key(), _key(name="other", key="sk-own-other-key-zzzzzzzzzzzz")).status_code == 200
    shown = client.get("/v1/admin/integrations").json()["model_map"]
    model = "gpt-5.5"
    to = "other" if shown.get(model) == "mine" else "mine"
    pid = gw._vendor_models("openai")[model]
    vendor.answer = lambda m, u, b: ((404, '{"error":{"code":"model_not_found","message":"The model does not exist or you '
                                           'do not have access to it."}}') if b.get("model") == pid else (200, "{}"))
    n = len(vendor.calls)
    r = _put(client, _key(key=gw._SECRET_SENTINEL), _key(name="other", key=gw._SECRET_SENTINEL),
             model_map={**shown, model: to})
    assert r.status_code == 400, r.text
    assert r.json()["detail"].startswith(f"integration '{to}': OpenAI refused {model} for this key when we tried it")
    assert r.json()["detail"].endswith(f"Enable {model} for your OpenAI account, or route {model} to another key.")
    assert _tried(vendor)[n:] == [pid]                                   # only the newly routed model was tried
    assert client.get("/v1/admin/integrations").json()["model_map"].get(model) == shown.get(model)   # the route stayed


def test_sending_back_the_routes_that_were_shown_tries_nothing(world):
    client, vendor, store = world
    assert _put(client, _key()).status_code == 200
    n = len(vendor.calls)
    shown = client.get("/v1/admin/integrations").json()["model_map"]
    assert shown                                                          # claimed on read, made explicit on this write
    assert _put(client, _key(key=gw._SECRET_SENTINEL), model_map=shown).status_code == 200
    assert len(vendor.calls) == n


def test_a_new_key_tries_its_routed_model_first_and_says_a_refused_one_without_refusing_the_key(world):
    client, vendor, store = world
    pid = gw._vendor_models("openai")["gpt-5.5"]
    vendor.answer = lambda m, u, b: ((403, '{"error":{"message":"Project does not have access to model gpt-5.5"}}')
                                     if b.get("model") == pid else (200, "{}"))
    r = _put(client, _key(), model_map={"gpt-5.5": "mine"})
    assert r.status_code == 200, r.text
    t = r.json()["key_tests"][0]
    assert t["result"] == "ok" and t["refused_models"] == ["gpt-5.5"] and t["model"] == "gpt-5.4-mini"
    assert _tried(vendor)[0] == pid


# ── vendors tried another way, or not at all ─────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("status,body,want", [
    (200, '{"character_count": 10000, "character_limit": 10000, "status": "active"}', "quota"),
    (401, '{"detail":{"status":"invalid_api_key","message":"Invalid API key"}}', "refused"),
    (401, '{"detail":{"status":"missing_permissions","message":"The API key is missing the permission user_read"}}', "untested"),
    (200, '{"character_count": 12, "character_limit": 10000, "status": "active"}', "ok"),
])
def test_an_elevenlabs_key_is_tried_by_reading_its_subscription(world, status, body, want):
    client, vendor, store = world
    vendor.answer = lambda m, u, b: (status, body)
    r = _put(client, _key(name="voice", provider="elevenlabs"))
    (c,) = vendor.calls
    assert c["method"] == "GET" and c["url"] == "https://api.elevenlabs.io/v1/user/subscription"
    assert c["headers"] == {"xi-api-key": KEY}
    if want == "quota":
        assert r.status_code == 400 and "no credit or quota left for it: 10,000 of 10,000 characters used" in r.json()["detail"]
    elif want == "refused":
        assert r.status_code == 400 and "your ElevenLabs key didn't work when we tried it: Invalid API key." in r.json()["detail"]
    else:
        assert r.status_code == 200 and r.json()["key_tests"][0]["result"] == want


def _saved_names(store) -> set:
    raw = store.get((gw.GLOBAL_TENANT, gw._INTEGRATIONS_KEY))
    return {str(i.get("name")) for i in json.loads(raw)} if raw else set()


def test_a_made_up_google_key_is_refused_not_saved_untested(world):
    """A random Google key saved and showed Connected: Google answers a key it does not know with a 400."""
    client, vendor, store = world
    vendor.answer = lambda m, u, b: (400, '[{"error":{"code":400,"message":"API key not valid. Please pass a valid API key.",'
                                          '"status":"INVALID_ARGUMENT","details":[{"reason":"API_KEY_INVALID"}]}}]')
    r = _put(client, _key(name="g", provider="google"))
    assert r.status_code == 400, r.text
    assert "your Google AI key didn't work when we tried it: API key not valid. Please pass a valid API key. Check" in r.json()["detail"]
    assert len(vendor.calls) == 1 and "g" not in _saved_names(store)
    assert _no_key(r.text)


def test_a_bedrock_key_is_tried_with_one_token_in_its_own_region(world):
    client, vendor, store = world
    tok = "ABSK" + KEY
    vendor.answer = lambda m, u, b: (403, '{"Message":"Invalid API Key format: Base64 decoding failed"}')
    r = _put(client, {"name": "aws", "provider": "bedrock", "config": {"aws_bearer_token": tok, "aws_region": "eu-west-1"}, "models": []})
    assert r.status_code == 400 and "your AWS Bedrock key didn't work when we tried it: Invalid API Key format" in r.json()["detail"], r.text
    (c,) = vendor.calls
    pid = gw._vendor_models("bedrock")["claude-haiku-4.5"]
    assert c["url"] == f"https://bedrock-runtime.eu-west-1.amazonaws.com/model/{pid}/converse"
    assert c["headers"] == {"authorization": f"Bearer {tok}"}
    assert c["json"] == {"messages": [{"role": "user", "content": [{"text": "ok"}]}], "inferenceConfig": {"maxTokens": 1}}
    vendor.calls.clear()
    vendor.answer = lambda m, u, b: (200, '{"output":{}}')
    r = _put(client, {"name": "aws", "provider": "bedrock", "config": {"aws_bearer_token": tok, "aws_region": "eu-west-1"}, "models": []})
    assert r.status_code == 200 and r.json()["key_tests"][0]["result"] == "ok"


@pytest.mark.parametrize("region", ["evil.example.com#", "us-east-1.evil.example.com", "", "US-EAST-1/../x"])
def test_a_bedrock_region_that_is_not_one_is_never_put_in_an_address(world, region):
    client, vendor, store = world
    r = _put(client, {"name": "aws", "provider": "bedrock", "config": {"aws_bearer_token": "ABSK" + KEY, "aws_region": region}, "models": []})
    assert vendor.calls == []
    assert r.status_code != 200 or r.json().get("key_tests", [{}])[0].get("result") == "untested"


def test_a_bedrock_key_without_the_model_goes_on_to_the_next_model(world):
    client, vendor, store = world
    first = gw._vendor_models("bedrock")["claude-haiku-4.5"]
    vendor.answer = lambda m, u, b: ((403, '{"message":"You don\'t have access to the model with the specified model ID."}')
                                     if first in u else (200, "{}"))
    r = _put(client, {"name": "aws", "provider": "bedrock", "config": {"aws_bearer_token": "ABSK" + KEY, "aws_region": "us-east-1"}, "models": []})
    assert r.status_code == 200 and r.json()["key_tests"][0]["result"] == "ok" and len(vendor.calls) == 2


@pytest.mark.parametrize("provider,url,status,body,want", [
    ("qoder", "https://api.qoder.com/api/v1/cloud/agents", 401, '{"code":"TOKEN_INVALID","message":"invalid pt-token"}', "refused"),
    ("qoder", "https://api.qoder.com/api/v1/cloud/agents", 200, '{"data":[]}', "ok"),
    ("typesafe", "https://api.typesafe.ai/v1/models", 401,
     '{"detail":{"error_type":"authentication_error","message":"Cannot authenticate with the server. Please check your API key and try again."}}', "refused"),
    ("typesafe", "https://api.typesafe.ai/v1/models", 200, '{"data":[]}', "ok"),
    ("typesafe", "https://api.typesafe.ai/v1/models", 503, "busy", "untested"),
])
def test_qoder_and_typesafe_keys_are_tried_by_a_read_that_spends_nothing(world, provider, url, status, body, want):
    client, vendor, store = world
    vendor.answer = lambda m, u, b: (status, body)
    r = _put(client, _key(name="k", provider=provider))
    (c,) = vendor.calls
    assert c["method"] == "GET" and c["url"] == url and c["headers"] == {"authorization": f"Bearer {KEY}"}
    if want == "refused":
        assert r.status_code == 400 and "didn't work when we tried it" in r.json()["detail"]
        assert "{" not in r.json()["detail"]                                     # the vendor's words, never its JSON
    else:
        assert r.status_code == 200 and r.json()["key_tests"][0]["result"] == want
    assert _no_key(r.text)


EVERY = [
    ("openai", {}), ("anthropic", {}), ("google", {}), ("alibabacloud", {"base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"}),
    ("openrouter", {"base_url": "https://openrouter.ai/api/v1"}), ("tokenrouter", {"base_url": "https://api.tokenrouter.com/v1"}),
    ("vercel", {"base_url": "https://ai-gateway.vercel.sh/v1"}), ("llmtr", {"base_url": "https://llmtr.example.com/v1"}),
    ("azure-foundry", {"base_url": "https://r.openai.azure.com/openai/v1"}), ("typesafe", {"base_url": "https://api.typesafe.ai/v1"}),
    ("qoder", {}), ("elevenlabs", {}),
]
REFUSALS = {"google": (400, '[{"error":{"code":400,"message":"Please pass a valid API key","status":"INVALID_ARGUMENT"}}]'),
            "anthropic": (401, '{"type":"error","error":{"type":"authentication_error","message":"invalid x-api-key"}}'),
            "qoder": (401, '{"code":"TOKEN_INVALID","message":"invalid pt-token"}'),
            "elevenlabs": (401, '{"detail":{"status":"invalid_api_key","message":"Invalid API key"}}')}


@pytest.mark.parametrize("provider,cfg", EVERY + [("bedrock", None)])
def test_every_vendor_a_person_can_add_a_key_for_is_tried_and_a_made_up_key_never_saves(world, provider, cfg):
    if provider not in {p for p, _ in gw._INTEGRATION_WIRING} and not gw.media_plane.provider_meta(provider).get("key_check"):
        pytest.skip(f"{provider} is not offered by this build")
    client, vendor, store = world
    vendor.answer = lambda m, u, b: REFUSALS.get(provider, (401, '{"error":{"message":"Incorrect API key provided","code":"invalid_api_key"}}'))
    integ = ({"name": "k", "provider": "bedrock", "config": {"aws_bearer_token": "ABSK" + KEY, "aws_region": "us-east-1"}, "models": []}
             if cfg is None else _key(name="k", provider=provider, **cfg))
    if provider == "bedrock":
        vendor.answer = lambda m, u, b: (403, '{"Message":"The security token included in the request is invalid."}')
    r = _put(client, integ)
    assert vendor.calls, f"{provider}: the key was never tried"
    assert r.status_code == 400 and "didn't work when we tried it" in r.json()["detail"], (provider, r.status_code, r.text[:300])
    assert _no_key(r.text)


def test_the_off_switch_tries_nothing(world, monkeypatch):
    client, vendor, store = world
    assert asyncio.run(gw._key_tests([{"name": "x", "provider": "openai", "config": {"api_key": KEY}, "models": []}],
                                     set(), {})) == []
    monkeypatch.setattr(gw, "_KEY_TEST_OFF", True)
    assert _put(client, _key()).status_code == 200 and vendor.calls == []


def test_the_log_line_names_the_try_and_never_the_key(world, capsys):
    client, vendor, store = world
    vendor.answer = lambda m, u, b: (401, json.dumps({"error": {"message": f"Incorrect API key provided: {KEY}"}}))
    _put(client, _key())
    out = capsys.readouterr().out
    line = next(x for x in out.splitlines() if x.startswith("[key-test] "))
    assert "provider=openai" in line and "status=401 verdict=refused" in line and "model=gpt-5.4-mini" in line
    assert _no_key(out)


# ── how many keys may be tried: the save is no oracle for keys someone holds ─────────────────────────────────────────

def test_past_the_instances_cap_a_key_saves_untested_with_no_try_and_no_verdict(world, monkeypatch, capsys):
    client, vendor, store = world
    monkeypatch.setattr(gw, "_KEY_TEST_CAPS", {**gw._KEY_TEST_CAPS, "org-hour": 2})
    vendor.answer = lambda m, u, b: (401, '{"error":{"code":"invalid_api_key","message":"Incorrect API key provided"}}')
    assert _put(client, _key(name="a", key=KEY + "1")).status_code == 400
    assert _put(client, _key(name="a", key=KEY + "2")).status_code == 400
    n = len(vendor.calls)
    r = _put(client, _key(name="a", key=KEY + "3"))                     # a third try in the hour: no try, no verdict
    assert r.status_code == 200, r.text
    assert r.json()["key_tests"] == [{"connection": "a", "provider": "OpenAI", "result": "untested", "model": "",
                                      "refused_models": [], "limited": True}]
    assert len(vendor.calls) == n
    line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("[key-test] limited "))
    assert "window=org-hour keys=1: saved untested" in line and _no_key(line)


def test_past_the_callers_cap_that_caller_is_limited_and_another_address_still_tries(world, monkeypatch):
    client, vendor, store = world
    monkeypatch.setattr(gw, "_KEY_TEST_CAPS", {**gw._KEY_TEST_CAPS, "src-hour": 1})
    src = {"x-forwarded-for": "203.0.113.9"}
    r = client.put("/v1/admin/integrations", json={"integrations": [_key()], "model_map": {}}, headers=src)
    assert r.json()["key_tests"][0]["result"] == "ok"
    n = len(vendor.calls)
    r = client.put("/v1/admin/integrations", json={"integrations": [_key(key=KEY + "x")], "model_map": {}}, headers=src)
    assert r.json()["key_tests"][0].get("limited") is True and len(vendor.calls) == n
    r = client.put("/v1/admin/integrations", json={"integrations": [_key(key=KEY + "y")], "model_map": {}},
                   headers={"x-forwarded-for": "198.51.100.7"})              # another address still tries
    assert r.json()["key_tests"][0]["result"] == "ok"


def test_a_count_that_cannot_be_read_tries_nothing(world, monkeypatch):
    client, vendor, store = world

    class _Broken:
        async def get(self, k):
            raise ConnectionError("store down")
    monkeypatch.setattr(gw, "REDIS_URL", "redis://store.invalid:6379")
    monkeypatch.setattr(gw, "_key_test_store", lambda: _Broken())
    r = _put(client, _key())
    assert r.status_code == 200 and r.json()["key_tests"][0].get("limited") is True and vendor.calls == []


def test_the_shared_store_counts_each_try_once_with_its_own_expiry_and_names_no_one(world, monkeypatch):
    client, vendor, store = world
    kv: dict = {}
    ttl: dict = {}

    class _Store:
        async def get(self, k):
            return kv.get(k)

        async def incrby(self, k, n):
            kv[k] = int(kv.get(k) or 0) + n
            return kv[k]

        async def expire(self, k, s):
            ttl[k] = s
    monkeypatch.setattr(gw, "REDIS_URL", "redis://store.invalid:6379")
    monkeypatch.setattr(gw, "_key_test_store", lambda: _Store())
    r = client.put("/v1/admin/integrations", json={"integrations": [_key(), _key(name="b", key=KEY + "b")], "model_map": {}},
                   headers={"x-forwarded-for": "203.0.113.9"})
    assert r.status_code == 200 and [t["result"] for t in r.json()["key_tests"]] == ["ok", "ok"]
    assert sorted(k.split(":")[2] for k in kv) == ["org-day", "org-hour", "src-day", "src-hour"]
    assert set(kv.values()) == {2}                                       # two keys tried, counted once each
    assert {ttl[k] for k in kv} == {3660, 86460}
    assert not any("203.0.113.9" in k for k in kv)                       # never the address itself
