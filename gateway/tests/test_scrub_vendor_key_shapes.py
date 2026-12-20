"""The scrubber's key shapes, one family at a time: a value in the family's published format is removed from a
provider's sentence, and prose that only starts the same way is left as it was. Each value is assembled here from its
prefix and a filler of the published length and character set, so none appears whole in this file."""
import string
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402
import media_plane  # noqa: E402

ALNUM = string.ascii_letters + string.digits
UPPER = string.ascii_uppercase + string.digits
URLSAFE = ALNUM + "-_"
HEX = "0123456789abcdef"


def fill(n: int, alphabet: str = ALNUM) -> str:
    """`n` characters of `alphabet`, every one of them used, in a fixed order."""
    return "".join(alphabet[(i * 7 + 3) % len(alphabet)] for i in range(n))


def digits(n: int) -> str:
    return fill(n, string.digits)


FAMILIES = {
    "huggingface": ([f"hf_{fill(34, string.ascii_letters)}"],
                    ["the hf_hub_download helper", "set hf_token in the shell"]),
    "replicate": ([f"r8_{fill(37, URLSAFE)}"],
                  ["the r8_ prefix", "r8_tokens are long"]),
    "github": ([f"{p}_{fill(36)}" for p in ("ghp", "gho", "ghu", "ghs", "ghr")]
               + [f"github_pat_11{fill(20, UPPER)}_{fill(59)}"],
               ["the ghp_ prefix", "github_pat_ tokens", "ghs_ and ghr_ prefixes"]),
    "slack": ([f"xoxb-{digits(12)}-{digits(13)}-{fill(24)}",
               f"xoxp-{digits(12)}-{digits(12)}-{digits(13)}-{fill(32, HEX)}",
               f"xoxe.xoxp-1-{fill(163, UPPER)}", f"xoxe-1-{fill(146, UPPER)}",
               f"xapp-1-A{fill(10, UPPER)}-{digits(13)}-{fill(64, HEX)}",
               f"xoxa-2-{fill(30)}", f"xoxr-{fill(30)}",
               f"xoxo-{digits(10)}-{digits(10)}-{digits(10)}-{fill(32, HEX)}"],
              ["xoxo-gossip-girl-2024", "xoxb- tokens", "xapp-level settings"]),
    "aws": ([f"AKIA{fill(16, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567')}",
             f"ASIA{fill(16, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567')}"],
            ["the AKIA rule", "ASIA-PACIFIC", "ASIAPACIFIC"]),
    "google": ([f"AIza{fill(35, URLSAFE)}"],
               ["the AIza prefix", "AIzaKey"]),
    "anthropic": ([f"sk-ant-api03-{fill(93, URLSAFE)}AA", f"sk-ant-admin01-{fill(93, URLSAFE)}AA"],
                  ["sk-ant tokens", "Ask a question"]),
    "openai": ([f"sk-proj-{fill(74, URLSAFE)}T3BlbkFJ{fill(74, URLSAFE)}",
                f"sk-svcacct-{fill(58, URLSAFE)}T3BlbkFJ{fill(58, URLSAFE)}"],
               ["sk-proj keys", "sk-learn", "Ask a question"]),
    "gitlab": ([f"glpat-{fill(20, URLSAFE)}", f"glpat-{fill(27, URLSAFE)}.01{fill(7, HEX)}"],
               ["the glpat- prefix", "glpat-style tokens"]),
    "stripe": ([f"{k}_{m}_{fill(24)}" for k in ("sk", "pk", "rk") for m in ("live", "test")],
               ["pk_live_ keys", "sk_test_ mode"]),
    "sendgrid": ([f"SG.{fill(22, URLSAFE)}.{fill(43, URLSAFE)}"],
                 ["SG.Global", "SG.example.com"]),
    "npm": ([f"npm_{fill(36)}"],
            ["npm_config_cache", "the npm_ prefix"]),
    "groq": ([f"gsk_{fill(52)}"],
             ["the gsk_ prefix", "gsk_keys"]),
    "xai": ([f"xai-{fill(80)}"],
            ["xai-sdk", "the xai-org repository"]),
    "perplexity": ([f"pplx-{fill(48)}"],
                   ["pplx-api", "the pplx-7b model"]),
    "nvidia": ([f"nvapi-{fill(64, URLSAFE)}"],
               ["nvapi-key", "the nvapi- prefix"]),
}


@pytest.mark.parametrize("family", sorted(FAMILIES))
def test_a_key_in_the_familys_published_format_is_removed(family):
    for key in FAMILIES[family][0]:
        said = f"The provider said: invalid key {key}, check it and try again."
        for out in (media_plane.scrub(said), gw._error_words(said)):
            assert key not in out, (family, out)
            assert "[redacted]" in out and out.startswith("The provider said: invalid key"), (family, out)


@pytest.mark.parametrize("family", sorted(FAMILIES))
def test_prose_that_starts_like_the_familys_keys_is_left_alone(family):
    for words in FAMILIES[family][1]:
        assert media_plane.scrub(words) == words, (family, words)
        assert gw._error_words(words) == words, (family, words)


@pytest.mark.parametrize("task_id", [
    "6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b",                    # a UUID
    "cgt-20261220093015-abcde",                                 # a dated task handle
    "784512369874563210",                                       # a number
    "task_01HZX3K4M5N6P7Q8R9S0T1V2W3",                          # a prefixed ULID
    "rrr4z55ocneqzikepnug6xezpe",                               # a bare lowercase handle
    '{"operationId":"op_7d1e9c2b","provider":"vertex","id":"projects/p/locations/l/operations/123"}',
])
def test_the_shapes_leave_a_providers_task_id_as_it_came(task_id):
    """A scrubbed task id is a render nobody can poll: none of the forms providers hand back is a key shape."""
    assert media_plane.scrub(task_id) == task_id
