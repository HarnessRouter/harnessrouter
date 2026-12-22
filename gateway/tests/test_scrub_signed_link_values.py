"""A signed link quoted in a provider's sentence keeps its address and the parameters that say when and what, and loses
the values that let anyone fetch it: the signature, the credential and the session token of an S3 or Cloud Storage
link, and a SAS's sig. Each value is built here from parts, so none appears whole in this file."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402
import media_plane  # noqa: E402

HEX = "0123456789abcdef"
SIG = "".join(HEX[(i * 7 + 3) % 16] for i in range(64))
CRED = "QWPLANTEDCRED7Z" + "%2F20261220%2Fus-east-1%2Fs3%2Faws4_request"
TOKEN = "IQoJb3JpZ2luX2VjPLANTED" + "x" * 40 + "%2B%2F%3D"
SAS_SIG = "pLaNtEdSaSsIg7%2Bq9%3D"


def said(url: str) -> str:
    return f"The provider said: the file at {url} could not be read."


@pytest.mark.parametrize("name, value", [
    ("X-Amz-Signature", SIG),
    ("x-amz-signature", SIG),
    ("X-Amz-Credential", CRED),
    ("X-Amz-Security-Token", TOKEN),
    ("X-Goog-Signature", SIG),
    ("x-goog-credential", CRED),
    ("X-Goog-Credential", CRED),
    ("sig", SAS_SIG),
    ("SIG", SAS_SIG),
])
def test_a_signed_links_secret_value_is_removed_and_its_name_kept(name, value):
    url = f"https://files.example.com/out/clip.mp4?X-Amz-Date=20261220T093015Z&{name}={value}&X-Amz-Expires=900"
    for out in (media_plane.scrub(said(url)), gw._error_words(said(url))):
        assert value not in out, out
        assert f"{name}=[redacted]" in out, out
        assert "https://files.example.com/out/clip.mp4?X-Amz-Date=20261220T093015Z&" in out, out
        assert "&X-Amz-Expires=900" in out, out


def test_a_sas_links_times_version_and_permissions_stay():
    url = f"https://acct.blob.example.net/c/clip.mp4?sv=2024-11-04&se=2026-12-21T00%3A00%3A00Z&sp=r&sig={SAS_SIG}"
    out = media_plane.scrub(said(url))
    assert SAS_SIG not in out
    assert "?sv=2024-11-04&se=2026-12-21T00%3A00%3A00Z&sp=r&sig=[redacted]" in out, out


@pytest.mark.parametrize("url", [
    "https://shop.example.com/items?page=2&sort=name",
    "https://docs.example.com/guide?section=signatures&lang=en",
])
def test_an_ordinary_address_comes_through_unchanged(url):
    assert media_plane.scrub(said(url)) == said(url)
    assert gw._error_words(said(url)) == said(url)
