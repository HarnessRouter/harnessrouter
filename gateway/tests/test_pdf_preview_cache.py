"""PDF previews follow the current source when stable file IDs are replaced."""
import asyncio
import hashlib
import http.server
import io
import os
import pathlib
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

import pytest
from fastapi import HTTPException

import app as gw


@pytest.mark.asyncio
async def test_replacement_uses_new_pdf_and_deleted_source_does_not_hit_cache(monkeypatch):
    sid, fid = "hsess_preview", "wf_c2xpZGVzLm9kcA"
    source = [b"version A"]
    filename = ["slides.odp"]
    cache = {}
    conversions = []
    deleted = []

    async def owned(*_args):
        return None

    async def file_bytes(_sid, _fid):
        if source[0] is None:
            return None
        return source[0], "application/vnd.oasis.opendocument.presentation", filename[0]

    async def blob_get(key, kb=None):
        assert kb == gw.RESP_BLOB_KB
        return cache.get(key)

    async def blob_put(key, data, kb=None):
        assert kb == gw.RESP_BLOB_KB
        cache[key] = data
        return True

    async def blob_list(prefix, kb=None, hard_cap=None):
        assert kb == gw.RESP_BLOB_KB and hard_cap == 1000
        return [{"file_id": key} for key in cache if key.startswith(prefix)]

    async def blob_delete(key, kb=None):
        assert kb == gw.RESP_BLOB_KB
        deleted.append(key)
        cache.pop(key, None)
        return True

    def convert(data, _ext):
        conversions.append(data)
        return b"pdf:" + data

    monkeypatch.setattr(gw, "_owned_session", owned)
    monkeypatch.setattr(gw, "_container_file_bytes", file_bytes)
    monkeypatch.setattr(gw, "_blob_get", blob_get)
    monkeypatch.setattr(gw, "_blob_put", blob_put)
    monkeypatch.setattr(gw, "_blob_list_all", blob_list)
    monkeypatch.setattr(gw, "_blob_delete", blob_delete)
    monkeypatch.setattr(gw, "_convert_to_pdf", convert)
    monkeypatch.setattr(gw.office_pdf, "SOFFICE", "soffice")

    first = await gw.container_file_pdf(sid, fid, request=None)
    assert first.body == b"pdf:version A"
    source[0] = b"version B"
    second = await gw.container_file_pdf(sid, fid, request=None)
    assert second.body == b"pdf:version B"
    again = await gw.container_file_pdf(sid, fid, request=None)
    assert again.body == b"pdf:version B"
    assert conversions == [b"version A", b"version B"]
    assert any(key.endswith(".pdf") and key == f"previews/{sid}/{fid}.pdf" for key in deleted)
    assert len(cache) == 1 and next(iter(cache.values())) == b"pdf:version B"

    filename[0] = "slides.txt"
    with pytest.raises(HTTPException) as unsupported:
        await gw.container_file_pdf(sid, fid, request=None)
    assert unsupported.value.status_code == 415

    source[0] = None
    with pytest.raises(HTTPException) as exc:
        await gw.container_file_pdf(sid, fid, request=None)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_concurrent_versions_never_overwrite_each_others_cache(monkeypatch):
    sid, fid = "hsess_race", "wf_c2xpZGVzLm9kcA"
    source = [b"version A"]
    cache = {}
    a_started = threading.Event()
    release_a = threading.Event()

    async def owned(*_args):
        return None

    async def file_bytes(_sid, _fid):
        return source[0], "application/vnd.oasis.opendocument.presentation", "slides.odp"

    async def blob_get(key, kb=None):
        return cache.get(key)

    async def blob_put(key, data, kb=None):
        cache[key] = data
        return True

    async def blob_list(prefix, kb=None, hard_cap=None):
        return [{"file_id": key} for key in cache if key.startswith(prefix)]

    async def blob_delete(key, kb=None):
        cache.pop(key, None)
        return True

    def convert(data, _ext):
        if data == b"version A":
            a_started.set()
            assert release_a.wait(timeout=10)
        return b"pdf:" + data

    monkeypatch.setattr(gw, "_owned_session", owned)
    monkeypatch.setattr(gw, "_container_file_bytes", file_bytes)
    monkeypatch.setattr(gw, "_blob_get", blob_get)
    monkeypatch.setattr(gw, "_blob_put", blob_put)
    monkeypatch.setattr(gw, "_blob_list_all", blob_list)
    monkeypatch.setattr(gw, "_blob_delete", blob_delete)
    monkeypatch.setattr(gw, "_convert_to_pdf", convert)
    monkeypatch.setattr(gw.office_pdf, "SOFFICE", "soffice")

    stale_request = asyncio.create_task(gw.container_file_pdf(sid, fid, request=None))
    assert await asyncio.to_thread(a_started.wait, 10)
    source[0] = b"version B"
    fresh = await gw.container_file_pdf(sid, fid, request=None)
    assert fresh.body == b"pdf:version B"
    release_a.set()
    assert (await stale_request).body == b"pdf:version A"

    # A finishing last may evict B's cached object as best-effort cleanup, but it cannot replace
    # B's bytes under B's key. A later request therefore always returns B, even if reconversion is needed.
    latest = await gw.container_file_pdf(sid, fid, request=None)
    assert latest.body == b"pdf:version B"
    current_key = f"previews/{sid}/{fid}/{hashlib.sha256(b'version B').hexdigest()}.pdf"
    assert cache[current_key] == b"pdf:version B"


def test_the_converter_is_given_its_own_small_environment(monkeypatch):
    seen = {}

    def run(argv, env, _seconds):
        seen.update(argv=argv, env=env)
        out = argv[argv.index("--outdir") + 1]
        with open(f"{out}/in.pdf", "wb") as f:
            f.write(b"%PDF-1.7")
    monkeypatch.setenv("SOME_PROVIDER_API_KEY", "made-up")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.setattr(gw.office_pdf, "SOFFICE", "/usr/bin/soffice")
    monkeypatch.setattr(gw.office_pdf, "run_group", run)
    assert gw._convert_to_pdf(b"an office file", "pptx") == b"%PDF-1.7"
    assert seen["env"]["HOME"] == seen["argv"][seen["argv"].index("--outdir") + 1]      # a home of its own
    assert seen["env"]["LANG"] == "C.UTF-8" and seen["env"]["PATH"]
    assert set(seen["env"]) <= {*gw.media_plane._HELPER_ENV} and "SOME_PROVIDER_API_KEY" not in seen["env"]


def test_a_conversion_that_runs_out_of_time_leaves_nothing_running(monkeypatch, tmp_path):
    launcher, pid_file = tmp_path / "soffice", tmp_path / "pid"
    launcher.write_text(f"#!/bin/sh\nsleep 60 &\necho $! > {pid_file}\nwait\n")       # a launcher, as soffice is
    launcher.chmod(0o755)
    monkeypatch.setattr(gw.office_pdf, "SOFFICE", str(launcher))
    monkeypatch.setattr(gw.office_pdf, "SECONDS", 2)
    began = time.monotonic()
    assert gw._convert_to_pdf(b"an office file", "docx") is None
    assert time.monotonic() - began < 20                        # it did not wait for the one it started
    child = int(pid_file.read_text())
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        state = pathlib.Path(f"/proc/{child}/stat")             # in a container nobody may collect it: dead is enough
        assert state.exists() and state.read_text().rsplit(")", 1)[1].split()[0] == "Z"


def test_each_conversion_gets_a_profile_that_fetches_nothing_a_document_links_to(monkeypatch):
    seen = {}

    def run(argv, _env, _seconds):
        at = next(a for a in argv if a.startswith("-env:UserInstallation=file:///")).split("file://", 1)[1]
        seen["profile"] = (pathlib.Path(at) / "user" / "registrymodifications.xcu").read_text(encoding="utf-8")
        seen["inside"] = at.startswith(str(pathlib.Path(argv[argv.index("--outdir") + 1]).as_uri())[7:])
    monkeypatch.setattr(gw.office_pdf, "SOFFICE", "/usr/bin/soffice")
    monkeypatch.setattr(gw.office_pdf, "run_group", run)
    assert gw._convert_to_pdf(b"an office file", "docx") is None            # this converter made nothing
    assert seen["inside"]
    ET.fromstring(seen["profile"].encode())                     # LibreOffice drops a profile it cannot read, without a word
    for name, value in (("BlockUntrustedRefererLinks", "true"), ("ooInetProxyType", "2"), ("ooInetHTTPProxyName", "127.0.0.1"),
                        ("ooInetHTTPProxyPort", "9"), ("ooInetHTTPSProxyName", "127.0.0.1"), ("ooInetHTTPSProxyPort", "9"),
                        ("ooInetNoProxy", "")):
        assert f'"{name}" oor:op="fuse"><value>{value}</value>' in seen["profile"], name
    assert "DisableActiveContent" not in seen["profile"]        # it takes the charts out of a preview


NS = {"office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0", "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
      "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0", "xlink": "http://www.w3.org/1999/xlink",
      "svg": "urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0",
      "presentation": "urn:oasis:names:tc:opendocument:xmlns:presentation:1.0"}


def _odf(kind: str, href: str) -> bytes:
    """A document (odt) or a slide (odp) with one linked picture."""
    mime = "application/vnd.oasis.opendocument." + kind
    pic = (f'<draw:frame svg:width="2cm" svg:height="2cm"><draw:image xlink:href="{href}" xlink:type="simple" '
           'xlink:show="embed" xlink:actuate="onLoad"/></draw:frame>')
    body = (f"<office:text><text:p>Hello {pic}</text:p></office:text>" if kind == "text" else
            f'<office:presentation><draw:page draw:name="p1">{pic}</draw:page></office:presentation>')
    ns = " ".join(f'xmlns:{k}="{v}"' for k, v in NS.items())
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("mimetype", mime)
        z.writestr("META-INF/manifest.xml", '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0">'
                   f'<manifest:file-entry manifest:full-path="/" manifest:media-type="{mime}"/>'
                   '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/></manifest:manifest>')
        z.writestr("content.xml", f'<?xml version="1.0"?><office:document-content {ns} office:version="1.2">'
                   f"<office:body>{body}</office:body></office:document-content>")
    return out.getvalue()


@pytest.mark.skipif(not gw.office_pdf.SOFFICE, reason="the document converter is not installed here; the image has it")
@pytest.mark.parametrize("kind,ext", [("text", "odt"), ("presentation", "odp")])
def test_a_linked_picture_is_not_asked_for(monkeypatch, tmp_path, kind, ext):
    asked = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_error(404)
        do_HEAD = do_OPTIONS = do_GET

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        doc = _odf(kind, f"http://127.0.0.1:{srv.server_port}/linked.png")
        assert gw._convert_to_pdf(doc, ext) and asked == []
        version = subprocess.run([gw.office_pdf.SOFFICE, "--version"], capture_output=True, text=True, timeout=60, env={**os.environ, "HOME": str(tmp_path)})
        if tuple(int(n) for n in re.search(r"LibreOffice (\d+)\.(\d+)", version.stdout).groups()) < (26, 8):
            # the control: without the setting, 25.2.3 asks for it. 26.8.3 asks for none either way (both measured)
            monkeypatch.setattr(gw.office_pdf, "PROFILE", gw.office_pdf.PROFILE.split("<item", 1)[0] + "</oor:items>")
            monkeypatch.setattr(gw.media_plane, "off_network", list)                    # nor the network taken away
            assert gw._convert_to_pdf(doc, ext) and asked
        else:
            with pytest.raises(urllib.error.HTTPError):         # the control: the address does answer, and is counted
                urllib.request.urlopen(f"http://127.0.0.1:{srv.server_port}/linked.png", timeout=10)
            assert asked == ["/linked.png"]
    finally:
        srv.shutdown()
