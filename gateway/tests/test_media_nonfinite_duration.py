"""A duration that is not a finite number is refused before any render is computed.

`float("nan")` compares False to every number, so the range checks meant to reject an
out-of-range duration silently pass it: a candidate declared with only `duration_min_s` /
`duration_max_s` accepted `seconds: NaN`, and `build_submit` then put the value straight into
the request body, where `json.dumps` emits the invalid literal `NaN` and sends it to the
provider. `inf` and `-inf` fall to the bound checks; NaN slips through all of them.

What this pins: `can_serve` refuses a non-finite duration (NaN, +/-inf) with a sentence that
says so, for a candidate with bounds only and for one with a duration allowlist, and a finite
duration still serves.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import media_plane  # noqa: E402

BOUNDS_ONLY = {"model": "bounds", "duration_min_s": 1, "duration_max_s": 30}
ALLOWLIST = {"model": "listed", "durations_s": [5, 10], "duration_min_s": 1, "duration_max_s": 30}

@pytest.mark.parametrize("cand", [BOUNDS_ONLY, ALLOWLIST], ids=["bounds-only", "allowlist"])
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")], ids=["nan", "inf", "neg-inf"])
def test_nonfinite_duration_is_refused(cand, bad):
    refusal = media_plane.can_serve(cand, {"seconds": bad})
    assert "finite" in refusal


@pytest.mark.parametrize("secs", [5.0, 10, 1.5], ids=["float", "int", "half"])
def test_finite_duration_still_serves(secs):
    assert media_plane.can_serve(BOUNDS_ONLY, {"seconds": secs}) == ""
