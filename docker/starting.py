"""What this instance answers on its port while its agents install, before the console is up: a page for a person and
a 503 with Retry-After for a program, both with the real count. entrypoint.sh starts it before the installs, as a uid
that owns nothing and with an empty environment, and stops it when the console takes the port.

    python3 -I starting.py <port> <progress folder> <wordmark.svg>

The progress folder is written by entrypoint.sh: `total` (how many agents this start looks at), `seen` (one line for
each it has come to) and `now/` (a file for each one being installed). Stdlib only."""
import contextlib
import http.server
import json
import pathlib
import sys
import threading

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Getting ready | HarnessRouter</title><link rel="icon" href="data:,">
<noscript><meta http-equiv="refresh" content="10"></noscript>
<style>
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:40px 16px 56px;background:#fff;color:#1d1d1f;
font:14px/1.5 Geist,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;-webkit-font-smoothing:antialiased}
body:before{content:"";position:fixed;inset:0;pointer-events:none;
background:linear-gradient(rgba(40,90,255,.06) 1px,transparent 1px) 0 0/28px 28px,linear-gradient(90deg,rgba(40,90,255,.06) 1px,transparent 1px) 0 0/28px 28px;
-webkit-mask-image:radial-gradient(ellipse 75% 65% at 50% 40%,#000 25%,transparent 78%);mask-image:radial-gradient(ellipse 75% 65% at 50% 40%,#000 25%,transparent 78%)}
main{position:relative;width:100%;max-width:384px;padding:24px 28px;background:#fff;border:1px solid #e8e8ec;border-radius:20px;box-shadow:0 24px 60px -36px rgba(30,60,160,.35)}
.logo{height:40px;margin:-4px 0 20px;display:flex;align-items:center}
.logo svg{display:block;height:30px;width:auto;margin-left:-2px}
h1{font-size:22px;font-weight:600;letter-spacing:-.02em;line-height:1.2;margin:0 0 6px}
p{color:#5b5b64;margin:0 0 20px;text-wrap:pretty}
progress{display:block;width:100%;height:6px;border:0;border-radius:3px;overflow:hidden;background:#ececf0;appearance:none;-webkit-appearance:none}
progress::-webkit-progress-bar{background:#ececf0}
progress::-webkit-progress-value{background:#285aff;transition:width .4s}
progress::-moz-progress-bar{background:#285aff}
.row{display:flex;justify-content:space-between;gap:16px;margin-top:10px;font-size:13px;color:#5b5b64;min-height:20px}
#now{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#count{flex:none;font-variant-numeric:tabular-nums}
</style></head><body><main>
<div class="logo">__LOGO__</div>
<h1>Installing your agents</h1>
<p>This page opens the console when they are ready.</p>
<div id="bar" hidden><progress id="p" aria-label="Agents done"></progress>
<div class="row"><span id="now"></span><span id="count" role="status"></span></div></div>
</main><script>
function show(s){if(!s.total)return;bar.hidden=false;p.max=s.total;p.value=s.done;now.textContent=s.now||"";count.textContent=s.done+" of "+s.total}
var bar=document.getElementById("bar"),p=document.getElementById("p"),now=document.getElementById("now"),count=document.getElementById("count");
show(__STATE__);
setInterval(function(){fetch("/starting.json",{cache:"no-store"}).then(function(r){
if(r.status!==503)return location.reload();return r.json().then(show)}).catch(function(){})},3000);
</script></body></html>
"""


def state(folder: pathlib.Path) -> dict:
    """The counts as they are on disk now; no count when they can't be read, never a guess."""
    out: dict = {"status": "starting"}
    try:
        total = int((folder / "total").read_text())
        seen = len((folder / "seen").read_text().splitlines())
    except (OSError, ValueError):
        return out
    if total > 0:
        busy = []
        try:
            for f in sorted((folder / "now").iterdir()):
                with contextlib.suppress(OSError):         # it ended while we looked
                    busy.append(f.read_text().strip())
        except OSError:
            pass
        out.update(done=min(max(seen - len(busy), 0), total), total=total, now=", ".join(b for b in busy if b))
    return out


def handler(folder: pathlib.Path, logo: str) -> type:
    class Starting(http.server.BaseHTTPRequestHandler):
        timeout = 15
        server_version, sys_version = "HarnessRouter", ""

        def log_message(self, *_a) -> None:
            return

        def _answer(self) -> None:
            s = state(folder)
            path = self.path.split("?")[0]
            if path == "/starting.json":
                kind, body = "application/json", json.dumps(s)
            elif self.command in ("GET", "HEAD") and "text/html" in (self.headers.get("accept") or ""):
                # "<" is written as an escape: the state sits inside the page's script.
                kind = "text/html; charset=utf-8"
                body = PAGE.replace("__LOGO__", logo).replace("__STATE__", json.dumps(s).replace("<", "\\u003c"))
            else:
                count = f" {s['done']} of {s['total']} are done." if "total" in s else ""
                kind = "application/json"
                body = json.dumps({"error": {"code": "starting", "message": f"This instance is still installing its agents.{count}"}})
            data = body.encode()
            self.send_response(503)
            for k, v in (("content-type", kind), ("content-length", str(len(data))), ("retry-after", "15"),
                         ("cache-control", "no-store"), ("connection", "close"), ("x-content-type-options", "nosniff"),
                         ("x-frame-options", "DENY")):
                self.send_header(k, v)
            self.end_headers()
            self.close_connection = True
            if self.command != "HEAD":
                self.wfile.write(data)

        do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _answer  # noqa: N815

    return Starting


class Server(http.server.ThreadingHTTPServer):
    """One thread for each connection, up to MOST of them; one more is closed unanswered."""
    MOST = 64
    daemon_threads = True

    def __init__(self, *a) -> None:
        self._free = threading.BoundedSemaphore(self.MOST)
        super().__init__(*a)

    def process_request(self, request, client_address) -> None:
        if not self._free.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._free.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._free.release()


def main() -> None:
    port, folder, mark = int(sys.argv[1]), pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
    try:
        logo = mark.read_text()
    except OSError:
        logo = ""
    Server(("0.0.0.0", port), handler(folder, logo)).serve_forever()


if __name__ == "__main__":
    main()
