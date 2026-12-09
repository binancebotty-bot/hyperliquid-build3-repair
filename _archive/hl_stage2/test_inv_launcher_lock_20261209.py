"""Headless subprocess coverage of the Core launcher locks (testnet, no keys/network)."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

CORE = Path(__file__).with_name("HL_Live_Copy_Service_Core.py")


pytestmark = pytest.mark.skipif(os.name != "nt", reason="launcher contract requires Windows CREATE_NO_WINDOW")


def _env(tmp_path, state_dir):
    env = os.environ.copy()
    env.update({
        "HL_LEADER_NETWORK": "testnet",
        "HL_FOLLOWER_NETWORK": "testnet",
        "HL_LIVE_AUDIT_DIR": str(state_dir),
        "HL_LIVE_ENV_FILE": str(tmp_path / "missing.env"),
        "HL_LIVE_WS_ENABLED": "0",
        "PYTHONPATH": str(CORE.parent),
    })
    env.pop("HL_TESTNET_AGENT_PRIVATE_KEY", None)
    env.pop("HL_TESTNET_ACCOUNT_ADDRESS", None)
    return env


def _start_holder(code, env, *args):
    proc = subprocess.Popen(
        [sys.executable, "-c", code, *map(str, args)], env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert proc.stdout is not None
    ready = proc.stdout.readline().strip()
    if ready != "READY":
        stderr = proc.stderr.read() if proc.stderr else ""
        proc.wait(timeout=5)
        pytest.fail(f"lock holder did not start (exit={proc.returncode}): {stderr}")
    return proc


def _launcher(code, env):
    return subprocess.run(
        [sys.executable, "-c", code], env=env, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, timeout=10,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


def test_launcher_refuses_second_process_machine_wide(tmp_path):
    lock = tmp_path / "machine" / "engine.lock"
    holder_code = (
        "import sys,time; from pathlib import Path; import HL_Live_Copy_Service_Core as c; "
        f"c._global_instance_lock_path=lambda: Path({str(lock)!r}); "
        "c.acquire_global_instance_lock(Path(sys.argv[1])); print('READY',flush=True); time.sleep(30)"
    )
    launcher_code = (
        "import sys; from pathlib import Path; import HL_Live_Copy_Service_Core as c; "
        f"c._global_instance_lock_path=lambda: Path({str(lock)!r}); "
        "sys.argv=['core','--once']; c.main()"
    )
    env = _env(tmp_path, tmp_path / "state-b")
    holder = _start_holder(holder_code, env, tmp_path / "state-a")
    try:
        result = _launcher(launcher_code, env)
        assert result.returncode != 0
        assert "INSTANCE_ALREADY_RUNNING_GLOBAL" in result.stderr
    finally:
        holder.terminate()
        holder.wait(timeout=5)


def test_launcher_refuses_second_process_for_same_state(tmp_path):
    state = tmp_path / "same-state"
    holder_code = (
        "import sys,time; from pathlib import Path; import HL_Live_Copy_Service_Core as c; "
        "c.acquire_instance_lock(Path(sys.argv[1])); print('READY',flush=True); time.sleep(30)"
    )
    launcher_code = "import sys; import HL_Live_Copy_Service_Core as c; sys.argv=['core','--repair-ledger-catch-up']; c.main()"
    env = _env(tmp_path, state)
    holder = _start_holder(holder_code, env, state)
    try:
        result = _launcher(launcher_code, env)
        assert result.returncode != 0
        assert "INSTANCE_ALREADY_RUNNING:" in result.stderr
    finally:
        holder.terminate()
        holder.wait(timeout=5)
