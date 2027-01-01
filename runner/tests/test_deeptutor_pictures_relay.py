"""A picture the media tools make for DeepTutor, over the whole path it takes in a turn: the server entry as the gateway
sends it, the runner's relay, the job the driver is given, and the driver fetching the file through the relay's address."""
import http.server
import json
import pathlib
import sys
import threading

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import deeptutor_backend  # noqa: E402
import deeptutor_driver as dd  # noqa: E402
import server  # noqa: E402
import vimax_media  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40
MED = "med_352939bfecbd430b"


def test_the_made_picture_reaches_the_tasks_folder_through_the_relay(tmp_path, monkeypatch):
    seen = []

    class Media(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("authorization")))
            self.send_response(200)
            self.send_header("content-length", str(len(PNG)))
            self.end_headers()
            self.wfile.write(PNG)

        def log_message(self, *_a):
            pass

    monkeypatch.setenv("no_proxy", "127.0.0.1")
    media = http.server.HTTPServer(("127.0.0.1", 0), Media)
    threading.Thread(target=media.serve_forever, daemon=True).start()
    try:
        sent = {"name": "media", "url": f"http://127.0.0.1:{media.server_port}/v1/mcp/media", "transport": "http",
                "auth": "the-turns-credential", "platform": "media"}
        relayed, = server._mcp_through_relay([sent])
        entry = json.loads(json.dumps(deeptutor_backend._job_server(relayed)))      # as the driver reads it from its job
        assert "the-turns-credential" not in json.dumps(entry)
        assert vimax_media.is_media_server(entry)
        at = vimax_media.find_server([entry])
        files = dd._MediaFiles(tmp_path, lambda med: dd._fetch_made(at, med))
        out = json.loads(files.answer(json.dumps({"status": "succeeded", "media_id": MED})))
    finally:
        media.shutdown()
        media.server_close()
    assert out.get("saved_as") == "pictures/picture.png", out
    assert (tmp_path / "pictures" / "picture.png").read_bytes() == PNG
    assert seen == [(f"/v1/mcp/media/files/{MED}", "Bearer the-turns-credential")]


def test_a_persons_own_server_is_not_taken_for_it():
    entry = deeptutor_backend._job_server({"name": "media", "url": "http://127.0.0.1:1/tok/mcp"})
    assert "platform" not in entry and not vimax_media.is_media_server(entry)
