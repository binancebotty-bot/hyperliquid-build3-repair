"""Collects the hot-path replay bench (test_hotpath_replay_bench.py is a script, so pytest and unittest found no tests).
Runs it headless in a subprocess at the default worker count and requires every check to pass (TOTAL=n FAILED=0)."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
BENCH = HERE / "test_hotpath_replay_bench.py"


def test_hotpath_bench_passes_at_default_workers():
    env = {k: v for k, v in os.environ.items() if k != "HL_BENCH_HOT_SEND_WORKERS"}
    env.update(HL_BENCH_STRICT="1", HL_BENCH_TIME_SCALE="1", HL_BENCH_FILLS="300",
               HL_LEADER_NETWORK="testnet", HL_FOLLOWER_NETWORK="testnet")
    proc = subprocess.run([sys.executable, str(BENCH)], cwd=str(HERE), env=env,
                          capture_output=True, text=True, timeout=540)
    tail = (proc.stdout or "")[-2000:] + (proc.stderr or "")[-500:]
    assert proc.returncode == 0, tail
    summary = [line for line in proc.stdout.splitlines() if line.startswith("TOTAL=")]
    assert summary, tail
    assert summary[-1].endswith("FAILED=0"), summary[-1]
