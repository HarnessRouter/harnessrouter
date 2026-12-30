"""Paths are checked before use: a "." or ".." part in an argument is refused before anything is sent, by the tool and again
by the client every plug shares. The vendors are httpx MockTransports, so nothing is called for real."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import plugs_plane  # noqa: E402

GH = ({"token": "ghs_x"}, {"repo": "acme/site"})
VC = ({"token": "vc_x"}, {"project_id": "prj_1"})
INF = ({"api_key": "ik_x"}, {"url": "https://acme.insforge.app"})
M365 = ({}, {"_identity": "member.ada", "_org": "org.acme"})
UP = ["../../../other/two/contents/a", "docs/../../../../other/two", "..", "%2e%2e/%2E%2E/x", "%252e%252e/x", "a\\..\\..\\b"]


@pytest.fixture
def sent(monkeypatch):
    seen = []

    def handle(r: httpx.Request) -> httpx.Response:
        path = r.url.raw_path.decode().split("?", 1)[0]
        seen.append((r.method, path))
        if path.startswith("/v13/deployments/"):
            did = path.rsplit("/", 1)[1]
            return httpx.Response(200, json={"id": did, "name": "site", "readyState": "READY",
                                             "projectId": "prj_2" if did == "dpl_other" else "prj_1"})
        return httpx.Response(200, json={"sha": "s1", "object": {"sha": "h1"}, "file": {"mimeType": "text/plain"}, "id": "x"})
    monkeypatch.setattr(plugs_plane, "transport", httpx.MockTransport(handle))

    async def token(*_a, **_k):
        return "tok"
    monkeypatch.setattr(plugs_plane, "_m365_token", token)
    return seen


def _call(plug, name, args, rec):
    return asyncio.run(plugs_plane.call(plug, name, args, rec[0], rec[1]))


FILE = [{"path": "a", "content": "b"}]
TOOLS = [
    ("github", "get_file_contents", GH, lambda v: {"path": v}),
    ("github", "create_or_update_file", GH, lambda v: {"path": v, "content": "x", "message": "m", "sha": "s"}),
    ("github", "delete_file", GH, lambda v: {"path": v, "message": "m", "sha": "s"}),
    ("github", "get_commit", GH, lambda v: {"sha": v}),
    ("github", "push_files", GH, lambda v: {"branch": v, "message": "m", "files": FILE}),
    ("github", "push_files", GH, lambda v: {"branch": "b", "message": "m", "files": [*FILE, {"path": v, "content": "b"}]}),
    ("github", "create_branch", GH, lambda v: {"branch": "n", "from_branch": v}),
    ("github", "list_workflow_runs", GH, lambda v: {"workflow_id": v}),
    ("github", "run_workflow", GH, lambda v: {"workflow_id": v, "ref": "main"}),
    ("vercel", "get_deployment", VC, lambda v: {"id": v}),
    ("vercel", "get_deployment_logs", VC, lambda v: {"id": v}),
    ("vercel", "cancel_deployment", VC, lambda v: {"id": v}),
    ("insforge", "describe_table", INF, lambda v: {"table": v}),
    ("microsoft365", "read_file", M365, lambda v: {"path": v}),
    ("microsoft365", "list_files", M365, lambda v: {"path": v}),
    ("microsoft365", "list_mail", M365, lambda v: {"folder": v}),
    ("microsoft365", "read_mail", M365, lambda v: {"id": v}),
    ("microsoft365", "list_files", M365, lambda v: {"site": "contoso.sharepoint.com:/sites/" + v}),
]


@pytest.mark.parametrize("value", UP)
@pytest.mark.parametrize("plug, name, rec, args", TOOLS, ids=[f"{t[1]}-{i}" for i, t in enumerate(TOOLS)])
def test_a_part_that_goes_up_is_refused_and_nothing_is_sent(sent, plug, name, rec, args, value):
    with pytest.raises(plugs_plane.PlugToolError):
        _call(plug, name, args(value), rec)
    assert sent == []


def test_a_person_is_one_name(sent):
    with pytest.raises(plugs_plane.PlugToolError):
        _call("microsoft365", "list_mail", {"user": ".."}, M365)
    assert sent == []


@pytest.mark.parametrize("path", ["/repos/acme/site/../../other/two", "/repos/a/%2e%2e/b", "/repos/a/%252E%252e/b", "/repos/./a"])
def test_the_shared_client_refuses_what_a_tool_let_through(sent, path):
    async def go():
        async with plugs_plane.client() as c:
            await plugs_plane._gh(c, {"token": "t"}, "GET", path)
    with pytest.raises(plugs_plane.PlugToolError):
        asyncio.run(go())
    assert sent == []


def test_a_file_download_is_checked_too(sent):
    async def go():
        async with plugs_plane.client() as c:
            await plugs_plane._graph(c, {}, {}, "GET", "/me/../users/x", raw=True)
    with pytest.raises(plugs_plane.PlugToolError):
        asyncio.run(go())
    assert sent == []


def test_dots_that_are_part_of_a_name_and_a_leading_dot_slash_still_work(sent):
    base = "/repos/acme/site/contents/"
    for path, wire in (("a..b.md", "a..b.md"), (".github/ci.yml", ".github/ci.yml"), ("docs/...", "docs/..."),
                       ("./docs/a.md", "docs/a.md"), (".", ""), ("", "")):
        sent.clear()
        _call("github", "get_file_contents", {"path": path}, GH)
        assert sent == [("GET", base + wire)]
    sent.clear()
    _call("microsoft365", "list_files", {"path": "./Reports/v1..v2"}, M365)
    assert sent == [("GET", "/v1.0/me/drive/root:/Reports/v1..v2:/children")]


def test_a_query_may_hold_dots(sent):
    _call("insforge", "request", {"method": "GET", "path": "/api/storage/list?prefix=../a"}, INF)
    assert len(sent) == 1


def test_a_deployment_of_another_project_is_not_read_or_cancelled(sent):
    for name in ("get_deployment", "get_deployment_logs", "cancel_deployment"):
        sent.clear()
        with pytest.raises(plugs_plane.PlugToolError, match="not in this plug's project"):
            _call("vercel", name, {"id": "dpl_other"}, VC)
        assert sent == [("GET", "/v13/deployments/dpl_other")]
    sent.clear()
    _call("vercel", "cancel_deployment", {"id": "dpl_1"}, VC)
    assert sent == [("GET", "/v13/deployments/dpl_1"), ("PATCH", "/v12/deployments/dpl_1/cancel")]


def test_a_plug_that_knows_its_project_by_name_only_goes_by_the_name(sent):
    _call("vercel", "get_deployment", {"id": "dpl_1"}, ({"token": "t"}, {"project": "site"}))
    with pytest.raises(plugs_plane.PlugToolError):
        _call("vercel", "get_deployment", {"id": "dpl_1"}, ({"token": "t"}, {"project": "shop"}))


def test_another_projects_deployment_named_like_ours_is_refused(monkeypatch):
    monkeypatch.setattr(plugs_plane, "transport", httpx.MockTransport(lambda r: httpx.Response(200, json={
        "id": "dpl_9", "name": "site", "projectId": "prj_2", "project": {"id": "prj_2", "name": "shop"}})))
    with pytest.raises(plugs_plane.PlugToolError, match="not in this plug's project"):
        _call("vercel", "get_deployment", {"id": "dpl_9"}, ({"token": "t"}, {"project": "site"}))
    assert _call("vercel", "get_deployment", {"id": "dpl_9"}, ({"token": "t"}, {"project": "shop"}))
