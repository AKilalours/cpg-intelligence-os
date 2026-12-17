"""Is the deployed live server the one the numbers were measured with? Reads /live/status only: no uploads.

    .venv/bin/python scripts/live_status_check.py --api https://cpgos-live.onrender.com
    .venv/bin/python scripts/live_status_check.py --api ... --since <commit>   # also: redeployed since that commit

Example: on 2026-12-17 the server said "ocr": "tesseract-5.3.0-psm3-x2" and had no "ocr_expected" or "commit":
it still ran code from before PR #72, so it never got the Tesseract 5.5 image. This prints each problem and STOP,
and exits 1. A free Render server sleeps; the first request can take about a minute, so it retries for 5 minutes.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cpgos import live  # noqa: E402


def fetch_status(api: str, wait_s: float = 300) -> dict:
    t0, last = time.time(), None
    while time.time() - t0 < wait_s:
        try:
            with urllib.request.urlopen(f"{api.rstrip('/')}/live/status", timeout=90) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = type(e).__name__
        time.sleep(10)                                  # asleep or the database waking up: try again
    raise SystemExit(f"STOP: no status from {api} in {wait_s:.0f} s ({last})")


def deployed_since(server_commit: str, since: str) -> bool:
    """True when the server's commit contains `since` (the last change to the server's code)."""
    return subprocess.run(["git", "merge-base", "--is-ancestor", since, server_commit], cwd=ROOT,
                          capture_output=True).returncode == 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", required=True)
    ap.add_argument("--since", help="a commit the server must include (the last change to cpgos/ or deploy/live/)")
    ap.add_argument("--wait", type=float, default=300)
    a = ap.parse_args()
    status = fetch_status(a.api, a.wait)
    print(json.dumps(status))
    problems = live.live_problems(status)
    if a.since and status.get("commit") and not deployed_since(status["commit"], a.since):
        problems.append(f"the server runs commit {status['commit'][:7]}, older than {a.since[:7]}, the last change "
                        "to its code")
    for p in problems:
        print(f"STOP: {p}.")
    print("DONE: the live server reads with the measured Tesseract and runs current code" if not problems else
          "STOP: redeploy the live server (see docs/decisions.md 152)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
