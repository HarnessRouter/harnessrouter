"""runner/public_web.py: a fetch reaches public addresses only, decided at the connection. A stand-in server on loopback counts what
arrives. A name is given a public address, and the connection to that one address is led to the stand-in, so every refusal has a
fetch beside it that works."""
import asyncio
import http.server
import pathlib
import sys
import threading

import httpcore
import httpx
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import public_web as pw  # noqa: E402

PUBLIC = "93.184.216.34"
INSIDE = ("127.0.0.1", "127.8.8.8", "0.0.0.0", "10.0.0.5", "172.16.0.1", "192.168.1.1", "169.254.169.254", "168.63.129.16", "100.64.0.1",
          "100.100.100.200", "224.0.0.1", "::1", "::", "fe80::1", "fe80::1%eth0", "fd00:ec2::254", "fc00::1", "::ffff:127.0.0.1",
          "::ffff:10.0.0.5", "64:ff9b::7f00:1", "2002:7f00:1::", "::7f00:1")


@pytest.mark.parametrize("addr", INSIDE)
def test_an_inside_address_is_internal(addr):
    assert pw.internal(addr)


@pytest.mark.parametrize("addr", (PUBLIC, "8.8.8.8", "2606:4700:4700::1111", "::ffff:8.8.8.8"))
def test_a_public_address_is_not(addr):
    assert not pw.internal(addr)


@pytest.fixture
def stand():
    """(port, the paths that were asked for)."""
    asked = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            to = self.path.removeprefix("/go?") if self.path.startswith("/go?") else ""
            self.send_response(302 if to else 200)
            if to:
                self.send_header("Location", to)
            self.send_header("Content-Length", "0" if to else "5")
            self.end_headers()
            if not to:
                self.wfile.write(b"hello")

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], asked
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def names(monkeypatch):
    """What each name answers, one list for each lookup, the last one kept; PUBLIC leads to the stand-in."""
    table, seen = {}, []
    real_lookup, real_connect = pw.lookup, httpcore.AnyIOBackend.connect_tcp

    async def lookup(host, port):
        if host not in table:
            return await real_lookup(host, port)
        seen.append(host)
        return table[host].pop(0) if len(table[host]) > 1 else table[host][0]

    async def connect(self, host, port, *a, **k):
        return await real_connect(self, "127.0.0.1" if host == PUBLIC else host, port, *a, **k)

    monkeypatch.setattr(pw, "lookup", lookup)
    monkeypatch.setattr(httpcore.AnyIOBackend, "connect_tcp", connect)
    return table, seen


def get(url, follow=False):
    async def go():
        async with pw.client(timeout=5, user_agent="t") as c:
            return await c.get(url, follow_redirects=follow)
    return asyncio.run(go())


def test_a_public_name_is_fetched_from_the_address_that_was_checked(stand, names):
    port, asked = stand
    table, seen = names
    table["site.example"] = [[PUBLIC], ["127.0.0.1"]]          # a second lookup would lead inside
    assert get(f"http://site.example:{port}/page").text == "hello"
    assert asked == ["/page"] and seen == ["site.example"]     # looked up once


@pytest.mark.parametrize("host", ("127.0.0.1", "localhost", "[::ffff:127.0.0.1]", "2130706433", "0.0.0.0"))
def test_loopback_is_refused_in_every_spelling(stand, names, host):
    port, asked = stand
    with pytest.raises(httpx.ConnectError):
        get(f"http://{host}:{port}/secret")
    assert asked == []


@pytest.mark.parametrize("answer", (["127.0.0.1"], ["10.0.0.5"], ["169.254.169.254"], ["::1"], [PUBLIC, "127.0.0.1"]))
def test_a_name_that_leads_inside_is_refused_also_with_a_public_answer_beside_it(stand, names, answer):
    port, asked = stand
    names[0]["inside.example"] = [answer]
    with pytest.raises(httpx.ConnectError, match="public internet"):
        get(f"http://inside.example:{port}/secret")
    assert asked == []


def test_a_redirect_is_decided_like_a_first_address(stand, names):
    port, asked = stand
    names[0].update({"site.example": [[PUBLIC]], "other.example": [[PUBLIC]], "inside.example": [["127.0.0.1"]]})
    assert get(f"http://site.example:{port}/go?http://other.example:{port}/page", follow=True).text == "hello"
    assert asked.pop() == "/page"
    for to in (f"http://127.0.0.1:{port}/secret", f"http://inside.example:{port}/secret"):
        with pytest.raises(httpx.ConnectError, match="public internet"):
            get(f"http://site.example:{port}/go?{to}", follow=True)
    assert "/secret" not in asked


def test_a_proxy_in_the_environment_is_not_used(stand, names, monkeypatch):
    port, asked = stand
    names[0]["site.example"] = [[PUBLIC]]
    for n in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(n, "http://127.0.0.1:9")
    for n in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(n, raising=False)
    assert get(f"http://site.example:{port}/page").text == "hello" and asked == ["/page"]
