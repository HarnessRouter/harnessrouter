"""A harness skill may name a git `source` instead of carrying files (#23, #861). The gateway keeps
only a public http(s) address without credentials, classifies it as an environment import is
classified before the runner clones anything, and stores what the fetch returned as the skill's files
with the commit as provenance. A save that carries files fetches nothing."""
import asyncio
import os
import sys

import pytest
from fastapi import HTTPException

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app  # noqa: E402


def _status(exc):
    return getattr(exc, "status_code", None)


@pytest.mark.parametrize("source", [
    "https://github.com/a/b",                       # not an object
    {},                                             # no url
    {"url": "git@github.com:a/b.git"},              # not http(s)
    {"url": "file:///etc/passwd"},
    {"url": "https://user:token@github.com/a/b"},   # a credential would come back on every read
    {"url": "https://token@github.com/a/b"},
    {"url": "https://github.com/a/b", "ref": 7},    # ref must be text
])
def test_a_source_that_cannot_be_kept_is_refused(source):
    with pytest.raises(HTTPException) as e:
        app._skill_source_clean(source, "tone")
    assert _status(e.value) == 400


def test_a_source_keeps_its_url_ref_path_and_commit_trimmed():
    got = app._skill_source_clean({"url": " https://github.com/a/b ", "ref": " main ", "path": "skills/tone",
                                   "commit": "abc", "extra": "dropped"}, "tone")
    assert got == {"url": "https://github.com/a/b", "ref": "main", "path": "skills/tone", "commit": "abc"}


def test_on_a_shared_deployment_a_private_address_is_refused_before_the_runner_clones(monkeypatch):
    """The rule an environment import follows (_git_url_refused): a shared deployment refuses a
    private, local or metadata address, and the runner is never asked."""
    async def no_runner(*a, **k):
        raise AssertionError("the runner was asked to clone a refused address")
    monkeypatch.setattr(app, "_pool_is_local", lambda: False)
    monkeypatch.setattr(app, "_env_runner", no_runner)
    for url in ("http://127.0.0.1/repo.git", "http://169.254.169.254/latest", "http://10.0.0.5/r.git"):
        with pytest.raises(HTTPException) as e:
            asyncio.run(app._skill_source_fetch({"url": url}, "tone"))
        assert _status(e.value) == 422, url


def test_on_a_self_hosted_box_its_own_network_is_the_operators(monkeypatch):
    """Self-hosted, the operator's private network is allowed with no pin, as for an environment."""
    seen = {}

    class R:
        status_code = 200

        @staticmethod
        def json():
            return {"commit": "c0ffee", "files": []}

    async def runner(method, path, *a, **k):
        seen["path"], seen["params"] = path, k.get("params")
        return R()
    monkeypatch.setattr(app, "_pool_is_local", lambda: True)
    monkeypatch.setattr(app, "_env_runner", runner)
    got = asyncio.run(app._skill_source_fetch({"url": "http://10.0.0.5/r.git", "ref": "v1"}, "tone"))
    assert got["commit"] == "c0ffee" and seen["path"] == "/skills/fetch"
    assert seen["params"]["url"] == "http://10.0.0.5/r.git" and seen["params"]["ref"] == "v1"
    assert seen["params"]["git_pin"] == ""


def test_a_source_only_save_stores_the_fetched_files_and_the_commit(monkeypatch):
    calls = []

    async def fake_fetch(source, name):
        calls.append(source)
        return {"commit": "c0ffee", "files": [{"path": "SKILL.md", "content": "---\nname: tone\ndescription: d\n---\n"}]}
    monkeypatch.setattr(app, "_skill_source_fetch", fake_fetch)
    out = asyncio.run(app._skills_prepare([{"name": "tone", "source": {"url": "https://github.com/a/b", "path": "tone"}}]))
    assert calls == [{"url": "https://github.com/a/b", "path": "tone"}]
    assert out[0]["files"][0]["path"] == "SKILL.md"
    assert out[0]["source"] == {"url": "https://github.com/a/b", "path": "tone", "commit": "c0ffee"}


def test_a_save_that_carries_files_fetches_nothing(monkeypatch):
    async def no_fetch(*a, **k):
        raise AssertionError("fetched although the save carried files")
    monkeypatch.setattr(app, "_skill_source_fetch", no_fetch)
    files = [{"path": "SKILL.md", "content": "---\nname: tone\ndescription: d\n---\n"}]
    out = asyncio.run(app._skills_prepare([{"name": "tone", "files": files,
                                            "source": {"url": "https://github.com/a/b", "commit": "c0ffee"}}]))
    assert out[0]["files"] == files and out[0]["source"]["commit"] == "c0ffee"


def test_a_skill_with_no_payload_and_no_source_is_still_refused():
    with pytest.raises(HTTPException) as e:
        asyncio.run(app._skills_prepare([{"name": "tone"}]))
    assert _status(e.value) == 400
