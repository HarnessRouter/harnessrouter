"""One real runner turn for gateway/tests/browser_use_managed.py, in the runner venv."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
import time


async def checkpoint(server, identifier, ws, sid):
    from browser_use_history import load

    assert load(ws, sid)
    response = server.checkpoint(server.BackgroundTasks(), identifier=identifier)
    try:
        archive = Path(response.path).read_bytes()
        assert len(archive) == int(response.headers["X-Checkpoint-Bytes"])
        digest = hashlib.sha256(archive).hexdigest()
        assert server._ws_marker_get(identifier) == digest
        assert response.headers["X-Git-Commit"]
        paths = server._git(str(ws), "ls-tree", "-r", "--name-only", "HEAD", "--",
                            ".harness/browser-use", check=True)
        assert not paths.stdout.strip()
        with Path("checkpoint.tgz").open("xb") as stream:
            stream.write(archive)
        return digest
    finally:
        await response.background()


async def restore(server, identifier, ws, sid, digest):
    from browser_use_history import load

    # The parent passes only the preceding test turn's archive through stdin.
    archive = sys.stdin.buffer.read()
    assert archive and hashlib.sha256(archive).hexdigest() == digest
    if ws.exists() or ws.is_symlink():
        raise RuntimeError("Restore requires a new fixture workspace")

    async def receive():
        return {"type": "http.request", "body": archive, "more_body": False}

    request = server.Request({"type": "http", "query_string": b""}, receive)
    result = await server.hydrate(request, identifier=identifier)
    assert result["restored"] and result["bytes_in"] == len(archive)
    assert server._ws_marker_get(identifier) == digest
    assert load(ws, sid)


def main():
    if not __debug__ or os.geteuid() == 0:
        raise RuntimeError("Use an unprivileged runner with assertions enabled")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import server
    from browser_use_history import NOTICE

    identifier = "managed-browser-fixture"
    root = Path(os.environ["HARNESS_WORKSPACE"]).resolve()
    assert root == Path.cwd() / "sessions" and not root.is_symlink()
    assert Path(server._ws(identifier)).resolve() == root / identifier
    assert server._sweep_uid(str(root / identifier)) is None
    if sys.argv[1:]:
        mode, sid, *args = sys.argv[1:]
        if mode == "checkpoint":
            print(asyncio.run(checkpoint(server, identifier, root / identifier, sid)))
        elif mode == "produced":
            print(json.dumps(server.produced(identifier)))
        elif mode == "ack":
            result = server.produced_ack(identifier)
            assert result["collected"]
            print(json.dumps(result))
        elif mode == "restore":
            asyncio.run(restore(server, identifier, root / identifier, sid, *args))
        else:
            raise ValueError("Unknown fixture operation")
        return
    # The session capability travels on stdin, never in argv or fixture output.
    request = server.TurnReq(**json.load(sys.stdin))
    started = server.turn(request, identifier=identifier)
    assert started["backend"] == "browser-use"
    deadline = time.monotonic() + 80
    while time.monotonic() < deadline:
        out = asyncio.run(server.get_turn(started["turn_id"], identifier=identifier))
        if out["done"] and not server._HERMES_RELAY["routes"] and not server._MCP_RELAY["routes"]:
            break
        time.sleep(0.1)
    else:
        raise TimeoutError("Turn or relay cleanup timed out")
    if out["status"] != "done" or out["result"] != "done":
        raise AssertionError(f"Unexpected turn status: {out['status']}")
    sid = out["session_id"]
    assert sid and (not request.resume_session_id or sid == request.resume_session_id)
    notices = [e for e in out["events"] if e.get("subtype") == "notice" and e.get("text") == NOTICE]
    assert len(notices) == int(bool(request.resume_session_id))
    print(json.dumps({"start": started, "poll": out}))


if __name__ == "__main__":
    main()
