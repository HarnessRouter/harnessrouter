"""Filters that collide with a reserved key or with each other are all applied (#1139).

Before the fix, _flat() wrote each predicate into the server's equality map, so a later predicate overwrote an earlier
one (AND became the last value) or the reserved user_id. Now a predicate the map cannot hold is applied here, and the
result is the intersection of every predicate.
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import memory_mem0 as m  # noqa: E402
import memory_plane as mp  # noqa: E402

MID = "mem-1"
RECORDS = [
    {"type": "fact", "attributes": {"user_id": "alice", "k": "a", "hr_type": "x"}},
    {"type": "note", "attributes": {"user_id": "bob", "k": "b", "hr_type": "y"}},
    {"type": "fact", "attributes": {"user_id": "alice", "k": "b", "hr_type": "x"}},
]


def select(req):
    """What list() keeps: the server's equality checks, then the filters applied here."""
    flat, later = m.Mem0Server._flat(MID, req, [])
    checks = [{"field": "type", "op": "eq", "value": flat[m._RESERVED + "type"]}] if m._RESERVED + "type" in flat else []
    checks += [{"field": f"attributes.{k}", "op": "eq", "value": v}
               for k, v in flat.items() if k not in ("user_id", m._RESERVED + "type")]
    return [r for r in RECORDS if all(mp.matches(r, f) for f in [*checks, *later])]


def test_an_attributes_user_id_filter_is_applied_not_dropped():
    kept = select({"filters": {"field": "attributes.user_id", "op": "eq", "value": "bob"}})
    assert kept == [RECORDS[1]]


def test_a_type_filter_that_conflicts_with_types_intersects_with_it():
    assert select({"types": ["fact"], "filters": {"field": "type", "op": "eq", "value": "note"}}) == []
    assert select({"types": ["fact"], "filters": {"field": "type", "op": "eq", "value": "fact"}}) == [RECORDS[0], RECORDS[2]]


def test_two_type_predicates_in_an_and_both_hold():
    req = {"filters": {"and": [{"field": "type", "op": "eq", "value": "fact"}, {"field": "type", "op": "eq", "value": "note"}]}}
    assert select(req) == []


def test_two_equalities_on_one_attribute_in_an_and_both_hold():
    req = {"filters": {"and": [{"field": "attributes.k", "op": "eq", "value": "a"}, {"field": "attributes.k", "op": "eq", "value": "b"}]}}
    assert select(req) == []


def test_a_reserved_attribute_does_not_overwrite_the_record_type_filter():
    req = {"types": ["fact"], "filters": {"field": "attributes." + m._RESERVED + "type", "op": "eq", "value": "x"}}
    flat, later = m.Mem0Server._flat(MID, req, [])
    assert flat[m._RESERVED + "type"] == "fact"
    assert {"field": "attributes." + m._RESERVED + "type", "op": "eq", "value": "x"} in later
    assert select(req) == [RECORDS[0], RECORDS[2]]


def test_a_single_non_colliding_equality_still_goes_to_the_server():
    flat, later = m.Mem0Server._flat(MID, {"filters": {"field": "attributes.k", "op": "eq", "value": "a"}}, [])
    assert flat == {"user_id": MID, "k": "a"} and later == []
