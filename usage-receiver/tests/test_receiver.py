"""The receiver: what it takes, what it passes on, and that nothing of a sender is written anywhere."""
import asyncio
import datetime
import json
import logging
import pathlib
import sys

import httpx
import pytest
from starlette.testclient import TestClient

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "usage-receiver"), str(ROOT / "gateway")]
import receiver  # noqa: E402
import usage_schema as schema  # noqa: E402

NOW = datetime.datetime(2026, 1, 11, 9, tzinfo=datetime.timezone.utc).timestamp()
DOC = {"schema": 1, "install_id": "6f1f1b0e-0c5e-4b7a-8d55-3f0a4d1c2b3a", "day": "2026-01-10", "version": "0.46.15", "os": "linux",
       "arch": "amd64", "deployment": "docker", "tasks": {"completed": 2}, "api_tasks_completed": 0, "by_harness": {"claude": {"completed": 2}},
       "by_model": {"other": 2}, "providers": ["openai"], "harnesses": "1", "api_keys": "0", "workspaces": "1", "features": [],
       "duration": {}, "tokens": {}, "page_steps": {"start": {"studio": "1"}}, "actions": {}, "flows": {}}
ADDRESS = "203.0.113.77"


class Setup:
    def __init__(self, status=200):
        self.passed, self.status, self.now = [], status, NOW

        def posthog(request):
            self.passed.append((str(request.url), json.loads(request.content), dict(request.headers)))
            if isinstance(self.status, Exception):
                raise self.status
            return httpx.Response(self.status)
        self.c = TestClient(receiver.make_app("phc_test", client=httpx.AsyncClient(transport=httpx.MockTransport(posthog)), now=lambda: self.now))

    def send(self, doc=DOC, address=ADDRESS, **kw):
        kw = kw or {"json": doc}
        return self.c.post("/v1/summary", headers={"x-forwarded-for": address}, **kw)


def test_a_summary_is_passed_on_whole_without_a_person_a_place_or_an_address():
    s = Setup()
    r = s.send()
    assert (r.status_code, r.content) == (204, b"")
    url, e, headers = s.passed[0]
    assert url == "https://eu.i.posthog.com/i/v0/e/"
    assert e["distinct_id"] == DOC["install_id"] and e["timestamp"] == "2026-01-10T12:00:00Z"
    p = e["properties"]
    assert p.pop("$process_person_profile") is False and p.pop("$geoip_disable") is True and p.pop("$ip") is None
    assert p == {k: v for k, v in DOC.items() if k != "install_id"}
    assert ADDRESS not in json.dumps([e, headers])


def test_one_install_and_day_is_one_event_even_across_a_restart():
    a, b = Setup(), Setup()
    assert [a.send().status_code, a.send().status_code, b.send().status_code] == [204, 204, 204]
    assert len(a.passed) == 1 and a.passed[0][1]["uuid"] == b.passed[0][1]["uuid"]
    a.send({**DOC, "day": "2026-01-09"})
    assert a.passed[1][1]["uuid"] != a.passed[0][1]["uuid"]


@pytest.mark.parametrize("doc", [{**DOC, "hostname": "db.corp"}, {**DOC, "by_model": {"my-private-model": 1}}, {**DOC, "day": "2026-01-12"},
                                 {**DOC, "day": "2026-01-01"}, {**DOC, "tasks": {"completed": 10**9}}, [], "x", None, {}])
def test_what_is_not_a_summary_is_refused_whole_and_not_repeated(doc):
    s = Setup()
    r = s.send(doc)
    assert (r.status_code, r.content, s.passed) == (422, b"", [])


@pytest.mark.parametrize("raw,status", [(b"{", 422), (b"\xff\xfe", 422), (b"[" * 9000, 422), (b" " * (schema.MAX_BYTES + 1), 413)])
def test_a_body_that_can_not_be_read_is_refused(raw, status):
    s = Setup()
    assert s.send(content=raw).status_code == status and s.passed == []


def test_a_summary_that_could_not_be_passed_on_is_asked_for_again():
    for status in (500, 302, httpx.ConnectError("x")):
        s = Setup(status)
        assert s.send().status_code == 503
        s.status = 200
        assert s.send().status_code == 204 and len(s.passed) == 2


def test_one_address_is_held_to_a_number_a_day_and_cannot_write_itself_another():
    s = Setup()
    for i in range(receiver.PER_ADDRESS_DAY):
        assert s.send(address=f"198.51.100.{i}, {ADDRESS}").status_code == 204
    assert s.send(address=f"198.51.100.250, {ADDRESS}").status_code == 429
    assert s.send(address="192.0.2.1").status_code == 204
    s.now += 86400
    assert s.send().status_code == 204


def test_an_ipv6_sender_is_its_network_and_a_mapped_one_its_ipv4():
    s = Setup()
    for i in range(receiver.PER_ADDRESS_DAY):
        assert s.send(address=f"2001:db8:1:2::{i:x}").status_code == 204
    assert s.send(address="2001:db8:1:2:ffff::1").status_code == 429
    assert s.send(address="2001:db8:1:3::1").status_code == 204
    for _ in range(receiver.PER_ADDRESS_DAY):
        s.send(address=ADDRESS)
    assert s.send(address=f"::ffff:{ADDRESS}").status_code == 429


def test_a_full_table_forgets_the_longest_silent_sender_and_refuses_nobody(monkeypatch):
    monkeypatch.setattr(receiver, "SEEN_MAX", 3)
    monkeypatch.setattr(receiver, "PER_ADDRESS_DAY", 2)
    s = Setup()
    codes = [s.send(address=f"192.0.2.{i}").status_code for i in (1, 1, 1, 2, 3, 1, 4, 5, 1, 2)]
    assert codes == [204, 204, 429, 204, 204, 429, 204, 204, 429, 204]        # 1 keeps being heard and stays held


def _asgi(app, receive):
    """One request straight into the app, whose body arrives as `receive` says; gives the status."""
    said = []

    async def send(m):
        said.append(m)
    scope = {"type": "http", "http_version": "1.1", "method": "POST", "path": "/v1/summary", "raw_path": b"/v1/summary", "root_path": "",
             "scheme": "https", "query_string": b"", "headers": [], "client": ("192.0.2.9", 1), "server": ("x", 443)}

    async def call():
        await app(scope, receive, send)
        return said[0]["status"]
    return call()


def test_a_body_that_does_not_arrive_is_let_go_and_open_requests_are_capped(monkeypatch):
    monkeypatch.setattr(receiver, "BODY_S", 0.2)
    monkeypatch.setattr(receiver, "OPEN_MAX", 2)
    app = receiver.make_app("phc_test", client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200))), now=lambda: NOW)

    async def never():
        await asyncio.sleep(60)

    async def whole():
        return {"type": "http.request", "body": json.dumps(DOC).encode(), "more_body": False}

    async def go():
        slow = [asyncio.create_task(_asgi(app, never)) for _ in range(2)]
        await asyncio.sleep(0.05)
        turned_away = await _asgi(app, whole)
        return turned_away, await asyncio.gather(*slow), await _asgi(app, whole)
    assert asyncio.run(asyncio.wait_for(go(), 5)) == (503, [408, 408], 204)


def test_no_address_and_no_summary_reaches_a_log(caplog, capfd):
    caplog.set_level(logging.DEBUG)
    s = Setup()
    s.send(); s.send({**DOC, "hostname": "db.corp"}); s.send(content=b"{")  # noqa: E702
    s.status = httpx.ConnectError("x")
    s.send({**DOC, "day": "2026-01-09"})
    out = capfd.readouterr()
    # the test's own client logs its call's URL; it is the sender here, not the receiver
    said = out.out + out.err + "\n".join(r.getMessage() for r in caplog.records)
    assert not [x for x in (ADDRESS, DOC["install_id"], "db.corp", "phc_test") if x in said]


def test_it_answers_nothing_else():
    s = Setup()
    assert s.c.get("/v1/summary").status_code == 405 and s.c.get("/docs").status_code == 404 and s.c.get("/healthz").status_code == 200


def test_it_does_not_start_without_its_key(monkeypatch):
    monkeypatch.delenv("HR_USAGE_POSTHOG_KEY", raising=False)
    with pytest.raises(SystemExit):
        receiver.app()
