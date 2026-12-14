"""Which planned price cuts are likely to pay back (docs/decisions.md 144).

    python scripts/promo_recommend.py design    # the last development window (8 weeks before the test); reported only
    python scripts/promo_recommend.py score     # once: the 167 cuts in the test weeks (reports/promo-rec-1.0.0_test.json)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cpgos.forecast import data, evidence  # noqa: E402
from cpgos.forecast import recommend as r  # noqa: E402

MARGIN, SHARE, BOOT, SEED = 0.30, 0.2, 4000, 144
REPORT = ROOT / "reports" / f"{r.VERSION}_test.json"


def evaluate(w, ev, start: int, end: int) -> dict:
    """Candidates: real cuts in weeks [start, end). History: every cut before start."""
    cand = (ev["week"] >= start) & (ev["week"] < end)
    hist = ev["week"] < start
    s, d, lift = ev["series"][cand], ev["depth"][cand], ev["lift"][cand]
    h = r.History(w.dept[ev["series"][hist]], w.item[ev["series"][hist]], ev["depth"][hist], ev["lift"][hist])
    c = r.chance(h, w.dept[s], w.item[s], d, MARGIN)
    y = r.paid_back(lift, d, MARGIN)
    n = len(y)

    def shares(idx: np.ndarray) -> dict[str, float]:
        cc = r.Chance(c.p[idx], c.lo[idx], c.hi[idx], c.similar[idx], c.same_item[idx])
        picks = r.policies(cc, d[idx], s[idx], SHARE)
        out = {k: float(y[idx][v].mean()) for k, v in picks.items()}
        out["random"] = float(y[idx].mean())
        return out

    point = shares(np.arange(n))
    rng = np.random.default_rng(SEED)
    boots = [shares(rng.integers(0, n, n)) for _ in range(BOOT)]

    def diff(a: str, b: str) -> dict:
        x = np.array([q[a] - q[b] for q in boots])
        lo, hi = np.percentile(x, [2.5, 97.5])
        return {"difference": round(point[a] - point[b], 4), "ci95": [round(float(lo), 4), round(float(hi), 4)],
                "beats": bool(lo > 0)}

    base = y.mean()
    brier, brier_base = float(np.mean((c.p - y) ** 2)), float(np.mean((base - y) ** 2))
    picks = r.policies(c, d, s, SHARE)
    return {
        "version": r.VERSION, "margin": MARGIN, "candidates": n, "top_k": int(np.ceil(SHARE * n)),
        "weeks": [start, end], "history_cuts": int(hist.sum()), "paid_back": int(y.sum()),
        "share_paid_back_in_top": {k: round(v, 4) for k, v in point.items()},
        "vs_random": diff("recommender", "random"), "vs_deepest": diff("recommender", "deepest"),
        "vs_shallowest_reported_only": diff("recommender", "shallowest"),
        "auc": r.auc(c.p, y), "brier": round(brier, 4), "brier_base_rate": round(brier_base, 4),
        "mean_chance": round(float(c.p.mean()), 4), "observed_share": round(float(base), 4),
        "ships": bool(diff("recommender", "random")["beats"] and diff("recommender", "deepest")["beats"]),
        "top_picks": [{"series": int(s[i]), "item": str(w.item[s[i]]), "store": str(w.store[s[i]]),
                       "dept": str(w.dept[s[i]]), "depth": round(float(d[i]), 4),
                       "chance": round(float(c.p[i]), 4), "range80": [round(float(c.lo[i]), 4), round(float(c.hi[i]), 4)],
                       "similar": int(c.similar[i]), "same_item": int(c.same_item[i]),
                       "lift": round(float(lift[i]), 4), "paid_back": bool(y[i])} for i in picks["recommender"]],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=("design", "score"))
    a = ap.parse_args()
    w = data.load()
    ev = evidence.build(w)
    T = w.test_start
    if a.command == "design":
        out = evaluate(w, ev, T - data.HORIZON, T)
        out.pop("top_picks")
        print(json.dumps({"design_window": out}, indent=1))
        return 0
    if REPORT.exists():
        print(f"already scored ({REPORT.relative_to(ROOT)}); scored once per version")
        return 1
    out = evaluate(w, ev, T, T + data.TEST_WEEKS)
    REPORT.write_text(json.dumps(out, indent=1))
    print(json.dumps({k: v for k, v in out.items() if k != "top_picks"}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
