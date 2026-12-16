"""A separate process that sends one ERP instruction and kills itself with SIGKILL at one moment
(tests/test_erp_writeback.py).

    python -m tests.erp_child DATABASE_URL MOMENT
"""

import os
import signal
import sys

import psycopg

from cpgos.erp import sender
from cpgos.erp.standin import StandinERP


def main() -> None:
    url, moment = sys.argv[1], sys.argv[2]

    def crash(m: str) -> None:
        if m == moment:
            os.kill(os.getpid(), signal.SIGKILL)          # no cleanup, no rollback handler: the process is gone

    with psycopg.connect(url, autocommit=True) as conn:
        erp = StandinERP(url)
        sender.send_one(conn, erp, crash=crash)


if __name__ == "__main__":
    main()
