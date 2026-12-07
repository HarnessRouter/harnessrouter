"""One Z Code turn, as a runner subprocess.

Spawned per turn by server.py (the one-process-per-turn contract every backend has: the runner reads
NDJSON off stdout, cancel is a process-group kill). Inside, the CLI is run once —
`zcode -p <prompt> --output-format stream-json` — and its own event stream is re-emitted as CLAUDE'S
stream-json, which is why this backend's normaliser in server.py is the passthrough (the
zeroclaw_driver precedent).

WHAT THE CLI IS. Z Code publishes no Linux release asset and nothing usable on npm; the CLI ships
inside the Linux desktop package as one Node bundle, and install_zcode in docker/entrypoint.sh takes
only that subtree out of it. `doctor` calls the bundle the "default artifact", so this is the
vendor's own way to run it headless, not a workaround.

HOW THE MODEL IS ROUTED, and why it is a FILE and not the environment. Measured 2026-12-04 on CLI
0.18.3 against a local server standing in for the relay:

  * there is no `--model` flag and no base-url or key environment variable that this code path
    reads. THREE variables look like the hook and none of them is. ZCODE_BUILTIN_PROVIDER_CONFIG_FILE
    and ZCODE_PERSONAL_PROVIDER_CONFIG_FILE are dead: setting only one does not raise the "both
    paths must be provided" error the bundle itself contains, and setting both changes nothing. And
    ZCODE_STORAGE_DIR, which names the store every other part of this CLI keeps, is dead on this
    path too: pointed at a directory holding a valid provider config, the CLI never read it — it
    created .zcode/cli/db, .zcode/cli/log and .zcode/v2/runtime under $HOME instead and failed the
    turn. The storage root is $HOME/.zcode and nothing but `storage.dir` in the user config moves it,
    so the driver sets HOME and leaves the root alone.
  * what the CLI reads is $HOME/.zcode/v2/provider_config.json. server.py writes it per turn
    (_zcode_provider_config): one personal provider whose api.baseUrl is the loopback relay and whose
    access.apiKey is the relay's PLACEHOLDER, so the connection's real key never reaches the agent
    (#615), one manual model rule, and defaultModelSelection naming them — that last field is what
    stands in for the missing --model.
  * the request that comes out is the wire the config's `api.type` names, both measured against a
    recording stand-in: `anthropic-messages` posts <baseUrl>/v1/messages with anthropic-version
    2023-06-01 and the key in BOTH authorization and x-api-key, and `openai-chat-completions` posts
    <baseUrl>/chat/completions with a Bearer and stream_options. Either way stream: true.

A MALFORMED provider_config.json IS DISCARDED IN SILENCE. Measured: an unsupported schemaVersion, one
unrecognised key, and a file that is not JSON at all all produce the same single line —
"Error: Select a model before sending a message" — with nothing in `--verbose`, nothing with
ZCODE_DEBUG=1, and nothing in the CLI's own JSONL log, while the file is read and rejected six times
per run. So the shape of that file is not a detail: it is the difference between a turn and a turn
that cannot say why it did not happen, and runner/tests/test_zcode_provider_config.py pins it.

WHAT THIS DRIVER OWES THE TURN, and where each answer comes from:

  * continuity — the CLI's own session id. It is minted per run (`sess_...`), rides every event, and
    `--resume <sessionId>` in a LATER process replays the history: measured across two processes, the
    second request the provider saw carried three messages (user, assistant, user) where the first
    carried one. The id is reported as the init event's session_id and the gateway hands it back.
  * the served model and the token split — the relay's taps. The result line does carry the CLI's own
    usage, but a base's own numbers are not what this product reports (rule 2), so the result is
    emitted with an empty usage and server.py fills both from the relay.
  * a failure that reads as a failure. A `model.streaming` event of kind `error`, a result the CLI
    marks as anything but a finished turn, or a stream that ends with no result line at all each end
    the turn as an error with the reason.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

_OUT = sys.stdout
# The CLI's own streaming kinds (its L2r enum, read out of the 0.18.3 bundle, and the same on 0.18.4): start, finish, error,
# text_*, reasoning_*, tool_input_* and tool_call. Only the four below carry transcript; the rest are
# brackets around them and an IDE's progress.
_TEXT = "text_delta"
_THOUGHT = "reasoning_delta"
_TOOL_CALL = "tool_call"
_STREAM_ERROR = "error"
# A tool's terminal state, from the CLI's own status enum (pending/running/completed/failed/denied).
# `tool.updated` arrives four times per call — scheduled, started, result, batch — and only `result`
# carries output.
_TOOL_RESULT = "result"
_TOOL_OUT_MAX = 8000
# CLI 0.18.4 ends each of its own error lines with the vendor's trace id ("Error: Session not found:
# sess_x (traceId: 0fafdc75-...)"); it names nothing a person reading the turn can use.
_TRACE_ID = re.compile(r"\s*\(traceId: [0-9A-Za-z-]+\)\s*$")


def _emit(ev: dict) -> None:
    _OUT.write(json.dumps(ev, default=str) + "\n")
    _OUT.flush()


def _fail(reason: str) -> None:
    _emit({"type": "result", "subtype": "error", "is_error": True, "result": reason[:1000], "usage": {}})


class _Turn:
    """The CLI's event stream, translated. Holds only what the translation needs: whether the init
    event has gone out, and the text seen so far in case the result line carries none."""

    def __init__(self, model: str) -> None:
        self.model, self.session_id, self.text, self.error = model, "", "", ""

    def _init_once(self, sid: str) -> None:
        if sid and not self.session_id:
            self.session_id = sid
            _emit({"type": "system", "subtype": "init", "session_id": sid, "model": self.model})

    def event(self, ev: dict) -> None:
        kind = str(ev.get("type") or "")
        self._init_once(str(ev.get("sessionId") or ""))
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        if kind == "model.streaming":
            self._streaming(payload)
        elif kind == "tool.updated":
            self._tool(payload)

    def _streaming(self, p: dict) -> None:
        k = str(p.get("kind") or "")
        if k == _TEXT:
            delta = str(p.get("delta") or "")
            if delta:
                self.text += delta
                _emit({"type": "assistant", "message": {"content": [{"type": "text", "text": delta}]}})
        elif k == _THOUGHT:
            delta = str(p.get("delta") or "")
            if delta:
                _emit({"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": delta}]}})
        elif k == _TOOL_CALL:
            # The whole call, arguments parsed: tool_input_delta carries the same arguments as a
            # string, and repeating them would put every call in the transcript twice.
            args = p.get("input")
            _emit({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": str(p.get("toolCallId") or "tool"),
                 "name": str(p.get("toolName") or "tool"),
                 "input": args if isinstance(args, dict) else {}}]}})
        elif k == _STREAM_ERROR:
            self.error = str(p.get("delta") or "") or self.error

    def _tool(self, p: dict) -> None:
        if str(p.get("kind") or "") != _TOOL_RESULT:
            return
        res = p.get("result") if isinstance(p.get("result"), dict) else {}
        body = res.get("content")
        if not isinstance(body, str):
            body = "" if body is None else json.dumps(body, default=str)
        _emit({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": str(p.get("toolCallId") or "tool"),
             "is_error": res.get("success") is False,
             "content": body[:_TOOL_OUT_MAX]}]}})


def _argv(job: dict) -> list[str]:
    cwd = str(job["cwd"])
    # --mode yolo is the CLI's own default for --prompt and is passed explicitly so a settings file
    # left in a workspace cannot quietly put a runner turn back behind permission prompts.
    cmd = [str(job["zcode"]), "-p", str(job.get("prompt") or ""),
           "--output-format", "stream-json", "--cwd", cwd, "--mode", "yolo", "--no-color"]
    resume = str(job.get("resume_session_id") or "")
    if resume:
        cmd += ["--resume", resume]
    disabled = job.get("tools_disabled") or []
    if disabled:
        # One flag, comma-separated; whole tools only ("Bash(git *)" removes all of Bash), which is
        # what the product asks for anyway.
        cmd += ["--disallowed-tools", ",".join(str(t) for t in disabled)]
    return cmd


def _preflight(home: str) -> str:
    """Empty when the provider config server.py wrote is there and usable, else why it is not.

    The CLI's own answer to an unusable provider config is "Select a model before sending a message"
    and nothing else — no file name, no validation error, on stderr, for a missing file, a bad
    schemaVersion, one wrong key and a file that is not JSON alike. A turn that fails for this reason
    should say which file, so the check is here rather than left to that message."""
    path = os.path.join(home, ".zcode", "v2", "provider_config.json")
    if not os.path.isfile(path):
        return f"zcode has no provider config at {path}: the turn has no model to run on"
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError) as e:
        return f"zcode's provider config at {path} could not be read: {e}"
    sel = (cfg.get("config") or {}).get("defaultModelSelection") if isinstance(cfg, dict) else None
    if not isinstance(sel, dict) or not sel.get("modelId"):
        return f"zcode's provider config at {path} names no defaultModelSelection: there is no --model flag to fall back on"
    return ""


def _run(job: dict) -> int:
    home = str(job["home"])
    bad = _preflight(home)
    if bad:
        print(f"zcode driver: {bad}", file=sys.stderr)
        _fail(bad)
        return 1
    env = dict(os.environ)
    # The whole store — the provider config, the session database --resume reads, the user config
    # with the turn's MCP servers, the skills root — hangs off $HOME/.zcode, and this is the one
    # thing that moves it (see the note above on ZCODE_STORAGE_DIR). server.py points HOME at the
    # session's .harness/home already; naming it here keeps the job self-contained.
    env["HOME"] = home
    turn = _Turn(str(job.get("model") or ""))
    proc = subprocess.Popen(_argv(job), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=None, text=True, cwd=str(job["cwd"]), env=env, bufsize=1)
    result: dict = {}
    try:
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                # The CLI prints its own errors as prose on this stream ("Error: Select a model
                # before sending a message"). Kept as the reason rather than dropped.
                turn.error = turn.error or _TRACE_ID.sub("", line)[:500]
                continue
            if not isinstance(ev, dict):
                continue
            if ev.get("type") == "result":
                result = ev
                turn._init_once(str(ev.get("sessionId") or ""))
                continue
            turn.event(ev)
    finally:
        _reap(proc)
    if not result:
        # No result line: empty text when there is no reason of our own, so the runner's stderr tail
        # is the turn's reason rather than a sentence invented here (nanobot_driver's rule).
        _fail(turn.error)
        return 1
    answer = str(result.get("response") or turn.text)
    err = result.get("error") or (result.get("projection") or {}).get("lastError")
    if err:
        reason = str((err or {}).get("message") or err) if isinstance(err, dict) else str(err)
        _emit({"type": "result", "subtype": "error", "is_error": True,
               "result": answer or reason, "reason": reason, "usage": {}})
        return 1
    _emit({"type": "result", "subtype": "success", "is_error": False, "result": answer, "usage": {}})
    return 0


def _reap(proc: subprocess.Popen) -> None:
    """The CLI exits on its own when the turn ends; one that does not is killed rather than
    outliving the turn."""
    import threading
    t = threading.Timer(20, proc.kill)
    t.start()
    try:
        proc.wait()
    finally:
        t.cancel()


def main() -> int:
    try:
        job = json.loads(sys.argv[1] if len(sys.argv) > 1 else os.environ.pop("HR_DRIVER_JOB"))
    except Exception as e:  # noqa: BLE001
        print(f"zcode driver: bad job: {e}", file=sys.stderr)
        return 2
    try:
        return _run(job)
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # noqa: BLE001
        # The exception text is the only reason anybody will have, so it goes to stderr (which the
        # runner collects into the turn's failure reason) AND the turn is failed explicitly.
        print(f"zcode driver: {type(e).__name__}: {e}", file=sys.stderr)
        _fail(f"{type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
