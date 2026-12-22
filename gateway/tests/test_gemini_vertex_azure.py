"""The keyless sign-in to Google Cloud from Azure: a named managed identity, Google's token exchange, one service account.
Google's two endpoints and the identity endpoint are stand-ins here; google-auth itself is real."""
from __future__ import annotations

import http.server
import json
import os
import pathlib
import sys
import threading
import urllib.parse

import pytest

pytest.importorskip("google.auth")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("HR_BACKING", "local")
import app as gw  # noqa: E402

POOL = "//iam.googleapis.com/projects/1/locations/global/workloadIdentityPools/p/providers/x"
SET = {"client_id": "11111111-2222", "resource": "api://only-for-google", "pool": POOL,
       "service_account": "voice@my-project.iam.gserviceaccount.com"}


class Google:
    """google-auth's transport: Security Token Service, then the service account's token."""

    def __init__(self):
        self.calls = []

    def __call__(self, url, method="GET", body=None, headers=None, timeout=None, **kw):
        text = body.decode() if isinstance(body, bytes) else body
        self.calls.append((url, text, dict(headers or {}), timeout))
        out = ({"access_token": "FEDERATED", "expires_in": 3600, "token_type": "Bearer",
                "issued_token_type": "urn:ietf:params:oauth:token-type:access_token"} if "sts." in url
               else {"accessToken": "GOOGLE-TOKEN", "expireTime": "2099-01-01T00:00:00Z"})
        return type("R", (), {"status": 200, "data": json.dumps(out).encode(), "headers": {}})()


@pytest.fixture
def azure(monkeypatch):
    seen = []
    answer = {"status": 200, "body": {"access_token": "AZURE-TOKEN"}}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query)), self.headers.get("X-IDENTITY-HEADER")))
            self.send_response(answer["status"])
            self.end_headers()
            self.wfile.write(json.dumps(answer["body"]).encode())

        def log_message(self, *a):
            pass
    s = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setenv("IDENTITY_ENDPOINT", f"http://127.0.0.1:{s.server_port}/msi/token")
    monkeypatch.setenv("IDENTITY_HEADER", "replica-1")
    monkeypatch.setattr(gw, "_VERTEX_AZURE", dict(SET))
    monkeypatch.setattr(gw, "_VERTEX_CREDS", {})
    google = Google()
    import google.auth.transport.requests as tr
    monkeypatch.setattr(tr, "Request", lambda *a, **k: google)
    import google.auth as ga
    monkeypatch.setattr(ga, "default", lambda *a, **k: pytest.fail("the machine's own credentials were used"))
    yield type("A", (), {"seen": seen, "answer": answer, "google": google})
    s.shutdown()


def test_the_named_identity_is_exchanged_for_the_one_service_accounts_token(azure):
    assert gw._vertex_token() == "GOOGLE-TOKEN"
    assert azure.seen == [({"api-version": "2019-08-01", "resource": "api://only-for-google", "client_id": "11111111-2222"}, "replica-1")]
    (sts, body, _, t1), (iam, _, headers, _) = azure.google.calls
    asked = dict(urllib.parse.parse_qsl(body))
    assert sts == "https://sts.googleapis.com/v1/token" and asked["subject_token"] == "AZURE-TOKEN" and asked["audience"] == POOL
    assert iam.endswith("/voice@my-project.iam.gserviceaccount.com:generateAccessToken") and t1 == gw._VERTEX_SIGN_IN_S
    assert gw._vertex_token() == "GOOGLE-TOKEN" and len(azure.seen) == 1        # kept until close to its end


@pytest.mark.parametrize("missing", sorted(SET))
def test_a_sign_in_partly_set_is_refused_and_nothing_else_is_tried(azure, monkeypatch, missing):
    monkeypatch.setattr(gw, "_VERTEX_AZURE", {**SET, missing: ""})
    with pytest.raises(RuntimeError):
        gw._vertex_token()
    assert azure.seen == [] and azure.google.calls == []


@pytest.mark.parametrize("status, body", [(400, {"error": "SECRET-WORDS"}), (200, {}), (302, {})])
def test_an_identity_that_is_not_there_is_refused_and_its_answer_is_not_repeated(azure, status, body):
    azure.answer.update(status=status, body=body)
    with pytest.raises(Exception) as e:
        gw._vertex_token()
    assert "SECRET-WORDS" not in str(e.value) and azure.google.calls == [] and "c" in gw._VERTEX_CREDS


def test_off_azure_it_is_refused(azure, monkeypatch):
    monkeypatch.delenv("IDENTITY_ENDPOINT")
    with pytest.raises(RuntimeError):
        gw._vertex_token()
