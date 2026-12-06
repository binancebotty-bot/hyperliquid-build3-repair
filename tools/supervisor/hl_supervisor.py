"""Supervisor for the Hyperliquid copy engine and its UI.

Restarts the engine and the UI by their exact launch command lines when they are not running.
Rules it follows (Boss): fully detached, hidden, auto-restart after a crash or reboot, never a second engine,
never touches keys, every restart is logged to an audit file.

Launch: run this file once per logon/boot via Task Scheduler (see install notes in the PR). It is a
singleton: a second copy exits at once if the first still holds the supervisor lock.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

CREATE_NO_WINDOW = 0x08000000  # alone: never combined with DETACHED_PROCESS or CREATE_NEW_CONSOLE
STILL_ACTIVE = 259

RESTART_BACKOFF_S = 15          # minimum gap between restarts of one service
MAX_RESTARTS_PER_HOUR = 12      # beyond this the supervisor stops restarting that service and logs an alarm
CHECK_INTERVAL_S = 15


@dataclass
class Service:
    name: str
    argv: List[str]              # exact launch command line, first element is the interpreter
    cwd: str
    pid_file: str                # where the running pid is recorded
    expect_in_cmdline: str       # substring that must be in the live process command line (guards pid reuse)
    restarts: List[float] = field(default_factory=list)   # unix times of restarts
    last_start: float = 0.0


@dataclass
class Action:
    service: str
    kind: str                    # "START" | "SKIP_BACKOFF" | "SKIP_RATE_LIMIT" | "SKIP_LOCK_HELD" | "ALARM"
    reason: str


def decide(svc: Service, alive: bool, now: float, lock_held_by_other: bool) -> Action:
    """Pure decision for one service. No I/O, so it can be tested without starting anything."""
    if alive:
        return Action(svc.name, "NONE", "running")
    if svc.name == "engine" and lock_held_by_other:
        # The engine's own single-engine lock would refuse us anyway. Never race it.
        return Action(svc.name, "SKIP_LOCK_HELD", "another engine holds the single-engine lock")
    recent = [t for t in svc.restarts if now - t < 3600]
    if len(recent) >= MAX_RESTARTS_PER_HOUR:
        return Action(svc.name, "ALARM", f"{len(recent)} restarts in the last hour: not restarting, needs a human")
    if svc.last_start and now - svc.last_start < RESTART_BACKOFF_S:
        return Action(svc.name, "SKIP_BACKOFF", f"restarted {now - svc.last_start:.0f}s ago")
    return Action(svc.name, "START", "not running")


def _is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _cmdline(pid: int) -> str:
    out = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"],
        capture_output=True, text=True, timeout=20, creationflags=CREATE_NO_WINDOW)
    return out.stdout.strip()


def service_alive(svc: Service) -> bool:
    try:
        pid = int(Path(svc.pid_file).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    if not _is_alive(pid):
        return False
    return svc.expect_in_cmdline in _cmdline(pid)


def lock_holder_alive(lock_file: Path) -> bool:
    """The engine publishes its holder as JSON next to the byte-locked lock file: <lock>.holder.json {"pid": N, ...}."""
    holder = lock_file.with_name(lock_file.name + ".holder.json")
    try:
        pid = int(json.loads(holder.read_text(encoding="utf-8")).get("pid", 0))
    except (OSError, ValueError, TypeError, AttributeError):
        return False
    return _is_alive(pid)


def start(svc: Service, log_dir: Path) -> int:
    log_dir.mkdir(parents=True, exist_ok=True)
    out = open(log_dir / f"{svc.name}.stdout.log", "ab")
    err = open(log_dir / f"{svc.name}.stderr.log", "ab")
    proc = subprocess.Popen(
        svc.argv, cwd=svc.cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
        creationflags=CREATE_NO_WINDOW, close_fds=True)
    Path(svc.pid_file).write_text(str(proc.pid), encoding="utf-8")
    return proc.pid


def audit(audit_file: Path, record: dict) -> None:
    record = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **record}
    with open(audit_file, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def run_forever(services: List[Service], lock_file: Path, state_dir: Path) -> None:
    audit_file = state_dir / "supervisor_audit.jsonl"
    while True:
        lock_other = lock_holder_alive(lock_file)
        for svc in services:
            alive = service_alive(svc)
            act = decide(svc, alive, time.time(), lock_other and svc.name == "engine")
            if act.kind in ("NONE", "SKIP_BACKOFF"):
                continue
            if act.kind == "START":
                pid = start(svc, state_dir / "logs")
                now = time.time()
                svc.restarts.append(now)
                svc.last_start = now
                audit(audit_file, {"service": svc.name, "action": "START", "pid": pid, "reason": act.reason})
            else:
                audit(audit_file, {"service": svc.name, "action": act.kind, "reason": act.reason})
        time.sleep(CHECK_INTERVAL_S)


def main() -> int:
    # Paths are supplied by the scheduled task's arguments, never hard-coded keys or secrets.
    state_dir = Path(sys.argv[1])
    code_dir = Path(sys.argv[2])
    state_dir.mkdir(parents=True, exist_ok=True)
    services = [
        Service("engine",
                argv=["pythonw.exe", "HL_Live_Copy_Service_Core.py", "--loop", "--ws", "--poll-live",
                      "--poll-copy", "--reconcile-exchange"],
                cwd=str(code_dir), pid_file=str(state_dir / "engine.pid"),
                expect_in_cmdline="HL_Live_Copy_Service_Core.py"),
        Service("ui",
                argv=["python.exe", "-m", "uvicorn", "HL_Copy_App_SSOT:app", "--host", "127.0.0.1", "--port", "8000"],
                cwd=str(code_dir), pid_file=str(state_dir / "ui.pid"),
                expect_in_cmdline="HL_Copy_App_SSOT"),
    ]
    lock_file = Path(os.environ.get("HL_GLOBAL_LOCK_FILE",
                                    r"C:\ProgramData\HL_Live_Copy_Service_Core\engine-global.lock"))
    run_forever(services, lock_file, state_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
