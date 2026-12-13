"""Prophet against the shipped LightGBM on a stratified 3,000-series sample (docs/decisions.md 132).

    python scripts/forecast_prophet.py design   # 4 development origins; test weeks cut off first (rerunnable)
    python scripts/forecast_prophet.py score    # once: the held-out final 8 weeks (writes reports/)

The sample is drawn from demand classes computed before the test origin only. LightGBM is the shipped model
trained on all 30,490 series, restricted to the sample afterwards, never retrained on it.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cpgos.forecast import compare, data, gbm, metrics, models, prophet_model, stats_models  # noqa: E402

VERSION = "prophet-1.0.0"
REPORT = ROOT / "reports" / f"{VERSION}_test.json"
OUT = ROOT / "local_runs"
CACHE = OUT / "forecast_cache"
CONTEXT = ("seasonal_naive", "ses", "auto_arima", "ets", "theta")


def _sample(full: data.Weekly) -> np.ndarray:
    return prophet_model.stratified_sample(metrics.demand_class(full.units[:, :full.test_start]))


def _score(units, price, o, fcs, s) -> tuple[dict, dict, dict]:
    """Scores and paired comparisons over the sampled series s, at origin o."""
    train, actual = units[s, :o], units[s, o:o + data.HORIZON]
    wts, cls, sc = metrics.weights(train, price[s, :o]), metrics.demand_class(train), metrics.scale(train)
    scores = {k: metrics.summary(actual, f, train, wts, cls) for k, f in fcs.items()}
    r = {k: metrics.rmsse(actual, f, sc) for k, f in fcs.items()}
    paired = {f"lgbm_vs_{k}": compare.paired_bootstrap(r["lgbm"], r[k], wts) for k in ("prophet", *CONTEXT) if k in r}
    return scores, paired, {c: int((cls == c).sum()) for c in metrics.CLASSES}


def _forecasts(units, weeks, s, lgbm_full) -> dict[str, np.ndarray]:
    H = units[s]
    fcs = {k: models.LOCAL[k](H, data.HORIZON) for k in ("seasonal_naive", "ses")}
    fcs.update(stats_models.forecast_all(H, data.HORIZON))
    fcs["lgbm"] = lgbm_full[s]
    t = time.time()
    fcs["prophet"] = prophet_model.forecast(H, weeks, data.HORIZON)
    print(f"   prophet: {len(s)} series in {time.time() - t:.0f}s, "
          f"{int((~np.isnan(fcs['prophet']).any(axis=1)).sum())} with a forecast", flush=True)
    return fcs


def _row(name, sc):
    bc = " ".join(f"{c} {v:.3f}" for c, v in sc["by_class"].items() if v is not None)
    return f"   {name:<15} WRMSSE {sc['wrmsse']:.4f}  scored {sc['series_scored']:>5}  bias {sc['bias']:+.3f} | {bc}"


def cmd_design() -> int:
    full = data.load()
    s = _sample(full)
    w = full.upto(full.test_start)                       # the test weeks are gone from here on
    out = {"version": VERSION, "sample": len(s), "origins": {}}
    for o in [w.units.shape[1] - data.HORIZON * k for k in range(data.DEV_ORIGINS, 0, -1)]:   # = full.dev_origins()
        cached = CACHE / f"lgbm_{gbm.VERSION}_{w.weeks[o]}.npy"
        lg = np.load(cached) if cached.exists() else gbm.lgbm(w.upto(o), o)
        fcs = _forecasts(w.units[:, :o], w.weeks[:o], s, lg)
        scores, paired, _ = _score(w.units, w.price, o, fcs, s)
        out["origins"][str(w.weeks[o])] = {"scores": scores, "paired": paired}
        print(f" origin {w.weeks[o]}", flush=True)
        for k in ("lgbm", "prophet", *CONTEXT):
            print(_row(k, scores[k]))
        print(f"   lgbm_vs_prophet: {paired['lgbm_vs_prophet']}", flush=True)
    OUT.mkdir(exist_ok=True)
    (OUT / "prophet_design.json").write_text(json.dumps(out, indent=1))
    print("saved local_runs/prophet_design.json")
    return 0


def cmd_score() -> int:
    if REPORT.exists():
        print(f"already scored ({REPORT.relative_to(ROOT)}); the test weeks are scored once per version")
        return 0
    t0 = time.time()
    full = data.load()
    o = full.test_start
    s = _sample(full)
    lg = gbm.lgbm(full.upto(o), o)
    # Same model as forecast-1.1.0, or this is not the shipped LightGBM (decision 132).
    tr = full.units[:, :o]
    check = metrics.summary(full.units[:, o:], lg, tr, metrics.weights(tr, full.price[:, :o]), metrics.demand_class(tr))["wrmsse"]
    print(f"   lgbm full-catalogue WRMSSE {check:.4f} (forecast-1.1.0: 0.8551)", flush=True)
    assert abs(check - 0.8551) < 5e-4, "LightGBM does not reproduce the shipped model's test score"
    fcs = _forecasts(full.units[:, :o], full.weeks[:o], s, lg)
    scores, paired, classes = _score(full.units, full.price, o, fcs, s)
    p = paired["lgbm_vs_prophet"]
    lo, hi = p["ci95"]
    verdict = "prophet_wins" if lo > 0 else "lgbm_wins" if hi < 0 else "no_difference"
    body = {"version": VERSION, "prophet": prophet_model.VERSION, "gbm": gbm.VERSION, "shipped": "lgbm",
            "test_weeks": [str(full.weeks[o]), str(full.weeks[-1])], "catalogue": int(full.units.shape[0]),
            "sample": len(s), "sample_seed": prophet_model.SAMPLE_SEED, "sample_by_class": classes,
            "lgbm_full_catalogue_wrmsse": round(check, 4), "verdict": verdict,
            "scores": scores, "paired": paired,
            "sample_series": [f"{full.item[i]}|{full.store[i]}" for i in s]}
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text(json.dumps(body, indent=1, default=float))
    print(f"{VERSION} TEST (scored once): {full.weeks[o]} to {full.weeks[-1]}, sample {len(s)} {classes}")
    for k in ("lgbm", "prophet", *CONTEXT):
        print(_row(k, scores[k]))
    for k, v in paired.items():
        print(f"   {k}: {v}")
    print(f"verdict: {verdict}\nsaved {REPORT.relative_to(ROOT)}  {time.time() - t0:.0f}s")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["design", "score"])
    return cmd_design() if ap.parse_args().command == "design" else cmd_score()


if __name__ == "__main__":
    sys.exit(main())
