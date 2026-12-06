"""Supervisor for the Hyperliquid copy engine and its UI.

Restarts the engine and the UI by their exact launch command lines when they are not running.
Boss's rules: fully detached and hidden, auto-restart after a crash or reboot, never a second engine,
never touches keys, every action audited.

Run once per logon/boot from Task Scheduler. It is a singleton (named mutex): a second copy exits at once.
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
from typing import List, Optional, Sequence, Tuple

CREATE_NO_WINDOW = 0x08000000  # alone: never combined with DETACHED_PROCESS or CREATE_NEW_CONSOLE
STILL_ACTIVE = 259
ERROR_ALREADY_EXISTS = 183
LOG_ROTATE_BYTES = 20 * 1024 * 1024
RESTART_BACKOFF_S = 15
CHECK_INTERVAL_S = 15
ENGINE_SCRIPT = "HL_Live_Copy_Service_Core.py"

def interpreters(exe: Optional[Path] = None) -> Tuple[str, str]:
    """Absolute pythonw.exe and python.exe taken from the folder of the interpreter running this supervisor
    (or the given one). Nothing is hard-coded to a user profile, and scheduled tasks need no PATH."""
    exe = Path(exe or sys.executable).resolve()
    pyw, py = exe.parent / "pythonw.exe", exe.parent / "python.exe"
    if not (pyw.exists() and py.exists()):
        raise RuntimeError("pythonw.exe/python.exe not found next to %s" % exe)
    return str(pyw), str(py)


def resolve_or_alarm(state_dir: Path, exe: Optional[Path] = None) -> Optional[Tuple[str, str]]:
    """Interpreter resolution that can never fail silently: on failure it writes an audit row and a sticky alarm,
    and returns None so the caller exits non-zero."""
    try:
        pyw, py = interpreters(exe)
    except RuntimeError as exc:
        audit(state_dir / "supervisor_audit.jsonl", {"action": "INTERPRETERS_MISSING", "error": str(exc)})
        set_alarm(state_dir / "alarm.json", "supervisor", "interpreters missing: " + str(exc))
        return None
    audit(state_dir / "supervisor_audit.jsonl", {"action": "INTERPRETERS", "pythonw": pyw, "python": py})
    return pyw, py


def engine_argv(pythonw: str) -> List[str]:
    # The live command line (pid 24908, 2026-12-06): pythonw.exe HL_Live_Copy_Service_Core.py --loop --ws
    # --poll-live --poll-copy --reconcile-exchange. Only the interpreter path differs, and it is resolved at start.
    return [pythonw, ENGINE_SCRIPT, "--loop", "--ws", "--poll-live", "--poll-copy", "--reconcile-exchange"]


def ui_argv(python: str) -> List[str]:
    return [python, "-m", "uvicorn", "HL_Copy_App_SSOT:app", "--host", "127.0.0.1", "--port", "8000"]

# HL_* environment of the RUNNING engine, read with dump_env.py on pid 24908 (2026-12-06): only HL_ENABLE_LIVE_SEND=0.
# The engine's other settings come from defaults and its state folder. The runbook's HL_LIVE_HOT_SEND_WORKERS=12 is
# not in effect: the live engine reports hot_send_workers=24 (its default). Children get exactly these HL_ values.
LIVE_HL_ENV = {"HL_ENABLE_LIVE_SEND": "0"}

# Non-HL system variables a child may inherit. No keys, no HL_ variables from the scheduler's environment.
ENV_ALLOWLIST = {"PATH", "SystemRoot", "SYSTEMDRIVE", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP",
                 "ProgramData", "COMPUTERNAME", "PYTHONUNBUFFERED", "PYTHONIOENCODING"}

SINGLETON_NAME = "Global\\hl_supervisor_singleton"


@dataclass
class Service:
    name: str
    argv: List[str]
    cwd: str
    pid_file: str
    max_per_hour: int
    restarts: List[float] = field(default_factory=list)
    last_start: float = 0.0
    proc: Optional[subprocess.Popen] = None
    started_at: float = 0.0


@dataclass
class Action:
    service: str
    kind: str  # NONE | START | SKIP_BACKOFF | SKIP_LOCK_HELD | ALARM
    reason: str


# ---------------------------------------------------------------- pure logic (tested, no I/O except the alarm file)

def cmdline_matches(cmdline: str, argv: Sequence[str]) -> bool:
    """True only if the live command line carries every flag of argv, not just the script name."""
    text = cmdline.replace('"', " ")
    for tok in argv[1:]:
        if tok.startswith("--"):
            if tok not in text.split():
                return False
        elif tok not in text:
            return False
    return True


def set_alarm(alarm_file: Path, service: str, reason: str) -> None:
    alarm_file.write_text(json.dumps({"service": service, "reason": reason,
                                      "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}), encoding="utf-8")


def clear_alarm(alarm_file: Path) -> None:
    """Only a human runs this (or deletes the file). The supervisor never clears its own alarm."""
    try:
        alarm_file.unlink()
    except FileNotFoundError:
        pass


def decide(svc: Service, alive: bool, now: float, lock_held_by_other: bool,
           alarm_file: Optional[Path] = None) -> Action:
    if alive:
        return Action(svc.name, "NONE", "running")
    if alarm_file is not None and alarm_file.exists():
        return Action(svc.name, "ALARM", "sticky alarm set: a human must clear it before any restart")
    if svc.name == "engine" and lock_held_by_other:
        return Action(svc.name, "SKIP_LOCK_HELD", "another engine holds the single-engine lock")
    recent = [t for t in svc.restarts if now - t < 3600]
    if len(recent) >= svc.max_per_hour:
        return Action(svc.name, "ALARM", f"{len(recent)} restarts in the last hour (cap {svc.max_per_hour}): stopped, needs a human")
    if svc.last_start and now - svc.last_start < RESTART_BACKOFF_S:
        return Action(svc.name, "SKIP_BACKOFF", f"restarted {now - svc.last_start:.0f}s ago")
    return Action(svc.name, "START", "not running")


def start_record(name: str, pid: int, reason: str) -> dict:
    # Not proof the process is alive: the next check reports EXITED_AFTER_START if it died straight away.
    return {"service": name, "action": "START", "pid": pid, "reason": reason, "alive_checked": False}


def exit_record(name: str, returncode: Optional[int], started_at: float, now: float) -> dict:
    return {"service": name, "action": "EXITED_AFTER_START", "returncode": returncode,
            "lived_s": int(now - started_at)}


def pids_matching_argv(rows: Sequence[Tuple[int, str]], argv: Sequence[str], own_pid: int) -> List[int]:
    """Processes already running with this service's command line (started by hand before the supervisor).
    They are adopted, so the supervisor never starts a second copy of a service that is already up."""
    out = []
    for pid, cmd in rows:
        if pid == own_pid or "hl_supervisor" in cmd:
            continue
        if cmdline_matches(cmd, argv) and cmd.strip():
            out.append(pid)
    return sorted(out)


def engine_pids_from_process_rows(rows: Sequence[Tuple[int, str]], own_pid: int) -> List[int]:
    """Engine processes found by command line: the fallback when the holder sidecar is missing."""
    out = []
    for pid, cmd in rows:
        if pid == own_pid or "hl_supervisor" in cmd:
            continue
        if ENGINE_SCRIPT in cmd:
            out.append(pid)
    return sorted(out)


def child_env(base: dict) -> dict:
    env = {k: v for k, v in base.items() if k in ENV_ALLOWLIST}
    env.update(LIVE_HL_ENV)  # HL_* is exactly the live engine's set, never inherited from the scheduler
    return env


def hl_env_matches_live(child_hl: dict, live_hl: dict) -> bool:
    return dict(child_hl) == dict(live_hl)


def rotate_if_big(path: Path, max_bytes: int = LOG_ROTATE_BYTES) -> None:
    try:
        if path.stat().st_size > max_bytes:
            os.replace(path, path.with_name(path.name + ".1"))
    except FileNotFoundError:
        pass


# ---------------------------------------------------------------- Windows I/O

def _is_alive(pid: int) -> bool:
    if pid <= 0 or os.name != "nt":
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


def _process_rows() -> List[Tuple[int, str]]:
    out = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         "Get-CimInstance Win32_Process | Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"],
        capture_output=True, text=True, timeout=60, creationflags=CREATE_NO_WINDOW).stdout
    try:
        data = json.loads(out) if out.strip() else []
    except ValueError:
        return []
    if isinstance(data, dict):
        data = [data]
    return [(int(r["ProcessId"]), r.get("CommandLine") or "") for r in data if r.get("ProcessId") is not None]


def _cmdline_of(pid: int) -> str:
    for p, cmd in _process_rows():
        if p == pid:
            return cmd
    return ""


def service_alive(svc: Service) -> bool:
    """Alive means: the recorded pid is live with the full command line, or a matching process is already running
    (adopted and its pid recorded). A process started by hand is never duplicated."""
    try:
        pid = int(Path(svc.pid_file).read_text(encoding="utf-8").strip())
        if _is_alive(pid) and cmdline_matches(_cmdline_of(pid), svc.argv):
            return True
    except (OSError, ValueError):
        pass
    found = pids_matching_argv(_process_rows(), svc.argv, own_pid=os.getpid())
    if found:
        Path(svc.pid_file).write_text(str(found[0]), encoding="utf-8")
        return True
    return False


def lock_holder_alive(lock_file: Path) -> bool:
    """Holder sidecar first (<lock>.holder.json, written after the lock is taken). If it is missing or dead,
    fall back to any live engine process found by command line, so a sidecar gap never starts a second engine."""
    holder = lock_file.with_name(lock_file.name + ".holder.json")
    try:
        pid = int(json.loads(holder.read_text(encoding="utf-8")).get("pid", 0))
        if _is_alive(pid):
            return True
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return bool(engine_pids_from_process_rows(_process_rows(), own_pid=os.getpid()))


def acquire_singleton(name: str):
    if os.name != "nt":
        return object()  # no-op off Windows: the supervisor is only deployed on Windows
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return None
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return handle


def release_singleton(handle) -> None:
    if os.name == "nt" and handle:
        ctypes.windll.kernel32.CloseHandle(handle)


def start(svc: Service, log_dir: Path) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    outp, errp = log_dir / f"{svc.name}.stdout.log", log_dir / f"{svc.name}.stderr.log"
    rotate_if_big(outp)
    rotate_if_big(errp)
    with open(outp, "ab") as out, open(errp, "ab") as err:  # parent's copies close here; the child keeps its own
        proc = subprocess.Popen(svc.argv, cwd=svc.cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                env=child_env(dict(os.environ)), creationflags=CREATE_NO_WINDOW, close_fds=True)
    Path(svc.pid_file).write_text(str(proc.pid), encoding="utf-8")
    svc.proc = proc
    svc.started_at = time.time()


def audit(audit_file: Path, record: dict) -> None:
    record = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **record}
    with open(audit_file, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def run_forever(services: List[Service], lock_file: Path, state_dir: Path) -> None:
    audit_file = state_dir / "supervisor_audit.jsonl"
    alarm_file = state_dir / "alarm.json"
    while True:
        lock_other = lock_holder_alive(lock_file)
        for svc in services:
            if svc.proc is not None and svc.proc.poll() is not None:
                audit(audit_file, exit_record(svc.name, svc.proc.returncode, svc.started_at, time.time()))
                svc.proc = None
            alive = service_alive(svc)
            act = decide(svc, alive, time.time(), lock_other and svc.name == "engine", alarm_file)
            if act.kind in ("NONE", "SKIP_BACKOFF"):
                continue
            if act.kind == "START":
                start(svc, state_dir / "logs")
                now = time.time()
                svc.restarts.append(now)
                svc.last_start = now
                audit(audit_file, start_record(svc.name, svc.proc.pid, act.reason))
                try:  # prove the child's HL_* environment is the live set, not just assume it
                    from dump_env import read_env
                    child_hl = {k: v for k, v in read_env(svc.proc.pid).items() if k.upper().startswith("HL_")}
                    audit(audit_file, {"service": svc.name, "action": "ENV_CHECK", "pid": svc.proc.pid,
                                       "matches_live": hl_env_matches_live(child_hl, LIVE_HL_ENV),
                                       "hl_names": sorted(child_hl)})
                except OSError as exc:
                    audit(audit_file, {"service": svc.name, "action": "ENV_CHECK_FAILED", "error": str(exc)})
            elif act.kind == "ALARM":
                set_alarm(alarm_file, svc.name, act.reason)
                audit(audit_file, {"service": svc.name, "action": "ALARM", "reason": act.reason})
            else:
                audit(audit_file, {"service": svc.name, "action": act.kind, "reason": act.reason})
        time.sleep(CHECK_INTERVAL_S)


def main() -> int:
    state_dir, code_dir = Path(sys.argv[1]), Path(sys.argv[2])
    state_dir.mkdir(parents=True, exist_ok=True)
    mutex = acquire_singleton(SINGLETON_NAME)
    if mutex is None:
        print("another supervisor is running; exiting")
        return 0
    resolved = resolve_or_alarm(state_dir)
    if resolved is None:
        release_singleton(mutex)
        return 3  # non-zero: the scheduled task shows the failure, and the alarm file is in place
    pyw, py = resolved
    services = [
        Service("engine", engine_argv(pyw), str(code_dir), str(state_dir / "engine.pid"), max_per_hour=3),
        Service("ui", ui_argv(py), str(code_dir), str(state_dir / "ui.pid"), max_per_hour=12),
    ]
    lock_file = Path(os.environ.get("HL_GLOBAL_LOCK_FILE", r"C:\ProgramData\HL_Live_Copy_Service_Core\engine-global.lock"))
    try:
        run_forever(services, lock_file, state_dir)
    finally:
        release_singleton(mutex)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
