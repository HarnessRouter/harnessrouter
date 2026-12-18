"""H-05 reads a model's `price` (Harnesses §3.3) against a stub server: an optional field, so a server
without it passes, null is a full answer, and a price that is given has to have the published shape."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from uhp_conformance import checks
from uhp_conformance.client import Client
from uhp_conformance.context import Context

GOOD = {"currency": "USD", "input": 8.0, "output": 40.0, "cache_read": 0.4, "cache_write": None,
        "connection": "mine", "source": "https://openrouter.ai/api/v1/models", "read_at": 1797552000}
ROUTES = ("/v1/models", "/v1/bases", "/v1/harnesses/chrn_a/models")


class _Stub(BaseHTTPRequestHandler):
    models: dict[str, list] = {}

    def log_message(self, *a):
        pass

    def do_GET(self):
        models = self.models.get(self.path)
        body = {"/v1/harnesses": {"harnesses": [{"id": "chrn_a"}]},
                "/v1/models": {"backends": {"b": {"default": "m", "models": models}}},
                "/v1/bases": {"bases": [{"id": "b", "models": models}]}}.get(self.path, {"models": models})
        status = 200 if self.path == "/v1/harnesses" or models is not None else 404
        raw = json.dumps(body if status == 200 else {}).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def run():
    srv = HTTPServer(("127.0.0.1", 0), _Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def go(models: dict[str, list]):
        _Stub.models = models
        return checks.h05(Context(client=Client(f"http://127.0.0.1:{srv.server_address[1]}", "k")))
    yield go
    srv.shutdown()
    srv.server_close()


def _model(**extra) -> dict:
    return {"id": "m", "available": True, **extra}


def test_a_server_that_reports_no_prices_passes(run):
    assert run({path: [_model()] for path in ROUTES}) == "this server reports no prices"


def test_a_price_and_null_pass_and_the_optional_bases_route_may_be_missing(run):
    models = [_model(price=GOOD), _model(price=None)]
    assert run({path: models for path in ROUTES}) == "3 price(s), 3 unknown"
    assert run({"/v1/models": models, "/v1/harnesses/chrn_a/models": models}) == "2 price(s), 2 unknown"


def test_a_free_model_passes(run):
    assert run({"/v1/models": [_model(price={**GOOD, "input": 0, "output": 0})]}) == "1 price(s), 0 unknown"


@pytest.mark.parametrize("path", ROUTES)
@pytest.mark.parametrize("bad", [
    {**GOOD, "input": "0.000008"},                          # the vendor's string, passed through
    {**GOOD, "input": -1},                                  # a vendor's "it depends"
    {k: v for k, v in GOOD.items() if k != "read_at"},      # a price that does not say how old it is
    {k: v for k, v in GOOD.items() if k != "cache_read"},   # an unknown rate left out, not null
    8.0,
], ids=["string", "negative", "undated", "rate-missing", "bare-number"])
def test_a_price_of_another_shape_fails_on_every_route(run, path, bad):
    with pytest.raises(AssertionError, match="the price of model 'm'"):
        run({path: [_model(price=bad)]})
