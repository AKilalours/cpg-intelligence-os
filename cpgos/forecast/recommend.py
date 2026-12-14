"""Which planned price cuts are likely to pay back (docs/decisions.md 144).

Example at a 30% margin: a planned 10% cut needs +50% sales to pay back. Of 400 earlier 7.5-12.5% cuts in the same
department, 108 reached +50%; two earlier cuts of the same item reached it once (counted three times each). The
chance is the mean of Beta(1 + 108 + 3, 1 + 292 + 3) = 27%, with an 80% range from that Beta. A 30% cut at a 30%
margin can never pay back: chance 0.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

VERSION = "promo-rec-1.0.0"
DEPT_WINDOW = 0.025      # similar department cuts: within 2.5 points of depth
ITEM_WINDOW = 0.05       # earlier cuts of the same item: within 5 points
ITEM_WEIGHT = 3
DRAWS = 20_000         # the 80% range: percentiles of seeded Beta draws (no extra dependency)
EPS = 1e-9               # at exactly break-even the cut pays back (floating point, decision 108)


def need(depth: np.ndarray | float, margin: float) -> np.ndarray:
    """Break-even lift d / (m - d); infinite at or beyond the margin."""
    d = np.asarray(depth, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(d < margin, d / (margin - d), np.inf)


def paid_back(lift: np.ndarray, depth: np.ndarray, margin: float) -> np.ndarray:
    return np.asarray(lift) >= need(depth, margin) - EPS


@dataclass
class History:
    """Earlier real cuts: department and item of each, its depth and its controlled lift."""
    dept: np.ndarray
    item: np.ndarray
    depth: np.ndarray
    lift: np.ndarray


@dataclass
class Chance:
    p: np.ndarray
    lo: np.ndarray
    hi: np.ndarray
    similar: np.ndarray        # department cuts found
    same_item: np.ndarray      # earlier cuts of the same item found


def chance(h: History, dept: np.ndarray, item: np.ndarray, depth: np.ndarray, margin: float) -> Chance:
    n = len(depth)
    p, lo, hi = np.zeros(n), np.zeros(n), np.zeros(n)
    sim, same = np.zeros(n, dtype=int), np.zeros(n, dtype=int)
    for k in range(n):
        if depth[k] >= margin:
            continue                                       # cannot pay back: chance 0, no range
        bar = need(depth[k], margin) - EPS
        mi = (h.item == item[k]) & (np.abs(h.depth - depth[k]) <= ITEM_WINDOW + EPS)
        md = (h.dept == dept[k]) & (np.abs(h.depth - depth[k]) <= DEPT_WINDOW + EPS) & ~mi   # an item's own cut: 3x, once
        yes = int((h.lift[md] >= bar).sum()) + ITEM_WEIGHT * int((h.lift[mi] >= bar).sum())
        no = int(md.sum()) + ITEM_WEIGHT * int(mi.sum()) - yes
        a, b = 1 + yes, 1 + no
        p[k] = a / (a + b)
        lo[k], hi[k] = np.percentile(np.random.default_rng(144).beta(a, b, DRAWS), [10, 90])
        sim[k], same[k] = int(md.sum()), int(mi.sum())
    return Chance(p, lo, hi, sim, same)


def top(order_key: np.ndarray, tiebreak: np.ndarray, share: float = 0.2) -> np.ndarray:
    """Indices of the first ceil(share * n) by order_key descending, ties by tiebreak ascending."""
    n = len(order_key)
    k = int(np.ceil(share * n))
    return np.lexsort((tiebreak, -order_key))[:k]


def policies(c: Chance, depth: np.ndarray, series: np.ndarray, share: float = 0.2) -> dict[str, np.ndarray]:
    """The picks of each policy in decision 144 (random is scored by its expectation, not picks)."""
    return {"recommender": top(c.p, depth, share),          # ties: shallower first
            "deepest": top(depth, series, share),
            "shallowest": top(-depth, series, share)}


def auc(score: np.ndarray, y: np.ndarray) -> float | None:
    pos, neg = score[y], score[~y]
    if len(pos) == 0 or len(neg) == 0:
        return None
    gt = (pos[:, None] > neg[None, :]).sum() + 0.5 * (pos[:, None] == neg[None, :]).sum()
    return float(gt / (len(pos) * len(neg)))
