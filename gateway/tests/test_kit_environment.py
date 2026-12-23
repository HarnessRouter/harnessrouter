"""A kit that declares an environment (kit.json harness.environment) gets it made when the kit is added:
one per kit per workspace, from the kit's own files and packages, through the record, the package check
and the build an environment made by hand goes through. Adding the kit again (the console does, each
time the kit is opened) builds nothing twice. A kit that asks only for what the runner's image already
holds gets none, and a kit without the field behaves exactly as before."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402

REC = [{"base": "hermes", "model": "deepseek-v4-pro"}]
PLAIN = {"id": "slides", "title": "Slides", "harness": {"name": "Slides", "mcp_servers": [], "recommended": REC}}
CAD = {"id": "cad", "title": "CAD", "harness": {"name": "CAD", "mcp_servers": [], "recommended": REC, "environment": {
    "name": "CAD", "description": "The CAD tool.", "files": "environment",
    "packages": {"pip": ["cad[x]==1", "uv==0.13.17"], "apt": ["libgl1"]}}}}
FILM = {"id": "film", "title": "Film", "harness": {"name": "Film", "mcp_servers": [], "recommended": REC, "environment": {
    "name": "Film", "description": "ffmpeg.", "files": "environment", "packages": {"apt": ["ffmpeg"]}}}}


class _Req:
    headers: dict = {}


class _Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._body, self.content, self.headers = status, body if body is not None else {}, b"", {}

    def json(self):
        return self._body


class _Runner:
    """The runner's side of an environment, as far as these routes ask it: files put, builds started,
    what a build came to, and which system packages its box already has."""
    def __init__(self):
        self.files: dict = {}        # env id -> {path: bytes}
        self.versions: dict = {}     # env id -> [{version, status}]
        self.active: dict = {}       # env id -> version
        self.installed: dict = {"ffmpeg": True}
        self.asked: list = []
        self.down = False
        self.no_field = False

    def builds(self, eid=None):
        return sum(len(v) for k, v in self.versions.items() if eid in (None, k))

    def finish(self, eid, ok=True):
        rec = self.versions[eid][-1]
        rec["status"] = "ready" if ok else "failed"
        if ok:
            self.active[eid] = rec["version"]

    async def __call__(self, method, path, env_id, *, params=None, content=None, timeout=120.0):
        if self.down:
            raise gw.uhp_error(502, "environment_unavailable", "The runner did not answer: ConnectError.")
        params = params or {}
        if path == "/environments/packages/installed":
            self.asked.append(params["spec"])
            name = params["spec"].split("=")[0]
            return _Resp(200, {} if self.no_field else {"installed": self.installed.get(name, False)})
        if method == "PUT" and path.endswith("/source"):
            self.files.setdefault(env_id, {})[params["path"]] = content
            return _Resp(200, {"path": params["path"]})
        if method == "POST" and path.endswith("/build"):
            self.versions.setdefault(env_id, []).append({"version": int(params["version"]), "status": "building",
                                                         "spec": json.loads(content)})
            return _Resp(200, {})
        if method == "GET" and path.endswith("/build"):
            return _Resp(200, {"packages": []})
        if method == "GET" and path == f"/environments/{env_id}":
            fs = self.files.get(env_id, {})
            return _Resp(200, {"source": {"count": len(fs), "bytes": sum(len(b) for b in fs.values())},
                               "versions": [{k: v for k, v in r.items() if k != "spec"} for r in self.versions.get(env_id, [])],
                               "active": self.active.get(env_id)})
        return _Resp(404, {"detail": "no such route in this test"})


@pytest.fixture
def world(monkeypatch, tmp_path):
    store: dict = {}
    who = {"org": "org.a", "member": "m@a", "workspace": "org.a__ws1", "workspace_default": False}
    runner = _Runner()

    async def _principal(request):
        return dict(who)

    async def _vg_list_by_org(label, org):
        return [dict(v, id=k) for k, v in store.items() if v.get("org") == org]

    async def _vertex_get(vid):
        return dict(store[vid], id=vid) if vid in store else None

    async def _get(vid, label=None):
        return dict(store[vid], id=vid) if vid in store else None

    async def _vg_upsert(label, vid, props, **kw):
        store.setdefault(vid, {}).update(props)

    async def _find(label, eq=None, neq=None):
        rows = [dict(v, id=k) for k, v in store.items()]
        return [r for r in rows if all(str(r.get(k)) == str(v) for k, v in (eq or {}).items())
                and all(str(r.get(k)) != str(v) for k, v in (neq or {}).items())]

    async def _servable_models(org, backend):
        return None

    async def _skills_prepare(skills):
        return list(skills or [])

    async def _plugins_prepare(body, org, previous=None, reserved_mcp=()):
        return []

    async def _mcp_migrate(org, hid, v):
        return v
    monkeypatch.setattr(gw.BACKING.graph, "find", _find)
    monkeypatch.setattr(gw.BACKING.graph, "get", _get)
    for name, fn in (("_principal", _principal), ("_vg_list_by_org", _vg_list_by_org), ("_vertex_get", _vertex_get),
                     ("_vg_upsert", _vg_upsert), ("_servable_models", _servable_models), ("_skills_prepare", _skills_prepare),
                     ("_plugins_prepare", _plugins_prepare), ("_mcp_migrate", _mcp_migrate), ("_env_runner", runner)):
        monkeypatch.setattr(gw, name, fn)
    for kid, files in (("cad", {"requirements.txt": b"cad[build123d]==0.11.25\n", "README.md": b"# CAD\n"}),
                       ("film", {"README.md": b"# Film\n"})):
        d = tmp_path / kid / "environment"
        d.mkdir(parents=True)
        for rel, data in files.items():
            (d / rel).write_bytes(data)
    monkeypatch.setattr(gw, "_KITS_DIR", str(tmp_path))
    monkeypatch.setattr(gw, "_kits", lambda: {"slides": PLAIN, "cad": CAD, "film": FILM})
    monkeypatch.setattr(gw, "_kit_plugin", lambda kit: None)
    monkeypatch.setattr(gw, "_kit_skills", lambda kit: [])
    return store, who, runner, tmp_path


def _launch(kid):
    return asyncio.run(gw.launch_kit(kid, _Req(), None))


def _envs(store):
    return {k: v for k, v in store.items() if k.startswith("henv_") and str(v.get("deleted") or "0") != "1"}


def test_a_kit_without_the_field_makes_no_environment_and_asks_the_runner_nothing(world):
    store, _, runner, _ = world
    out = _launch("slides")
    assert out["created"] and "environment" not in out
    assert not _envs(store) and not runner.asked and not runner.files and not runner.builds()
    assert not store[out["harnessId"]].get("environment")
    assert "environment" not in next(k for k in asyncio.run(gw.list_kits(_Req()))["kits"] if k["id"] == "slides")


def test_the_first_add_makes_the_environment_from_the_kit_and_the_harness_names_it(world):
    store, _, runner, _ = world
    out = _launch("cad")
    (eid, env), = _envs(store).items()
    assert store[out["harnessId"]]["environment"] == eid and out["environment"] == {"id": eid, "status": "building"}
    assert env["org"] == "org.a" and env["workspace"] == "org.a__ws1" and env["name"] == "CAD"
    assert env["slug"].startswith("cad-") and len(env["slug"]) == len("cad-") + 8
    # the declared packages, through the check an environment made by hand goes through: the spec with
    # brackets is one the pattern refuses, so it is dropped here exactly as it is there
    assert json.loads(env["pkg_pip"]) == ["uv==0.13.17"] and json.loads(env["pkg_apt"]) == ["libgl1"]
    assert runner.files[eid] == {"requirements.txt": b"cad[build123d]==0.11.25\n", "README.md": b"# CAD\n"}
    assert runner.builds(eid) == 1 and runner.versions[eid][0]["spec"]["apt"] == ["libgl1"]
    assert not runner.asked            # it declares pip packages: the image is not asked at all


def test_adding_again_builds_nothing_while_a_build_runs_or_once_a_version_is_built(world):
    store, _, runner, _ = world
    first = _launch("cad")
    eid = first["environment"]["id"]
    again = _launch("cad")
    assert not again["created"] and again["harnessId"] == first["harnessId"]
    assert list(_envs(store)) == [eid] and runner.builds() == 1
    runner.finish(eid)
    third = _launch("cad")
    assert third["environment"] == {"id": eid, "status": "ready"} and runner.builds() == 1
    row = next(k for k in asyncio.run(gw.list_kits(_Req()))["kits"] if k["id"] == "cad")
    assert row["environment"] == {"id": eid, "status": "ready"}


def test_the_catalog_brings_a_build_that_finished_up_to_date_without_another_add(world):
    """The Shop reads the list, not launch: a card must stop saying "preparing" once the build is done."""
    store, _, runner, _ = world
    eid = _launch("cad")["environment"]["id"]
    row = lambda: next(k for k in asyncio.run(gw.list_kits(_Req()))["kits"] if k["id"] == "cad")  # noqa: E731
    assert row()["environment"] == {"id": eid, "status": "building"}
    runner.finish(eid)
    assert row()["environment"] == {"id": eid, "status": "ready"}
    runner.versions[eid].append({"version": 2, "status": "building"})   # a later rebuild is not this card's news
    assert row()["environment"]["status"] == "ready"


def test_adding_again_after_a_build_that_never_succeeded_builds_once_more(world):
    store, _, runner, _ = world
    eid = _launch("cad")["environment"]["id"]
    runner.finish(eid, ok=False)
    out = _launch("cad")
    assert runner.builds(eid) == 2 and list(_envs(store)) == [eid] and out["environment"]["status"] == "building"


def test_a_kit_added_before_gets_its_environment_on_the_next_add(world):
    store, _, runner, _ = world
    plain_cad = {**CAD, "harness": {k: v for k, v in CAD["harness"].items() if k != "environment"}}
    gw._kits = lambda: {"cad": plain_cad}
    hid = _launch("cad")["harnessId"]
    assert not _envs(store) and not store[hid].get("environment")
    gw._kits = lambda: {"cad": CAD}
    out = _launch("cad")
    (eid, _), = _envs(store).items()
    assert not out["created"] and out["harnessId"] == hid and store[hid]["environment"] == eid and runner.builds(eid) == 1


def test_an_environment_the_person_chose_for_the_kits_harness_stays(world):
    store, _, runner, _ = world
    plain_cad = {**CAD, "harness": {k: v for k, v in CAD["harness"].items() if k != "environment"}}
    gw._kits = lambda: {"cad": plain_cad}
    hid = _launch("cad")["harnessId"]
    mine = "henv_" + "a" * 32
    store[mine] = {"org": "org.a", "workspace": "org.a__ws1", "slug": "mine", "status": "ready", "active_version": "1", "deleted": "0"}
    store[hid]["environment"] = mine
    gw._kits = lambda: {"cad": CAD}
    _launch("cad")
    assert store[hid]["environment"] == mine and list(_envs(store)) == [mine] and not runner.builds()


def test_a_second_workspace_gets_its_own_environment(world):
    store, who, runner, _ = world
    a = _launch("cad")["environment"]["id"]
    who["workspace"] = "org.a__ws2"
    b = _launch("cad")["environment"]["id"]
    assert a != b and store[a]["slug"] != store[b]["slug"] and store[b]["workspace"] == "org.a__ws2"
    assert runner.builds(a) == 1 and runner.builds(b) == 1


def test_a_mount_path_someone_else_holds_is_refused_and_no_harness_is_made(world):
    store, _, runner, _ = world
    slug = gw._kit_environment_slug("org.a__ws1", "cad")
    store["henv_" + "b" * 32] = {"org": "org.b", "workspace": "org.b__w", "slug": slug, "deleted": "0"}
    with pytest.raises(HTTPException) as e:
        _launch("cad")
    assert e.value.status_code == 409 and "environment_exists" in json.dumps(e.value.detail)
    assert not [k for k in store if k.startswith("chrn_")] and not runner.builds()


@pytest.mark.parametrize("files", ["../x", "a/b", "x" * 65, "env ironment", "."])
def test_a_files_value_that_is_not_one_plain_folder_name_is_no_environment(files):
    kit = {"harness": {"environment": {"name": "X", "files": files}}}
    assert gw._kit_launch_environment(kit) is None


def test_a_declaration_needs_a_name_and_takes_the_hosted_field_names():
    assert gw._kit_launch_environment({"harness": {"environment": {"packages": {"apt": ["jq"]}}}}) is None
    assert gw._kit_launch_environment({"harness": {"environment": "CAD"}}) is None
    assert gw._kit_launch_environment({"harness": {}}) is None
    d = gw._kit_launch_environment({"harness": {"environment": {"name": " CAD ", "description": "d", "files": "environment",
                                                               "packages": {"apt": ["jq"]}}}})
    assert d == {"name": "CAD", "description": "d", "packages": {"apt": ["jq"]}, "files": "environment"}


def test_links_oversized_files_and_files_past_the_count_are_left_out(world, monkeypatch):
    store, _, runner, tmp = world
    root = tmp / "cad" / "environment"
    (root / "big.bin").write_bytes(b"x" * 64)
    (root / "sub").mkdir()
    (root / "sub" / "a.txt").write_bytes(b"a")
    linked = False
    try:
        os.symlink(str(tmp / "film" / "environment" / "README.md"), str(root / "link.md"))
        linked = True
    except (OSError, NotImplementedError):
        pass                                   # a box that cannot make links: the rest still holds
    monkeypatch.setattr(gw, "_ENV_FILE_MAX", 32)
    eid = _launch("cad")["environment"]["id"]
    assert set(runner.files[eid]) == {"README.md", "requirements.txt", "sub/a.txt"}
    assert not linked or "link.md" not in runner.files[eid]


def test_no_more_files_than_the_count_allows(world, monkeypatch):
    _, _, runner, tmp = world
    for i in range(5):
        (tmp / "cad" / "environment" / f"f{i}.txt").write_bytes(b"x")
    monkeypatch.setattr(gw, "_KIT_ENV_FILES_MAX", 3)
    eid = _launch("cad")["environment"]["id"]
    assert len(runner.files[eid]) == 3


def test_a_kit_with_no_files_gets_a_readme_because_a_build_needs_a_file(world):
    _, _, runner, tmp = world
    for f in (tmp / "cad" / "environment").iterdir():
        f.unlink()
    eid = _launch("cad")["environment"]["id"]
    assert list(runner.files[eid]) == ["README.md"] and b"The CAD tool." in runner.files[eid]["README.md"]


def test_a_runner_that_does_not_answer_fails_the_add_and_leaves_nothing_half_made(world):
    store, _, runner, _ = world
    runner.down = True
    with pytest.raises(HTTPException) as e:
        _launch("cad")
    assert e.value.status_code == 502
    assert not [k for k in store if k.startswith("chrn_")] and not _envs(store)
    runner.down = False                         # and the next add starts clean
    out = _launch("cad")
    assert out["created"] and len(_envs(store)) == 1 and runner.builds() == 1


# ── what the image already holds is not built again ─────────────────────────────────────────────
def test_only_system_packages_the_image_has_and_a_readme_make_no_environment(world):
    store, _, runner, _ = world
    out = _launch("film")
    assert out["created"] and "environment" not in out and not store[out["harnessId"]].get("environment")
    assert runner.asked == ["ffmpeg"] and not _envs(store) and not runner.builds() and not runner.files
    again = _launch("film")                     # and adding it again changes nothing
    assert not again["created"] and not _envs(store) and not runner.builds()


def test_the_question_is_asked_on_every_add_so_an_image_that_later_lacks_the_package_gets_it_built(world):
    store, _, runner, _ = world
    out = _launch("film")
    assert not _envs(store)
    runner.installed = {}                       # the runner's image changed: ffmpeg is no longer in it
    again = _launch("film")
    (eid, _env), = _envs(store).items()
    assert not again["created"] and again["harnessId"] == out["harnessId"]
    assert runner.asked == ["ffmpeg", "ffmpeg"] and runner.builds(eid) == 1
    assert again["environment"] == {"id": eid, "status": "building"} and store[out["harnessId"]]["environment"] == eid


def test_one_package_the_image_lacks_and_it_is_built(world):
    store, _, runner, _ = world
    runner.installed = {}
    out = _launch("film")
    (eid, env), = _envs(store).items()
    assert out["environment"]["id"] == eid and json.loads(env["pkg_apt"]) == ["ffmpeg"] and runner.builds(eid) == 1


@pytest.mark.parametrize("how", ["down_for_the_question", "no_field", "none", "not_200"])
def test_an_answer_that_is_not_a_plain_yes_and_it_is_built(world, monkeypatch, how):
    store, _, runner, _ = world
    real = runner.__call__

    async def odd(method, path, env_id, **kw):
        if path == "/environments/packages/installed":
            if how == "down_for_the_question":
                raise gw.uhp_error(502, "environment_unavailable", "The runner did not answer: ReadTimeout.")
            if how == "none":
                return _Resp(200, {"installed": None})
            if how == "not_200":
                return _Resp(500, {"installed": True})
        return await real(method, path, env_id, **kw)
    runner.no_field = how == "no_field"
    monkeypatch.setattr(gw, "_env_runner", odd)
    _launch("film")
    assert len(_envs(store)) == 1 and runner.builds() == 1


def test_another_file_in_the_kits_folder_and_it_is_built(world):
    store, _, runner, tmp = world
    (tmp / "film" / "environment" / "lut.cube").write_bytes(b"x")
    eid = _launch("film")["environment"]["id"]
    assert set(runner.files[eid]) == {"README.md", "lut.cube"} and runner.builds(eid) == 1


def test_a_pip_or_npm_package_beside_the_system_ones_and_it_is_built(world):
    store, _, runner, _ = world
    kit = json.loads(json.dumps(FILM))
    kit["harness"]["environment"]["packages"]["npm"] = ["sharp@0.33.5"]
    gw._kits = lambda: {"film": kit}
    _launch("film")
    assert len(_envs(store)) == 1 and not runner.asked


def test_a_pinned_version_is_asked_as_declared_so_the_runner_compares_it(world):
    store, _, runner, _ = world
    kit = json.loads(json.dumps(FILM))
    kit["harness"]["environment"]["packages"]["apt"] = ["ffmpeg=7:5.1.6-0+deb12u1"]
    gw._kits = lambda: {"film": kit}
    _launch("film")
    assert runner.asked == ["ffmpeg=7:5.1.6-0+deb12u1"]


def test_a_spec_the_pattern_refuses_is_not_waved_through_as_installed(world):
    store, _, runner, _ = world
    kit = json.loads(json.dumps(FILM))
    kit["harness"]["environment"]["packages"]["apt"] = ["ffmpeg", "not a spec !!"]
    gw._kits = lambda: {"film": kit}
    _launch("film")
    (_, env), = _envs(store).items()
    assert json.loads(env["pkg_apt"]) == ["ffmpeg"] and runner.builds() == 1


# ── a task sent before the first build is done ──────────────────────────────────────────────────
def test_a_task_waits_for_a_first_build_and_runs_when_it_finishes(world, monkeypatch):
    store, _, runner, _ = world
    eid = _launch("cad")["environment"]["id"]
    naps = []

    async def nap(s):
        naps.append(s)
        if len(naps) == 2:
            runner.finish(eid)
    monkeypatch.setattr(gw.asyncio, "sleep", nap)
    out = asyncio.run(gw._environment_for_turn("org.a", eid, wait=True))
    assert out["id"] == eid and out["version"] == 1 and out["path"] == f"/env/{store[eid]['slug']}" and len(naps) == 2


def test_a_task_is_refused_in_words_a_person_can_act_on_when_the_wait_runs_out_or_the_build_failed(world, monkeypatch):
    _, _, runner, _ = world
    eid = _launch("cad")["environment"]["id"]
    naps = []

    async def nap(s):
        naps.append(s)
    monkeypatch.setattr(gw.asyncio, "sleep", nap)
    monkeypatch.setattr(gw, "_ENV_TURN_WAIT_S", 15.0)
    with pytest.raises(HTTPException) as e:
        asyncio.run(gw._environment_for_turn("org.a", eid, wait=True))
    assert e.value.status_code == 409 and "still being set up" in json.dumps(e.value.detail) and len(naps) == 3
    runner.finish(eid, ok=False)
    naps.clear()
    with pytest.raises(HTTPException) as e:
        asyncio.run(gw._environment_for_turn("org.a", eid, wait=True))
    said = json.dumps(e.value.detail)
    assert "Setting up this agent's environment failed" in said and "build it again" in said
    assert '"status": "failed"' in said and not naps


def test_a_rebuild_never_holds_a_task_that_has_a_built_version(world, monkeypatch):
    _, _, runner, _ = world
    eid = _launch("cad")["environment"]["id"]
    runner.finish(eid)
    runner.versions[eid].append({"version": 2, "status": "building"})

    async def nap(s):
        raise AssertionError("a task with a built version waited")
    monkeypatch.setattr(gw.asyncio, "sleep", nap)
    assert asyncio.run(gw._environment_for_turn("org.a", eid, wait=True))["version"] == 1


def test_a_voice_call_never_waits_for_a_build_and_a_typed_task_is_the_caller_that_does(world, monkeypatch):
    """A call reads the same check while someone is on the line: holding it for a build would hold the call."""
    _, _, _, _ = world
    eid = _launch("cad")["environment"]["id"]

    naps = []

    async def nap(s):                 # recorded, not raised: _call_environment turns any error into words
        naps.append(s)
    monkeypatch.setattr(gw.asyncio, "sleep", nap)
    env, words = asyncio.run(gw._call_environment({"org": "org.a", "environment": eid}))
    assert env is None and words and not naps
    import inspect
    src = inspect.getsource(gw)
    assert src.count("_environment_for_turn(org, _task_environment_ref(body, hv), wait=True)") == 1


# ── a kit that already works, two adds at once, a deleted environment ────────────────────────

def _before(kid, kit):
    """The kit as it was added before it declared an environment: its setup exists and names none."""
    plain = {**kit, "harness": {k: v for k, v in kit["harness"].items() if k != "environment"}}
    gw._kits = lambda: {kid: plain}
    hid = _launch(kid)["harnessId"]
    gw._kits = lambda: {kid: kit}
    return hid


def test_a_working_kit_still_opens_when_the_runner_is_away(world):
    _, _, runner, _ = world
    _before("film", FILM)
    runner.down = True
    assert _launch("film")["created"] is False


def test_an_unclear_answer_changes_nothing_for_a_kit_that_works(world, monkeypatch):
    store, _, runner, _ = world
    hid = _before("film", FILM)
    real = runner.__call__

    async def odd(method, path, env_id, **kw):
        if path.endswith("/installed"):
            return _Resp(200, {"installed": None})
        return await real(method, path, env_id, **kw)
    monkeypatch.setattr(gw, "_env_runner", odd)
    _launch("film")
    assert not store[hid].get("environment")


def test_two_adds_at_once_make_one(world, monkeypatch):
    store, _, runner, _ = world
    real = runner.__call__

    async def slow(method, path, env_id, **kw):
        await asyncio.sleep(0.01)
        return await real(method, path, env_id, **kw)
    monkeypatch.setattr(gw, "_env_runner", slow)

    async def go():
        return await asyncio.gather(gw.launch_kit("cad", _Req(), None), gw.launch_kit("cad", _Req(), None))
    asyncio.run(go())
    assert len(_envs(store)) == 1 and runner.builds() == 1


def test_a_deleted_kit_environment_comes_back_on_the_next_add(world):
    store, _, runner, _ = world
    out = _launch("cad")
    eid = out["environment"]["id"]
    runner.finish(eid)
    store[eid]["deleted"] = "1"
    _launch("cad")
    ref = store[out["harnessId"]]["environment"]
    assert store[ref].get("deleted") != "1"


def test_a_kit_whose_own_environment_never_built_still_opens_when_the_runner_is_away(world):
    store, _, runner, _ = world
    out = _launch("cad")
    eid = out["environment"]["id"]
    runner.finish(eid, ok=False)
    runner.down = True
    again = _launch("cad")
    assert again["created"] is False and store[out["harnessId"]]["environment"] == eid and runner.builds(eid) == 1


def test_a_deleted_kit_environment_that_cannot_be_made_anew_leaves_the_kit_opening(world):
    store, _, runner, _ = world
    out = _launch("cad")
    eid = out["environment"]["id"]
    runner.finish(eid)
    store[eid]["deleted"] = "1"
    runner.down = True
    again = _launch("cad")
    assert again["created"] is False and store[out["harnessId"]]["environment"] == eid and not _envs(store)
    runner.down = False                         # and the add after that makes it
    _launch("cad")
    (new, _env), = _envs(store).items()
    assert new != eid and store[out["harnessId"]]["environment"] == new and runner.builds(new) == 1


def test_a_deleted_environment_the_person_chose_is_not_replaced_by_the_kits(world):
    store, who, runner, _ = world
    hid = _before("cad", CAD)
    mine = "henv_" + "b" * 32
    store[mine] = {"org": who["org"], "workspace": who["workspace"], "slug": "mine", "status": "ready",
                   "active_version": "1", "deleted": "1"}
    store[hid]["environment"] = mine
    _launch("cad")
    assert store[hid]["environment"] == mine and not _envs(store) and not runner.builds()


def test_a_deleted_kit_environment_the_image_now_holds_leaves_the_setup_naming_none(world):
    store, _, runner, _ = world
    runner.installed = {}
    out = _launch("film")                       # built, because the image lacked ffmpeg then
    eid = out["environment"]["id"]
    runner.finish(eid)
    store[eid]["deleted"] = "1"
    runner.installed = {"ffmpeg": True}
    again = _launch("film")
    assert store[out["harnessId"]]["environment"] == "" and "environment" not in again and not _envs(store)


def test_a_new_setup_is_still_built_on_an_unclear_answer_and_still_fails_when_the_runner_is_away(world):
    store, _, runner, _ = world
    runner.no_field = True
    out = _launch("film")
    assert out["environment"]["status"] == "building" and len(_envs(store)) == 1
    runner.down = True
    with pytest.raises(HTTPException) as e:
        _launch("cad")
    assert e.value.status_code == 502 and not [k for k, v in store.items() if v.get("kit") == "cad"]


def test_adds_of_two_kits_at_once_do_not_wait_on_each_other_and_each_makes_its_own(world, monkeypatch):
    store, _, runner, _ = world
    runner.installed = {}
    real = runner.__call__

    async def slow(method, path, env_id, **kw):
        await asyncio.sleep(0.01)
        return await real(method, path, env_id, **kw)
    monkeypatch.setattr(gw, "_env_runner", slow)

    async def go():
        return await asyncio.gather(gw.launch_kit("cad", _Req(), None), gw.launch_kit("film", _Req(), None),
                                    gw.launch_kit("film", _Req(), None))
    a, b, c = asyncio.run(go())
    assert b["harnessId"] == c["harnessId"] != a["harnessId"] and sorted([b["created"], c["created"]]) == [False, True]
    assert len(_envs(store)) == 2 and runner.builds() == 2 and not gw._KIT_LAUNCH_LOCKS


def test_what_is_left_out_of_a_kits_environment_is_named_in_the_log(world, monkeypatch, capsys):
    _, _, runner, tmp = world
    root = tmp / "cad" / "environment"
    (root / "big.bin").write_bytes(b"x" * 64)
    for i in range(3):
        (root / f"z{i}.txt").write_bytes(b"x")
    monkeypatch.setattr(gw, "_ENV_FILE_MAX", 32)
    monkeypatch.setattr(gw, "_KIT_ENV_FILES_MAX", 3)
    odd = {**CAD, "harness": {**CAD["harness"], "environment": {**CAD["harness"]["environment"],
           "packages": {"pip": ["uv==0.13.17", "not a spec; rm -rf"], "apt": ["libgl1"]}}}}
    monkeypatch.setattr(gw, "_kits", lambda: {"cad": odd})
    eid = _launch("cad")["environment"]["id"]
    log = capsys.readouterr().out
    assert sorted(runner.files[eid]) == ["README.md", "requirements.txt", "z0.txt"]
    assert "pip package 'not a spec; rm -rf' is left out" in log and "uv==0.13.17" not in log and "libgl1" not in log
    assert "file 'big.bin' is left out of the environment: larger than" in log
    assert "file 'z1.txt' is left out of the environment: past 3 files" in log and "'z2.txt'" in log
    assert "'z0.txt'" not in log and "'README.md'" not in log


QODER = {"id": "far", "title": "Far", "harness": {"name": "Far", "mcp_servers": [], "environment": CAD["harness"]["environment"],
         "recommended": [{"base": "qoder", "model": ""}, {"base": "hermes", "model": "deepseek-v4-pro"}]}}


def test_a_base_that_mounts_no_environment_is_not_offered_or_picked_for_a_kit_that_declares_one(world, monkeypatch):
    store, _, _, tmp = world
    assert gw._BASE_CATALOG["qoder"]["environments"] is False
    (tmp / "far" / "environment").mkdir(parents=True)
    plain = {**QODER, "harness": {k: v for k, v in QODER["harness"].items() if k != "environment"}}
    monkeypatch.setattr(gw, "_kits", lambda: {"far": plain})
    assert [b for b, _ in gw._kit_preference(plain)] == ["qoder", "hermes"]      # without one, as before
    monkeypatch.setattr(gw, "_kits", lambda: {"far": QODER})
    assert [b for b, _ in gw._kit_preference(QODER)] == ["hermes"]
    row = next(k for k in asyncio.run(gw.list_kits(_Req()))["kits"] if k["id"] == "far")
    assert [c["base"] for c in row["choices"]] == ["hermes"]
    with pytest.raises(HTTPException) as e:
        asyncio.run(gw.launch_kit("far", _Req(), gw.KitLaunchBody(base="qoder")))
    assert e.value.status_code == 400 and e.value.detail["code"] == "environment_unsupported" and not store
    out = _launch("far")
    assert store[out["harnessId"]]["base"] == "hermes" and out["environment"]["status"] == "building"


def test_a_kit_that_names_only_a_base_that_mounts_none_falls_to_the_default_order_without_it(world, monkeypatch):
    only = {**QODER, "harness": {**QODER["harness"], "recommended": [{"base": "qoder", "model": ""}]}}
    monkeypatch.setattr(gw, "_KIT_BASE_PREFERENCE", (("qoder", ""), ("hermes", "deepseek-v4-pro")))
    assert gw._kit_preference(only) == [("hermes", "deepseek-v4-pro")]
    assert gw._kit_preference({"id": "x", "harness": {}}) == [("qoder", ""), ("hermes", "deepseek-v4-pro")]


def test_a_deleted_kit_environment_is_made_anew_on_an_unclear_answer_too(world):
    store, _, runner, _ = world
    runner.installed = {}
    out = _launch("film")
    eid = out["environment"]["id"]
    runner.finish(eid)
    store[eid]["deleted"] = "1"
    runner.no_field = True                      # the setup does not work as it is: nothing to protect
    _launch("film")
    (new, _env), = _envs(store).items()
    assert new != eid and store[out["harnessId"]]["environment"] == new
