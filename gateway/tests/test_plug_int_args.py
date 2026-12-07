from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import plugs_plane  # noqa: E402


@pytest.fixture
def vendor_requests():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.host == "login.microsoftonline.com":
            return httpx.Response(200, json={"access_token": "test-access-token", "expires_in": 3600})
        if request.url.host == "graph.microsoft.com" and request.url.path == "/v1.0/users":
            return httpx.Response(200, json={"value": []})
        if request.url.host == "acme.insforge.app" and request.url.path == "/api/database/records/orders":
            return httpx.Response(200, json=[])
        if request.method == "PUT" and request.url.path == "/repos/acme/site/pulls/7/merge":
            return httpx.Response(200, json={"sha": "abc", "merged": True, "message": "merged"})
        if request.method == "GET" and request.url.path == "/repos/acme/site/commits":
            return httpx.Response(200, json=[])
        if request.method == "POST" and request.url.path == "/repos/acme/site/actions/runs/123/rerun":
            return httpx.Response(204)
        return httpx.Response(404, json={"message": "unexpected request"})

    previous = plugs_plane.transport
    plugs_plane.transport = httpx.MockTransport(handler)
    try:
        yield requests
    finally:
        plugs_plane.transport = previous


@pytest.fixture(autouse=True)
def isolated_m365_tokens(monkeypatch):
    monkeypatch.setattr(plugs_plane, "_m365_tokens", {})


def _call(name: str, args: dict) -> str:
    return asyncio.run(plugs_plane.call(
        "github", name, args, {"token": "test-token"},
        {"repo": "acme/site", "default_branch": "main"},
    ))


def _call_m365(name: str, args: dict) -> str:
    return asyncio.run(plugs_plane.call(
        "microsoft365", name, args, {"client_secret": "test-secret"},
        {"mode": "application", "tenant_id": "test-tenant", "client_id": "test-client"},
    ))


def _call_insforge(name: str, args: dict) -> str:
    return asyncio.run(plugs_plane.call(
        "insforge", name, args, {"api_key": "test-key"},
        {"url": "https://acme.insforge.app"},
    ))


def _call_vercel(name: str, args: dict) -> str:
    return asyncio.run(plugs_plane.call(
        "vercel", name, args, {"token": "test-token"},
        {"project": "site", "project_id": "prj_1", "team_id": "team_1"},
    ))


@pytest.mark.parametrize("number", [7.9, True, "#7", "abc", [7], "9" * 5000])
def test_write_tool_refuses_non_whole_numbers_without_calling_vendor(vendor_requests, number):
    with pytest.raises(plugs_plane.PlugToolError, match="number must be a whole number"):
        _call("merge_pull_request", {"number": number})
    assert vendor_requests == []


def test_write_tool_requires_its_number_without_calling_vendor(vendor_requests):
    with pytest.raises(plugs_plane.PlugToolError, match="number is required"):
        _call("merge_pull_request", {})
    assert vendor_requests == []


@pytest.mark.parametrize(("name", "key", "required"), (
    ("get_issue", "number", {}),
    ("get_issue_comments", "number", {}),
    ("get_pull_request", "number", {}),
    ("get_pull_request_files", "number", {}),
    ("get_pull_request_diff", "number", {}),
    ("update_issue", "number", {}),
    ("add_issue_comment", "number", {"body": "comment"}),
    ("update_pull_request", "number", {}),
    ("create_pull_request_review", "number", {"event": "COMMENT"}),
    ("merge_pull_request", "number", {}),
    ("get_workflow_run", "run_id", {}),
    ("rerun_workflow_run", "run_id", {}),
    ("cancel_workflow_run", "run_id", {}),
    ("get_job_logs", "job_id", {}),
))
@pytest.mark.parametrize("value", [-7, 0])
def test_id_arguments_must_be_positive_without_calling_vendor(vendor_requests, name, key, required, value):
    with pytest.raises(plugs_plane.PlugToolError, match=rf"{key} must be at least 1"):
        _call(name, {key: value, **required})
    assert vendor_requests == []


@pytest.mark.parametrize("number", [7, "7", 7.0, "+7", " 7 "])
def test_write_tool_accepts_whole_number_forms(vendor_requests, number):
    _call("merge_pull_request", {"number": number})
    assert vendor_requests[-1].url.path == "/repos/acme/site/pulls/7/merge"


def test_count_arguments_are_validated_defaulted_and_clamped(vendor_requests):
    with pytest.raises(plugs_plane.PlugToolError, match="per_page must be a whole number"):
        _call("list_commits", {"per_page": "ten"})
    assert vendor_requests == []

    for per_page, expected in (
        ("50", 50), (50, 50), (500, 100), (0, 30), ("0", 30), ("", 30), ("  ", 30), (None, 30),
    ):
        args = {} if per_page is None else {"per_page": per_page}
        _call("list_commits", args)
        assert vendor_requests[-1].url.params["per_page"] == str(expected)


@pytest.mark.parametrize(("plug", "name", "args", "key"), (
    ("github", "list_commits", {"per_page": -1}, "per_page"),
    ("github", "list_issues", {"per_page": -1}, "per_page"),
    ("github", "list_pull_requests", {"per_page": -1}, "per_page"),
    ("github", "list_workflow_runs", {"per_page": -1}, "per_page"),
    ("microsoft365", "find_people", {"query": "Ada", "top": -1}, "top"),
    ("microsoft365", "list_sites", {"top": -1}, "top"),
    ("microsoft365", "list_files", {"user": "ada@example.com", "top": -1}, "top"),
    ("microsoft365", "search_files", {"user": "ada@example.com", "query": "roadmap", "top": -1}, "top"),
    ("microsoft365", "list_mail", {"user": "ada@example.com", "top": -1}, "top"),
    ("microsoft365", "list_events", {
        "user": "ada@example.com", "start": "2026-11-01T00:00:00Z",
        "end": "2026-12-01T00:00:00Z", "top": -1,
    }, "top"),
    ("vercel", "list_deployments", {"limit": -1}, "limit"),
    ("vercel", "get_deployment_logs", {"id": "dpl_1", "limit": -1}, "limit"),
    ("insforge", "query_rows", {"table": "orders", "limit": -1}, "limit"),
))
def test_count_arguments_must_be_positive_without_calling_vendor(vendor_requests, plug, name, args, key):
    call = {
        "github": _call,
        "microsoft365": _call_m365,
        "vercel": _call_vercel,
        "insforge": _call_insforge,
    }[plug]
    with pytest.raises(plugs_plane.PlugToolError, match=rf"{key} must be at least 1"):
        call(name, args)
    assert vendor_requests == []


def test_zero_counts_still_send_their_defaults(vendor_requests):
    _call("list_commits", {"per_page": 0})
    assert vendor_requests[-1].url.path == "/repos/acme/site/commits"
    assert vendor_requests[-1].url.params["per_page"] == "30"

    _call_m365("find_people", {"query": "Ada", "top": 0})
    assert vendor_requests[-1].url.path == "/v1.0/users"
    assert vendor_requests[-1].url.params["$top"] == "10"

    _call_insforge("query_rows", {"table": "orders", "limit": 0})
    assert vendor_requests[-1].url.path == "/api/database/records/orders"
    assert vendor_requests[-1].url.params["limit"] == "100"


def test_non_github_count_is_validated_without_calling_vendor(vendor_requests):
    with pytest.raises(plugs_plane.PlugToolError, match="top must be a whole number"):
        asyncio.run(plugs_plane.call(
            "microsoft365", "find_people", {"query": "Ada", "top": "ten"}, {}, {},
        ))
    assert vendor_requests == []


@pytest.mark.parametrize("offset", [1.5, "abc", True, -3])
def test_query_rows_refuses_invalid_offset_without_calling_vendor(vendor_requests, offset):
    message = "offset must be at least 0" if offset == -3 else "offset must be a whole number"
    with pytest.raises(plugs_plane.PlugToolError, match=message):
        _call_insforge("query_rows", {"table": "orders", "offset": offset})
    assert vendor_requests == []


@pytest.mark.parametrize("offset", [5, "5"])
def test_query_rows_sends_positive_parsed_offset(vendor_requests, offset):
    _call_insforge("query_rows", {"table": "orders", "offset": offset})
    request = vendor_requests[-1]
    assert request.url.path == "/api/database/records/orders"
    assert request.url.params["offset"] == str(int(offset))


@pytest.mark.parametrize("offset", [0, "  "])
def test_query_rows_omits_zero_or_blank_offset(vendor_requests, offset):
    _call_insforge("query_rows", {"table": "orders", "offset": offset})
    request = vendor_requests[-1]
    assert request.url.path == "/api/database/records/orders"
    assert "offset" not in request.url.params


def test_read_file_refuses_max_chars_before_reading_the_file(vendor_requests):
    with pytest.raises(plugs_plane.PlugToolError, match="max_chars must be a whole number"):
        asyncio.run(plugs_plane.call(
            "microsoft365", "read_file", {"path": "notes.txt", "max_chars": "lots"}, {}, {},
        ))
    assert vendor_requests == []


def test_rerun_workflow_returns_normalized_run_id(vendor_requests):
    out = json.loads(_call("rerun_workflow_run", {"run_id": "123"}))
    assert out == {"rerun": True, "run_id": 123}
    assert vendor_requests[-1].url.path == "/repos/acme/site/actions/runs/123/rerun"
