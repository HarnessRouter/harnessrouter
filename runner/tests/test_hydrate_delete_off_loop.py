"""`/hydrate` and `DELETE /workspace` must keep blocking disk, tar, and account work off the event loop.

Like `_hydrate_branch`, both routes run on uvicorn's single event loop, so inline `tar`, `shutil.rmtree`,
`_reap_workspaces`, `_git_ensure`, workspace tree walks, and `userdel`/`groupdel` stall `/healthz`
and concurrent session polling for every other session on the runner.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import pathlib
import subprocess
import sys
import tarfile
import threading
import time

import httpx
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server  # noqa: E402


@pytest.fixture
def runner_env(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "WORKSPACE_ROOT", str(tmp_path / "ws"))
    monkeypatch.setattr(server, "_WS_MARKER_DIR", str(tmp_path / "markers"))
    monkeypatch.setattr(server, "SPOOL_DIR", str(tmp_path / "spool"))
    monkeypatch.setattr(server, "_SANDBOX_PER_SESSION", False)
    monkeypatch.setattr(server, "_SESSION_UIDS", False)
    monkeypatch.setattr(server, "_INTERNAL_KEY", "")
    (tmp_path / "ws").mkdir()
    (tmp_path / "spool").mkdir()
    return tmp_path


def _checkpoint() -> tuple[bytes, str]:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        data = b'{"step": 1}'
        info = tarfile.TarInfo("./plan.json")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    body = buf.getvalue()
    return body, hashlib.sha256(body).hexdigest()


def _on_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://runner")


async def _wait_event(ev: threading.Event, timeout: float = 1.0) -> bool:
    deadline = time.monotonic() + timeout
    while not ev.is_set() and time.monotonic() < deadline:
        await asyncio.sleep(0.002)
    return ev.is_set()


async def test_hydrate_untar_does_not_block_event_loop(runner_env, monkeypatch):
    body, _ = _checkpoint()
    started = threading.Event()
    release = threading.Event()
    seen: dict = {}
    real_run = server.subprocess.run

    def gated_run(cmd, *args, **kwargs):
        if cmd[:2] == ["tar", "xzf"]:
            seen["on_loop"] = _on_event_loop()
            started.set()
            seen["unblocked_while_running"] = release.wait(timeout=0.35)
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(server.subprocess, "run", gated_run)

    async with _client() as client:
        async def probe_health():
            assert await _wait_event(started), "tar never started"
            resp = await client.get("/healthz")
            release.set()
            return resp.status_code

        probe_task = asyncio.create_task(probe_health())
        try:
            hy_resp = await client.post("/hydrate?identifier=s1", content=body)
            health_status = await probe_task
        finally:
            release.set()
            if not probe_task.done():
                probe_task.cancel()

    assert hy_resp.status_code == 200, hy_resp.text
    assert hy_resp.json()["restored"] is True
    assert health_status == 200
    assert seen["on_loop"] is False
    assert seen["unblocked_while_running"] is True
    assert (runner_env / "ws" / "s1" / "plan.json").read_text() == '{"step": 1}'


async def test_hydrate_prepare_and_post_restore_run_off_event_loop(runner_env, monkeypatch):
    body, sha = _checkpoint()
    seen: dict = {"fs_as": []}
    real_reap = server._reap_workspaces
    real_wipe = server._ws_wipe
    real_git_ensure = server._git_ensure
    real_fs_as = server._fs_as

    def spy_reap(*args, **kwargs):
        seen["reap_on_loop"] = _on_event_loop()
        return real_reap(*args, **kwargs)

    def spy_wipe(*args, **kwargs):
        seen["wipe_on_loop"] = _on_event_loop()
        return real_wipe(*args, **kwargs)

    def spy_git_ensure(*args, **kwargs):
        seen["git_ensure_on_loop"] = _on_event_loop()
        seen["git_ensure_thread"] = threading.get_ident()
        return real_git_ensure(*args, **kwargs)

    @contextlib.contextmanager
    def spy_fs_as(uid):
        seen["fs_as"].append((threading.get_ident(), _on_event_loop()))
        with real_fs_as(uid):
            yield

    monkeypatch.setattr(server, "_reap_workspaces", spy_reap)
    monkeypatch.setattr(server, "_ws_wipe", spy_wipe)
    monkeypatch.setattr(server, "_git_ensure", spy_git_ensure)
    monkeypatch.setattr(server, "_fs_as", spy_fs_as)

    async with _client() as client:
        r = await client.post("/hydrate?identifier=s2", content=body)
        assert r.status_code == 200 and r.json()["restored"] is True
        assert (await client.post(f"/hydrate?identifier=s2&probe={sha}", content=b"")).json()["skipped"] is True
        assert (await client.post("/hydrate?identifier=fresh_s2", content=b"")).json()["restored"] is False
        assert (await client.post("/hydrate?identifier=..", content=b"")).status_code == 400
        bad = await client.post("/hydrate?identifier=bad_tar", content=b"not a gzip tar archive")
        assert bad.status_code == 500
        assert not server._ws_marker_path("bad_tar").exists()

    assert list((runner_env / "spool").glob("*.tgz")) == []
    assert seen["reap_on_loop"] is False
    assert seen["wipe_on_loop"] is False
    assert seen["git_ensure_on_loop"] is False
    assert seen["fs_as"] and all(not on_loop for _, on_loop in seen["fs_as"])


async def test_delete_workspace_rmtree_and_userdel_do_not_block_event_loop(runner_env, monkeypatch):
    body, _ = _checkpoint()
    async with _client() as client:
        r = await client.post("/hydrate?identifier=s3", content=body)
        assert r.status_code == 200

    started = threading.Event()
    release = threading.Event()
    seen: dict = {"cmds": []}
    real_rmtree = server.shutil.rmtree
    real_run = server.subprocess.run

    def gated_rmtree(path, *args, **kwargs):
        if pathlib.Path(path).name == "s3":
            seen["rmtree_on_loop"] = _on_event_loop()
            started.set()
            seen["unblocked_while_running"] = release.wait(timeout=0.35)
        return real_rmtree(path, *args, **kwargs)

    def spy_run(cmd, *args, **kwargs):
        if cmd and cmd[0] in ("userdel", "groupdel"):
            seen["cmds"].append((tuple(cmd), _on_event_loop()))
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(server, "_session_uid", lambda _ws: 20001)
    monkeypatch.setattr(server.shutil, "rmtree", gated_rmtree)
    monkeypatch.setattr(server.subprocess, "run", spy_run)

    async with _client() as client:
        async def probe_health():
            assert await _wait_event(started), "rmtree never started"
            resp = await client.get("/healthz")
            release.set()
            return resp.status_code

        probe_task = asyncio.create_task(probe_health())
        try:
            del_resp = await client.delete("/workspace?identifier=s3")
            health_status = await probe_task
        finally:
            release.set()
            if not probe_task.done():
                probe_task.cancel()

    assert del_resp.status_code == 200
    assert del_resp.json() == {"identifier": "s3", "removed": True}
    assert health_status == 200
    assert seen["rmtree_on_loop"] is False
    assert seen["unblocked_while_running"] is True
    assert [cmd for cmd, _ in seen["cmds"]] == [("userdel", "hs20001"), ("groupdel", "hs20001")]
    assert all(not on_loop for _, on_loop in seen["cmds"])
    assert not (runner_env / "ws" / "s3").exists()
    assert not server._ws_marker_path("s3").exists()


async def test_hydrate_cancellation_waits_for_worker_and_cleans_spool(runner_env, monkeypatch):
    body, _ = _checkpoint()
    spool_dir = runner_env / "spool"

    for fail_on_release in (False, True):
        started = threading.Event()
        release = threading.Event()
        real_run = server.subprocess.run

        def gated_run(cmd, *args, **kwargs):
            if cmd[:2] == ["tar", "xzf"]:
                started.set()
                release.wait(timeout=0.5)
                if fail_on_release:
                    raise RuntimeError("tar died while cancelled")
            return real_run(cmd, *args, **kwargs)

        monkeypatch.setattr(server.subprocess, "run", gated_run)

        async with _client() as client:
            hy_task = asyncio.create_task(client.post("/hydrate?identifier=s_cancel", content=body))
            try:
                assert await _wait_event(started), "tar never started"
                hy_task.cancel()
                await asyncio.sleep(0.02)
                # Worker is still running untar, so the spooled tarball must not be unlinked yet.
                assert len(list(spool_dir.glob("*.tgz"))) == 1
                release.set()
                with pytest.raises(asyncio.CancelledError):
                    await hy_task
            finally:
                release.set()
                if not hy_task.done():
                    hy_task.cancel()
                    with contextlib.suppress(BaseException):
                        await hy_task

        assert list(spool_dir.glob("*.tgz")) == []


async def test_concurrent_healthz_latency_during_slow_hydrate_and_delete(runner_env, monkeypatch):
    body, _ = _checkpoint()
    delay_s = 0.20
    real_run = server.subprocess.run
    real_rmtree = server.shutil.rmtree
    state: dict = {"started": threading.Event(), "t0": 0.0}

    def slow_tar(cmd, *args, **kwargs):
        if cmd[:2] == ["tar", "xzf"]:
            state["t0"] = time.monotonic()
            state["started"].set()
            time.sleep(delay_s)
        return real_run(cmd, *args, **kwargs)

    def slow_rmtree(path, *args, **kwargs):
        if pathlib.Path(path).name == "s_slow":
            state["t0"] = time.monotonic()
            state["started"].set()
            time.sleep(delay_s)
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(server.subprocess, "run", slow_tar)
    monkeypatch.setattr(server.shutil, "rmtree", slow_rmtree)

    async with _client() as client:
        async def measure_health_during(coro):
            state["started"].clear()

            async def probe():
                assert await _wait_event(state["started"]), "slow operation never started"
                health = await client.get("/healthz")
                return health, time.monotonic() - state["t0"]

            probe_task = asyncio.create_task(probe())
            op_task = asyncio.create_task(coro)
            res = await op_task
            health, lag = await probe_task
            return res, health, lag

        hy_res, h1, hy_lag = await measure_health_during(client.post("/hydrate?identifier=s_slow", content=body))
        assert hy_res.status_code == 200 and h1.status_code == 200
        assert hy_lag < delay_s * 0.5, f"/healthz waited {hy_lag:.3f}s behind {delay_s:.2f}s /hydrate"

        del_res, h2, del_lag = await measure_health_during(client.delete("/workspace?identifier=s_slow"))
        assert del_res.status_code == 200 and h2.status_code == 200
        assert del_lag < delay_s * 0.5, f"/healthz waited {del_lag:.3f}s behind {delay_s:.2f}s DELETE /workspace"


async def test_one_change_to_a_sessions_folder_at_a_time(runner_env, monkeypatch):
    """Two hydrates of one session, or a hydrate and its delete, never unpack and wipe its folder at once
    (the disk work now runs off the event loop); another session's hydrate does not wait for them."""
    body, _ = _checkpoint()
    inside: dict[str, int] = {}
    overlap: list[str] = []
    together: list[tuple] = []
    real_restore = server._hydrate_restore
    real_remove = server._remove_workspace

    def held(key, fn, *args):
        inside[key] = inside.get(key, 0) + 1
        if inside[key] > 1:
            overlap.append(key)
        together.append(tuple(sorted(k for k, v in inside.items() if v)))
        try:
            time.sleep(0.15)
            return fn(*args)
        finally:
            inside[key] -= 1

    monkeypatch.setattr(server, "_hydrate_restore", lambda ident, *a: held(ident, real_restore, ident, *a))
    monkeypatch.setattr(server, "_remove_workspace", lambda ws: held(pathlib.Path(ws).name, real_remove, ws))

    async with _client() as client:
        a, b, c = await asyncio.gather(client.post("/hydrate?identifier=same", content=body),
                                       client.post("/hydrate?identifier=same", content=body),
                                       client.post("/hydrate?identifier=other", content=body))
        assert {a.status_code, b.status_code, c.status_code} == {200}
        assert overlap == []                                  # the two of `same` took turns
        assert ("other", "same") in together                  # `other` unpacked beside one of them, not after
        h, d = await asyncio.gather(client.post("/hydrate?identifier=same", content=body),
                                    client.delete("/workspace?identifier=same"))
        assert h.status_code == 200 and d.status_code == 200
        assert overlap == []
