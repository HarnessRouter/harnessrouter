"""A UHP server that gets a background task's webhook wrong, one way at a time (Tasks §9).

    DEFECT=no_retry PORT=8944 python3 webhook_stub.py
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

DEFECT = os.environ.get("DEFECT", "none")
PORT = int(os.environ.get("PORT", "8944"))
KEY = "stub-key"
RAW = b"a stub's signing secret, 32 byte"

DEFECTS = {
    "none",
    "no_capability",        # reports webhooks false: the checks skip
    "accepts_any_address",  # an ftp address, or one with a password, is taken
    "wrong_param",          # refused, without naming webhook_url
    "not_kept",             # the harness reads back no webhookUrl
    "ignored_in_silence",   # a blocking task's webhook_url is dropped and not named
    "secret_changes",       # every read of the secret makes a new one
    "never_calls",          # the task ends and nobody is told
    "bad_signature",        # signed with the secret's text, not its decoded bytes
    "carries_output",       # the event holds the result
    "new_id_on_retry",      # the retry has another webhook-id
    "repeats_accepted",     # an acknowledged call is sent again
}
assert DEFECT in DEFECTS, f"unknown defect {DEFECT!r}; one of {sorted(DEFECTS)}"

HARNESSES: dict[str, dict] = {"h1": {"id": "h1", "name": "stub", "base": "stub-base", "defaultModel": "m",
                                     "webhookUrl": None}}
RESPONSES: dict[str, dict] = {}


def _deliver(url: str, r: dict) -> None:
    if DEFECT == "never_calls":
        return
    did, accepted = "whd_" + r["id"], 0
    for _ in range(4):
        event = {"type": f"response.{r['status']}", "id": did, "created_at": r["created_at"],
                 "data": {"response_id": r["id"], "status": r["status"], "incomplete_details": None}}
        if DEFECT == "carries_output":
            event["data"]["output"] = r["output"]
        body, ts = json.dumps(event).encode(), str(int(time.time()))
        key = base64.b64encode(RAW) if DEFECT == "bad_signature" else RAW
        mac = hmac.new(key, f"{did}.{ts}.".encode() + body, hashlib.sha256).digest()
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "content-type": "application/json", "webhook-id": did, "webhook-timestamp": ts,
            "webhook-signature": "v1," + base64.b64encode(mac).decode()})
        try:
            urllib.request.urlopen(req, timeout=5).close()
            accepted += 1
        except (urllib.error.URLError, OSError):
            if DEFECT == "new_id_on_retry":
                did = "whd_" + uuid.uuid4().hex
        if accepted > (DEFECT == "repeats_accepted"):
            return
        time.sleep(0.1)


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send(self, status: int, payload: dict):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("uhp-version", "2026-10-19")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def refuse(self, status: int, code: str, param: str | None = None):
        return self.send(status, {"error": {"type": "invalid_request_error", "code": code, "message": "no",
                                            "param": param, "detail": None}})

    def authed(self) -> bool:
        return (self.headers.get("authorization") or "").removeprefix("Bearer ").strip() == KEY

    def do_GET(self):
        p = [x for x in urlsplit(self.path).path.split("/") if x]
        if p == ["v1", "uhp"]:
            return self.send(200, {
                "object": "uhp.discovery", "protocol": "uhp", "versions": ["2026-10-19"],
                "default_version": "2026-10-19", "conformance_class": "full",
                "capabilities": {"harness_management": True, "webhooks": DEFECT != "no_capability"}})
        if not self.authed():
            return self.refuse(401, "invalid_credential")
        if p == ["v1", "webhooks", "secret"]:
            raw = os.urandom(32) if DEFECT == "secret_changes" else RAW
            return self.send(200, {"object": "webhook.secret", "secret": "whsec_" + base64.b64encode(raw).decode(),
                                   "previous_expires_at": None})
        if p == ["v1", "harnesses"]:
            return self.send(200, {"harnesses": [HARNESSES["h1"]]})
        if len(p) == 3 and p[1] == "harnesses" and p[2] in HARNESSES:
            return self.send(200, HARNESSES[p[2]])
        if len(p) == 3 and p[1] == "responses" and p[2] in RESPONSES:
            return self.send(200, RESPONSES[p[2]])
        return self.refuse(404, "not_found")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        if not self.authed():
            return self.refuse(401, "invalid_credential")
        p = [x for x in urlsplit(self.path).path.split("/") if x]
        url, background = str(body.get("webhook_url") or ""), bool(body.get("background"))
        u = urlsplit(url)
        if (url and (background or p[1] == "harnesses") and DEFECT != "accepts_any_address"
                and (u.scheme not in ("http", "https") or "@" in u.netloc)):
            return self.refuse(400, "invalid_input", None if DEFECT == "wrong_param" else "webhook_url")
        if p == ["v1", "harnesses"]:
            hid = "h_" + uuid.uuid4().hex[:8]
            HARNESSES[hid] = {"id": hid, "name": body.get("name"), "base": body.get("base"), "defaultModel": "m",
                              "webhookUrl": None if DEFECT == "not_kept" else url or None}
            return self.send(200, HARNESSES[hid])
        if p != ["v1", "responses"]:
            return self.refuse(404, "not_found")
        ignored = ["webhook_url"] if url and not background and DEFECT != "ignored_in_silence" else []
        r = {"id": f"resp_{uuid.uuid4().hex[:10]}", "object": "response", "status": "completed", "model": "m",
             "created_at": int(time.time()), "error": None, "incomplete_details": None,
             "output": [{"id": "msg_1", "type": "message", "role": "assistant", "status": "completed", "content": [
                 {"type": "output_text", "text": str(body.get("input")).split(": ")[-1], "annotations": []}]}],
             "metadata": {"harness_id": "h1", **({"ignored_fields": ignored} if ignored else {})}}
        RESPONSES[r["id"]] = r
        if background and url:
            threading.Thread(target=_deliver, args=(url, r), daemon=True).start()
        return self.send(200, {**r, "status": "in_progress"} if background else r)

    def do_DELETE(self):
        p = [x for x in urlsplit(self.path).path.split("/") if x]
        if self.authed() and len(p) == 3 and HARNESSES.pop(p[2], None):
            return self.send(200, {"id": p[2], "deleted": True})
        return self.refuse(404, "not_found")


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
