"""Timed runs on a laptop: wait until the machine is quiet, then record how busy it was (decision 150 addendum).

Example: the SafetyEval replay is running at 90% CPU. `wait_until_quiet()` sees it, waits, and the report says
"waited 312 s for: run_live_provider_eval (pid 4411, 90% CPU)". During the run `CpuSampler` reads the load
average and total CPU once a second, so the report can say "load 3.1 mean, 6.0 max; CPU 41% mean".
"""

from __future__ import annotations

import os
import subprocess
import threading
import time

HEAVY_NAMES = ("run_live_provider_eval", "safety_eval", "safetyeval")
MODEL_RUNNERS = ("ollama runner", "llama-server", "llama_server")
MAX_LOAD_1M = 4.0
MAX_OTHER_CPU = 50.0


def busy_reasons(procs: list[dict], load_1m: float, own_pids: set[int]) -> list[str]:
    """Why the machine is not quiet; empty when a timed run may start.

    procs: dicts with pid, cpu (percent of one core), cmd. Pure, so it can be tested without a busy machine.
    """
    out = []
    for p in procs:
        if p["pid"] in own_pids:
            continue
        cmd = p["cmd"].lower()
        if any(n in cmd for n in HEAVY_NAMES):
            out.append(f"SafetyEval replay (pid {p['pid']}, {p['cpu']:.0f}% CPU)")
        elif any(n in cmd for n in MODEL_RUNNERS) and p["cpu"] > 5:
            out.append(f"local model runner (pid {p['pid']}, {p['cpu']:.0f}% CPU)")
        elif p["cpu"] > MAX_OTHER_CPU:
            out.append(f"{p['cmd'][:60]} (pid {p['pid']}, {p['cpu']:.0f}% CPU)")
    if load_1m >= MAX_LOAD_1M:
        out.append(f"1-minute load average {load_1m:.1f} (limit {MAX_LOAD_1M})")
    return out


def _snapshot() -> list[dict]:
    """Every process with its CPU use as `ps` reports it (percent of one core)."""
    txt = subprocess.run(["ps", "-Ao", "pid=,ppid=,%cpu=,command="], capture_output=True, text=True).stdout
    out = []
    for line in txt.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4:
            out.append({"pid": int(parts[0]), "ppid": int(parts[1]), "cpu": float(parts[2]), "cmd": parts[3]})
    return out


def _family(procs: list[dict], root: int) -> set[int]:
    """root, its ancestors and all its descendants: this run's own processes are never 'other' load."""
    parent = {p["pid"]: p["ppid"] for p in procs}
    fam, x = {root}, root
    while x in parent and parent[x] not in fam and parent[x] > 1:
        x = parent[x]
        fam.add(x)
    grew = True
    while grew:
        kids = {p["pid"] for p in procs if p["ppid"] in fam} - fam
        fam |= kids
        grew = bool(kids)
    return fam


def wait_until_quiet(poll_s: float = 30.0, max_wait_s: float = 4 * 3600) -> dict:
    """Block until busy_reasons() is empty. Returns what was waited for, for the report."""
    t0, seen = time.time(), []
    while True:
        procs = _snapshot()
        reasons = busy_reasons(procs, os.getloadavg()[0], _family(procs, os.getpid()))
        if not reasons:
            return {"waited_s": round(time.time() - t0), "waited_for": sorted(set(seen)),
                    "load_1m_at_start": round(os.getloadavg()[0], 2)}
        seen.extend(r.split(" (")[0] for r in reasons)
        if time.time() - t0 > max_wait_s:
            raise SystemExit(f"machine still busy after {max_wait_s:.0f} s: {reasons}")
        print(f"waiting for a quiet machine: {reasons}", flush=True)
        time.sleep(poll_s)


class CpuSampler:
    """Once a second: the 1-minute load average, and total CPU (sum of every process's `ps` %CPU / cores)."""

    def __init__(self, every_s: float = 1.0):
        self.every_s, self.load, self.cpu = every_s, [], []
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        cores = os.cpu_count() or 1
        while True:                                  # one sample at the start, then once a second
            self.load.append(os.getloadavg()[0])
            self.cpu.append(min(100.0, sum(p["cpu"] for p in _snapshot()) / cores))
            if self._stop.wait(self.every_s):
                break

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join()

    def report(self) -> dict:
        def summ(xs):
            return {"mean": round(sum(xs) / len(xs), 1), "max": round(max(xs), 1)} if xs else None
        return {"cores": os.cpu_count(), "samples": len(self.cpu), "load_1m": summ(self.load),
                "cpu_percent_of_all_cores": summ(self.cpu)}


def docker_context() -> dict:
    """The Docker VM size and the containers sharing it (they compete with Postgres)."""
    def run(*a):
        try:
            return subprocess.run(a, capture_output=True, text=True, timeout=20).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            return ""
    vm = run("colima", "list", "--json")
    names = [n for n in run("docker", "ps", "--format", "{{.Names}}").splitlines() if n]
    return {"vm": vm or None, "running_containers": sorted(names)}
