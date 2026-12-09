"""JiuwenSwarm beside an MCP server: the runtime cannot take the allowlist there, so it also declares `ask_user` and its six
`subagent_*` tools. The base view names them, so the console can say so wherever an MCP server is attached (the hosted service's
security review, 2026-12-09); every other base names none."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import app as A  # noqa: E402

SEVEN = ["ask_user", "subagent_spawn", "subagent_send_input", "subagent_wait", "subagent_list", "subagent_resume",
         "subagent_close"]


def test_jiuwenswarm_names_the_seven_tools_it_also_declares_beside_an_mcp_server():
    b = A._BASE_CATALOG["jiuwenswarm"]
    assert [n for n, _ in b["declared_with_mcp"]] == SEVEN
    # none of them is a tool the harness offers or can switch off
    assert not set(SEVEN) & {n for n, _ in b["tools"]}
    # the fourteen it offers plus these seven are the twenty-one a turn without the allowlist declares
    assert len(b["tools"]) + len(SEVEN) == 21


def test_no_other_base_claims_extra_tools_beside_an_mcp_server():
    assert [bid for bid, b in A._BASE_CATALOG.items() if b.get("declared_with_mcp")] == ["jiuwenswarm"]
