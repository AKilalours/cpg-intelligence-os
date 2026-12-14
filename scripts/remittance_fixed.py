"""The fixed-width remittance layout from the command line (docs/onboarding_walkthrough.md).

    .venv/bin/python scripts/remittance_fixed.py write OUT.txt     # every payment on file, in the new layout
    .venv/bin/python scripts/remittance_fixed.py check FILE.txt    # parse and validate only; nothing is loaded
    .venv/bin/python scripts/remittance_fixed.py load FILE.txt     # validate and load (payments already on file are skipped)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cpgos import db  # noqa: E402
from cpgos.ingest import remittance_fixed as rf  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=("write", "check", "load"))
    ap.add_argument("path", type=Path)
    a = ap.parse_args()
    if a.action == "check":
        try:
            blocks = rf.parse(a.path.read_text())
        except rf.Rejected as e:
            print(json.dumps({"status": "rejected", "reason": str(e)}))
            sys.exit(1)
        print(json.dumps({"status": "valid", "payments": len(blocks), "lines": sum(len(b.lines) for b in blocks),
                          "quarantined": sum(len(b.bad) for b in blocks)}))
        return
    with db.connect() as conn:
        conn.autocommit = True
        if a.action == "write":
            ids = [r[0] for r in conn.execute("SELECT payment_id FROM payment ORDER BY payment_id")]
            a.path.write_text(rf.write(conn, ids))
            print(json.dumps({"status": "written", "payments": len(ids), "path": str(a.path)}))
        else:
            print(json.dumps(rf.load(conn, a.path.read_text(), a.path.name), default=str))


if __name__ == "__main__":
    main()
