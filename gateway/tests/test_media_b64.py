import base64
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import media_plane  # noqa: E402

PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


@pytest.mark.parametrize("bad", [
    "____aGVsbG8=",
    "https://cdn.example.com/img1.png",
    "<p>error!</p>",
])
def test_read_submit_rejects_non_base64_payload_with_media_empty(bad):
    cand = {"shape": "image-generation", "provider": "openai"}
    with pytest.raises(media_plane.MediaEmpty, match="not base64"):
        media_plane.read_submit(cand, 200, {"data": [{"b64_json": bad}]})


def test_read_submit_rejects_empty_data_uri_and_accepts_multiline_base64():
    with pytest.raises(media_plane.MediaEmpty, match="not base64"):
        media_plane.read_submit(
            {"shape": "openai", "provider": "openrouter"},
            200,
            {"choices": [{"message": {"images": [{"image_url": {"url": "data:image/png;base64,   "}}]}}]},
        )

    encoded = base64.b64encode(PNG_1PX).decode("ascii")
    multiline = encoded[:24] + "\n" + encoded[24:48] + "\r\n" + encoded[48:]
    _, payload = media_plane.read_submit(
        {"shape": "image-generation", "provider": "openai"},
        200,
        {"data": [{"b64_json": multiline}]},
    )
    assert payload.data == PNG_1PX
