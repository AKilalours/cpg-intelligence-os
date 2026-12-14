"""A separate process that runs the durable agent and kills itself with SIGKILL at one step (tests/test_durable.py).

    python -m tests.durable_child DATABASE_URL RUN_KEY STEP MOMENT
"""

import os
import signal
import sys

import psycopg

from cpgos.agent import durable


def main() -> None:
    url, key, step, moment = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]

    def crash(n: int, m: str) -> None:
        if n == step and m == moment:
            os.kill(os.getpid(), signal.SIGKILL)          # no cleanup, no rollback handler: the process is gone

    with psycopg.connect(url, autocommit=True) as conn:
        durable.run(conn, key, crash=crash)


if __name__ == "__main__":
    main()
