"""Behind the write-wall the runner answers one address without the internal key: /healthz, with its own name and nothing else.

Every agent process, and a converter where the network block isn't to be had, can reach the runner's port from inside the container."""
from __future__ import annotations

import re
import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server


def test_only_health_is_told_without_the_key(monkeypatch):
    monkeypatch.setattr(server, "_SESSION_UIDS", True)
    monkeypatch.setattr(server, "_INTERNAL_KEY", "made-up")
    client = TestClient(server.app, raise_server_exceptions=False)
    told = {}
    for r in server.app.routes:
        for m in getattr(r, "methods", None) or ():
            for headers in ({}, {"x-harness-internal": "wrong"}, {"authorization": "Bearer made-up"}):
                a = client.request(m, re.sub(r"\{[^}]*\}", "x", r.path), headers=headers, json={} if m in ("POST", "PUT") else None)
                if a.status_code != 401:
                    told[m, r.path] = a
    assert set(told) == {("GET", "/healthz")} and len(server.app.routes) > 30
    assert set(told["GET", "/healthz"].json()) == {"ok", "host"}
    assert client.get("/backends", headers={"x-harness-internal": "made-up"}).status_code == 200
