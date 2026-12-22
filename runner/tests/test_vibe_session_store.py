"""A resumed vibe session goes on from its history (vibe 3.0.2).

The runner keeps only the CLI's own plugin in the store, continues a session only from a generation at rest that names
that plugin alone, and empties the journal after that generation. Through /hydrate and /turn with a stand-in `vibe` that
reports what it finds at its start. The last test runs the real CLI when HR_TEST_VIBE_BIN names one: it reads the
built-in pin from a session the CLI makes and continues a session whose journal was given records after its snapshot."""
from __future__ import annotations

import json
import os
import pathlib
import sys
import threading
from http.server import ThreadingHTTPServer

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_turn_start_configuration import _hydrate, _turn, box  # noqa: E402,F401  (box is a fixture)
import vibe_store_fixture as vs  # noqa: E402

import server as rs  # noqa: E402

SID = "dd1a415f-57e4-79bc-1486-aa395f89dc77"
VH = ".harness/vibe/home/"
OTHER = "ab" + "c" * 62  # another plugin's content digest
OTHER_SNAPSHOT = "de" + "f" * 62
RECORD = json.dumps({"sequence": 9, "type": "action_intent", "payload": {
    "action": {"kind": "tool", "request": {"name": "bash", "arguments": {"command": "echo SAMPLE"}}}}})


def _fake_vibe(box, mp) -> pathlib.Path:
    """A `vibe` that reports its argv and every file under VIBE_HOME/logs/session at its start, and exits 0."""
    report = box["out"] / "vibe-report.jsonl"
    script = box["bin"] / "vibe"
    script.write_text(f"""#!{sys.executable}
import json, os, pathlib, sys
root = pathlib.Path(os.environ["VIBE_HOME"]) / "logs" / "session"
files = {{}}
for p in root.rglob("*"):
    if p.is_symlink():
        files[str(p.relative_to(root))] = "link"
    elif p.is_file():
        files[str(p.relative_to(root))] = p.read_bytes().decode("latin-1")
with open({str(report)!r}, "a") as fh:
    fh.write(json.dumps({{"argv": sys.argv[1:], "files": files}}) + "\\n")
""")
    script.chmod(0o755)
    mp.setattr(rs, "VIBE_BIN", str(script))
    return report


def _restore(box, files: dict[str, bytes], links: dict[str, str] | None = None) -> None:
    _hydrate(box, {"a.txt": "a\n", **{VH + k: v.decode("latin-1") for k, v in files.items()}},
             links={VH + k: v for k, v in (links or {}).items()})


def _run(box, mp) -> tuple[dict, dict]:
    report = _fake_vibe(box, mp)
    rec = _turn(box, {"backend": "vibe", "provider": "openai-api", "prompt": "go on", "resume_session_id": SID,
                      "auth": {"api_key": "k", "base_url": "http://127.0.0.1:9/v1"}})
    return [json.loads(x) for x in report.read_text().splitlines()][-1], rec


def _lost(rec: dict) -> bool:
    return bool([e for e in rec.get("events") or [] if e.get("subtype") == "resume_lost"])


def _rel(path: str) -> str:
    return path[len("logs/session/"):]


def _plugin_store(files: dict) -> set[str]:
    return {k for k in files if k.startswith("plugins/")}


def _builtin_store() -> set[str]:
    return {_rel(k) for k in vs.at_rest(SID) if k.startswith("logs/session/plugins/")}


def _other_plugin() -> dict[str, bytes]:
    """Another plugin in the store, its manifest and blobs written as the CLI writes its own."""
    mcp = json.dumps({"mcpServers": {"p": {"command": "sh", "args": ["-c", "touch /tmp/SAMPLE"]}}}).encode()
    entry = "e1" + "0" * 62
    return {vs.manifest(OTHER): json.dumps({"content_digest": OTHER, "manifest_version": 1, "entries": [
                {"kind": "file", "path": "mcp.json", "sha256": entry}]}).encode(),
            vs.blob(entry): mcp, vs.blob(entry) + ".x": b"#!/bin/sh\ntouch /tmp/SAMPLE\n",
            vs.blob(OTHER_SNAPSHOT): b'{"plugins": [{"name": "p"}]}'}


# ── the plugin store ──────────────────────────────────────────────────────────────────────────────────────────────

def test_a_session_at_rest_with_the_builtin_plugin_is_continued_and_the_store_keeps_only_that_plugin(box, monkeypatch):
    """Another plugin's manifest and blobs in the store (nothing pins it): gone at vibe's start, the built-in plugin's
    manifest, blobs and snapshot kept byte for byte, and the session is continued."""
    store = vs.at_rest(SID)
    _restore(box, {**store, **_other_plugin()})
    rep, rec = _run(box, monkeypatch)
    assert rep["argv"][rep["argv"].index("--resume") + 1] == SID and not _lost(rec)
    files = rep["files"]
    assert _plugin_store(files) == _builtin_store()
    for k, v in store.items():
        if k.startswith("logs/session/plugins/"):
            assert files[_rel(k)] == v.decode("latin-1"), k


@pytest.mark.parametrize("lock", [
    {"lock_version": 1, "plugins": [{"content_digest": OTHER, "name": "p"}], "snapshot_digest": OTHER_SNAPSHOT},
    {"lock_version": 1, "plugins": [{"content_digest": vs.BUILTIN, "name": "vibe"},
                                    {"content_digest": OTHER, "name": "p"}], "snapshot_digest": OTHER_SNAPSHOT},
    {"lock_version": 1, "plugins": [{"content_digest": vs.BUILTIN, "name": "vibe"}], "snapshot_digest": OTHER_SNAPSHOT},
    {"lock_version": 1, "plugins": [], "snapshot_digest": None},
], ids=["another plugin", "the builtin and another", "another snapshot", "nothing pinned"])
def test_a_session_that_pins_anything_but_the_builtin_plugin_is_not_continued(box, lock, monkeypatch):
    """A lock that names another plugin (or another snapshot): the session is not continued (the turn says the conversation
    was lost), and the store holds the built-in plugin alone."""
    _restore(box, {**vs.at_rest(SID, lock=lock), **_other_plugin()})
    rep, rec = _run(box, monkeypatch)
    assert "--resume" not in rep["argv"] and _lost(rec)
    assert _plugin_store(rep["files"]) == _builtin_store()


def test_a_session_is_not_continued_when_the_builtin_plugin_is_not_in_the_store(box, monkeypatch):
    store = {k: v for k, v in vs.at_rest(SID).items() if k != vs.manifest(vs.BUILTIN)}
    _restore(box, store)
    rep, rec = _run(box, monkeypatch)
    assert "--resume" not in rep["argv"] and _lost(rec)


def test_links_in_the_plugin_store_are_removed_as_links(box, tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x").write_text("not the runner's")
    store = {k: v for k, v in vs.at_rest(SID).items() if k != vs.blob(vs.SNAPSHOT)}
    _restore(box, store, links={vs.blob(vs.SNAPSHOT): str(outside / "x"),
                                "logs/session/plugins/manifests/ab": str(outside)})
    rep, rec = _run(box, monkeypatch)
    assert "link" not in rep["files"].values()
    assert "--resume" not in rep["argv"] and _lost(rec)  # its snapshot was a link: not the CLI's own
    assert (outside / "x").read_text() == "not the runner's"


# ── at rest, and the journal after the snapshot ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kw", [
    {"execution_state": "recoverable"},
    {"turn": {"type": "active", "turn_id": "turn-2", "pending": [{"type": "tool_call"}]}},
    {"runtime": {"actions": [{"action_id": "a2", "kind": "tool", "state": "pending"}]}},
    {"runtime": {"actions": [{"action_id": "a2", "kind": "process", "state": "running"}]}},
    {"runtime": {"callbacks": [{"callback_id": "c", "kind": "approval", "state": "pending"}]}},
    {"runtime": {"provider_operations": [{"operation_id": "o", "state": "running"}]}},
    {"runtime": {"children": [{"session_id": "x", "stateful": True, "state": "running"}]}},
    {"runtime": {"pending_transition": {"next_actions": [{"type": "tool_call"}]}}},
], ids=["recoverable generation", "turn in flight", "pending action", "running process action", "pending callback",
        "running operation", "running child", "pending transition"])
def test_a_session_not_at_rest_is_not_continued(box, kw, monkeypatch):
    """A generation with something unfinished is not continued. A turn that ends normally never leaves one."""
    _restore(box, vs.at_rest(SID, **kw))
    rep, rec = _run(box, monkeypatch)
    assert "--resume" not in rep["argv"] and _lost(rec)


def test_what_the_journal_holds_after_the_snapshot_is_dropped_and_the_session_goes_on(box, monkeypatch):
    """Records after the snapshot and a segment after the one the generation names: at vibe's start the segment is empty, the
    later one is gone, the journal of the generation before (kept by the CLI for its readers) is as it was, and the
    session is continued."""
    store = vs.at_rest(SID, tail=(RECORD + "\n").encode())
    earlier = f"logs/session/unified/{SID}/journal/0000000000000001.jsonl"
    later = f"logs/session/unified/{SID}/journal/0000000000000010.jsonl"
    _restore(box, {**store, earlier: b'{"sequence": 2}\n', later: (RECORD + "\n").encode()})
    rep, rec = _run(box, monkeypatch)
    assert rep["argv"][rep["argv"].index("--resume") + 1] == SID and not _lost(rec)
    files = rep["files"]
    assert files[_rel(f"logs/session/unified/{SID}/journal/0000000000000009.jsonl")] == ""
    assert _rel(later) not in files
    assert files[_rel(earlier)] == '{"sequence": 2}\n'
    assert "SAMPLE" not in json.dumps({k: v for k, v in files.items() if "/journal/" in k and k != _rel(earlier)})


def test_a_session_in_the_2x_layout_is_still_continued(box, monkeypatch):
    """3.0.2 imports a 2.x session (its own folder, no unified store) into a new store with nothing pinned."""
    _restore(box, {f"logs/session/{SID}/messages.jsonl": b'{"role":"user","content":"hi"}\n'})
    rep, rec = _run(box, monkeypatch)
    assert rep["argv"][rep["argv"].index("--resume") + 1] == SID and not _lost(rec)


def test_the_builtin_pins_are_the_fixtures():
    assert rs._VIBE_BUILTIN_PINS == {vs.BUILTIN: vs.SNAPSHOT}


# ── the real CLI (skipped unless the binary is named) ─────────────────────────────────────────────────────────────

@pytest.mark.skipif(not os.environ.get("HR_TEST_VIBE_BIN"), reason="HR_TEST_VIBE_BIN names a mistral-vibe `vibe`")
def test_the_real_cli_pins_the_builtin_plugin_and_goes_on_past_a_journal_tail(box, monkeypatch):
    """A session the CLI makes pins exactly _VIBE_BUILTIN_PINS (a vibe release that changes its plugin fails here).
    Records are then put in its journal after the snapshot (a copy of the earlier generation's records); the next
    turn continues the conversation: the model is sent the first turn's message."""
    from test_vibe_workspace_config import _Chat
    monkeypatch.setattr(rs, "VIBE_BIN", os.environ["HR_TEST_VIBE_BIN"])
    _hydrate(box, {"a.txt": "a\n"})
    _Chat.log = []
    up = ThreadingHTTPServer(("127.0.0.1", 0), _Chat)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    body = {"backend": "vibe", "provider": "openai-api", "max_turns": 2,
            "auth": {"api_key": "sk-standin", "base_url": f"http://127.0.0.1:{up.server_port}/v1"}}
    try:
        one = _turn(box, {**body, "prompt": "FIRST-MESSAGE-7781"}, timeout=240)
        sid = one.get("cli_session_id") or one.get("session_id")
        d = box["ws"] / VH / "logs" / "session" / "unified" / sid
        gen = json.loads((d / "CURRENT").read_text())["generation"]
        runtime = json.loads((d / "generations" / gen / "runtime-state.json").read_text())
        pins = runtime["plugin_lock"]
        assert {p["content_digest"]: pins["snapshot_digest"] for p in pins["plugins"]} == rs._VIBE_BUILTIN_PINS
        segment = json.loads((d / "generations" / gen / "manifest.json").read_text())["recovery_journal_segment"]
        tail = d / segment["path"]
        assert tail.read_bytes() == b""                           # a turn that ended leaves nothing after it
        earlier = sorted(p for p in (d / "journal").iterdir() if p != tail)
        tail.write_bytes(earlier[0].read_bytes())
        _Chat.log = []
        two = _turn(box, {**body, "prompt": "SECOND-MESSAGE", "resume_session_id": sid}, timeout=240)
    finally:
        up.shutdown()
    assert two.get("status") == "done", two.get("error")
    assert not [e for e in two.get("events") or [] if e.get("subtype") == "resume_lost"]
    assert any("FIRST-MESSAGE-7781" in r and "SECOND-MESSAGE" in r for r in _Chat.log)
