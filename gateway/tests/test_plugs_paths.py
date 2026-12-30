"""A # or a ? in a file path, a branch or a search stays in the request's path. Unquoted it ended the path there, so a
commit to docs/C#.md was sent to docs/C. The vendors are httpx MockTransports, so nothing is called for real."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import plugs_plane  # noqa: E402

GH = ({"token": "ghs_x"}, {"repo": "acme/site"})
M365 = ({"client_secret": "s"}, {"tenant_id": "t", "client_id": "c", "mode": "application"})
SITE = "contoso.sharepoint.com:/sites/Eng"
CONTENTS, GIT = "/repos/acme/site/contents/", "/repos/acme/site/git/"


@pytest.fixture
def sent(monkeypatch):
    """Every request but the sign-in, as (method, the path as it goes on the wire, without its query)."""
    seen = []

    def handle(r: httpx.Request) -> httpx.Response:
        if r.url.host == "login.microsoftonline.com":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        seen.append((r.method, r.url.raw_path.decode().split("?", 1)[0]))
        return httpx.Response(200, json={"sha": "s1", "object": {"sha": "h1"}, "file": {"mimeType": "text/plain"}})
    monkeypatch.setattr(plugs_plane, "transport", httpx.MockTransport(handle))
    plugs_plane._m365_tokens.clear()
    return seen


def _call(plug, name, args, rec):
    return asyncio.run(plugs_plane.call(plug, name, args, rec[0], rec[1]))


@pytest.mark.parametrize("path, wire", [
    ("docs/C#.md", "docs/C%23.md"), ("docs/why?.md", "docs/why%3F.md"), ("docs/100%25.md", "docs/100%2525.md"),
    ("docs/a b.md", "docs/a%20b.md"), ("docs/plain.md", "docs/plain.md")])
def test_a_github_file_is_the_one_named(sent, path, wire):
    _call("github", "get_file_contents", {"path": path}, GH)
    _call("github", "create_or_update_file", {"path": path, "content": "x", "message": "m"}, GH)
    _call("github", "delete_file", {"path": path, "message": "m"}, GH)
    assert sent == [("GET", CONTENTS + wire), ("GET", CONTENTS + wire), ("PUT", CONTENTS + wire),
                    ("GET", CONTENTS + wire), ("DELETE", CONTENTS + wire)]


def test_a_github_branch_is_the_one_named(sent):
    _call("github", "push_files", {"branch": "fix/#12", "message": "m", "files": [{"path": "a", "content": "b"}]}, GH)
    assert sent[0] == ("GET", GIT + "ref/heads/fix/%2312") and sent[-1] == ("PATCH", GIT + "refs/heads/fix/%2312")
    sent.clear()
    _call("github", "create_branch", {"branch": "next", "from_branch": "fix/#12"}, GH)
    _call("github", "get_commit", {"sha": "fix/#12"}, GH)
    assert [p for _, p in sent] == [GIT + "ref/heads/fix/%2312", GIT + "refs", "/repos/acme/site/commits/fix/%2312"]


def test_a_microsoft_file_search_and_person_are_the_ones_named(sent):
    drive = f"/v1.0/sites/{SITE}/drive/root"
    _call("microsoft365", "read_file", {"site": SITE, "path": "Reports/Q3 #1.txt"}, M365)
    _call("microsoft365", "list_files", {"site": SITE, "path": "C#"}, M365)
    _call("microsoft365", "search_files", {"site": SITE, "query": "C#/F# or what's new?"}, M365)
    # a guest's sign-in address holds #EXT#
    _call("microsoft365", "list_mail", {"user": "bob_example.com#EXT#@contoso.onmicrosoft.com"}, M365)
    assert [p for _, p in sent] == [
        f"{drive}:/Reports/Q3%20%231.txt", f"{drive}:/Reports/Q3%20%231.txt:/content", f"{drive}:/C%23:/children",
        f"{drive}/search(q='C%23%2FF%23%20or%20what%27%27s%20new%3F')",
        "/v1.0/users/bob_example.com%23EXT%23%40contoso.onmicrosoft.com/mailFolders/inbox/messages"]
