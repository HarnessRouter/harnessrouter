"""A plug hands the agent the whole of what a vendor answered. Where the vendor itself pages (GitHub, Microsoft,
Vercel, InsForge), the answer says there is more and how to read on, never a page taken for the whole. The vendors
are httpx MockTransports, so nothing is called for real."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import plugs_plane  # noqa: E402

GH = ({"token": "ghs_x"}, {"repo": "acme/site"})
VC = ({"token": "vc_x"}, {"project_id": "prj_1"})
INF = ({"api_key": "ik_x"}, {"url": "https://backend.example"})
TENANT = "11111111-2222-3333-4444-555555555555"
CLIENT = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
M365 = ({"client_secret": "s", plugs_plane.m365_person_field("member.ada"): "rt-ada"},
        {"tenant_id": TENANT, "client_id": CLIENT, "mode": "delegated", "member": "member.ada"})


def _vendor(monkeypatch, handle):
    seen = []

    def h(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        if r.url.host == "login.microsoftonline.com":
            return httpx.Response(200, json={"access_token": "tok-ada", "expires_in": 3600})
        return handle(r)
    monkeypatch.setattr(plugs_plane, "transport", httpx.MockTransport(h))
    plugs_plane._m365_tokens.clear()
    return seen


def _call(plug, name, args, rec):
    return asyncio.run(plugs_plane.call(plug, name, args, rec[0], rec[1]))


def test_a_long_tool_result_comes_back_whole(monkeypatch):
    body = "x" * 300_000                                                            # past the old 200,000
    _vendor(monkeypatch, lambda r: httpx.Response(200, text=body))
    assert _call("github", "get_pull_request_diff", {"number": 1}, GH) == body


def test_a_github_list_says_when_github_has_more_and_reads_on_by_page(monkeypatch):
    def handle(r):
        page = int(r.url.params.get("page", "1"))
        link = '<https://api.github.com/x?page=2>; rel="next"' if page == 1 else ""
        return httpx.Response(200, json=[{"name": f"b{page}-{i}", "commit": {"sha": "s"}} for i in range(100)],
                              headers={"link": link} if link else {})
    seen = _vendor(monkeypatch, handle)
    first = json.loads(_call("github", "list_branches", {}, GH))
    assert first["notice"] == "GitHub has more: this is page 1, at most 100 a page. Read on with page=2."
    assert len(first["items"]) == 100 and seen[-1].url.params["per_page"] == "100"
    last = json.loads(_call("github", "list_branches", {"page": 2}, GH))
    assert isinstance(last, list) and last[0]["name"] == "b2-0"                       # no more: the list itself
    monkeypatch.setattr(plugs_plane, "transport", httpx.MockTransport(lambda r: httpx.Response(
        200, json={"total_count": 450, "items": [{"path": f"p{i}"} for i in range(100)]},
        headers={"link": '<https://api.github.com/x?page=2>; rel="next"'})))
    out = json.loads(_call("github", "search_code", {"query": "TODO"}, GH))
    assert out["total"] == 450 and len(out["items"]) == 100 and "Read on with page=2" in out["notice"]


def test_a_workflow_run_with_many_jobs_shows_them_all_or_says_there_are_more(monkeypatch):
    total = 40

    def handle(r):
        if not r.url.path.endswith("/jobs"):
            return httpx.Response(200, json={"id": 9, "status": "completed", "conclusion": "failure"})
        size, page = int(r.url.params.get("per_page", "30")), int(r.url.params.get("page", "1"))     # 30: GitHub's default
        rows = [{"id": i, "name": f"job{i}", "conclusion": "failure" if i == total else "success"}
                for i in range(1, total + 1)][(page - 1) * size:page * size]
        link = {"link": '<https://api.github.com/x?page=2>; rel="next"'} if page * size < total else {}
        return httpx.Response(200, json={"total_count": total, "jobs": rows}, headers=link)
    _vendor(monkeypatch, handle)
    out = json.loads(_call("github", "get_workflow_run", {"run_id": 9}, GH))
    assert len(out["jobs"]) == 40 and out["jobs"][-1]["conclusion"] == "failure" and "notice" not in out
    total = 140
    first = json.loads(_call("github", "get_workflow_run", {"run_id": 9}, GH))
    assert list(first)[0] == "notice" and "Read on with page=2" in first["notice"] and len(first["jobs"]) == 100
    rest = json.loads(_call("github", "get_workflow_run", {"run_id": 9, "page": 2}, GH))
    assert len(rest["jobs"]) == 40 and rest["jobs"][-1]["name"] == "job140" and "notice" not in rest


def test_a_commit_with_many_files_says_there_are_more_and_reads_on(monkeypatch):
    def handle(r):
        page = int(r.url.params.get("page", "1"))                                       # GitHub: 300 files at a time
        names = [f"f{i}" for i in range(1, 451)][(page - 1) * 300:page * 300]
        return httpx.Response(200, json={"sha": "abc", "commit": {"message": "m"}, "stats": {"total": 450},
                                         "files": [{"filename": n, "status": "modified"} for n in names]},
                              headers={"link": '<https://api.github.com/x?page=2>; rel="next"'} if page == 1 else {})
    _vendor(monkeypatch, handle)
    first = json.loads(_call("github", "get_commit", {"sha": "abc"}, GH))
    assert len(first["files"]) == 300 and list(first)[0] == "notice" and "Read on with page=2" in first["notice"]
    rest = json.loads(_call("github", "get_commit", {"sha": "abc", "page": 2}, GH))
    assert [rest["files"][0]["filename"], rest["files"][-1]["filename"]] == ["f301", "f450"] and "notice" not in rest


def test_a_github_job_log_and_refusal_come_back_whole(monkeypatch):
    log = "".join(f"step {i}: " + "o" * 100 + "\n" for i in range(2_000))               # past the old 60,000
    _vendor(monkeypatch, lambda r: httpx.Response(200, text=log))
    assert _call("github", "get_job_logs", {"job_id": 7}, GH) == log
    said = "Validation Failed: " + "detail " * 200
    _vendor(monkeypatch, lambda r: httpx.Response(422, json={"message": said}))
    with pytest.raises(plugs_plane.PlugToolError) as e:
        _call("github", "get_repo", {}, GH)
    assert str(e.value) == f"GitHub answered 422: {said}"
    many = {"repos": [f"acme/r{i}" for i in range(30)]}
    with pytest.raises(plugs_plane.PlugToolError) as e:
        plugs_plane._repo(many)
    assert "acme/r29" in str(e.value)                                                   # every repository named


def test_microsoft_saying_it_has_more_is_said_and_a_message_and_a_file_are_whole(monkeypatch):
    _vendor(monkeypatch, lambda r: httpx.Response(200, json={
        "value": [{"id": f"m{i}", "subject": "s"} for i in range(20)],
        "@odata.nextLink": "https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages?$skip=20"}))
    out = json.loads(_call("microsoft365", "list_mail", {"top": 20}, M365))
    assert list(out)[0] == "notice" and "Microsoft has more than these 20" in out["notice"] and len(out["messages"]) == 20
    big = "b" * 200_000                                                             # past the old 60,000
    _vendor(monkeypatch, lambda r: httpx.Response(200, json={"id": "m1", "subject": "s", "body": {"content": big}}))
    assert json.loads(_call("microsoft365", "read_mail", {"id": "m1"}, M365))["body"] == big

    def files(r):
        if r.url.path.endswith(":/content"):
            return httpx.Response(200, content=big.encode())
        return httpx.Response(200, json={"name": "notes.md", "file": {"mimeType": "text/markdown"}})
    seen = _vendor(monkeypatch, files)
    out = json.loads(_call("microsoft365", "read_file", {"path": "notes.md"}, M365))
    assert out["content"] == big and "truncated" not in out                            # no max_chars: all of it
    _call("microsoft365", "list_files", {"top": 900}, M365)
    assert seen[-1].url.params["$top"] == "900"                                         # Microsoft's own most applies


def test_vercel_reads_every_log_line_and_says_when_it_has_more_deployments(monkeypatch):
    seen = _vendor(monkeypatch, lambda r: httpx.Response(200, json={"id": "dpl_1", "projectId": "prj_1"} if "/v13/" in r.url.path else [
        {"type": "stdout", "payload": {"text": f"l{i}"}} for i in range(3_000)]))
    out = _call("vercel", "get_deployment_logs", {"id": "dpl_1"}, VC)
    assert seen[-1].url.params["limit"] == "-1" and len(out.splitlines()) == 3_000     # Vercel's own "all of them"
    _vendor(monkeypatch, lambda r: httpx.Response(200, json={
        "deployments": [{"uid": f"d{i}"} for i in range(20)], "pagination": {"next": 1700000000000}}))
    out = json.loads(_call("vercel", "list_deployments", {}, VC))
    assert out["notice"] == "Vercel has more than these 20. Read on with until=1700000000000." and len(out["deployments"]) == 20


def test_insforge_reads_as_many_rows_as_asked_and_says_when_there_may_be_more(monkeypatch):
    seen = _vendor(monkeypatch, lambda r: httpx.Response(200, json=[{"id": i} for i in range(int(r.url.params["limit"]))]))
    out = json.loads(_call("insforge", "query_rows", {"table": "t", "limit": 5_000}, INF))
    assert seen[-1].url.params["limit"] == "5000" and len(out["rows"]) == 5_000
    assert out["notice"] == "5,000 rows, the limit asked; there may be more. Read on with offset=5000."
    said = "relation does not exist: " + "detail " * 200
    _vendor(monkeypatch, lambda r: httpx.Response(400, text=said))
    with pytest.raises(plugs_plane.PlugToolError) as e:
        _call("insforge", "list_tables", {}, INF)
    assert str(e.value) == f"InsForge answered 400: {said}"
