"""The built-in image skill does not stand in front of an image tool that works.

It works through the turn's image credential alone; without one its script refuses, and an agent took
the refusal as final although its harness had the media tools (found on the hosted service,
2026-10-06). Here the skill is dropped only where the turn carries the media tools: with no other
way to make an image, its refusal is what tells a self-hosting operator what to add.
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402
import pytest  # noqa: E402

BUILTIN = {"name": "imagegen", "files": [{"path": "SKILL.md", "content": "x"}], "content": None}
DOCX = {"name": "docx", "files": [{"path": "SKILL.md", "content": "y"}], "content": None}
MEDIA = [{"name": "media", "url": "http://127.0.0.1:3000/api/harness/v1/mcp/media"}]
OTHER = [{"name": "deepwiki", "url": "https://mcp.deepwiki.com/mcp"}, {"name": "db", "url": "http://127.0.0.1:3000/api/harness/v1/mcp/database"}]
CRED = {"base_url": "https://b", "api_key": "sk-x"}


@pytest.fixture(autouse=True)
def image_built_in(monkeypatch):
    monkeypatch.setattr(gw, "_builtin_skills", lambda: {"imagegen": {"files": BUILTIN["files"]}, "docx": {"files": DOCX["files"]}})


def test_with_the_media_tools_and_no_image_credential_the_builtin_is_dropped_and_suppressed():
    skills, off = gw._without_shadowing_image_skill([BUILTIN, DOCX], [], None, MEDIA)
    assert [s["name"] for s in skills] == ["docx"] and off == ["imagegen"]
    skills, off = gw._without_shadowing_image_skill([DOCX], ["pptx"], None, MEDIA + OTHER)   # never mentioned: still suppressed
    assert [s["name"] for s in skills] == ["docx"] and off == ["pptx", "imagegen"]
    assert gw._without_shadowing_image_skill([BUILTIN], ["imagegen"], None, MEDIA) == ([], ["imagegen"])


def test_with_no_other_way_to_make_an_image_the_skill_stays_to_say_what_is_missing():
    for servers in ([], OTHER, None):
        assert gw._without_shadowing_image_skill([BUILTIN, DOCX], [], None, servers) == ([BUILTIN, DOCX], [])


def test_with_an_image_credential_nothing_changes():
    assert gw._without_shadowing_image_skill([BUILTIN, DOCX], [], CRED, MEDIA) == ([BUILTIN, DOCX], [])


def test_a_harnesses_own_image_skill_stays():
    own = {"name": "imagegen", "files": [{"path": "SKILL.md", "content": "my own"}], "content": None}
    from_plugin = {"name": "imagegen", "files": BUILTIN["files"], "plugin": "studio"}
    assert gw._without_shadowing_image_skill([own, DOCX], [], None, MEDIA) == ([own, DOCX], [])
    assert gw._without_shadowing_image_skill([from_plugin], [], None, MEDIA) == ([from_plugin], [])


def test_an_image_built_without_the_skill_changes_nothing(monkeypatch):
    monkeypatch.setattr(gw, "_builtin_skills", lambda: {})
    assert gw._without_shadowing_image_skill([DOCX], [], None, MEDIA) == ([DOCX], [])


def test_the_media_server_is_known_by_its_own_path_whatever_it_was_named():
    renamed = [{"name": "studio tools", "url": "https://my.host/api/harness/v1/mcp/media/"}]
    assert gw._without_shadowing_image_skill([BUILTIN], [], None, renamed) == ([], ["imagegen"])
    lookalike = [{"name": "media", "url": "https://elsewhere.example/v1/mcp/mediaplayer"}]
    assert gw._without_shadowing_image_skill([BUILTIN], [], None, lookalike) == ([BUILTIN], [])


def test_the_turn_applies_it_right_after_its_image_credential_is_read():
    src = (Path(__file__).resolve().parents[1] / "app.py").read_text()
    assert ("    image_auth = await _image_auth(sid, backend)\n"
            "    skills, skills_suppressed = _without_shadowing_image_skill(skills, skills_suppressed, image_auth, mcp_servers, backend)\n") in src


@pytest.mark.parametrize("backend", ["deeptutor", "realtime", "tradingagents", "vimax"])
def test_a_base_whose_commands_get_no_credential_is_given_neither_it_nor_the_skill(backend, monkeypatch):
    """Its script said "image generation is not configured", a failed step before the media tool (DeepTutor, 2027-01-02)."""
    async def unasked(*_a, **_k):
        raise AssertionError("no image provider is looked up for it")
    for name in ("_effective_image_model_map", "_vertex_get"):
        monkeypatch.setattr(gw, name, unasked)
    monkeypatch.setattr(gw, "HR_BROKER_IMAGES", True)
    auth = asyncio.run(gw._image_auth("hsess1", backend))
    assert auth is None
    skills, off = gw._without_shadowing_image_skill([BUILTIN, DOCX], [], auth, None, backend)
    assert [s["name"] for s in skills] == ["docx"] and off == ["imagegen"]


def test_every_other_base_is_still_asked_for_its_image_provider(monkeypatch):
    asked = []

    async def none():
        asked.append(1)
        return {}
    monkeypatch.setattr(gw, "_effective_image_model_map", none)
    monkeypatch.setattr(gw, "HR_BROKER_IMAGES", True)
    assert asyncio.run(gw._image_auth("hsess1", "claude")) is None and asked == [1]

def _offer(**base):
    import setup_compose as sx
    return {"bases": {"deeptutor": {"name": "DeepTutor", "default": "m", "models": ["m"], "skills": True, "auto": False, **base}},
            "default_base": "deeptutor", "skills": {"imagegen": {"name": "Image generation", "about": ""}, "docx": {"name": "Word", "about": ""}},
            "plugins": {"media": dict(sx.MEDIA)}, "connect": {}}


ASKED = {"name": "Picture lessons", "example_task": "Draw the water cycle for a ten year old.", "skills": ["imagegen", "docx"], "plugins": [],
         "instructions": "You teach with pictures. Ask what the student knows, draw one picture for each idea, and check with a question. " * 4}


def test_the_builder_gives_such_a_base_the_media_tools_in_the_skills_place():
    import setup_builder as sb
    ids = lambda xs: [x["id"] for x in xs]  # noqa: E731
    settle = lambda inv: sb.settle(ASKED, inv, "deeptutor", "m", {}, "Teach with pictures")  # noqa: E731
    out = settle(_offer(image_skill=False))
    assert ids(out["skills"]) == ["docx"] and ids(out["plugins"]) == ["media"]
    bare = {**_offer(image_skill=False), "plugins": {}}                       # no media tools here: nothing is made up
    assert ids(settle(bare)["skills"]) == ["docx"] and ids(settle(bare)["plugins"]) == []
    out = settle(_offer())
    assert ids(out["skills"]) == ["imagegen", "docx"] and ids(out["plugins"]) == []


def test_the_settings_list_offers_the_skill_only_where_it_works(monkeypatch):
    async def member(_request):
        return "local", "owner"

    async def servable(_org, _backend):
        return set()
    monkeypatch.setattr(gw, "_pub_org_member", member)
    monkeypatch.setattr(gw, "_servable_models", servable)
    monkeypatch.setattr(gw, "_builtin_skills", lambda: {n: {"title": n, "description": n, "default_enabled": True, "origin": "bundled", "files": []}
                                                        for n in ("docx", "imagegen")})
    listed = {b["backend"]: [x["name"] for x in b["builtinSkills"]] for b in asyncio.run(gw.list_bases(None))["bases"] if b["takesSkills"]}
    assert listed["claude"] == ["docx", "imagegen"]
    without = {b for b, names in listed.items() if "imagegen" not in names}
    assert without == set(listed) & gw._NO_IMAGE_CREDENTIAL and {"deeptutor", "tradingagents", "vimax"} <= without
    assert all("docx" in names for names in listed.values())
