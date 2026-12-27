"""What a file that didn't open says: every refusal of a file's content, of its PDF and of its read by path is a sentence a person
can use, and names no id, path or file. The console's preview shows it as it is."""
import ast
import inspect
import pathlib
import textwrap

import pytest
from fastapi.testclient import TestClient

import app as gw
import conversion_helper as ch
import media_plane

SID, NAME = "hsess_0123456789abcdef", "Board/Private plan.for-the-board"
FID = gw._wf_id(NAME)
GONE = "This file isn't available. It may have been moved or deleted."
SESSION = "This session doesn't exist, or it was deleted."
ROUTES = {"content": f"/v1/containers/{SID}/files/{FID}/content", "pdf": f"/v1/containers/{SID}/files/{FID}/pdf",
          "path": f"/a/{SID}/{gw.urllib.parse.quote(NAME)}"}


def usable(said: str) -> None:
    assert said[0].isupper() and said.endswith(".") and len(said) <= 200, said
    low = said.lower()
    assert not [w for w in (SID, FID, "board", "plan", "/", "_", "graph", "blob", "vault", "checkpoint", "gateway", "runner", "relay") if w.lower() in low], said


@pytest.fixture
def ask(monkeypatch):
    """One GET as the signed-in person: `file` is what the store gives for it, `why` what the conversion comes to."""
    async def principal(_r): return {"org": "local", "member": "m"}

    async def none(*_a, **_k): return None

    def go(route, *, file=None, why=None, session=True, soffice="/usr/bin/soffice"):
        async def vertex(_s): return {"tenant": "local", "status": "idle"} if session else None
        async def file_bytes(_c, _f): return file
        def helper(*_a, **_k): raise why
        for name, v in (("_principal", principal), ("_vertex_get", vertex), ("_container_file_bytes", file_bytes), ("_blob_get", none)):
            monkeypatch.setattr(gw, name, v)
        monkeypatch.setattr(gw.office_pdf, "SOFFICE", soffice)
        monkeypatch.setattr(media_plane, "through_helper", lambda: True)
        monkeypatch.setattr(ch, "ask", helper)
        r = TestClient(gw.app).get(ROUTES[route])
        body = r.json()
        assert body["error"]["message"] == body["detail"]
        usable(body["detail"])
        return r.status_code, body["detail"]
    return go


@pytest.mark.parametrize("route", ROUTES)
def test_a_file_or_a_session_that_is_not_there(ask, route):
    assert ask(route) == (404, GONE)
    assert ask(route, session=False) == (404, SESSION)


@pytest.mark.parametrize("why,status,said", [
    (ch.NotDone("failed", "Private plan: /data/x"), 502, "This document could not be turned into a preview. Download it to open it."),
    (ch.NotDone("too_long"), 502, "This document could not be turned into a preview. Download it to open it."),
    (ch.NotDone("too_large"), 502, "This document could not be turned into a preview. Download it to open it."),
    (ch.NotDone("too_much_memory"), 422, "This document needs too much memory to preview."),
    (ch.NotDone("refused"), 501, media_plane.NOT_RUNNING), (ch.NotRunning("ConnectionRefusedError"), 501, media_plane.NOT_RUNNING),
    (ch.NotDone("no_network_block"), 501, media_plane.NOT_CONVERTED)], ids=lambda v: getattr(v, "why", None) or "")
def test_a_document_that_was_not_converted(ask, monkeypatch, tmp_path, why, status, said):
    monkeypatch.setattr(ch, "SOCKET", str(tmp_path / "ask"))
    doc = (b"an office file", "", "Board/Private plan.docx")
    assert ask("pdf", file=doc, why=why) == (status, said)


def test_a_document_where_nothing_can_be_converted(ask, monkeypatch, tmp_path):
    monkeypatch.setattr(ch, "SOCKET", str(tmp_path / "ask"))
    (tmp_path / ch.STOPPED).write_text("")
    doc = (b"an office file", "", "Board/Private plan.docx")
    assert ask("pdf", file=doc, why=ch.NotRunning("gone")) == (501, media_plane.NOT_WITH_THESE_SETTINGS)
    assert ask("pdf", file=doc, soffice=None) == (501, "This server can't preview documents. Download the file to open it.")


def test_a_kind_with_no_preview_does_not_repeat_the_name(ask):
    assert ask("pdf", file=(b"x", "", NAME)) == (415, "This kind of file has no preview. Download it to open it.")


@pytest.mark.parametrize("route", ROUTES)
def test_no_key_and_a_wrong_key(route):
    for headers in ({}, {"authorization": "Bearer sk-hr-made-up"}, {"authorization": "Bearer hrc_made.up"}):
        r = TestClient(gw.app).get(ROUTES[route], headers=headers)
        assert r.status_code == 401
        usable(r.json()["detail"])


def test_every_refusal_written_in_these_routes_is_a_whole_sentence():
    """The ones no test above can reach too: a new raise here with a bare phrase, or with a value put into it, is red."""
    known = {"_FILE_GONE": gw._FILE_GONE}
    n = 0
    for f in (gw.container_file_content, gw.container_file_pdf, gw.artifact_by_path, gw._serve_workspace_path, gw._owned_session, gw._principal):
        for node in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(f)))):
            if not isinstance(node, ast.Raise):
                continue
            call = node.exc
            said = call.args[2 if call.func.id == "uhp_error" else 1]
            if ast.unparse(said) == "str(e)":                          # a sentence of media_plane's, below
                continue
            usable(known[said.id] if isinstance(said, ast.Name) else ast.literal_eval(said))
            n += 1
    assert n == 16
    for said in (media_plane.NOT_RUNNING, media_plane.NOT_WITH_THESE_SETTINGS, media_plane.NOT_CONVERTED, *media_plane.TOO_MUCH_MEMORY.values()):
        usable(said)
    assert pathlib.Path(gw.__file__).read_text().count('"file not found"') == 0
