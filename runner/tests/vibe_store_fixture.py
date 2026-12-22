"""A vibe 3.0.2 session store at rest: the files the CLI leaves after a turn that ended, in the shape read from sessions
the real CLI made. Not a test module: tests that stand in for the CLI build their checkpoint from it."""
from __future__ import annotations

import json

# The CLI's own skills-only `vibe` plugin, and the snapshot of a session that binds it alone (server._VIBE_BUILTIN_PINS)
BUILTIN = "99661bff0021b9aaa31a2f8446f4388ef82bad88e8c8e2298879981b9f0459b1"
SNAPSHOT = "600cc68fb3aa8b3e9b25931a8811c5ef595c414ae4933e04d001854b2e19c853"
# Its manifest as the store keeps it, byte for byte.
MANIFEST = '{"content_digest":"99661bff0021b9aaa31a2f8446f4388ef82bad88e8c8e2298879981b9f0459b1","entries":[{"kind":"file","path":"plugin.json","sha256":"6c288482b77047b21056653f3264d014090f4b7987ad19deacb0e95b01bf2ce3"},{"kind":"file","path":"skills/create-plugin/SKILL.md","sha256":"1b27a9d8a29c4922e6a83bd2172f2a8478984d481de12e661df21778846e7908"},{"kind":"file","path":"skills/skill-creator/SKILL.md","sha256":"c504a938d7d13ea67aae8d9b802c6d2a8be451e6dfc9cce0f37cf573c05af70d"},{"kind":"file","path":"skills/vibe/SKILL.md","sha256":"d01cab3f9625d083d2eb75a5e38a0913e89eca1e753d316095f07c5d88856fd3"},{"kind":"file","path":"skills/worktree/SKILL.md","sha256":"78087e952889a51fdbfa8e748763ccd9001bec473a9dee5231a69216bc45a91d"}],"manifest_version":1}'
FILE_BLOBS = [e["sha256"] for e in json.loads(MANIFEST)["entries"]]
LOCK = {"lock_version": 1, "plugins": [{"content_digest": BUILTIN, "name": "vibe"}], "snapshot_digest": SNAPSHOT}
TERMINAL = {"type": "terminal", "turn_id": "turn-1", "outcome": {"type": "completed", "output": []}}


def blob(digest: str) -> str:
    return f"logs/session/plugins/blobs/{digest[:2]}/{digest}"


def manifest(digest: str) -> str:
    return f"logs/session/plugins/manifests/{digest[:2]}/{digest}"


def at_rest(sid: str, *, generation: int = 8, execution_state: str = "quiescent", turn: dict | None = TERMINAL,
            lock: dict | None = None, runtime: dict | None = None, tail: bytes = b"") -> dict[str, bytes]:
    """Every file of one session at rest, keyed by its path under VIBE_HOME; the plugin store holds the built-in plugin.
    `tail` is what the recovery journal holds after the generation (nothing, after a turn that ended)."""
    s, gen = f"logs/session/unified/{sid}", f"{generation:016d}"
    segment = f"journal/{generation + 1:016d}.jsonl"
    state = {"actions": [{"action_id": "a1", "kind": "completion", "state": "succeeded"}], "callbacks": [],
             "children": [], "processes": [], "provider_operations": [{"operation_id": "a1", "state": "succeeded"}],
             "pending_transition": None, "plugin_lock": lock or LOCK, "session_id": sid,
             "snapshot_sequence": generation, **(runtime or {})}
    files = {
        f"{s}/CURRENT": {"generation": gen, "manifest_sha256": "0" * 64, "session_id": sid,
                         "snapshot_sequence": generation, "store_format": "mistral.vibe.unified-session-store/v1",
                         "store_format_minor": 9},
        f"{s}/meta.json": {"session_id": sid},
        f"{s}/generations/{gen}/manifest.json": {
            "execution_state": execution_state, "generation": gen, "manifest_version": 1, "session_id": sid,
            "snapshot_sequence": generation, "checkpoint": {"path": "checkpoint.json"},
            "runtime_state": {"path": "runtime-state.json"}, "projection_state": {"path": "projection-state.json"},
            "recovery_journal_segment": {"first_sequence": generation + 1, "path": segment}},
        f"{s}/generations/{gen}/checkpoint.json": {"checkpoint_version": 1, "context": {"messages": []},
                                                    **({"turn": turn} if turn is not None else {})},
        f"{s}/generations/{gen}/runtime-state.json": state,
        f"{s}/generations/{gen}/projection-state.json": {"snapshot": {}},
    }
    out = {k: json.dumps(v).encode() for k, v in files.items()}
    out[f"{s}/{segment}"] = tail
    out[manifest(BUILTIN)] = MANIFEST.encode()
    out[blob(SNAPSHOT)] = b'{"hooks": [], "plugins": [{"name": "vibe"}]}'
    for d in FILE_BLOBS:
        out[blob(d)] = f"builtin file {d[:8]}".encode()
    return out
