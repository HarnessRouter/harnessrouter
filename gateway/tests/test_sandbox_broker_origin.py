"""A self-hosted sandbox reaches the broker on loopback; a hosted one on the public base URL."""
import hashlib
import json
import os
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("HR_BACKING", "local")
import app as gw  # noqa: E402


def test_self_hosted_hands_the_sandbox_the_loopback_gateway(monkeypatch):
    monkeypatch.setenv("HARNESS_GATEWAY_URL", "http://127.0.0.1:8080/")
    monkeypatch.setattr(gw, "PUBLIC_BASE_URL", "https://console.example")
    monkeypatch.setattr(gw, "_pool_is_local", lambda: True)
    assert gw._sandbox_broker_origin() == "http://127.0.0.1:8080"


def test_hosted_hands_the_sandbox_the_public_base(monkeypatch):
    monkeypatch.setenv("HARNESS_GATEWAY_URL", "http://gateway.internal")
    monkeypatch.setattr(gw, "PUBLIC_BASE_URL", "https://app.example")
    monkeypatch.setattr(gw, "_pool_is_local", lambda: False)
    assert gw._sandbox_broker_origin() == "https://app.example"


def test_the_sandbox_auth_carries_that_origin(monkeypatch):
    monkeypatch.setenv("HARNESS_GATEWAY_URL", "http://127.0.0.1:8080")
    monkeypatch.setattr(gw, "PUBLIC_BASE_URL", "https://console.example")
    monkeypatch.setattr(gw, "_pool_is_local", lambda: True)
    monkeypatch.setattr(gw, "SANDBOX_TRUST", "")
    monkeypatch.setattr(gw, "_mint_turn_cred", lambda sid, name, *level: "hrt_x")
    out = gw._auth_from_conn({"provider": "anthropic", "api_key": "sk-ant-real", "name": "Anthropic"}, "sid1")
    assert out["base_url"] == "http://127.0.0.1:8080/v1/llm" and out["api_key"] == "hrt_x" and "sk-ant-real" not in str(out)


def test_a_brokered_connection_is_named_by_a_hash_and_only_a_maker_s_own_host(monkeypatch):
    monkeypatch.setenv("HARNESS_GATEWAY_URL", "http://127.0.0.1:8080")
    monkeypatch.setattr(gw, "_pool_is_local", lambda: True)
    monkeypatch.setattr(gw, "SANDBOX_TRUST", "")

    def name(sid="sid1", **conn):
        return gw._auth_from_conn({"provider": "custom", "api_key": "the-key", "name": "Mine", **conn}, sid)["upstream"]
    url = "https://models.example:8443/v1?token=in-the-address"
    first = name(base_url=url)
    assert re.fullmatch(r" [0-9a-f]{16}", first), "a hash and nothing of the address"
    assert name("sid2", base_url=url) == first, "the same connection in another task"
    plain = json.dumps(["Mine", url]).encode()
    assert first.strip() not in (hashlib.sha256(plain).hexdigest()[:16], hashlib.sha256(b"upstream|" + plain).hexdigest()[:16]), \
        "nobody who sees it can check a guess at the address"
    with monkeypatch.context() as other:
        other.setattr(gw, "_signing_key", lambda: b"another key")
        assert name(base_url=url) != first
    assert len({first, name(base_url=url, name="Other"), name(base_url="https://models.example/v2")}) == 3
    assert name(provider="anthropic").split(" ")[0] == "api.anthropic.com", "a key alone names the provider's own address"
    assert name(provider="anthropic", base_url="https://proxy.example").startswith(" ")
    assert name(provider="azure", base_url="https://mine.openai.azure.com").split(" ")[0] == ".openai.azure.com"
    assert name(provider="azure", base_url="https://mine.example").startswith(" ")
    assert name(base_url="http://[broken").startswith(" "), "an address that cannot be read stops nothing"
