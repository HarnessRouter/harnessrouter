"""A share link shows the conversation, not how the operator runs it: a fixed list of a turn's fields."""
import ast
import inspect
import sys
import textwrap
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402


def _keys(node) -> set:
    """The keys of a dict in the source, those of the dicts spread into it included."""
    if isinstance(node, ast.IfExp):
        return _keys(node.body) | _keys(node.orelse)
    out = set()
    if isinstance(node, ast.Dict):
        for k, v in zip(node.keys, node.values):
            out |= {k.value} if isinstance(k, ast.Constant) else _keys(v)
    return out


def _turn_fields() -> set:
    tree = ast.parse(textwrap.dedent(inspect.getsource(gw._session_turns_data)))
    (row,) = [n.args[0] for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func) == "turns.append"]
    later = {n.slice.value for n in ast.walk(tree) if isinstance(n, ast.Subscript) and ast.unparse(n.value) == "turns[-1]"
             and isinstance(n.slice, ast.Constant)}
    return {k for k in _keys(row) | later if not k.startswith("_")}


def test_every_field_of_a_turn_is_either_shown_to_a_link_or_kept():
    fields, shown, kept = _turn_fields(), set(gw._SHARE_TURN_FIELDS), set(gw._SHARE_TURN_KEPT)
    assert {"connection", "ran_on", "branchable", "voice", "input_request", "cost_usd"} <= fields      # it reads them all
    assert not shown & kept
    assert fields == shown | kept, f"decide for a share link: {sorted(fields ^ (shown | kept))}"


def test_a_field_nobody_decided_on_stays_in():
    (t,) = gw._turns_for_a_link({"turns": [{"id": "r", "user": "hi", "connection": "integration:Acme prod", "ran_on": {"provider": "vercel"},
                                            "served_model": "anthropic/claude-x", "something_new": "x"}]})["turns"]
    assert t == {"id": "r", "user": "hi", "tools": []}


CONN = {"provider": "tokenrouter", "_vendor": "tokenrouter"}


@pytest.mark.parametrize("err,kind", [("402 no credit", "quota"), ("401 bad key", "refused"), ("429 slow down", "rate_limit"),
                                      ("403 not for you", "model")])
def test_what_the_provider_said_to_the_operator_is_not_said_to_a_link(err, kind):
    said = gw._refusal_message(CONN, err, kind)
    for reason in (gw._PROVIDER_FAILURE_REASONS[kind][0], None):            # None: a record from before the reason
        (t,) = gw._turns_for_a_link({"turns": [{"id": "r", "status": "failed", "error": said, "error_reason": reason}]})["turns"]
        assert (t["error"], t["error_reason"], t["status"]) == ("This turn didn't finish.", None, "failed")


@pytest.mark.parametrize("error,reason", [(gw._INTERRUPTED_MESSAGE, "interrupted"), (gw._CAP_MESSAGE, "timeout"),
                                          ("The tool could not open report.pdf.", None), (None, None)])
def test_any_other_error_shows_as_it_did(error, reason):
    (t,) = gw._turns_for_a_link({"turns": [{"id": "r", "error": error, "error_reason": reason}]})["turns"]
    assert (t["error"], t["error_reason"]) == (error, reason)
