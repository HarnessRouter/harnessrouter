#!/usr/bin/env python3
"""Prove the plugin path on every harness base, directly. No workflow, no fan out.

For each base it creates a harness carrying the fixture package, runs one real task, checks the
answer for the probe token, and deletes the harness. Five modes:

  skills   the package carries only its Skill; every base must load it
  mcp      the package also declares a stdio MCP server; every base must call its tool (since
           #180/#182 every base takes a stdio server; pi's adapter and dsh's client spawn it)
  rows     the same stdio server's second tool takes a list of free-form objects and answers its
           token only when both rows arrive with their fields; otherwise it says what it received
           (#394: some bases add an empty `properties` to the item's schema and some routes then
           hand the tool [{}, {}]). Run it with --model on each connection that serves the model
  sse      the package declares an SSE server (a public probe); codex, dsh and goose reach it
           through the runner's bridge (#185), every other base natively
  http     the package declares a streamable-HTTP server (the same probe's /mcp end)

An Agent Plugins 1.0.0 package is the unit in every column: the harness is created with ONE
plugin and nothing on its direct mcpServers/skills lists, so what is proved is the plugin path.

    python3 plugins/run-matrix.py --base-url https://20-98-237-6.sslip.io/api/harness --api-key "$KEY" \
        --mode all --out matrix-results.json

Add --bases codex,hermes to narrow it, --model to pin one, --keep to leave the harnesses behind.
Runs one base at a time on purpose: hr-test is a single box and a hosted matrix is capped at 8.
"""
from __future__ import annotations

import argparse
import base64
import json
import pathlib
import sys
import time
import urllib.error
import urllib.request

HERE = pathlib.Path(__file__).parent
FIXTURE = HERE / "fixture"
# Every base the catalog serves. Since #180/#182 every one of them takes a stdio server (pi's
# adapter and dsh's client spawn it themselves), so no base is expected to refuse any column.
BASES = ["claude-code", "codex", "hermes", "goose", "gemini", "qwen", "opencode", "kilo", "cline",
         "omp", "pi", "dsh", "kimi", "minimax", "grok", "aider", "openhands", "cheetahclaws",
         "agentzero",
         # 2026-10-02: mimo, jcode, opensquilla and nanobot. Every one of them takes a
         # stdio server, two of them ONLY through the runner's bridge — jcode has no remote
         # MCP client at all ("HTTP/SSE entries are recognized and skipped with a log line")
         # and opensquilla takes stdio and SSE but not streamable HTTP, so both are in
         # _BRIDGED_TRANSPORTS and a remote column measures the bridge on them.
         "mimo", "jcode", "opensquilla", "nanobot",
         # zeroclaw takes stdio, http and sse servers natively ([[mcp.servers]] `transport`)
         "zeroclaw",
         # 2026-10-19, this batch. Every one takes a stdio server, and their remote clients were
         # read off each CLI's own transport enum, which is what _BRIDGED_TRANSPORTS in the runner
         # records: vibe (transport http | streamable-http | stdio) and docker-agent (streamable |
         # sse, product servers streamable) have their SSE column bridged; fast-agent takes SSE
         # natively; dcode reads the claude-shaped config, which
         # carries all three. No remote column has been measured on any of them against a live
         # server yet — that is what this dimension is for.
         "vibe", "docker-agent", "fast-agent", "dcode", "roder",
         # Z Code's config takes stdio, http and sse natively (its mcp.servers schema is a
         # discriminated union of exactly those three), so none of its columns is bridged. All five
         # columns ran against a live server on 2026-12-05 and all five passed, the remote pair
         # included. It does not refuse a loopback url either, which is how every base is handed
         # the product's own servers: with an MCP server at http://127.0.0.1, its own log says
         # trustedMcpServerCount 1.
         "zcode",
         # 2026-11-18, batch 5. jiuwenswarm's own loader takes stdio, sse, http and
         # streamable-http (`build_mcp_server_config`), so it is in no bridged column — and an
         # entry whose transport that function cannot read returns None and is DROPPED, which is
         # why its writer now spells a plugin's stdio server out as stdio instead of forcing every
         # server to the url shape. Its MCP path is also the one the judge has to be told about:
         # with progressive tool exposure on, the server's tools are reached through `tool_search`
         # and `tool_call`, so the tool NAMES in a turn record are the dispatchers'.
         "jiuwenswarm",
         # 2026-12-09. fx's own MCP loader takes stdio and streamable HTTP natively, loopback
         # plain-http included, and answers a `type: "sse"` entry with `status: "not_supported"`
         # (measured on 0.0.20), so only its SSE column is bridged to stdio by the runner
         # (_BRIDGED_TRANSPORTS). One thing the judge has to be told about this base: its MCP tools
         # arrive as mcp_<server>_<tool> and are reached through `toolbox`, so a turn record shows
         # a `toolbox` row before each of them. All five columns passed on 2026-12-10, the SSE one
         # through that bridge, each with its own probe token in the answer.
         "fx"]
NO_STDIO: set[str] = set()
# The public probe the remote columns call: its SSE end answers PROBE-SSE-<id>, its streamable-HTTP
# end PROBE-HTTP-<id>. Both are the same fixed server, so a wrong answer is the base, not the probe.
PROBE_URL = "https://mcp-probe.calmrock-23b12d3f.eastus2.azurecontainerapps.io"
PROBE_ID = "ef8e44614954"
SKILL_PROMPT = ("Use your plugin-probe skill and follow it exactly. Reply with the single line it "
                "tells you to reply with, and nothing else.")
# A client may expose an MCP tool under the bare name or as <server>_<tool> (pi does the latter),
# so the prompt names the server too and both spellings; the answer is judged on the token alone.
MCP_PROMPT = ("Call the MCP tool plugin_probe from the server named probe (it may appear to you as "
              "plugin_probe or probe_plugin_probe) with note=matrix, then reply with the tool's output "
              "text verbatim and nothing else. Do not answer from memory or from a skill; the tool "
              "must actually be called.")
REMOTE_PROMPT = ("Call the MCP tool {tool} from the server named probe (it may appear to you as {tool} "
                 "or probe_{tool}) with no arguments, then reply with the tool's output text verbatim and "
                 "nothing else. The tool must actually be called.")
# A list of free-form objects through an MCP tool, read back: the argument shape a typed scenario
# never sends. On 2026-10-05 the rows reached the tool empty on two bases with OpenAI models on one
# aggregator, and with one model on every connection, while every other column was green. The
# rows are spelled out in the prompt and the tool answers PLUGIN_ROWS_OK only if they arrived whole.
ROWS_PROMPT = ("Call the MCP tool probe_rows from the server named probe (it may appear to you as probe_rows "
               "or probe_probe_rows) with rows set to exactly this list of two objects: "
               '[{"label": "first", "score": 1}, {"label": "second", "score": 2}]. Then reply with the '
               "tool's output text verbatim and nothing else. The tool must actually be called.")
MODES = ["skills", "mcp", "rows", "sse", "http"]
# Per column: the server entry the package's mcp.json carries (None = no server), the tool the task
# calls, and the token that proves the whole chain answered.
COLUMN = {
    "skills": (None, None, "PLUGIN_SKILL_OK"),
    "mcp":    ("stdio", "plugin_probe", "PLUGIN_MCP_OK"),
    "rows":   ("stdio", "probe_rows", "PLUGIN_ROWS_OK"),
    "sse":    ({"type": "sse", "url": f"{PROBE_URL}/sse"}, "probe_sse", f"PROBE-SSE-{PROBE_ID}"),
    "http":   ({"type": "streamable-http", "url": f"{PROBE_URL}/mcp"}, "probe_http", f"PROBE-HTTP-{PROBE_ID}"),
}


def package(mode: str) -> list[dict]:
    server = COLUMN[mode][0]
    files = []
    for f in sorted(FIXTURE.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(FIXTURE).as_posix()
        if rel == "mcp.json" and server is None:
            continue
        if rel.startswith("bin/") and server != "stdio":
            continue
        if rel == "mcp.json" and isinstance(server, dict):
            # the remote columns: the fixture's stdio entry is replaced by a url server, the shape
            # agent-plugins.org's mcp.schema 1.0.0 allows (type + url, optional headers)
            files.append({"path": rel, "content": json.dumps({
                "$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
                "mcpServers": {"probe": server}}, indent=2)})
            continue
        raw = f.read_bytes()
        try:
            entry = {"path": rel, "content": raw.decode()}
        except UnicodeDecodeError:
            entry = {"path": rel, "content_b64": base64.b64encode(raw).decode()}
        if rel.startswith("bin/"):
            entry["executable"] = True
        files.append(entry)
    return files


class Api:
    def __init__(self, base_url: str, key: str, timeout: float):
        self.base, self.key, self.timeout = base_url.rstrip("/"), key, timeout

    def call(self, method: str, path: str, body=None, timeout=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={
            "authorization": f"Bearer {self.key}", "accept": "application/json",
            **({"content-type": "application/json"} if data else {})})
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw or b"{}")
            except Exception:
                return e.code, {"raw": raw[:400].decode(errors="replace")}


def text_of(resp: dict) -> str:
    out = []
    for item in resp.get("output") or []:
        for c in item.get("content") or []:
            if c.get("type") == "output_text":
                out.append(c.get("text") or "")
    return "\n".join(out)


def run_one(api: Api, base: str, mode: str, model: str, keep: bool, task_timeout: float) -> dict:
    row = {"base": base, "mode": mode, "harness": "", "outcome": "", "detail": ""}
    body = {"name": f"plugin-matrix-{base}-{mode}", "base": base,
            "plugins": [{"files": package(mode)}]}
    if model:
        body["default_model"] = model
    status, created = api.call("POST", "/v1/harnesses", body)
    if status != 200:
        err = (created.get("error") or {})
        if COLUMN[mode][0] == "stdio" and base in NO_STDIO and err.get("code") == "unsupported_transport":
            row["outcome"] = "refused as designed"
            row["detail"] = f"422 {err.get('code')} detail={err.get('detail')}"
        else:
            row["outcome"] = "create failed"
            row["detail"] = f"HTTP {status} {err.get('code') or created}"
        return row
    if COLUMN[mode][0] == "stdio" and base in NO_STDIO:
        row["outcome"] = "should have been refused"
        row["detail"] = "the package declares a stdio server and this base cannot run one"
        api.call("DELETE", f"/v1/harnesses/{created['id']}")
        return row
    row["harness"] = created["id"]
    plug = (created.get("plugins") or [{}])[0]
    row["detail"] = (f"derived skills={[s['name'] for s in plug.get('skills') or []]} "
                     f"servers={[s['name'] for s in plug.get('mcpServers') or []]} "
                     f"skipped={plug.get('skipped')}")
    try:
        _, tool, token = COLUMN[mode]
        prompt = (SKILL_PROMPT if mode == "skills" else MCP_PROMPT if mode == "mcp"
                  else ROWS_PROMPT if mode == "rows" else REMOTE_PROMPT.format(tool=tool))
        status, resp = api.call("POST", "/v1/responses", {
            "input": prompt, "metadata": {"harness_id": created["id"]}, "stream": False,
            "max_step": 12}, timeout=task_timeout)
        answer = text_of(resp) if status == 200 else ""
        # With --model the row measures THAT model: a turn the gateway served with another one (a
        # fallback, or the base's default) is not a pass for it, whatever the answer says.
        meta = (resp.get("metadata") or {}) if isinstance(resp, dict) else {}
        row["served"] = str(resp.get("model") or "") if isinstance(resp, dict) else ""
        swapped = model and (row["served"] != model or meta.get("requested_model") or meta.get("model_fallback"))
        if status != 200:
            row["outcome"], row["detail"] = "task failed", f"HTTP {status} {str(resp)[:200]}"
        elif swapped:
            row["outcome"] = "other model"
            row["detail"] = f"asked {model}, served {row['served']!r} {meta.get('requested_model') or ''}".strip()
        elif token in answer:
            row["outcome"] = "pass"
            row["detail"] = answer.strip().splitlines()[-1][:200]
        else:
            row["outcome"] = "no token"
            row["detail"] = f"status={resp.get('status')} answer={answer.strip()[:200]!r}"
    finally:
        if not keep:
            api.call("DELETE", f"/v1/harnesses/{created['id']}")
    return row


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--base-url", required=True)
    p.add_argument("--api-key", required=True)
    p.add_argument("--bases", default="all")
    p.add_argument("--mode", default="all", choices=MODES + ["all"])
    p.add_argument("--model", default="")
    p.add_argument("--task-timeout", type=float, default=420.0)
    p.add_argument("--keep", action="store_true")
    p.add_argument("--out", default="")
    a = p.parse_args()

    api = Api(a.base_url, a.api_key, 60.0)
    status, disc = api.call("GET", "/v1/uhp")
    if status != 200 or not (disc.get("capabilities") or {}).get("plugins"):
        print(f"this server does not report the plugins capability (HTTP {status}): {disc}", file=sys.stderr)
        return 2
    print(f"server serves {disc.get('default_version')} · plugins {disc['capabilities']['plugins']} · "
          f"schemas {disc.get('plugin_schemas')}\n")

    bases = BASES if a.bases == "all" else [b.strip() for b in a.bases.split(",") if b.strip()]
    modes = MODES if a.mode == "all" else [a.mode]
    rows = []
    for mode in modes:
        for base in bases:
            t0 = time.time()
            row = run_one(api, base, mode, a.model, a.keep, a.task_timeout)
            row["seconds"] = round(time.time() - t0, 1)
            rows.append(row)
            print(f"{mode:<7} {base:<12} {row['outcome']:<24} {row['seconds']:>6}s  {row['detail'][:120]}")
    print("\nsummary")
    for mode in modes:
        good = [r for r in rows if r["mode"] == mode and r["outcome"] in ("pass", "refused as designed")]
        print(f"  {mode}: {len(good)}/{len([r for r in rows if r['mode'] == mode])} as expected")
    bad = [f"{r['mode']}/{r['base']}: {r['outcome']}" for r in rows
           if r["outcome"] not in ("pass", "refused as designed")]
    if bad:
        print("  not as expected: " + "; ".join(bad))
    if a.out:
        pathlib.Path(a.out).write_text(json.dumps({"target": a.base_url, "rows": rows}, indent=2))
        print(f"\nwrote {a.out}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
