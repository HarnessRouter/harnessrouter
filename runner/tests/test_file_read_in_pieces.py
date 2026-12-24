"""GET /file sends a file a piece at a time: a film is hundreds of MB, and the runner shares its memory with the turn.
What a reader is told (status, headers, bytes) is what it was when the file was read whole."""
import asyncio
import pathlib
import sys
import tracemalloc

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server  # noqa: E402

Q = {"identifier": "hsesspieces"}
MB = 1024 * 1024


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "WORKSPACE_ROOT", str(tmp_path / "root"))
    monkeypatch.setattr(server, "_SANDBOX_PER_SESSION", False, raising=False)
    d = tmp_path / "root" / "hsesspieces"
    d.mkdir(parents=True)
    return d


@pytest.mark.parametrize("name,data,kind", [("a.txt", b"words", "text/plain; charset=utf-8"), ("a.mp4", b"\0" * (2 * MB + 7), "video/mp4"),
                                            ("empty.bin", b"", "application/octet-stream"), ("exact.bin", b"x" * MB, "application/octet-stream")])
def test_the_answer_is_what_it_was(ws, name, data, kind):
    (ws / name).write_bytes(data)
    r = TestClient(server.app).get("/file", params={**Q, "path": name})
    assert r.status_code == 200 and r.content == data
    assert dict(r.headers) == {"content-length": str(len(data)), "content-type": kind}


def test_a_large_file_is_never_held_whole(ws):
    with open(ws / "film.mp4", "wb") as f:
        f.truncate(200 * MB)
    got = {"bytes": 0, "status": 0}

    async def send(m):
        if m["type"] == "http.response.start":
            got["status"] = m["status"]
        got["bytes"] += len(m.get("body") or b"")

    async def receive():
        await asyncio.sleep(3600)
    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"}, "http_version": "1.1", "method": "GET", "scheme": "http", "path": "/file",
             "raw_path": b"/file", "query_string": b"identifier=hsesspieces&path=film.mp4", "headers": [], "client": ("127.0.0.1", 1),
             "server": ("test", 80), "root_path": ""}
    tracemalloc.start()
    try:
        asyncio.run(server.app(scope, receive, send))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert got == {"bytes": 200 * MB, "status": 200}
    assert peak < 16 * MB, f"{peak / MB:.0f} MB held"


def test_a_file_that_changes_while_it_is_sent_never_sends_more_than_it_said(ws):
    (ws / "a.bin").write_bytes(b"x" * 10)
    f = open(ws / "a.bin", "rb")
    assert b"".join(server._file_pieces(f, 4)) == b"xxxx" and f.closed
    f = open(ws / "a.bin", "rb")
    assert b"".join(server._file_pieces(f, 40)) == b"x" * 10 and f.closed


def test_the_file_is_opened_as_the_session_and_one_that_is_gone_by_then_is_not_found(ws, monkeypatch):
    import contextlib
    (ws / "a.txt").write_text("mine")
    inside, opened = [], []

    @contextlib.contextmanager
    def as_session(uid):
        inside.append(uid)
        yield
        inside.pop()
    monkeypatch.setattr(server, "_fs_as", as_session)
    monkeypatch.setattr(server, "_session_uid", lambda _ws: 20001)
    monkeypatch.setattr(server, "open", lambda *a: opened.append(list(inside)) or open(*a), raising=False)
    client = TestClient(server.app)
    assert client.get("/file", params={**Q, "path": "a.txt"}).content == b"mine" and opened == [[20001]]
    monkeypatch.setattr(server, "_shown_file", lambda _root, _path: ws / "gone.txt")
    r = client.get("/file", params={**Q, "path": "a.txt"})
    assert r.status_code == 404 and r.json() == {"detail": "file not found"}
