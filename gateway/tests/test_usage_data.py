"""The daily usage summary: what it can hold, when it is counted and sent, and who may decide (docs/usage-data.md)."""
import asyncio
import datetime
import json
import logging
import uuid

import pytest
from fastapi.testclient import TestClient

import app as gw
import usage_data
import usage_schema as schema

T0 = datetime.datetime(2026, 1, 10, 12, 0, tzinfo=datetime.timezone.utc).timestamp()
DAY = 86400
SECRETS = ("Acme", "sk-live-123", "/home/ann/plan.docx", "ann@example.com", "my-private-model", "10.0.0.7", "db.corp.internal")


class Install:
    """An install with a clock of its own, whose sender records what it was given."""

    def __init__(self, tmp_path, env=None, have=None, answers=None, **kw):
        self.t, self.sent, self.answers = T0, [], list(answers or [])
        self.have = {"providers": [], "harnesses": 0, "api_keys": 0, "workspaces": 1, **(have or {})}
        self.path = tmp_path / "usage-data.json"

        async def facts():
            return self.have

        async def send(doc):
            self.sent.append(doc)
            a = self.answers.pop(0) if self.answers else True
            if isinstance(a, Exception):
                raise a
            return a
        self.make = lambda: usage_data.UsageData(str(self.path), facts, env=env or {}, send=send, now=lambda: self.t, **kw)
        self.u = self.make()
        self.u._jitter = 0

    def run(self, coro):
        return asyncio.run(coro)

    def turn(self, status="completed", rid=None, **kw):
        self.u.task_ended(rid or uuid.uuid4().hex, status, **{"harness": "claude", "model": "claude-sonnet-5.5", "seconds": 30,
                                                              "tokens": 20_000, **kw})

    def after(self, seconds):
        self.t += seconds
        self.run(self.u.tick())


@pytest.fixture
def install(tmp_path):
    return Install(tmp_path)


def test_nothing_is_counted_or_sent_before_the_notice_is_answered(install):
    install.turn()
    install.u.report({"actions": {"run_task": 1}})
    install.after(3 * DAY)
    assert install.sent == [] and not install.path.exists()
    assert install.run(install.u.view())["state"] == "ask"
    install.run(install.u.answer(True))
    assert install.run(install.u.view())["next"]["tasks"]["completed"] == 0      # what came before is not counted later


def test_the_first_summary_leaves_a_day_after_the_answer_and_holds_that_day(install):
    install.run(install.u.answer(True))
    install.turn()
    install.after(23 * 3600)
    assert install.sent == []
    install.after(2 * 3600)
    assert [d["day"] for d in install.sent] == ["2026-01-10"]
    assert install.sent[0]["tasks"] == {"completed": 1, "failed": 0, "cancelled": 0, "incomplete": 0}
    install.after(3600)
    assert len(install.sent) == 1                                                # one a day


def test_a_full_summary_holds_exactly_the_listed_fields_and_nothing_a_person_wrote(install):
    install.have.update(providers=["openai", "Acme gateway"], harnesses=3, api_keys=1, workspaces=9)
    install.run(install.u.answer(True))
    install.turn(api=True, features=["mcp", "Acme"])
    install.turn("failed", harness="Acme", model="my-private-model", seconds=4000, tokens=5_000_000)
    install.u.report({"page_steps": {"start": {"studio": 3}}, "actions": {"run_task": 7}, "flows": {"new_harness": {"page_opened": 2}}})
    install.after(DAY)
    doc = install.sent[0]
    schema.check(doc)
    assert set(doc) == set(schema.FIELDS)
    assert doc["by_harness"] == {"claude": {"completed": 1}, "other": {"failed": 1}}
    assert doc["by_model"] == {"claude-sonnet-5.5": 1, "other": 1}
    assert doc["providers"] == ["custom", "openai"]
    assert (doc["harnesses"], doc["api_keys"], doc["workspaces"]) == ("2-5", "1", "6+")
    assert doc["features"] == ["mcp"] and doc["api_tasks_completed"] == 1
    assert doc["duration"] == {"10s_to_60s": 1, "over_10m": 1} and doc["tokens"] == {"10k_to_100k": 1, "over_1m": 1}
    assert doc["page_steps"] == {"start": {"studio": "2-5"}} and doc["actions"] == {"run_task": "6-20"}
    text = json.dumps(doc) + install.path.read_text()
    assert not [s for s in SECRETS if s in text]


def test_a_summary_without_the_journey_fields_is_whole(tmp_path):
    i = Install(tmp_path, journey=False)
    i.run(i.u.answer(True))
    i.u.report({"actions": {"run_task": 1}})
    i.after(DAY)
    assert set(i.sent[0]) == set(schema.FIELDS) - set(schema.JOURNEY)
    schema.check(i.sent[0])


@pytest.mark.parametrize("change", [
    {"hostname": "db.corp.internal"}, {"install_id": "db.corp.internal"}, {"by_model": {"my-private-model": 1}},
    {"by_harness": {"Acme": {"completed": 1}}}, {"by_harness": {"claude": {"Acme": 1}}}, {"providers": ["Acme"]},
    {"version": "acme-build"}, {"day": "2026-1-1"}, {"schema": True}, {"tasks": {"completed": -1}},
    {"tasks": {"completed": 1.5}}, {"tasks": {"completed": True}}, {"tasks": {"completed": 10**9}},
    {"harnesses": "17"}, {"page_steps": {"/studio/hns_1": {"start": "1"}}}, {"page_steps": {"start": {"studio": 3}}},
    {"actions": {"Send to Acme": "1"}}, {"flows": {"new_harness": {"Acme": 1}}}, {"features": ["mcp", "mcp"]},
])
def test_a_summary_with_anything_not_listed_is_refused(install, change):
    install.run(install.u.answer(True))
    doc = install.run(install.u.summary("2026-01-10"))
    schema.check(doc)
    with pytest.raises(schema.Refused) as e:
        schema.check({**doc, **change})
    assert not [s for s in SECRETS if s in str(e.value)]
    with pytest.raises(schema.Refused):
        schema.check({k: v for k, v in doc.items() if k != (set(change) & set(doc) or {"day"}).pop()})


def test_switching_off_stops_at_once_and_deletes_the_counts_and_the_id(install):
    install.run(install.u.answer(True))
    install.turn()
    first = install.u._s["install_id"]
    install.run(install.u.flush())
    install.run(install.u.answer(False))
    install.turn()
    install.after(5 * DAY)
    assert install.sent == [] and json.loads(install.path.read_text()) == {"choice": "off", "days": {}}
    assert first not in install.path.read_text()
    install.run(install.u.answer(True))
    assert install.u._s["install_id"] != first


def test_switching_off_while_a_summary_is_on_its_way_keeps_nothing_of_it(install):
    install.run(install.u.answer(True))
    install.turn()

    async def slow(doc):
        await install.u.answer(False)
        return True
    install.u._send = slow
    install.after(DAY)
    assert json.loads(install.path.read_text()) == {"choice": "off", "days": {}}


def test_three_tries_an_hour_apart_and_then_the_day_is_dropped(tmp_path):
    i = Install(tmp_path, answers=[False, OSError("unreachable"), False])
    i.run(i.u.answer(True))
    i.after(DAY)
    i.after(60)
    assert len(i.sent) == 1
    i.after(3600)
    i.u = i.make()                      # a restart does not start the tries over
    i.u._jitter = 0
    i.after(3600)
    i.after(3600)
    assert len(i.sent) == 3
    i.after(3600)
    assert len(i.sent) == 3 and "2026-01-10" not in i.u._s["days"]


def test_a_day_nobody_could_send_for_long_is_dropped(install):
    install.run(install.u.answer(True))
    install.turn()
    install.after(9 * DAY)
    assert install.sent == []


def test_counts_that_could_not_be_read_are_not_sent_as_zero(install):
    install.run(install.u.answer(True))
    install.turn()

    async def down():
        raise OSError("store")
    install.u._facts = down
    with pytest.raises(OSError):
        install.after(DAY)
    assert install.sent == [] and "2026-01-10" in install.u._s["days"]


@pytest.mark.parametrize("env,mode,by", [
    ({}, "", ""), ({"DO_NOT_TRACK": "0"}, "", ""), ({"DO_NOT_TRACK": "1"}, "off", "DO_NOT_TRACK"),
    ({"DO_NOT_TRACK": "true", "HR_USAGE_DATA": "preview"}, "off", "DO_NOT_TRACK"),
    ({"HR_USAGE_DATA": "off"}, "off", "HR_USAGE_DATA"), ({"HR_USAGE_DATA": "on"}, "off", "HR_USAGE_DATA"),
    ({"HR_USAGE_DATA": "yes please"}, "off", "HR_USAGE_DATA"), ({"HR_USAGE_DATA": "Preview"}, "preview", "HR_USAGE_DATA")])
def test_a_variable_wins_over_the_switch_and_never_turns_sending_on(env, mode, by):
    assert usage_data.controls(env) == (mode, by)


def test_a_variable_that_turns_it_off_holds_against_an_earlier_yes(tmp_path):
    i = Install(tmp_path)
    i.run(i.u.answer(True))
    off = Install(tmp_path, env={"DO_NOT_TRACK": "1"})
    off.turn()
    off.after(2 * DAY)
    v = off.run(off.u.view())
    assert (v["state"], v["controlled_by"], v["install_id"], off.sent) == ("off", "DO_NOT_TRACK", "", [])
    with pytest.raises(usage_data.Refused):
        off.run(off.u.answer(True))


def test_a_preview_goes_to_the_log_and_nowhere_else(tmp_path, capsys):
    i = Install(tmp_path, env={"HR_USAGE_DATA": "preview"})
    i.turn()
    i.after(DAY)
    line = next(x for x in capsys.readouterr().out.splitlines() if "nothing is sent" in x)
    schema.check(json.loads(line.split("sent: ", 1)[1]))
    assert i.sent == [] and not i.path.exists()


@pytest.mark.parametrize("text", ["{", "[]", '{"choice":"on"}', '{"choice":"on","install_id":"host-1","at":1,"days":{},"seen":[]}'])
def test_a_setting_that_can_not_be_read_is_off(tmp_path, text):
    (tmp_path / "usage-data.json").write_text(text)
    i = Install(tmp_path)
    i.turn()
    i.after(2 * DAY)
    assert i.sent == [] and i.run(i.u.view())["state"] == "off"
    i.run(i.u.answer(True))
    assert i.run(i.u.view())["state"] == "on"


def test_an_answer_that_could_not_be_kept_is_not_taken(install, monkeypatch):
    monkeypatch.setattr(install.u, "_write", lambda *a: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(OSError):
        install.run(install.u.answer(True))
    assert not install.u.on and install.run(install.u.view())["state"] == "ask"


def test_a_turn_is_counted_once_and_a_live_one_not_at_all(install):
    install.run(install.u.answer(True))
    install.turn(rid="resp_1")
    install.turn("cancelled", rid="resp_1")
    install.turn("running", rid="resp_2")
    assert install.u._s["days"]["2026-01-10"]["tasks"] == {"completed": 1}


def test_first_setup_is_counted_once_and_never_on_an_install_that_was_set_up_before(tmp_path):
    i = Install(tmp_path)
    i.run(i.u.answer(True))
    for _ in range(2):
        i.u.task_started()
        i.turn()
        i.u.report({"flows": {"first_setup": {"console_opened": 4}}})
    assert i.u._s["days"]["2026-01-10"]["flows"] == {"first_setup": {"task_started": 1, "task_completed": 1, "console_opened": 1}}
    (tmp_path / "b").mkdir()
    old = Install(tmp_path / "b", have={"harnesses": 2})
    old.run(old.u.answer(True))
    old.u.task_started()
    old.turn(api=True)
    assert old.u._s["days"]["2026-01-10"]["flows"] == {"build_api": {"api_task_completed": 1}}


@pytest.mark.parametrize("doc", [
    [], {"url": 1}, {"actions": {"Buy Acme": 1}}, {"actions": {"run_task": 0}}, {"actions": {"run_task": 10**6}},
    {"actions": {"run_task": "1"}}, {"page_steps": {"start": {"/studio/hns_1": 1}}}, {"page_steps": {"start": 1}},
    {"flows": {"new_harness": {"nope": 1}}}, {"actions": {"run_task": 1}, "flows": {"nope": {}}}])
def test_a_report_with_anything_not_listed_counts_nothing(install, doc):
    install.run(install.u.answer(True))
    with pytest.raises(usage_data.Refused):
        install.u.report(doc)
    d = install.u._s["days"]["2026-01-10"]
    assert (d["page_steps"], d["actions"], d["flows"]) == ({}, {}, {})


def test_reports_are_held_to_a_number_a_minute(install):
    install.run(install.u.answer(True))
    for _ in range(usage_data.REPORTS_PER_MIN):
        install.u.report({"actions": {"run_task": 1}})
    with pytest.raises(usage_data.Refused):
        install.u.report({"actions": {"run_task": 1}})
    install.t += 61
    install.u.report({"actions": {"run_task": 1}})


def test_the_names_file_holds_every_name_the_gateway_has():
    """A receiver keeps the names of every release, so a name leaves this file never and joins it with the catalog."""
    assert set(gw._MODEL_CATALOG) <= schema.HARNESSES
    assert set(gw._catalog_canonicals()) <= schema.MODELS
    assert set(gw._PROVIDER_CATALOG) <= schema.PROVIDERS


def test_the_page_that_explains_it_names_every_field():
    import pathlib
    page = (pathlib.Path(gw.__file__).parent.parent / "docs" / "usage-data.md").read_text()
    names = [*schema.FIELDS, *schema.PAGES, *schema.ACTIONS, *schema.FLOWS, *(s for f in schema.FLOWS.values() for s in f), *schema.FEATURES]
    assert [n for n in names if f"`{n}`" not in page] == []


def test_the_console_counts_the_listed_names_and_each_of_them_somewhere():
    import pathlib
    import re
    src = pathlib.Path(gw.__file__).parent.parent / "ui" / "src"
    lib = (src / "lib" / "usage-data.ts").read_text()

    def union(name):
        return re.findall(r"'([a-z_]+)'", re.search(rf"export type {name} = ([^;]+);", lib).group(1))
    assert union("Page") == list(schema.PAGES) and union("Action") == list(schema.ACTIONS)
    flows = {k: tuple(re.findall(r"'([a-z_]+)'", v)) for k, v in
             re.findall(r"^  (\w+): \[([^\]]+)\]", re.search(r"FLOWS = \{(.+?)\n\}", lib, re.S).group(1), re.M)}
    server = {"first_setup": ("task_started", "task_completed"), "build_api": ("api_task_completed",)}
    assert {k: v + server.get(k, ()) for k, v in flows.items()} == schema.FLOWS
    code = "\n".join(p.read_text() for p in src.rglob("*.ts*") if ".test." not in p.name)
    assert set(re.findall(r"countAction\('(\w+)'\)", code)) == set(schema.ACTIONS)
    assert set(re.findall(r"countStep\('(\w+)', '(\w+)'\)", code)) == {(f, s) for f, steps in flows.items() for s in steps}


@pytest.mark.parametrize("again", ["the person presses again", "the background loop"])
def test_an_off_that_was_not_saved_is_written_later_and_holds_after_a_restart(install, monkeypatch, again):
    install.run(install.u.answer(True))
    assert install.make().on
    write, fail = install.u._write, [True]

    def full(*a):
        if fail:
            raise OSError("full")
        write(*a)
    monkeypatch.setattr(install.u, "_write", full)
    with pytest.raises(OSError):
        install.run(install.u.answer(False))
    assert not install.u.on and install.make().on             # the file still says on
    with pytest.raises(OSError):
        install.run(install.u.answer(False) if "person" in again else install.u.flush())
    fail.clear()
    install.run(install.u.answer(False) if "person" in again else install.u.flush())
    after = install.make()
    assert not after.on and install.run(after.view())["state"] == "off" and install.run(after.view())["install_id"] == ""


# ── in the gateway ───────────────────────────────────────────────────────────────────────────
SIGNED_IN = {"x-harness-internal": "test-internal-key", "x-harness-org": "local", "x-harness-member": "local"}


@pytest.fixture
def live(tmp_path, monkeypatch):
    u = usage_data.UsageData(str(tmp_path / "usage-data.json"), gw._usage_facts, env={})
    monkeypatch.setattr(gw, "_usage", u)
    return u


def test_only_the_signed_in_console_may_read_decide_or_count(live):
    c = TestClient(gw.app)
    key = c.post("/v1/orgs/local/keys", json={"name": "k"}, headers=SIGNED_IN).json()
    token = next(v for v in key.values() if isinstance(v, str) and v.startswith("sk-"))
    wrong = {"nobody": {}, "an API key": {"authorization": f"Bearer {token}"},
             "a key beside the console's": {**SIGNED_IN, "authorization": f"Bearer {token}"},
             "a service": {"x-harness-internal": "test-internal-key"}, "a wrong key": {**SIGNED_IN, "x-harness-internal": "x"}}
    for who, h in wrong.items():
        for call in (lambda: c.get("/v1/usage-data", headers=h), lambda: c.put("/v1/usage-data", json={"on": True}, headers=h),
                     lambda: c.post("/v1/usage-data/counts", json={}, headers=h)):
            assert call().status_code == 401, who
    assert not live.on
    r = c.put("/v1/usage-data", json={"on": True}, headers=SIGNED_IN)
    assert r.status_code == 200 and r.json()["state"] == "on"
    schema.check(r.json()["next"])
    assert c.post("/v1/usage-data/counts", json={"actions": {"run_task": 1}}, headers=SIGNED_IN).status_code == 204
    assert c.post("/v1/usage-data/counts", json={"actions": {"Acme": 1}}, headers=SIGNED_IN).status_code == 400
    assert c.put("/v1/usage-data", json={"on": "yes"}, headers=SIGNED_IN).status_code == 400


def test_a_turns_record_is_counted_when_it_ends_and_never_named(live):
    async def go():
        await live.answer(True)
        gw._usage_turn_started("resp_u1", {"via": "api_key"}, {"kit": "acme-kit", "skills": '[{"name":"Acme"}]'})
        rec = {"id": "resp_u1", "model": "claude", "_backend": "claude", "usage": {"total_tokens": 500}, "output": ["Acme plan"],
               "_input": ["sk-live-123"]}
        await gw._resp_put("resp_u1", rec, "local", "sess_u1", None, "in_progress", 1.0, True)
        await gw._resp_put("resp_u1", rec, "local", "sess_u1", None, "completed", 1.0, True)
        await gw._resp_put("resp_u1", rec, "local", "sess_u1", None, "completed", 1.0, True)
        await live.flush()
    asyncio.run(go())
    d = next(iter(live._s["days"].values()))
    assert d["tasks"] == {"completed": 1} and d["api"] == 1 and d["features"] == ["skills", "starter_kits"]
    assert d["by_model"] == {gw._MODEL_CATALOG["claude"]["default"]: 1}
    text = open(live._path).read()
    assert "resp_u1" not in text and "Acme" not in text and "sk-live" not in text


@pytest.mark.parametrize("via", ["api_key", "console"])
def test_a_whole_turn_through_the_api_is_counted_with_what_its_harness_uses(live, monkeypatch, via):
    org, hid = "org.usage." + uuid.uuid4().hex, "chrn_" + uuid.uuid4().hex

    async def principal(_):
        return {"org": org, "member": "ann@example.com", **({"via": "api_key"} if via == "api_key" else {})}

    async def chain(*_, **__):
        return ["fixture"]

    async def none(*_, **__):
        return None

    async def execute(tr, **kwargs):
        tr.output.append({"id": "msg_0", "type": "message", "status": "completed", "role": "assistant",
                          "content": [{"type": "output_text", "text": "Acme plan", "annotations": []}]})
        return "completed", [], {"status": "done"}
    for name, f in {"_principal": principal, "_resolve_chain": chain, "_resp_execute": execute, "_mapped_integration_conn": none}.items():
        monkeypatch.setattr(gw, name, f)

    async def before():
        await gw.BACKING.graph.upsert("Harness", hid, {
            "org": org, "member": "ann@example.com", "workspace": "", "name": "Acme", "base": "claude-code", "custom": "1", "deleted": "0",
            "skills": '[{"id": "s", "name": "Acme"}]'})
        await live.answer(True)
    asyncio.run(before())
    r = TestClient(gw.app).post("/v1/responses", json={"input": "Acme plan", "model": "claude-opus-5.6", "metadata": {"harness_id": hid}})
    assert r.status_code == 200, r.text
    d = next(iter(live._s["days"].values()))
    assert d["tasks"] == {"completed": 1} and d["by_harness"] == {"claude": {"completed": 1}} and d["by_model"] == {"claude-opus-5.6": 1}
    assert d["api"] == (1 if via == "api_key" else 0) and d["features"] == ["skills"]
    assert "Acme" not in json.dumps(live._s) and hid not in json.dumps(live._s) and r.json()["id"] not in json.dumps(live._s)


def test_counting_that_fails_never_reaches_the_turn(live, monkeypatch):
    live.on = True
    monkeypatch.setattr(live, "task_ended", lambda *a, **k: 1 / 0)
    monkeypatch.setattr(live, "task_started", lambda: 1 / 0)
    gw._usage_turn_started("resp_u2", {}, None)
    gw._usage_turn_ended("resp_u2", {"_backend": "claude"}, "completed")


def test_the_access_log_leaves_the_count_reports_out():
    log = logging.getLogger("uvicorn.access")
    rec = lambda path: logging.LogRecord("uvicorn.access", 20, "", 0, "", ("1.2.3.4", "POST", path, "1.1", 204), None)   # noqa: E731
    assert not log.filter(rec("/v1/usage-data/counts")) and log.filter(rec("/v1/usage-data"))


def test_the_sender_follows_no_redirect_and_reads_no_answer(monkeypatch):
    import httpx
    seen = []

    def answer(request):
        seen.append(str(request.url))
        return httpx.Response(302 if len(seen) == 1 else 200, headers={"location": "https://elsewhere.example/"}, content=b"x")
    real = httpx.AsyncClient
    monkeypatch.setattr(usage_data.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(answer), **k))
    assert asyncio.run(usage_data.post({"a": 1})) is False
    assert asyncio.run(usage_data.post({"a": 1})) is True
    assert seen == [usage_data.URL] * 2 and usage_data.URL.startswith("https://")
