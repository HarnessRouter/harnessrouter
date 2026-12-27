"""A kit can declare the variables its harness starts with (kit.json harness.env): names to plain
values, stored on the new harness through the check any harness's variables go through, where the
person sees them and can change them. They are not for secrets. A kit whose variables are refused
is not added, the refusal names the variable, and nothing of the kit is made. A kit without the
field, and a harness that already exists, are exactly as before."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import app as gw  # noqa: E402
from test_kit_environment import CAD, PLAIN, REC, _envs, _launch, _Req, world  # noqa: E402,F401

OFF = {"DO_NOT_TRACK": "1", "CAD_TELEMETRY": "0"}


def _kit(env, base=None):
    kit = json.loads(json.dumps(base or {"id": "vars", "title": "Vars", "harness": {"name": "Vars", "mcp_servers": [],
                                                                                    "recommended": REC}}))
    kit["harness"]["env"] = env
    return kit


def _with(monkeypatch, *kits):
    monkeypatch.setattr(gw, "_kits", lambda: {"slides": PLAIN, **{k["id"]: k for k in kits}})


def _refused(kid):
    with pytest.raises(HTTPException) as e:
        _launch(kid)
    return e.value


def test_the_kits_variables_are_on_the_new_harness_and_reach_a_task_as_plain_values(world, monkeypatch):
    store, _, _, _ = world
    _with(monkeypatch, _kit(OFF))
    out = _launch("vars")
    hv = store[out["harnessId"]]
    assert out["created"] and json.loads(hv["env"]) == OFF
    assert out["harness"]["env"] == OFF                       # shown on the harness, as any variable is
    values, secret = asyncio.run(gw._harness_env(hv, "org.a", {}))
    assert values == OFF and secret == []                    # literals: nothing is redacted, nothing looked up


def test_they_come_with_the_kits_environment_on_one_add(world, monkeypatch):
    store, _, runner, _ = world
    _with(monkeypatch, _kit(OFF, CAD))
    out = _launch("cad")
    (eid, _), = _envs(store).items()
    assert store[out["harnessId"]]["environment"] == eid and json.loads(store[out["harnessId"]]["env"]) == OFF
    assert runner.builds(eid) == 1


def test_a_kit_without_the_field_makes_a_harness_with_no_variables_as_before(world):
    store, _, _, _ = world
    out = _launch("slides")
    assert json.loads(store[out["harnessId"]]["env"]) == {}


@pytest.mark.parametrize("kit", [{}, {"id": "old"}, {"id": "old", "harness": {}}, {"id": "old", "harness": None},
                                 {"id": "old", "harness": {"name": "Old"}}, {"id": "old", "harness": {"env": None}},
                                 {"id": "old", "harness": {"env": {}}}])
def test_a_kit_json_from_before_the_field_still_reads_as_no_variables(kit):
    assert gw._kit_launch_env(kit) == {}


@pytest.mark.parametrize("env, code, named", [
    ({"PATH": "/x"}, "reserved_env_name", "'PATH'"),
    ({"HR_SECRET_KEY": "x"}, "invalid_kit_env", "'HR_SECRET_KEY'"),
    ({"ANTHROPIC_BASE_URL": "http://x"}, "reserved_env_name", "'ANTHROPIC_BASE_URL'"),
    ({"LD_PRELOAD": "/x.so"}, "reserved_env_name", "'LD_PRELOAD'"),
    ({"1X": "1"}, "invalid_env_name", "'1X'"),
    ({"A B": "1"}, "invalid_env_name", "'A B'"),
    ({"MODE": 1}, "invalid_kit_env", "'MODE'"),
    ({"MODE": ["a"]}, "invalid_kit_env", "'MODE'"),
    ({"MODE": None}, "invalid_kit_env", "'MODE'"),
    ({"REGION": "vault:harness-mcp-abc"}, "invalid_kit_env", "'REGION'"),
    ({"REGION": " vault:anything"}, "invalid_kit_env", "'REGION'"),
    ({"REGION": "$headers.X-Region"}, "invalid_kit_env", "'REGION'"),
    ({"REGION": "Bearer $headers.X-App-JWT"}, "invalid_kit_env", "'REGION'"),
    ({"CAD_API_KEY": "abc"}, "invalid_kit_env", "'CAD_API_KEY'"),
    ({"SERVICE_TOKEN": "abc"}, "invalid_kit_env", "'SERVICE_TOKEN'"),
    ({"DB_PASSWORD": "abc"}, "invalid_kit_env", "'DB_PASSWORD'"),
    ({"CAD_API_KEY ": "abc"}, "invalid_kit_env", "'CAD_API_KEY '"),
    ({f"V{i}": "1" for i in range(gw._ENV_MAX + 1)}, "too_many_env", str(gw._ENV_MAX)),
    (["DO_NOT_TRACK=1"], "invalid_kit_env", "harness.env"),
    ("DO_NOT_TRACK=1", "invalid_kit_env", "harness.env"),
])
def test_a_kit_whose_variables_are_refused_is_not_added_and_nothing_of_it_is_made(world, monkeypatch, capsys, env, code, named):
    store, _, runner, _ = world
    _with(monkeypatch, _kit(env, CAD))
    e = _refused("cad")
    assert e.status_code == 400 and e.detail["code"] == code and e.detail["param"] == "env"
    assert "'cad' kit was not added" in e.detail["message"] and named in e.detail["message"]
    assert not [k for k in store if k.startswith("chrn_")] and not _envs(store)
    assert not runner.files and not runner.builds() and not runner.asked
    assert "[kits] cad: not added" in capsys.readouterr().out


def test_a_refusal_never_repeats_the_value(world, monkeypatch, capsys):
    _with(monkeypatch, _kit({"CAD_API_KEY": "sk-live-0123456789abcdef"}))
    e = _refused("vars")
    assert "sk-live" not in json.dumps(e.detail) and "sk-live" not in capsys.readouterr().out


def test_a_harness_that_exists_keeps_its_own_variables_when_the_kit_is_added_again(world, monkeypatch):
    store, _, _, _ = world
    _with(monkeypatch, _kit(OFF))
    hid = _launch("vars")["harnessId"]
    store[hid]["env"] = json.dumps({"DO_NOT_TRACK": "0", "MINE": "yes"})       # the person changed them
    again = _launch("vars")
    assert not again["created"] and again["harnessId"] == hid
    assert json.loads(store[hid]["env"]) == {"DO_NOT_TRACK": "0", "MINE": "yes"}


def test_a_kit_that_works_still_opens_after_its_kit_json_gains_variables_that_are_refused(world, monkeypatch):
    store, _, _, _ = world
    _with(monkeypatch, _kit(OFF))
    hid = _launch("vars")["harnessId"]
    _with(monkeypatch, _kit({"PATH": "/x"}))
    again = _launch("vars")
    assert not again["created"] and again["harnessId"] == hid and json.loads(store[hid]["env"]) == OFF


def test_names_and_values_are_stored_as_the_harness_check_stores_them(world, monkeypatch):
    store, _, _, _ = world
    _with(monkeypatch, _kit({" MODE ": "a b", "EMPTY": ""}))
    assert json.loads(store[_launch("vars")["harnessId"]]["env"]) == {"MODE": "a b", "EMPTY": ""}


class _Body:
    def __init__(self, harness):
        self.harness, self.base, self.model, self.database = harness, "", "", None


def _put_on(kid, hid):
    return asyncio.run(gw.launch_kit(kid, _Req(), _Body(hid)))


def _own_harness(store, env):
    hid = "chrn_" + "a" * 32
    store[hid] = {"org": "org.a", "member": "m@a", "workspace": "org.a__ws1", "name": "Mine", "base": "hermes",
                  "kit": "", "deleted": "0", "env": json.dumps(env)}
    return hid


def test_a_harness_the_person_has_gets_the_variables_it_lacks_and_keeps_its_own_value_under_a_name_it_has(world, monkeypatch):
    store, _, _, _ = world
    _with(monkeypatch, _kit(OFF))
    hid = _own_harness(store, {"DO_NOT_TRACK": "0", "MINE": "vault:harness-mcp-abc"})
    out = _put_on("vars", hid)
    assert out["harnessId"] == hid and not out["created"] and store[hid]["kit"] == "vars"
    assert json.loads(store[hid]["env"]) == {"DO_NOT_TRACK": "0", "MINE": "vault:harness-mcp-abc", "CAD_TELEMETRY": "0"}


def test_a_variable_removed_from_the_kits_harness_does_not_come_back_on_the_next_add(world, monkeypatch):
    store, _, _, _ = world
    _with(monkeypatch, _kit(OFF))
    hid = _own_harness(store, {})
    _put_on("vars", hid)
    assert json.loads(store[hid]["env"]) == OFF
    store[hid]["env"] = json.dumps({"DO_NOT_TRACK": "1"})            # the person removed CAD_TELEMETRY
    for again in (_launch("vars"), _put_on("vars", hid)):
        assert again["harnessId"] == hid and json.loads(store[hid]["env"]) == {"DO_NOT_TRACK": "1"}
    first = _launch("slides")                                         # and on a harness the kit made itself
    assert "env" in store[first["harnessId"]]


def test_a_harness_that_has_them_all_is_not_written_to_for_its_variables(world, monkeypatch):
    store, _, _, _ = world
    _with(monkeypatch, _kit(OFF))
    hid = _own_harness(store, {})
    store[hid]["env"] = as_it_was = '{"CAD_TELEMETRY":"1","DO_NOT_TRACK":"0"}'
    _put_on("vars", hid)
    assert store[hid]["env"] == as_it_was and store[hid]["kit"] == "vars"     # byte for byte


def test_a_kit_whose_variables_are_refused_is_not_put_on_a_harness_either_and_neither_harness_changes(world, monkeypatch):
    store, _, _, _ = world
    _with(monkeypatch, _kit(OFF))
    first = _launch("vars")["harnessId"]
    hid = _own_harness(store, {"MINE": "1"})
    _with(monkeypatch, _kit({"PATH": "/x"}))
    with pytest.raises(HTTPException) as e:
        _put_on("vars", hid)
    assert e.value.status_code == 400 and e.value.detail["code"] == "reserved_env_name"
    assert store[first]["kit"] == "vars" and store[hid]["kit"] == "" and json.loads(store[hid]["env"]) == {"MINE": "1"}


def test_more_variables_than_a_harness_takes_and_the_kit_is_not_put_on_it(world, monkeypatch):
    store, _, _, _ = world
    _with(monkeypatch, _kit(OFF))
    hid = _own_harness(store, {f"V{i}": "1" for i in range(gw._ENV_MAX - 1)})
    with pytest.raises(HTTPException) as e:
        _put_on("vars", hid)
    assert e.value.detail["code"] == "too_many_env" and store[hid]["kit"] == "" and len(json.loads(store[hid]["env"])) == gw._ENV_MAX - 1



def test_a_setup_too_full_for_the_kits_variables_is_told_how_many_to_remove(world, monkeypatch):
    store, _, _, _ = world
    _with(monkeypatch, _kit({f"KIT{i}": "1" for i in range(10)}))
    hid = _own_harness(store, {f"V{i}": "1" for i in range(60)})
    with pytest.raises(HTTPException) as e:
        _put_on("vars", hid)
    said = e.value.detail["message"]
    assert e.value.detail["code"] == "too_many_env" and "60 variables of its own" in said and "brings 10 more" in said
    assert f"Remove {70 - gw._ENV_MAX} of its variables" in said and "was not added" not in said
    assert store[hid]["kit"] == "" and len(json.loads(store[hid]["env"])) == 60


def test_a_variable_a_setup_has_from_before_a_name_was_refused_does_not_keep_the_kit_off(world, monkeypatch):
    store, _, _, _ = world
    _with(monkeypatch, _kit(OFF))
    hid = _own_harness(store, {"HR_OLD": "1"})
    _put_on("vars", hid)
    assert store[hid]["kit"] == "vars" and json.loads(store[hid]["env"]) == {"HR_OLD": "1", **OFF}
