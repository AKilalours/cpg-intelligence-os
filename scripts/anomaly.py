"""Lost-sales detection on real M5 sales (Founding Staff project 4: "detecting anomalies in sales data").

    python scripts/anomaly.py design   # 24 development weeks before the test: choose the detector
    python scripts/anomaly.py score    # once per version: the chosen detector on the 8 test weeks
    python scripts/anomaly.py publish  # real flagged weeks and estimated lost sales, for the app

Rule written before any result (decision 116): each detector's threshold flags 1% of ordinary development
weeks; the detector that catches the most planted stock-outs at that rate ships (ties to the simpler one).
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

from cpgos.forecast import anomaly as an, data  # noqa: E402

VERSION = "anomaly-1.0.0"
FLAG_RATE = 0.01
ORDER = ("zero_rule", "poisson", "neg_binomial")          # simplest first, for ties
REPORT = ROOT / "reports" / f"{VERSION}_test.json"
DESIGN = ROOT / "local_runs" / f"{VERSION}_design.json"
PUBLISHED = ROOT / "data" / "processed" / "forecast" / "lost_sales.npz"


def evaluate(w: data.Weekly, weeks: range, seed: int, thresholds: dict | None = None) -> dict:
    stocked = ~np.isnan(w.price)
    clean = an.score_weeks(w.units, stocked, weeks)
    th = thresholds or {k: an.threshold_for(FLAG_RATE, clean[k]) for k in ORDER}
    U, planted = an.inject(w.units, w.price, weeks, 0.3, np.random.default_rng(seed))
    dirty = an.score_weeks(U, stocked, weeks)
    P = planted[:, weeks.start:weeks.stop]
    full = P & (U[:, weeks.start:weeks.stop] == 0)
    mu = np.stack([an.expected(w.units, t) for t in weeks], axis=1)
    # Dollars at stake in each planted week: expected units times shelf price (reported, not used to choose).
    at_stake = np.nan_to_num(mu * w.price[:, weeks.start:weeks.stop]) * P
    out = {"weeks": [str(w.weeks[weeks.start]), str(w.weeks[weeks.stop - 1])], "planted": int(P.sum()),
           "thresholds": th, "detectors": {}}
    for k in ORDER:
        flag_clean = np.nan_to_num(clean[k], nan=-1) > th[k]
        flag_dirty = np.nan_to_num(dirty[k], nan=-1) > th[k]
        bands = {}
        for name, lo, hi in (("1-3 a week", 1, 3), ("3-10 a week", 3, 10), ("10+ a week", 10, 1e9)):
            m = P & (mu >= lo) & (mu < hi)
            bands[name] = {"planted": int(m.sum()), "caught": round(float(flag_dirty[m].mean()), 4) if m.any() else None}
        out["detectors"][k] = {
            "flag_rate_on_real_weeks": round(float(flag_clean[~np.isnan(clean[k])].mean()), 4),
            "caught": round(float(flag_dirty[P].mean()), 4),
            "caught_dollar_weighted": round(float((at_stake * flag_dirty).sum() / at_stake.sum()), 4) if at_stake.sum() else None,
            "caught_full_stockouts": round(float(flag_dirty[full].mean()), 4),
            "caught_partial": round(float(flag_dirty[P & ~full].mean()), 4),
            "by_speed": bands}
    return out


def _show(r: dict) -> None:
    print(f"   weeks {r['weeks'][0]} to {r['weeks'][1]}, {r['planted']:,} planted stock-out weeks")
    for k, d in r["detectors"].items():
        b = " | ".join(f"{n}: {v['caught']:.0%}" for n, v in d["by_speed"].items() if v["caught"] is not None)
        print(f"   {k:<13} flags {d['flag_rate_on_real_weeks']:.1%} of real weeks; catches {d['caught']:.1%} "
              f"({d['caught_dollar_weighted']:.1%} of dollars at stake) "
              f"(full {d['caught_full_stockouts']:.1%}, partial {d['caught_partial']:.1%}) | {b}")


def choose(r: dict) -> str:
    best = max(r["detectors"][k]["caught"] for k in ORDER)
    return next(k for k in ORDER if r["detectors"][k]["caught"] >= best - 1e-9)


def cmd_design() -> int:
    t0 = time.time()
    w = data.load()
    T = w.test_start
    dev = w.upto(T)
    r = evaluate(dev, range(T - 24, T), seed=1)
    r["chosen"] = choose(r)
    DESIGN.parent.mkdir(exist_ok=True)
    DESIGN.write_text(json.dumps(r, indent=1))
    print(f"{VERSION} design (development weeks only, test weeks cut off):")
    _show(r)
    print(f"   chosen by the rule written beforehand: {r['chosen']}   ({time.time() - t0:.0f}s)")
    return 0


def cmd_score() -> int:
    if REPORT.exists():
        print(f"already scored ({REPORT.relative_to(ROOT)}); the test weeks are scored once per version")
        return 0
    if not DESIGN.exists():
        print("run design first: the detector and its threshold are chosen on development weeks")
        return 1
    d = json.loads(DESIGN.read_text())
    w = data.load()
    T = w.test_start
    r = evaluate(w, range(T, T + data.HORIZON), seed=2, thresholds=d["thresholds"])
    r.update({"version": VERSION, "chosen": d["chosen"], "chosen_in_design": d["detectors"][d["chosen"]],
              "flag_rate_target": FLAG_RATE})
    REPORT.write_text(json.dumps(r, indent=1))
    print(f"{VERSION} TEST (scored once; thresholds from design):")
    _show(r)
    print(f"   shipped: {d['chosen']}   saved {REPORT.relative_to(ROOT)}")
    return 0


def cmd_publish() -> int:
    """Real weeks the shipped detector flags over the last 52 weeks of data, with estimated lost sales:
    expected units minus sold, at the week's shelf price. An estimate: it assumes normal sales would have
    happened, and some flags will be data problems rather than empty shelves."""
    d = json.loads(DESIGN.read_text())
    k, th = d["chosen"], d["thresholds"][d["chosen"]]
    w = data.load()
    T = w.units.shape[1]
    weeks = range(T - 52, T)
    stocked = ~np.isnan(w.price)
    s = an.score_weeks(w.units, stocked, weeks)[k]
    mu = np.stack([an.expected(w.units, t) for t in weeks], axis=1)
    U, Pr = w.units[:, weeks.start:], w.price[:, weeks.start:]
    flag = np.nan_to_num(s, nan=-1) > th
    lost_units = np.where(flag, np.maximum(mu - U, 0), 0)
    lost = np.nan_to_num(lost_units * Pr)
    ii, jj = np.where(flag)
    np.savez_compressed(PUBLISHED, item=w.item[ii], store=w.store[ii], dept=w.dept[ii],
                        week=np.array([w.weeks[weeks.start + j].isoformat() for j in jj]),
                        sold=U[ii, jj].astype(np.float32), expected=mu[ii, jj].astype(np.float32),
                        price=Pr[ii, jj].astype(np.float32), lost=lost[ii, jj].astype(np.float32),
                        surprise=s[ii, jj].astype(np.float32), detector=np.array(k), threshold=np.array(th),
                        sold_total=np.array(float(np.nansum(U * Pr))), first_week=np.array(w.weeks[weeks.start].isoformat()),
                        last_week=np.array(w.weeks[T - 1].isoformat()))
    print(f"published {len(ii):,} flagged weeks over 52 weeks; estimated lost sales ${lost.sum():,.0f} "
          f"(of ${np.nansum(U * Pr):,.0f} sold)")
    return 0


# ---------- 1.1.0: the store-wide gap gate (docs/decisions.md 140) ----------

GATE_VERSION = "anomaly-1.1.0"
GATE_REPORT = ROOT / "reports" / f"{GATE_VERSION}_test.json"
SECOND_LOOK = ROOT / "reports" / f"{GATE_VERSION}_second_look.json"
NEW_SEEDS = range(3, 11)          # seeds 1 (design) and 2 (the 1.0.0 test) were already used; these never were


def _shipped_thresholds() -> tuple[str, float]:
    """The shipped detector and threshold, from the committed 1.0.0 test report (unchanged in 1.1.0)."""
    r = json.loads(REPORT.read_text())
    return r["chosen"], r["thresholds"][r["chosen"]]


def gate_shipped() -> bool:
    return GATE_REPORT.exists() and json.loads(GATE_REPORT.read_text()).get("ships") is True


def cmd_gate_score() -> int:
    """Fresh, once: old and new on the same 8 test weeks, stock-outs planted with seeds never used before."""
    if GATE_REPORT.exists():
        print(f"already scored ({GATE_REPORT.relative_to(ROOT)}); new seeds are used once")
        return 0
    k, th = _shipped_thresholds()
    w = data.load()
    T = w.test_start
    weeks = range(T, T + data.HORIZON)
    stocked = ~np.isnan(w.price)
    mu = np.stack([an.expected(w.units, t) for t in weeks], axis=1)
    per_seed, tot = {}, {"planted": 0, "old_caught": 0, "new_caught": 0, "stake": 0.0, "old_dollars": 0.0, "new_dollars": 0.0}
    for seed in NEW_SEEDS:
        U, planted = an.inject(w.units, w.price, weeks, 0.3, np.random.default_rng(seed))
        P = planted[:, weeks.start:weeks.stop]
        s = an.score_weeks(U, stocked, weeks)[k]
        old = np.nan_to_num(s, nan=-1) > th
        gap = an.store_gaps(U, w.store, weeks)
        new = old & ~gap
        stake = np.nan_to_num(mu * w.price[:, weeks.start:weeks.stop]) * P
        row = {"planted": int(P.sum()), "old_caught": int(old[P].sum()), "new_caught": int(new[P].sum()),
               "hidden_by_gate": int((old & gap)[P].sum()), "gap_store_weeks": int(len({(st, j) for st, j in
               zip(w.store[np.where(gap)[0]], np.where(gap)[1])})),
               "stake": float(stake.sum()), "old_dollars": float((stake * old).sum()), "new_dollars": float((stake * new).sum())}
        per_seed[seed] = row
        for key in tot:
            tot[key] += row[key]
        print(f"   seed {seed}: planted {row['planted']}, caught old {row['old_caught']} new {row['new_caught']}, "
              f"hidden by gate {row['hidden_by_gate']}, gap store-weeks {row['gap_store_weeks']}", flush=True)
    pooled = {"caught_old": tot["old_caught"] / tot["planted"], "caught_new": tot["new_caught"] / tot["planted"],
              "dollars_old": tot["old_dollars"] / tot["stake"], "dollars_new": tot["new_dollars"] / tot["stake"]}
    drop = pooled["dollars_old"] - pooled["dollars_new"]
    body = {"version": GATE_VERSION, "detector": k, "threshold": th, "gap_share": an.GAP_SHARE,
            "gap_lookback_weeks": an.GAP_LOOKBACK, "seeds": list(NEW_SEEDS),
            "weeks": [str(w.weeks[weeks.start]), str(w.weeks[weeks.stop - 1])], "per_seed": per_seed,
            "pooled": {k2: round(v, 6) for k2, v in pooled.items()}, "dollar_catch_drop": round(drop, 6),
            "passes_cost_rule": drop <= 0.01}
    GATE_REPORT.write_text(json.dumps(body, indent=1))
    print(f"{GATE_VERSION} fresh score on new seeds {list(NEW_SEEDS)}: planted dollars caught old "
          f"{pooled['dollars_old']:.2%} new {pooled['dollars_new']:.2%} (drop {drop:.2%}); weeks caught old "
          f"{pooled['caught_old']:.2%} new {pooled['caught_new']:.2%}\nsaved {GATE_REPORT.relative_to(ROOT)}")
    return 0


def cmd_second_look() -> int:
    """Old against new on real weeks already used for 1.0.0's numbers: a second look, not a fresh score."""
    if not GATE_REPORT.exists():
        print("run gate-score first")
        return 1
    k, th = _shipped_thresholds()
    w = data.load()
    stocked = ~np.isnan(w.price)
    out = {"version": GATE_VERSION, "label": "second look on the same weeks, not a fresh score"}
    T = w.test_start
    for name, weeks in (("test_weeks", range(T, T + data.HORIZON)), ("published_52_weeks", range(w.units.shape[1] - 52, w.units.shape[1]))):
        s = an.score_weeks(w.units, stocked, weeks)[k]
        old = np.nan_to_num(s, nan=-1) > th
        gap = an.store_gaps(w.units, w.store, weeks)
        new = old & ~gap
        mu = np.stack([an.expected(w.units, t) for t in weeks], axis=1)
        U, Pr = w.units[:, weeks.start:weeks.stop], w.price[:, weeks.start:weeks.stop]
        lost = np.nan_to_num(np.maximum(mu - U, 0) * Pr)
        valid = ~np.isnan(s)
        removed: dict[tuple[str, str], list] = {}
        for i, j in zip(*np.where(gap)):
            key = (str(w.store[i]), str(w.weeks[weeks.start + j]))
            r = removed.setdefault(key, [0, 0.0])
            if old[i, j]:
                r[0] += 1
                r[1] += float(lost[i, j])
        gaps = sorted(removed)
        out[name] = {"weeks": [str(w.weeks[weeks.start]), str(w.weeks[weeks.stop - 1])],
                     "flag_rate_old": round(float(old[valid].mean()), 5), "flag_rate_new": round(float(new[valid].mean()), 5),
                     "flagged_old": int(old.sum()), "flagged_new": int(new.sum()),
                     "lost_old": round(float((lost * old).sum()), 2), "lost_new": round(float((lost * new).sum()), 2),
                     "gap_store_weeks": [{"store": st, "week": wk, "flags_removed": removed[(st, wk)][0],
                                          "lost_removed": round(removed[(st, wk)][1], 2)} for st, wk in gaps]}
        o = out[name]
        print(f" {name} ({o['weeks'][0]} to {o['weeks'][1]}): flagged {o['flagged_old']:,} -> {o['flagged_new']:,}, "
              f"lost ${o['lost_old']:,.0f} -> ${o['lost_new']:,.0f}, gap store-weeks {len(gaps)}")
        for g in o["gap_store_weeks"]:
            print(f"    {g['store']} week of {g['week']}: {g['flags_removed']} flags, ${g['lost_removed']:,.0f} removed")
    r = json.loads(GATE_REPORT.read_text())
    r["removes_a_real_gap"] = len(out["published_52_weeks"]["gap_store_weeks"]) > 0
    r["ships"] = bool(r["passes_cost_rule"] and r["removes_a_real_gap"])
    GATE_REPORT.write_text(json.dumps(r, indent=1))
    SECOND_LOOK.write_text(json.dumps(out, indent=1))
    print(f"ships: {r['ships']} (cost rule {r['passes_cost_rule']}, removes a real gap {r['removes_a_real_gap']})")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["design", "score", "publish", "gate-score", "second-look"])
    return {"design": cmd_design, "score": cmd_score, "publish": cmd_publish, "gate-score": cmd_gate_score,
            "second-look": cmd_second_look}[ap.parse_args().command]()


if __name__ == "__main__":
    sys.exit(main())
