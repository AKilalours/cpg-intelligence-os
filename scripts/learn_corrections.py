#!/usr/bin/env python3
"""Learning from reviewer corrections on deduction reason text ($0, no database, seconds).

    make corrections-design   the grid on the first unseen set (development): how the frozen rule was chosen
    make corrections-score    the frozen rule, once, on the second unseen set; writes reports/

Protocol: lines arrive in order. People answer what the router sends them during the first half; the second
half is scored. The same stream is played with no memory, for the comparison, and with 5% of people's
answers wrong, because a rule that learns from people also learns their mistakes.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cpgos.codes import baselines, data, learn  # noqa: E402

REPORT = ROOT / "reports" / f"{learn.RULE_VERSION}_test.json"
ERRORS = (0.0, 0.05)


def _run(nb, stream, margin, sim, conf, learning, err):
    r = learn.Router(nb, learn.CorrectionMemory(sim, conf), margin, learning)
    rows = learn.simulate(r, stream, reviewer_error=err, seed=7)
    return rows, r


def _scored(rows):
    return learn.summarize(rows[len(rows) // 2:])


def cmd_design() -> int:
    ex = data.generate()
    nb = baselines.CharNaiveBayes([e for e in ex if e.split == "train"])
    dev = [e for e in ex if e.split == "heldout"]
    best = None
    print(f"{'margin':>6} {'sim':>4} {'conf':>4} {'err':>4} {'review':>7} {'wrong':>6}")
    for margin in (0.3, 0.5, 0.6):
        for sim in (0.4, 0.5, 0.6):
            for conf in (1, 2):
                worst = None
                for err in ERRORS:
                    s = _scored(_run(nb, dev, margin, sim, conf, True, err)[0])
                    print(f"{margin:>6} {sim:>4} {conf:>4} {err:>4} {s['review_rate']:>7.3f} {s['accepted_wrong']:>6}")
                    worst = s if worst is None or s["accepted_wrong"] > worst["accepted_wrong"] else worst
                    if err == max(ERRORS):
                        key = (worst["accepted_wrong"], s["review_rate"])
                        if best is None or key < best[0]:
                            best = (key, (margin, sim, conf))
    print(f"\nchosen: fewest wrong acceptances at any reviewer error, then fewest reviews: margin, similarity, "
          f"confirmations = {best[1]}")
    frozen = (learn.MARGIN, learn.SIMILARITY, learn.CONFIRMATIONS)
    print("frozen in cpgos/codes/learn.py:", frozen, "(matches)" if frozen == best[1] else "(DIFFERS)")
    return 0 if frozen == best[1] else 1


def cmd_score(force: bool) -> int:
    if REPORT.exists() and not force:
        print(f"{REPORT.name} exists: the second unseen set is read once per rule version")
        print(REPORT.read_text())
        return 0
    ex = data.generate()
    nb = baselines.CharNaiveBayes([e for e in ex if e.split == "train"])
    test = [e for e in ex if e.split == "heldout2"]
    seen = [e for e in ex if e.split == "validation"]
    m, s, c = learn.MARGIN, learn.SIMILARITY, learn.CONFIRMATIONS
    out = {"rule": learn.RULE_VERSION, "data": data.DATA_VERSION, "stream": "unseen set 2, 800 lines, in order",
           "scored": "second half (400 lines); people answer the first half", "margin": m, "similarity": s,
           "confirmations": c, "runs": {}}
    for err in ERRORS:
        key = f"reviewer_error_{int(err * 100)}pct"
        base = _scored(_run(nb, test, m, s, c, False, err)[0])
        rows, router = _run(nb, test, m, s, c, True, err)
        one = _scored(_run(nb, test, m, s, 1, True, err)[0])
        curve = [learn.summarize(rows[i:i + 100])["review_rate"] for i in range(0, len(rows), 100)]
        after = [learn.Router(nb, router.memory, m).decide(e.text) for e in seen]
        out["runs"][key] = {
            "no_memory": base, "with_memory": _scored(rows), "one_confirmation_not_shipped": one,
            "review_rate_per_100_lines": curve, "corrections_remembered": len(router.memory.entries),
            "seen_phrasings_after_learning": {
                "n": len(seen), "right": sum(d.category == e.category for d, e in zip(after, seen)
                                             if d.category is not None),
                "sent_to_people": sum(d.category is None for d in after)}}
    dev = [e for e in ex if e.split == "heldout"]
    _, dev_router = _run(nb, dev, m, s, c, True, 0.0)
    moved = learn.Router(nb, dev_router.memory, m)
    out["transfer_from_set_1_to_set_2"] = learn.summarize(
        [{"route": (d := moved.decide(e.text)).route, "right": d.category == e.category} for e in test])
    REPORT.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["design", "score"])
    ap.add_argument("--force", action="store_true", help="rewrite the report (only to check it reproduces)")
    a = ap.parse_args()
    return cmd_design() if a.command == "design" else cmd_score(a.force)


if __name__ == "__main__":
    sys.exit(main())
