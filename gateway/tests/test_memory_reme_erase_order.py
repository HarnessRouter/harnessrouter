"""An erase on ReMe takes a record's history and conversation first and the record last, so a step that fails leaves the
record and asking again ends it. A file that isn't there is nothing to delete; a delete that failed is an error."""
from __future__ import annotations

import asyncio
import json
import os
import sys

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import memory_plane as mp  # noqa: E402
import memory_reme as reme  # noqa: E402

MID, RID = "hmem_" + "a" * 32, "hrec_" + "1" * 32
REC, HIST, TALK = f"digest/{MID}/notes/{RID}.md", f"digest/{MID}/.history/{RID}.json", f"session/dialog/{MID}_{RID}.jsonl"
OTHER = f"digest/{MID}/notes/hrec_{'2' * 32}.md"


class Files:
    """ReMe 0.4.2.2's delete (reme/steps/file_io/delete.py): 200 either way; a missing file is success false with
    metadata.error "not found", a delete that raised is success false without it. A list that failed says why in its
    answer. `fail` names a path that fails once."""

    def __init__(self, *paths: str):
        self.paths, self.fail, self.how, self.asked = set(paths), None, "said", []
        self.unlisted = ""

    def __call__(self, req: httpx.Request) -> httpx.Response:
        route, body = req.url.path.strip("/"), json.loads(req.content)
        path = body["path"]
        if route == "list" and self.unlisted:
            return httpx.Response(200, json={"success": False, "answer": self.unlisted, "metadata": {}})
        if route == "list":
            items = sorted(p for p in self.paths if p.startswith(path + "/") and p.endswith(".md"))
            return httpx.Response(200, json={"success": True, "metadata": {"items": items[: body["limit"]]}})
        assert route == "delete"
        self.asked.append(path)
        if path == self.fail:
            self.fail = None
            if self.how == "http":
                return httpx.Response(500, json={})
            return httpx.Response(200, json={"success": False, "answer": "PermissionError", "metadata": {}})
        if path not in self.paths:
            return httpx.Response(200, json={"success": False, "answer": "Error: not found", "metadata": {"path": path, "error": "not found"}})
        self.paths.discard(path)
        return httpx.Response(200, json={"success": True, "metadata": {"path": path, "deleted": True}})


@pytest.fixture
def on(monkeypatch):
    def use(*paths: str):
        f = Files(*paths)
        monkeypatch.setattr(reme, "transport", httpx.MockTransport(f))
        return f, reme.ReMe("http://reme.test", "k")
    return use


def erase(p, *rids) -> dict:
    return asyncio.run(p.erase(MID, list(rids)))


@pytest.mark.parametrize("how", ["said", "http"])
@pytest.mark.parametrize("fails", [HIST, TALK, REC])
def test_a_failed_step_leaves_the_record_and_a_retry_ends_it(on, fails, how):
    f, p = on(REC, HIST, TALK, OTHER)
    f.fail, f.how = fails, how
    with pytest.raises(mp.MemoryError):
        erase(p, RID)
    assert REC in f.paths
    assert erase(p, RID) == {"erased": [RID], "unreachable": []} and f.paths == {OTHER}


def test_a_record_with_no_history_and_no_conversation_is_erased(on):
    f, p = on(REC, OTHER)
    assert erase(p, RID)["erased"] == [RID] and f.paths == {OTHER}


def test_what_an_earlier_erase_left_goes_though_its_record_is_gone(on):
    f, p = on(HIST, TALK, OTHER)
    assert erase(p, RID)["erased"] == [RID] and f.paths == {OTHER}
    assert erase(p, RID)["erased"] == []


def test_a_list_that_failed_touches_nothing_and_a_missing_folder_is_an_empty_one(on):
    f, p = on(REC, HIST, TALK)
    f.unlisted = "PermissionError"
    with pytest.raises(mp.MemoryError):
        erase(p, RID)
    assert f.asked == [] and len(f.paths) == 3
    f, p = on(TALK)
    f.unlisted = f"Error: directory /data/digest/{MID} does not exist"
    assert erase(p, RID)["erased"] == [RID] and f.paths == set()


def test_a_name_that_is_no_record_id_deletes_nothing(on):
    f, p = on(REC, HIST, TALK, OTHER)
    assert erase(p, "../" + RID, "", "hrec_x")["erased"] == [] and f.asked == [] and len(f.paths) == 4


def test_a_record_past_a_cut_list_is_refused_with_nothing_touched(on, monkeypatch):
    monkeypatch.setattr(reme, "LISTED_MOST", 1)
    first = f"digest/{MID}/a/hrec_{'0' * 32}.md"
    f, p = on(first, REC, HIST, TALK)
    with pytest.raises(mp.MemoryError) as e:
        erase(p, "hrec_" + "0" * 32, RID)
    assert e.value.status == 422 and f.asked == [] and len(f.paths) == 4
    assert erase(p, "hrec_" + "0" * 32)["erased"] == ["hrec_" + "0" * 32], "one the list does name is erased"
