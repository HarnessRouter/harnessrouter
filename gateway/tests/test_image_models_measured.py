"""The image models OpenAI and Vercel serve, as measured: gpt-image-2, and never the retired gpt-image-1 ids (a turn's
image model is the first of a connection's in sorted order, so a dead id left in the table is the one every image turn
asks for)."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import app as A  # noqa: E402


def test_openai_and_vercel_serve_gpt_image_2_and_no_retired_id():
    assert A._IMAGE_VENDOR_MODELS["openai"] == {"gpt-image-2": "gpt-image-2"}
    assert A._IMAGE_VENDOR_MODELS["vercel"] == {"gpt-image-2": "openai/gpt-image-2"}
    for vendor in ("openai", "vercel"):
        assert not [m for m in A._IMAGE_VENDOR_MODELS[vendor] if m.startswith("gpt-image-1")], vendor


def test_a_connection_s_image_model_is_the_one_it_serves():
    assert A._integration_image_models({"provider": "vercel"}) == {"gpt-image-2": "openai/gpt-image-2"}
    assert A._integration_image_models({"provider": "openai"}) == {"gpt-image-2": "gpt-image-2"}
    # a stored entry may rename a served model, never add a retired one back
    stored = {"provider": "vercel", "image_models": [{"canonical": "gpt-image-1", "provider_id": "openai/gpt-image-1"}]}
    assert A._integration_image_models(stored) == {"gpt-image-2": "openai/gpt-image-2"}


def test_the_newest_image_model_is_tried_first_whatever_else_is_served():
    # an Azure connection claims gpt-image-1 (its operator's deployment name, which may not exist); gpt-image-2 on the
    # instance's OpenAI or Vercel connection works, and is now what a turn gets
    assert A._image_order({"gpt-image-1": "Azure", "gpt-image-2": "Vercel"}) == ["gpt-image-2", "gpt-image-1"]
    assert A._image_order(["gpt-image-1-mini", "gpt-image-1", "gpt-image-2"]) == ["gpt-image-2", "gpt-image-1", "gpt-image-1-mini"]
    # a model outside the list follows them, by name
    assert A._image_order(["zz-image", "gpt-image-1", "aa-image"]) == ["gpt-image-1", "aa-image", "zz-image"]
    assert A._image_order({"gpt-image-1": "Azure"}) == ["gpt-image-1"]   # an Azure-only instance is as before
