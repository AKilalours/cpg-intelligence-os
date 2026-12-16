"""Set up and check the live upload-to-match flow (docs/decisions.md 145).

  python scripts/live.py samples            write cpgos/live_samples.json from public-snapshot (deterministic)
  python scripts/live.py samples --check    exit 1 if that file is out of date
  python scripts/live.py seed --to URL      migrate the hosted database, copy the newest rules model and layout
                                            router from your local database, and load the sample payments
  python scripts/live.py check --api URL    upload every sample to a running live API and print what came back

The hosted database never gets the answer key, the ledger or any image: only the two models tier 1 needs
(learned locally from the training split) and the simulated payments in cpgos/live_samples.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SNAP = ROOT / "public-snapshot" / "snap"
OUT = ROOT / "cpgos" / "live_samples.json"

# Six snapshot invoices where tier 1 read the invoice number, date and total the same as the accepted value
# and where OCR of the published (recompressed) image still shows the invoice number and total. Each is paired
# with one simulated payment that shows one branch of the cash-application engine. The payment is built from
# the accepted values; what the engine decides is whatever the live read gives it.
SCENARIOS = [
    (1327, "exact", "Reference and amount both match"),
    (2239, "typo", "Reference has a typo, amount matches"),
    (6286, "no_reference", "No reference, amount is unique"),
    (9707, "deduction", "Paid less, deduction explained on the line"),
    (1817, "short_pay", "Paid less, no explanation"),
    (1832, "no_payment", "No payment has arrived"),
]
PAY_AFTER_DAYS = 30
DEDUCTION = Decimal("25.00")
SHORT_BY = Decimal("50.00")


def accepted(doc_id: int) -> dict:
    d = json.loads((SNAP / f"_api_documents_{doc_id}.json").read_text())
    return {f["field"]: f["value"] for f in d["fields"]}


def swap_last_two(ref: str) -> str:
    return ref[:-2] + ref[-1] + ref[-2]


def build_samples() -> dict:
    out = []
    for doc_id, scenario, title in SCENARIOS:
        v = accepted(doc_id)
        img = SNAP / "img" / f"{doc_id}.jpg"
        number, total = v["invoice_number"], Decimal(v["total"])
        paid_on = (date.fromisoformat(v["invoice_date"]) + timedelta(days=PAY_AFTER_DAYS)).isoformat()
        payment = {
            "exact": {"date": paid_on, "gross": str(total), "reference": number},
            "typo": {"date": paid_on, "gross": str(total), "reference": swap_last_two(number)},
            "no_reference": {"date": paid_on, "gross": str(total), "reference": None},
            "deduction": {"date": paid_on, "gross": str(total), "deduction": str(DEDUCTION),
                          "reference": number, "code": "Promotional allowance"},
            "short_pay": {"date": paid_on, "gross": str(total - SHORT_BY), "reference": number},
            "no_payment": None,
        }[scenario]
        out.append({"key": f"sample-{doc_id}", "document_id": doc_id, "image": f"snap/img/{doc_id}.jpg",
                    "image_sha256": hashlib.sha256(img.read_bytes()).hexdigest(), "scenario": scenario,
                    "title": title, "accepted": {k: v[k] for k in ("invoice_number", "invoice_date", "total",
                                                                   "currency")},
                    "payment": payment})
    return {"about": "Simulated remittance for the live demo. Built by scripts/live.py samples; do not edit.",
            "payer": "One simulated payer", "pay_after_days": PAY_AFTER_DAYS, "samples": out}


def render(data: dict) -> str:
    return json.dumps(data, indent=2) + "\n"


def cmd_samples(args) -> int:
    text = render(build_samples())
    if args.check:
        if not OUT.is_file() or OUT.read_text() != text:
            print(f"{OUT.relative_to(ROOT)} is out of date: run python scripts/live.py samples")
            return 1
        print("samples up to date")
        return 0
    OUT.write_text(text)
    print(f"wrote {OUT.relative_to(ROOT)} ({len(build_samples()['samples'])} samples)")
    return 0


def cmd_seed(args) -> int:
    import psycopg

    from cpgos import config, db, live
    from cpgos.documents import layout, rules

    src = args.source or config.get("CPGOS_DATABASE_URL")
    dst = args.to
    if not dst:
        print("STOP: give the hosted database with --to (or LIVE_DATABASE_URL=... make live-seed)")
        return 2
    if src == dst:
        print("STOP: --to is your local database. Give the hosted one.")
        return 2
    with psycopg.connect(src) as s:
        rid, model = rules.load_model(s)
        try:
            lid, router = layout.load(s)
        except LookupError:
            lid, router = None, None
    print(f"local rules model {rid} ({model.version}), layout router {lid}")
    db.wait_until_ready(dst, timeout=60)
    with psycopg.connect(dst, autocommit=True) as d:
        applied = db.migrate(d)
        print(f"migrations applied: {len(applied)}")
        with d.transaction():
            new_rid = rules.save_model(d, model)
        new_lid = layout.save(d, router) if router is not None else None
        with d.transaction():
            n = live.seed_samples(d)
    print(f"hosted rules model {new_rid}, layout router {new_lid}, sample payments {n}")
    print("DONE: the hosted database is ready")
    return 0


def cmd_check(args) -> int:
    import httpx

    from cpgos import live

    data = build_samples()
    base = args.api.rstrip("/")
    with httpx.Client(timeout=180) as c:
        status = c.get(f"{base}/live/status").json()
        print(json.dumps(status))
        bad = 0
        problem = live.ocr_problem(status["ocr"])
        if problem:
            print(f"STOP: the server's {problem}. Redeploy it from deploy/live/Dockerfile.")
            bad += 1
        for s in data["samples"]:
            body = (SNAP / "img" / f"{s['document_id']}.jpg").read_bytes()
            r = c.post(f"{base}/live/invoices", content=body, headers={"Content-Type": "image/jpeg"})
            if r.status_code != 201:
                print(f"{s['key']}: HTTP {r.status_code} {r.text[:200]}")
                bad += 1
                continue
            res = r.json()
            vals = {f["field"]: f["value"] for f in res["fields"]}
            same = all(vals.get(k) == s["accepted"][k] for k in ("invoice_number", "invoice_date", "total"))
            m = res["match"]
            top = m["payments"][0] if m["payments"] else None
            print(f"{s['key']} {s['scenario']:<12} read {'as accepted' if same else 'DIFFERENT'} "
                  f"in {res['read']['seconds']}s, layout {'known' if res['layout']['known'] else 'new'}: "
                  f"{m['status']}" + (f" ({top['decision']} {top['confidence']:.2f})" if top else ""))
            if not same:
                print("   read:", {k: vals.get(k) for k in s["accepted"]}, "accepted:", s["accepted"])
                bad += 1
    print(f"STOP: {bad} problem(s) above." if bad else
          f"DONE: all {len(data['samples'])} samples read as accepted on the measured OCR.")
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("samples")
    p.add_argument("--check", action="store_true")
    p = sub.add_parser("seed")
    p.add_argument("--to", help="hosted database URL (keep it out of the repo: pass it from your shell)")
    p.add_argument("--source", help="local database URL (default: CPGOS_DATABASE_URL)")
    p = sub.add_parser("check")
    p.add_argument("--api", required=True)
    args = ap.parse_args()
    return {"samples": cmd_samples, "seed": cmd_seed, "check": cmd_check}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
