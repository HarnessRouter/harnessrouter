"""The Z Code base as the gateway offers it, held to what the runner and the installer can do.

  * the tool ids are the runner's ALL_ZCODE_TOOLS — the tools CLI 0.18.3 and 0.18.4 sent a recording stand-in
    under the runner's config, minus the thirteen the runner withholds on every turn — so no
    console toggle names a tool `--disallowed-tools` cannot remove (UHP section 4.3)
  * the ids the runner never offers are not toggles at all
  * every provider wiring row maps to a provider the runner accepts for this backend
  * the version a person reads is the package the installer pins, and the mark is in the tree
"""
import os
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "runner"))
os.environ.setdefault("HR_BACKING", "local")
import app as A  # noqa: E402
from server import ALL_ZCODE_TOOLS, BACKENDS, ZCODE_PROVIDERS, _ZCODE_NEVER  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]
ENTRY = (ROOT / "docker" / "entrypoint.sh").read_text()
HARNESS_TS = (ROOT / "ui" / "src" / "lib" / "harness.ts").read_text()


def test_zcode_offers_exactly_the_tools_the_runner_can_withhold():
    offered = {tid for tid, _label in A._BASE_CATALOG["zcode"]["tools"]}
    assert offered == set(ALL_ZCODE_TOOLS), (
        f"only in catalog: {offered - set(ALL_ZCODE_TOOLS)}, "
        f"only in the runner: {set(ALL_ZCODE_TOOLS) - offered}")
    assert not offered & set(_ZCODE_NEVER)
    # measured both ways on 0.18.3 and 0.18.4: a withheld tool is absent from the request, and the same flag
    # removes an MCP tool by its mcp__<server>__<tool> name
    assert A._BASE_CATALOG["zcode"]["tool_enforcement"] == "hard"


def test_zcode_is_a_base_the_runner_can_execute_and_connect():
    entry = A._BASE_CATALOG["zcode"]
    assert entry["backend"] == "zcode" and entry["backend"] in BACKENDS
    assert A._MODEL_CATALOG["zcode"]["models"]
    rows = {p: rp for (p, b), rp in A._INTEGRATION_WIRING.items() if b == "zcode"}
    assert rows and set(rows.values()) <= ZCODE_PROVIDERS
    # wired row for row with zeroclaw, the other relay-driven base of this shape
    assert rows == {p: rp for (p, b), rp in A._INTEGRATION_WIRING.items() if b == "zeroclaw"}


def test_zcode_takes_a_custom_endpoint_in_either_format_and_no_responses_model():
    """Both wires were recorded: `anthropic-messages` posts <base>/v1/messages, and
    `openai-chat-completions` posts <base>/chat/completions. Neither is the Responses API."""
    assert "zcode" in A._CUSTOM_FORMAT_BACKENDS["openai"]
    assert "zcode" in A._CUSTOM_FORMAT_BACKENDS["anthropic"]
    assert "zcode" in A.CHAT_ONLY_BACKENDS
    assert not set(A._MODEL_CATALOG["zcode"]["models"]) & A.RESPONSES_ONLY_MODELS


def test_it_offers_the_chat_completions_list_with_a_measured_default():
    """Its wire is chat/completions through the relay, which is kimi's reach, so it carries kimi's
    list as every base of that shape does, and the provider columns measure each id on it. Its
    default is claude-sonnet-5.5: GPT 5.4 is never a default (Richard, 2026-12-05), and the newest
    Sol, gpt-6.2-sol, skipped a skill's script it was told to run (2 of 4 ran) where Sonnet ran it
    4 of 4 (0.44.0-rc.2, 2026-12-07). The channels that refuse the Sol line with function tools grey
    it for this base (_CHANNEL_REFUSES), measured 2026-12-07."""
    cat = A._MODEL_CATALOG["zcode"]
    # kimi's list, less the three its own columns measured failing on two routes of three (_NOT_OFFERED)
    gone = A._NOT_OFFERED["zcode"]
    assert gone == {"grok-4.5", "muse-spark-1.1", "llama-3.3-70b"}
    assert cat["models"] == [m for m in A._MODEL_CATALOG["kimi"]["models"] if m not in gone]
    assert cat["default"] == "claude-sonnet-5.5"
    assert "zcode" not in A._STILL_QUALIFYING
    for p in ("tokenrouter", "openai", "openai-api", "azure-foundry", "azure"):
        assert A._channel_refuses(p, "zcode", "gpt-6.2-sol"), p
        assert A._channel_refuses(p, "zcode", "gpt-6.1-sol"), p
    # the HarnessRouter API served gpt-6.2-sol with a function tool and refused gpt-6.1-sol
    assert not A._channel_refuses("harnessrouter", "zcode", "gpt-6.2-sol")
    assert A._channel_refuses("harnessrouter", "zcode", "gpt-6.1-sol")
    # the aggregators translate to the Responses API upstream and serve it
    assert not A._channel_refuses("openrouter", "zcode", "gpt-6.2-sol")
    assert not A._channel_refuses("vercel", "zcode", "gpt-6.2-sol")
    # and the console's placeholder says the same thing at first paint
    assert re.search(r"id: 'zcode',[^}]*?defaultModel: 'claude-sonnet-5\.5'", HARNESS_TS)


def test_the_console_label_is_the_package_the_installer_pins():
    pin = re.search(r'^ZCODE_PIN="\$\{HR_ZCODE_VERSION:-([0-9.]+)\}"', ENTRY, re.M)
    assert pin, "ZCODE_PIN is not set in docker/entrypoint.sh"
    label = re.search(r"id: 'zcode',[^}]*?version: 'v([0-9.]+)'", HARNESS_TS)
    assert label and label.group(1) == pin.group(1), (label and label.group(1), pin.group(1))
    # the CLI inside that package is a second version, and the installer refuses any other
    assert re.search(r'^ZCODE_CLI_PIN="0\.18\.4"$', ENTRY, re.M)
    assert 'version: $ZCODE_CLI_PIN' in ENTRY


def test_the_base_draws_its_own_mark():
    logo = (ROOT / "ui" / "src" / "components" / "HarnessLogo.tsx").read_text()
    assert "zcode: '/logos/zcode.png'" in logo
    assert (ROOT / "ui" / "public" / "logos" / "zcode.png").is_file()


def test_z_code_is_opt_in_and_the_guide_says_so():
    """It downloads a 210 MB desktop package from a vendor CDN to keep 125 MB of it, so it is not
    in the default HR_BACKENDS; a person who wants it has to be told how to ask for it."""
    default = re.search(r'^export HR_BACKENDS="\$\{HR_BACKENDS:-([^"]+)\}"', ENTRY, re.M)
    assert default and "zcode" not in default.group(1).split(",")
    guide = (ROOT / "docs" / "self-hosting-guide.md").read_text()
    assert "Add `zcode` to `HR_BACKENDS`" in guide
