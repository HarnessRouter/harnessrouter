"""The scrubber's key shapes, one family at a time: a value in the family's published format, or at the shortest run
the shared table names, is removed from a provider's sentence; one character short is not a key, and prose that only
starts the same way is left as it was. Each value is assembled here from its prefix and a filler of the family's
character set, so none appears whole in this file."""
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


# The table both lines share: prefixes, the characters after them, and the shortest run that is a key (an exact
# length where the vendor fixes one). Every row sits on one anchor: no [A-Za-z0-9_-] just before or just after.
DIGITS_UPPER = string.ascii_uppercase + string.digits
TABLE = [
    # (prefixes, alphabet, min run, exact)
    (("hf_",), ALNUM, 30, False),
    (("xai-",), ALNUM + "_", 40, False),           # the shared table has [A-Za-z0-9]; xAI's keys also carry "_"
    (("gsk_",), ALNUM, 40, False),
    (("r8_",), URLSAFE, 30, False),                # the shared table has [A-Za-z0-9]; Replicate's carry "_" and "-"
    (("nvapi-",), URLSAFE, 40, False),
    (("ghp_", "gho_", "ghs_", "ghu_", "ghr_"), ALNUM, 30, False),
    (("github_pat_",), ALNUM + "_", 40, False),
    (("xoxb-", "xoxp-", "xoxa-", "xoxr-"), ALNUM + "-", 20, False),
    (("AKIA", "ASIA"), DIGITS_UPPER, 16, True),
    (("AIza",), URLSAFE, 35, True),
    (("sk-ant-",), URLSAFE, 40, False),
    (("sk-proj-",), URLSAFE, 40, False),
    (("glpat-",), URLSAFE, 20, False),
    (("sk_live_", "rk_live_", "pk_live_", "sk_test_", "rk_test_", "pk_test_"), ALNUM, 20, False),
    (("npm_",), ALNUM, 36, False),
    # Kept on the same anchor, beyond the shared table.
    (("pplx-",), ALNUM, 40, False),
    (("xoxe.xoxp-", "xoxe-", "xoxo-", "xoxs-", "xapp-"), ALNUM + "-", 20, False),
]
ROWS = [(p, alphabet, low, exact) for prefixes, alphabet, low, exact in TABLE for p in prefixes]
ROW_IDS = [f"{p}{low}{'x' if exact else '+'}-{len(a)}" for p, a, low, exact in ROWS]


def said(key: str) -> str:
    return f"The provider said: invalid key {key}, check it and try again."


@pytest.mark.parametrize("prefix,alphabet,low,exact", ROWS, ids=ROW_IDS)
def test_a_key_at_the_shortest_run_is_removed(prefix, alphabet, low, exact):
    key = prefix + fill(low, alphabet)
    assert media_plane._VENDOR_KEY_SHAPE.search(said(key)).group(0) == key
    for out in (media_plane.scrub(said(key)), gw._error_words(said(key))):
        assert key not in out and "[redacted]" in out, out


@pytest.mark.parametrize("prefix,alphabet,low,exact", ROWS, ids=ROW_IDS)
def test_one_character_short_is_not_a_key(prefix, alphabet, low, exact):
    assert media_plane._VENDOR_KEY_SHAPE.search(said(prefix + fill(low - 1, alphabet))) is None


@pytest.mark.parametrize("prefix,alphabet,low,exact", [r for r in ROWS if r[3]], ids=[i for r, i in zip(ROWS, ROW_IDS) if r[3]])
def test_an_exact_length_family_one_character_long_is_not_a_key(prefix, alphabet, low, exact):
    """A run one longer than the vendor's fixed length sits inside a longer token: AKIA and sixteen more, then one."""
    assert media_plane._VENDOR_KEY_SHAPE.search(said(prefix + fill(low + 1, alphabet))) is None


def test_sendgrid_is_its_exact_shape_only():
    shape = media_plane._VENDOR_KEY_SHAPE
    key = f"SG.{fill(22, URLSAFE)}.{fill(43, URLSAFE)}"
    assert shape.search(said(key)).group(0) == key
    for near in (f"SG.{fill(21, URLSAFE)}.{fill(43, URLSAFE)}", f"SG.{fill(22, URLSAFE)}.{fill(42, URLSAFE)}",
                 f"SG.{fill(23, URLSAFE)}.{fill(43, URLSAFE)}", f"SG.{fill(22, URLSAFE)}.{fill(44, URLSAFE)}"):
        assert shape.search(said(near)) is None, near


KEY_CHARS = ALNUM + "_-"


@pytest.mark.parametrize("before", [" ", "=", '"', "(", "/", ":", "x", "7", "_", "-"])
def test_a_key_character_just_before_the_prefix_makes_it_part_of_a_longer_token(before):
    for prefix, alphabet, low, _exact in ROWS:
        text = f"invalid{before}{prefix}{fill(low, alphabet)}, done"
        at = len("invalid") + 1
        starts = {m.start() for m in media_plane._VENDOR_KEY_SHAPE.finditer(text)}
        assert (at in starts) is (before not in KEY_CHARS), (prefix, before)


@pytest.mark.parametrize("after", [" ", ",", "&", '"', ")", ".", "/", "x", "7", "_", "-"])
def test_a_key_character_just_after_the_run_makes_it_part_of_a_longer_token(after):
    """Past the run, a character of the family's own set only makes the key longer, unless the vendor fixes its length;
    any other key character ([A-Za-z0-9_-]) means the run is part of a longer token, and it is not a key."""
    for prefix, alphabet, low, exact in ROWS:
        key = prefix + fill(low, alphabet)
        m = media_plane._VENDOR_KEY_SHAPE.search(f"invalid {key}{after} done")
        if after not in KEY_CHARS:
            assert m is not None and m.group(0) == key, (prefix, after)
        elif after in alphabet and not exact:
            assert m is not None and m.group(0) == key + after, (prefix, after)
        else:
            assert m is None, (prefix, after)
