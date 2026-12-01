"""Harness Tag's tests run on the real record store (harness_tag/store.py), each on a SQLite file of its own, and look
at it through a mapping: `g[id]` is a record with its `label`, `g.values()` every record, `g[id] = {...}` writes one
as it is given."""
from __future__ import annotations

import sys
from collections.abc import MutableMapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness_tag import store  # noqa: E402


class Record(dict):
    """One record as a dict; a change to it is written back to the store."""
    def __init__(self, v: dict):
        super().__init__(v)

    def _save(self):
        store.put_raw(self["label"], self["id"], {k: x for k, x in self.items() if k not in ("id", "label")})

    def __setitem__(self, k, v):
        super().__setitem__(k, v)
        self._save()

    def update(self, *a, **kw):
        super().update(*a, **kw)
        self._save()

    def pop(self, *a):
        out = super().pop(*a)
        self._save()
        return out


class View(MutableMapping):
    def __getitem__(self, vid):
        v = store.get_raw(vid)
        if v is None:
            raise KeyError(vid)
        return Record(v)

    def __setitem__(self, vid, rec):
        rec = dict(rec)
        store.put_raw(rec.pop("label"), vid, rec)

    def __delitem__(self, vid):
        if store.get_raw(vid) is None:
            raise KeyError(vid)
        store._run(lambda con: [con.execute(f"DELETE FROM {t} WHERE id=?", (vid,)) for t in store.TABLES.values()])

    def __iter__(self):
        return iter([r["id"] for r in store.all_records()])

    def __len__(self):
        return len(store.all_records())

    def values(self):
        return [Record(v) for v in store.all_records()]

    def __repr__(self):
        return repr({r["id"]: r for r in store.all_records()})


def install(monkeypatch, tmp_path) -> View:
    """A fresh store for one test, at tmp_path/tag.db; the process's own is restored after."""
    monkeypatch.setattr(store, "_path", str(tmp_path / "tag.db"))
    return View()


class Secrets(dict):
    """The secret store, as a dict keyed (organization, name), bound in place of the gateway's encrypted one. `down`
    makes every call fail as a store that can't be reached does; a put of an empty value is refused, as the real one
    refuses it."""
    down = False


def fake_secrets(monkeypatch) -> Secrets:
    from harness_tag import secret_store
    s = Secrets()

    async def get(space, name):
        if s.down:
            raise OSError("the store is down")
        return s.get((space, name))

    async def put(space, name, value):
        if s.down:
            raise OSError("the store is down")
        s[(space, name)] = value

    async def delete(space, name):
        if s.down:
            raise OSError("the store is down")
        s.pop((space, name), None)
    for k, v in (("_get", get), ("_put", put), ("_delete", delete), ("_space", lambda org: org or None),
                 ("_encrypts", lambda: True)):
        monkeypatch.setattr(secret_store, k, v)
    return s


def as_console(monkeypatch, who, harnesses, base: str = "https://hooks.example.test") -> None:
    """The console routes' caller is who() (the principal the gateway would resolve), and a harness is in reach when
    harnesses() holds it for the caller's organization (else the 404 an unknown id gets). Both are read on every
    request, so a test changes them as it goes."""
    from fastapi import HTTPException
    from harness_tag import console

    async def principal(request):
        p = who()
        if not p:
            raise HTTPException(401, "missing or invalid API key")
        return dict(p)

    async def in_reach(p, hid, deleted_ok=False):
        h = harnesses().get(hid)
        if not h or h.get("org") != p.get("org"):
            raise HTTPException(404, "No harness with that id.")
        return dict(h)
    monkeypatch.setattr(console, "_principal", principal)
    monkeypatch.setattr(console, "_harness_in_reach", in_reach)
    monkeypatch.setattr(console, "_public_base", lambda: base)


_loop = None


def run(coro):
    """Run a coroutine to its end on one loop kept for the whole run, as the routes' TestClient runs its own."""
    import asyncio
    global _loop
    if _loop is None or _loop.is_closed():
        _loop = asyncio.new_event_loop()
    return _loop.run_until_complete(coro)
