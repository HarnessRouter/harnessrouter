"""ReMe answers 200 with `success` false for work it did not do. Every such answer is an error, its reason reaches the log
without a word of a record, and a change refused half way keeps each version once."""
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

MID = "hmem_" + "a" * 32
ME = {"kind": "member", "id": "m1"}
SECRET = "Zephyrine keeps the red ledger"
REFUSED = f"Error: save failed: [Errno 1] Operation not permitted: '/data/digest/{SECRET}.md'"


def front_of(raw: str) -> dict:
    return {k: json.loads(v) for k, v in (x.split(": ", 1) for x in raw.split("---\n", 1)[1].split("\n---", 1)[0].splitlines())}


class Server:
    """ReMe 0.4.2.2's file routes over a dict. `refuse` is {(route, a part of the path): answers}, each used once."""

    def __init__(self):
        self.files, self.refuse, self.calls = {}, {}, []

    def __call__(self, req):
        route, b = req.url.path.strip("/"), json.loads(req.content)
        path = b.get("path") or b.get("src_path") or ""
        self.calls.append((route, path))
        for (r, part), answers in self.refuse.items():
            if r == route and part in path and answers:
                return httpx.Response(200, json=answers.pop(0))
        return httpx.Response(200, json=getattr(self, "do_" + route)(b))

    def do_save(self, b):
        self.files[b["path"]] = b["content"]
        return {"success": True, "answer": "Saved", "metadata": {}}

    def do_load(self, b):
        if b["path"] not in self.files:
            return {"success": False, "answer": "Error: file does not exist", "metadata": {"path": b["path"]}}
        return {"success": True, "answer": self.files[b["path"]], "metadata": {"encoding": "utf-8", "mtime": "2026-11-24T01:00:00"}}

    def do_stat(self, b):
        if b["path"] not in self.files:
            return {"success": False, "answer": "stat: not found", "metadata": {"path": b["path"], "exists": False}}
        return {"success": True, "metadata": {"exists": True, "mtime": "2026-11-24T01:00:00", "frontmatter": front_of(self.files[b["path"]])}}

    def do_list(self, b):
        ext = tuple("." + e for e in b.get("extensions") or [])
        return {"success": True, "metadata": {"items": sorted(p for p in self.files if p.startswith(b["path"] + "/") and p.endswith(ext))}}

    def do_delete(self, b):
        gone = [k for k in self.files if k == b["path"] or k.startswith(b["path"] + "/")]
        for k in gone:
            self.files.pop(k)
        return {"success": True, "metadata": {}} if gone else {"success": False, "answer": "Error: not found", "metadata": {"error": "not found"}}

    def do_search(self, b):
        return {"success": True, "metadata": {"results": [{"path": p, "scores": {"score": 1.0, "vector": 1.0}} for p in sorted(self.files) if p.endswith(".md")]}}

    def do_move(self, b):
        if b["dst_path"] in self.files and not b.get("overwrite"):
            return {"success": False, "answer": "Error: destination exists", "metadata": {"error": "destination exists; pass overwrite=True"}}
        self.files[b["dst_path"]] = self.files.pop(b["src_path"])
        return {"success": True, "metadata": {"src_removed": True}}

    def do_frontmatter_update(self, b):
        front = {**front_of(self.files[b["path"]]), **b["metadata"]}
        self.files[b["path"]] = reme.ReMe._text(front, reme.ReMe._body(self.files[b["path"]]))
        return {"success": True, "metadata": {}}

    def do_auto_memory(self, b):
        self.files["daily/note.md"] = "---\nname: \"n\"\n---\n\na note\n"
        return {"success": True, "metadata": {"path": "daily/note.md"}}


def no(answer=REFUSED, **meta):
    return {"success": False, "answer": answer, "metadata": meta}


@pytest.fixture
def on(monkeypatch):
    s = Server()
    monkeypatch.setattr(reme, "transport", httpx.MockTransport(s))
    return s, reme.ReMe("http://reme.test", "k")


def run(c):
    return asyncio.run(c)


def text(t):
    return [{"type": "text", "text": t}]


def made(p, words="the old words", **attrs):
    return run(p.remember(MID, {"type": "fact", "title": "t", "content": text(words), "attributes": attrs}, ME))["id"]


def said(r):
    return mp.text_of(r["content"])


def refused(c, told):
    with pytest.raises(mp.MemoryError) as e:
        run(c)
    assert (e.value.status, e.value.code, e.value.message) == (503, "memory_unavailable", told)


def test_a_refused_change_says_so_and_a_retry_keeps_one_old_version(on, capsys):
    s, p = on
    rid = made(p)
    s.refuse[("save", f"/{rid}.md")] = [no(), no()]
    for _ in range(2):
        refused(p.revise(MID, rid, {"content": text("new words")}, ME), reme.NOT_CHANGED)
        assert said(run(p.get(MID, rid))) == "the old words"
        assert [v["version"] for v in run(p.history(MID, rid))] == [1]        # the version that still stands, not twice
    out = capsys.readouterr().out
    assert out.count("[memories] reme did not do a save: save failed, EPERM") == 2 and SECRET not in out and "/data" not in out
    run(p.revise(MID, rid, {"content": text("new words")}, ME))
    h = run(p.history(MID, rid))
    assert [(v["version"], said(v), v["status"]) for v in h] == [(1, "the old words", "superseded"), (2, "new words", "active")]
    assert [c for c in s.calls if c[0] == "save" and "/.history/" in c[1]] == [("save", f"digest/{MID}/.history/{rid}.json")]
    run(p.revise(MID, rid, {"content": text("third")}, ME))
    assert [said(v) for v in run(p.history(MID, rid))] == ["the old words", "new words", "third"]


def test_a_history_that_is_not_written_stops_the_change(on):
    s, p = on
    rid = made(p)
    s.refuse[("save", "/.history/")] = [no()]
    refused(p.revise(MID, rid, {"content": text("new words")}, ME), reme.NOT_CHANGED)
    assert said(run(p.get(MID, rid))) == "the old words" and not [k for k in s.files if "/.history/" in k]


@pytest.mark.parametrize("bad", ["refused", "not json", "not a list", "not versions"])
def test_a_history_that_cannot_be_read_is_never_written_over(on, bad):
    s, p = on
    rid = made(p)
    run(p.revise(MID, rid, {"content": text("two")}, ME))
    at = f"digest/{MID}/.history/{rid}.json"
    if bad == "refused":
        s.refuse[("load", "/.history/")] = [no("Error: load failed: x"), no("Error: load failed: x")]
    else:
        s.files[at] = {"not json": "[{", "not a list": "{}", "not versions": "[1]"}[bad]
    before = s.files[at]
    refused(p.revise(MID, rid, {"content": text("three")}, ME), reme.NOT_CHANGED)
    with pytest.raises(mp.MemoryError):
        run(p.history(MID, rid))
    assert s.files[at] == before and said(run(p.get(MID, rid))) == "two"


@pytest.mark.parametrize("route", ["load", "stat"])
def test_a_record_that_cannot_be_read_is_not_changed_into_its_error(on, route):
    s, p = on
    rid = made(p)
    before = dict(s.files)
    s.refuse[(route, f"/{rid}.md")] = [no("Error: load failed: x")]
    refused(p.revise(MID, rid, {"title": "new title"}, ME), reme.NOT_CHANGED)
    assert s.files == before


def test_a_refused_forget_is_never_said_done(on, capsys):
    s, p = on
    rid = made(p)
    s.refuse[("frontmatter_update", rid)] = [no(f"PermissionError: [Errno 13] Permission denied: '{SECRET}'")]
    refused(p.forget(MID, rid, ME), reme.NOT_FORGOTTEN)
    out = capsys.readouterr().out
    assert "reme did not do a frontmatter_update: PermissionError, EACCES" in out and SECRET not in out
    assert run(p.get(MID, rid))["status"] == "active"
    assert run(p.forget(MID, rid, ME))["status"] == "forgotten"


@pytest.mark.parametrize("route", ["load", "stat"])
def test_a_record_that_cannot_be_read_is_not_forgotten(on, route):
    s, p = on
    rid = made(p)
    before = dict(s.files)
    s.refuse[(route, f"/{rid}.md")] = [no("Error: load failed: x")]
    refused(p.forget(MID, rid, ME), reme.NOT_FORGOTTEN)
    assert s.files == before


def test_a_refused_move_and_one_that_left_the_old_file(on, monkeypatch):
    s, p = on
    monkeypatch.setattr(reme, "_folder", lambda a: str(a.get("place") or ""))
    rid = made(p, place="one")
    patch = {"content": text("new words"), "attributes": {"place": "two"}}
    s.refuse[("move", rid)] = [no("Error: retarget raised: x", error="retarget raised: x")]
    refused(p.revise(MID, rid, patch, ME), reme.NOT_CHANGED)
    assert said(run(p.get(MID, rid))) == "the old words"
    old, new = f"digest/{MID}/one/{rid}.md", f"digest/{MID}/two/{rid}.md"
    s.files[new] = s.files[old]                                               # the copy such a move leaves behind
    s.refuse[("move", rid)] = [{"success": True, "metadata": {"src_removed": False}}]
    run(p.revise(MID, rid, patch, ME))
    assert [k for k in s.files if k.endswith(f"/{rid}.md")] == [new] and "new words" in s.files[new]


def test_an_earlier_tries_copy_is_moved_over(on, monkeypatch):
    s, p = on
    monkeypatch.setattr(reme, "_folder", lambda a: str(a.get("place") or ""))
    rid = made(p, place="one")
    s.files[f"digest/{MID}/two/{rid}.md"] = s.files[f"digest/{MID}/one/{rid}.md"]
    monkeypatch.setattr(p, "_path_of", lambda *a: asyncio.sleep(0, f"digest/{MID}/one/{rid}.md"))
    run(p.revise(MID, rid, {"content": text("new words"), "attributes": {"place": "two"}}, ME))
    assert [k for k in s.files if k.endswith(f"/{rid}.md")] == [f"digest/{MID}/two/{rid}.md"]


def test_a_refused_first_save_says_nothing_was_kept(on):
    s, p = on
    s.refuse[("save", MID)] = [no(), no()]
    refused(p.remember(MID, {"type": "fact", "content": text("x")}, ME), reme.NOT_KEPT)
    refused(p.create(MID, {"name": "n"}), reme.NOT_KEPT)
    assert s.files == {}


@pytest.mark.parametrize("route,part", [("move", "daily"), ("frontmatter_update", "/notes/")])
def test_a_note_that_cannot_be_placed_costs_the_note_and_stays_nowhere(on, route, part, capsys):
    s, p = on
    s.refuse[(route, part)] = [no()]
    got = run(p.observe(MID, [{"content": [{"type": "text", "role": "user", "text": "hello there"}]}], ME))
    assert [r["type"] for r in got["records"]] == ["episode"]
    assert not [k for k in s.files if k.startswith("daily/") or "/notes/" in k]
    assert f"reme did not do a {route}" in capsys.readouterr().out


def test_a_note_left_in_the_shared_folder_after_its_move_is_deleted(on):
    s, p = on
    move = s.do_move

    def keeps(b):
        kept = s.files[b["src_path"]]
        out = move(b)
        s.files[b["src_path"]] = kept
        return {**out, "metadata": {"src_removed": False}}
    s.do_move = keeps
    got = run(p.observe(MID, [{"content": [{"type": "text", "role": "user", "text": "hello there"}]}], ME))
    assert len(got["records"]) == 2 and "daily/note.md" not in s.files


def test_a_drop_refused_is_not_a_drop(on, capsys):
    s, p = on
    made(p)
    s.refuse[("delete", MID)] = [no("PermissionError: x")]
    with pytest.raises(mp.MemoryError):
        run(p.drop(MID))
    assert "reme did not do a delete: PermissionError" in capsys.readouterr().out
    run(p.drop(MID))
    assert s.files == {}
    run(p.drop(MID))                                                          # nothing there: done, as before


@pytest.mark.parametrize("answer", [SECRET, f"{SECRET}: MyVerySecretError", f"[Errno 99999] {SECRET}", f"[Errno 9999] {SECRET}", "", None, 7])
def test_the_reason_carries_no_word_of_the_answer(answer):
    assert reme._why_not({"answer": answer, "metadata": {"error": answer}}) == "no known reason"


def test_the_reason_is_short():
    every = " ".join([*reme._REASONS, "ValueError OSError KeyError TypeError RuntimeError PermissionError " * 9,
                      *(f"[Errno {n}]" for n in range(1, 90))])
    assert len(reme._why_not({"answer": every, "metadata": None})) == 200


# ── a read that failed ────────────────────────────────────────────────────────────────────────
BROKEN = f"Error: load failed: [Errno 5] Input/output error: '{SECRET}'"
READS = {"get": lambda p, rid: p.get(MID, rid), "list": lambda p, rid: p.list(MID, {}), "prime": lambda p, rid: p.prime(MID, 5000),
         "recall": lambda p, rid: p.recall(MID, {"query": "old words"}), "count": lambda p, rid: p.count(MID)}


@pytest.mark.parametrize("read, route", [*((r, x) for r in ("get", "list", "prime") for x in ("list", "stat", "load")), ("count", "list"),
                                         ("recall", "search"), ("recall", "stat"), ("recall", "load")])
def test_a_read_that_failed_is_an_error_never_a_record_or_nothing(on, read, route, capsys):
    s, p = on
    rid = made(p, standing=True)
    s.refuse[(route, "")] = [no(BROKEN)]
    refused(READS[read](p, rid), reme.NOT_READ)
    out = capsys.readouterr().out
    assert f"reme did not do a {route}: load failed, EIO" in out and SECRET not in out
    assert run(READS[read](p, rid))


def test_a_failed_listing_erases_nothing(on):
    s, p = on
    rid = made(p)
    run(p.revise(MID, rid, {"content": text("two")}, ME))
    before = dict(s.files)
    s.refuse[("list", "")] = [no("OSError: [Errno 5] x")]
    refused(p.erase(MID, [rid]), reme.NOT_READ)
    assert s.files == before
    assert run(p.erase(MID, [rid]))["erased"] == [rid] and not s.files


def test_a_memory_whose_folder_is_not_there_is_empty(on):
    s, p = on
    s.refuse[("list", "")] = [no("Error: directory /data/digest/x\ny does not exist") for _ in range(2)]
    assert run(p.count(MID)) == 0 and run(p.list(MID, {}))["records"] == []


@pytest.mark.parametrize("route, gone", [("stat", {"success": False, "answer": "stat: x not found", "metadata": {"exists": False}}),
                                         ("load", no("Error: file does not exist"))])
def test_a_record_erased_while_it_was_read_is_left_out(on, route, gone):
    s, p = on
    rid, other = made(p, standing=True), made(p, "stays", standing=True)
    s.refuse[(route, rid)] = [gone]
    assert [r["id"] for r in run(p.prime(MID, 5000))["records"]] == [other]
