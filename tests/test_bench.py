"""The busy-machine guard for timed runs (docs/decisions.md 150 addendum)."""
import time

from cpgos import bench


def p(pid, cpu, cmd, ppid=1):
    return {"pid": pid, "ppid": ppid, "cpu": cpu, "cmd": cmd}


def test_quiet_machine_may_start():
    assert bench.busy_reasons([p(10, 3.0, "/usr/bin/python app.py"), p(11, 20.0, "Terminal")], 1.2, set()) == []


def test_safety_eval_replay_blocks_even_when_idle_for_a_moment():
    r = bench.busy_reasons([p(10, 0.5, "python -m src.run_live_provider_eval --replay")], 0.5, set())
    assert r and r[0].startswith("SafetyEval replay")


def test_local_model_runner_blocks_only_while_working():
    runner = "/opt/homebrew/bin/ollama runner --model /x/blobs/sha256-abc"
    assert bench.busy_reasons([p(10, 0.0, runner)], 0.5, set()) == []
    assert bench.busy_reasons([p(10, 180.0, runner)], 0.5, set())[0].startswith("local model runner")


def test_any_other_heavy_process_and_high_load_block():
    assert bench.busy_reasons([p(10, 75.0, "ffmpeg -i big.mov")], 0.5, set())
    assert bench.busy_reasons([], 4.0, set()) == ["1-minute load average 4.0 (limit 4.0)"]


def test_the_runs_own_processes_never_count():
    procs = [p(100, 0.0, "zsh", ppid=1), p(200, 95.0, "python scripts/ingest_load.py", ppid=100),
             p(300, 99.0, "python worker", ppid=200)]
    fam = bench._family(procs, 200)
    assert {100, 200, 300} <= fam
    assert bench.busy_reasons(procs, 0.5, fam) == []


def test_sampler_records_at_least_one_sample_even_for_a_short_run():
    with bench.CpuSampler(every_s=0.05) as s:
        time.sleep(0.01)
    r = s.report()
    assert r["samples"] >= 1 and r["load_1m"]["max"] >= 0 and 0 <= r["cpu_percent_of_all_cores"]["max"] <= 100
