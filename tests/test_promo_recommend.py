"""The promotion recommender (docs/decisions.md 144) on hand-made cuts.

Example at a 30% margin: a 10% cut needs +50%. If most earlier 10% cuts in its department reached +50% and few
20% cuts reached +200%, the 10% cut ranks first; a 30% cut can never pay back and scores 0.
"""

from __future__ import annotations

import numpy as np

from cpgos.forecast import recommend as r

M = 0.30


def test_break_even_is_depth_over_margin_minus_depth_and_infinite_at_the_margin():
    assert np.allclose(r.need([0.10, 0.20], M), [0.5, 2.0])
    assert np.isinf(r.need(0.30, M)) and np.isinf(r.need(0.40, M))
    assert r.paid_back(np.array([2.0]), np.array([0.20]), M).all()          # exactly break-even pays back


def _history():
    # department A: 10% cuts mostly reach +50%; 20% cuts rarely reach +200%
    dept = np.array(["A"] * 20)
    item = np.array([f"i{k}" for k in range(20)])
    depth = np.array([0.10] * 10 + [0.20] * 10)
    lift = np.array([0.8] * 8 + [0.0] * 2 + [2.5] * 1 + [0.3] * 9)
    return r.History(dept, item, depth, lift)


def test_similar_history_ranks_the_likely_cut_first_with_a_range_and_zero_past_the_margin():
    c = r.chance(_history(), np.array(["A", "A", "A"]), np.array(["x", "y", "z"]), np.array([0.10, 0.20, 0.30]), M)
    assert c.p[0] > c.p[1] > c.p[2] == 0
    assert np.isclose(c.p[0], (1 + 8) / (2 + 10)) and np.isclose(c.p[1], (1 + 1) / (2 + 10))
    assert c.lo[0] < c.p[0] < c.hi[0] and c.lo[2] == c.hi[2] == 0
    assert list(c.similar) == [10, 10, 0]


def test_earlier_cuts_of_the_same_item_count_three_times():
    h = _history()
    plain = r.chance(h, np.array(["A"]), np.array(["new"]), np.array([0.20]), M)
    known = r.chance(h, np.array(["A"]), np.array(["i10"]), np.array([0.20]), M)      # i10 reached +250% at 20%
    # i10 leaves the department count (9 left, none paid back) and counts three times on its own
    assert known.same_item[0] == 1 and known.similar[0] == 9
    assert np.isclose(known.p[0], (1 + 3) / (2 + 9 + 3)) and known.p[0] > plain.p[0]


def test_another_department_does_not_count():
    c = r.chance(_history(), np.array(["B"]), np.array(["x"]), np.array([0.10]), M)
    assert c.similar[0] == 0 and np.isclose(c.p[0], 0.5)                             # the flat prior alone


def test_policies_pick_the_top_fifth_with_fixed_tie_breaks():
    c = r.Chance(np.array([0.1, 0.5, 0.5, 0.0, 0.2]), *([np.zeros(5)] * 2), np.zeros(5, int), np.zeros(5, int))
    depth = np.array([0.10, 0.20, 0.12, 0.40, 0.15])
    p = r.policies(c, depth, np.arange(5), share=0.4)
    assert list(p["recommender"]) == [2, 1]                  # tie at 0.5: the shallower 12% cut first
    assert list(p["deepest"]) == [3, 1] and list(p["shallowest"]) == [0, 2]


def test_auc():
    assert r.auc(np.array([0.9, 0.8, 0.1]), np.array([True, True, False])) == 1.0
    assert r.auc(np.array([0.5, 0.5]), np.array([True, False])) == 0.5
    assert r.auc(np.array([0.5]), np.array([True])) is None
