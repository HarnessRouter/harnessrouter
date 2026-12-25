"""What the gateway tells a program on this machine that has no key: every route it has is asked, by every method.

Programs that hold no key can reach the gateway's port from inside the container: an agent's, and a converter's where the
network block isn't to be had. A route that answers without one belongs in OPEN, with what it may say, or it needs a key.
"""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

import app

# route -> the names it may answer with. Health, version and documentation: no harness, task, file, person or key in any.
OPEN = {
    "/healthz": {"ok", "pool", "vault", "secrets_encrypted"},
    "/readyz": {"ok", "blob", "control_store", "redis", "bus_drops", "billing_drops", "identity", "credit", "input_history_over_cap", "build",
                "relay_refusals", "turns_reads"},
    "/version": {"build"},
    "/v1/uhp": {"object", "protocol", "versions", "default_version", "plugin_schemas", "implementation", "conformance_class", "capabilities"},
    "/v1/openapi.json": {"openapi", "info", "paths", "components"},
    "/v1/docs": None,
}
# opened by a secret of its own in the address, which "x" is not: the same answer as for one that never was
BY_LINK = {"/share/{token}", "/share/{token}/f/{path:path}", "/share/{token}/files", "/share/{token}/meta", "/share/{token}/turns",
           "/v1/media-input/{token}", "/w/{harness_id}/{sid}/workspace/{path:path}"}
# all it may be told
GONE = {"share not found", "not found", "This file isn't available. It may have been moved or deleted."}


def _value(schema: dict, defs: dict, depth: int = 0):
    """Something this schema takes, so that a request gets past the check of its body to the check of its caller."""
    if "$ref" in schema:
        return _value(defs[schema["$ref"].rsplit("/", 1)[1]], defs, depth + 1)
    for k in ("anyOf", "oneOf", "allOf"):
        if k in schema:
            return _value(schema[k][0], defs, depth + 1)
    if "enum" in schema or "const" in schema:
        return schema.get("const", (schema.get("enum") or [None])[0])
    kind = schema.get("type")
    if kind == "object":
        return {k: _value(v, defs, depth + 1) for k, v in (schema.get("properties") or {}).items() if k in (schema.get("required") or [])}
    if kind == "array":
        return [_value(schema.get("items") or {}, defs, depth + 1)] * int(schema.get("minItems") or 0)
    return {"integer": int(schema.get("minimum") or 1), "number": float(schema.get("minimum") or 1), "boolean": False}.get(kind, "x" * int(schema.get("minLength") or 1))


@pytest.fixture(scope="module")
def answers():
    client = TestClient(app.app, raise_server_exceptions=False, follow_redirects=False)
    from fastapi.openapi.utils import get_openapi
    for r in app.app.routes:
        if hasattr(r, "include_in_schema"):
            r.include_in_schema, _was = True, r.include_in_schema
            r._was = _was
    try:
        spec = get_openapi(title="x", version="x", routes=app.app.routes)
    finally:
        for r in app.app.routes:
            if hasattr(r, "_was"):
                r.include_in_schema = r._was
    defs, out = spec["components"]["schemas"], {}
    for r in app.app.routes:
        for m in sorted(getattr(r, "methods", None) or ()):
            op = (spec["paths"].get(r.path_format if hasattr(r, "path_format") else r.path) or {}).get(m.lower(), {})
            path, query, kw = r.path, {}, {}
            for p in op.get("parameters", []):
                v = _value(p.get("schema") or {}, defs)
                if p["in"] == "path":
                    path = re.sub(r"\{" + p["name"] + r"(:\w+)?\}", str(v), path)
                elif p["in"] == "query" and p.get("required"):
                    query[p["name"]] = v
            path = re.sub(r"\{[^}]*\}", "x", path)
            body = (op.get("requestBody") or {}).get("content") or {}
            if "application/json" in body:
                kw["json"] = _value(body["application/json"].get("schema") or {}, defs)
            elif "multipart/form-data" in body:
                kw["files"] = {"file": ("x.txt", b"x")}
            elif m in ("POST", "PUT", "PATCH"):
                kw["json"] = {}
            out[m, r.path] = client.request(m, path, params=query, **kw)
    return out


def test_every_route_but_these_needs_a_key(answers):
    told = {(m, p): r.status_code for (m, p), r in answers.items() if r.status_code not in (401, 403)}
    odd = {k: v for k, v in told.items() if not (k[1] in OPEN and v == 200 or k[1] in BY_LINK and v == 404)}
    assert len(answers) > 200 and not odd, odd


def test_those_say_nothing_but_what_is_listed(answers):
    for path, names in OPEN.items():
        r = answers["GET", path]
        assert r.status_code == 200, path
        if names is not None:
            assert set(r.json()) <= names, path


def test_a_link_that_is_none_is_told_nothing(answers):
    for path in BY_LINK:
        said = answers["GET", path].json()
        assert set(said) <= {"error", "detail"} and said["detail"] in GONE, path
        if "error" in said:
            assert said["error"] == {"type": "invalid_request_error", "code": "not_found", "message": said["detail"], "param": None, "detail": None}, path


def test_a_call_cannot_be_joined_without_a_key():
    client = TestClient(app.app)
    with pytest.raises(Exception) as e, client.websocket_connect("/v1/realtime/live") as ws:      # noqa: PT011, PT012
        ws.receive_json()
    assert "Disconnect" in type(e.value).__name__ or "Denial" in type(e.value).__name__, repr(e.value)
