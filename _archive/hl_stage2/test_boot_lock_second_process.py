"""Exercise the real --once boot guard with isolated OS processes, without importing Core."""
import argparse
import ast
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace

CORE = Path(__file__).with_name("HL_Live_Copy_Service_Core.py")
READY = "BOOT_LOCKS_ACQUIRED"


def _child(lock_path, state_dir):
    # Execute only the actual lock definitions and main(), not module initialization.
    names = {"_global_instance_lock_path", "_global_holder_path",
             "acquire_global_instance_lock", "acquire_instance_lock", "main"}
    tree = ast.parse(CORE.read_text(encoding="utf-8-sig"), filename=str(CORE))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert {n.name for n in nodes} == names and len(nodes) == len(names)

    def post_lock():
        print(READY, flush=True)
        sys.stdin.read(1)
        raise SystemExit(0)  # never reach sender initialization

    ns = dict(argparse=argparse, datetime=datetime, timezone=timezone, json=json,
              os=os, Path=Path, sys=sys, tempfile=tempfile, SCRIPT_FILE=CORE,
              _GLOBAL_INSTANCE_LOCK=None, _INSTANCE_LOCK=None,
              FOLLOWER_NETWORK="testnet", AUDIT_DIR=Path(state_dir), NETWORKS={},
              _XNET=SimpleNamespace(NetworkConfigError=ValueError,
                                    claim_network_stamp=lambda *_: None,
                                    stamp_state_refusal=lambda *_: ""),
              install_core_attribution_hooks=post_lock)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(CORE), "exec"), ns)
    ns["_global_instance_lock_path"] = lambda: Path(lock_path)
    sys.argv = [str(CORE), "--once"]
    ns["main"]()


def _check_contention(tmp_path, *, shared_global, refusal):
    lock_a = tmp_path / "global_a.lock"
    lock_b = lock_a if shared_global else tmp_path / "global_b.lock"
    state_a = tmp_path / "state_a"
    state_b = tmp_path / "state_b" if shared_global else state_a

    def command(lock, state):
        return [sys.executable, "-I", "-B", str(Path(__file__).resolve()),
                "--child", str(lock), str(state)]

    env = {k: v for k, v in os.environ.items()
           if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR"}}
    env.update({k: str(tmp_path) for k in ("TEMP", "TMP", "TMPDIR")})
    opts = dict(cwd=tmp_path, env=env, text=True,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    holder = subprocess.Popen(command(lock_a, state_a), stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **opts)
    lines = queue.Queue()
    reader = threading.Thread(target=lambda: lines.put(holder.stdout.readline()), daemon=True)
    try:
        reader.start()
        assert lines.get(timeout=15).strip() == READY
        assert holder.poll() is None
        second = subprocess.run(command(lock_b, state_b), input="", capture_output=True,
                                timeout=15, **opts)
        print(f"contender exit={second.returncode}; stderr={second.stderr.strip()}")
        assert second.returncode != 0
        assert second.stderr.startswith(refusal)
        assert READY not in second.stdout
        assert holder.poll() is None
    finally:
        if holder.poll() is None:
            holder.kill()
        holder.wait(timeout=10)
        holder.stdin.close()
        reader.join(timeout=5)
        holder.stdout.close()

    third = subprocess.run(command(lock_b, state_b), input="", capture_output=True,
                           timeout=15, **opts)
    assert third.returncode == 0 and READY in third.stdout
    print(f"after release exit={third.returncode}")


def test_global_boot_lock_second_process(tmp_path):
    _check_contention(tmp_path, shared_global=True, refusal="INSTANCE_ALREADY_RUNNING_GLOBAL:")


def test_state_boot_lock_second_process(tmp_path):
    # Separate artificial machine lock paths make the per-state guard reachable.
    _check_contention(tmp_path, shared_global=False, refusal="INSTANCE_ALREADY_RUNNING:")


if __name__ == "__main__":
    assert len(sys.argv) == 4 and sys.argv[1] == "--child"
    _child(*sys.argv[2:])
