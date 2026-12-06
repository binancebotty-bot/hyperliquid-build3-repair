"""Guard: keep the testnet copy engine and the Live Copy UI running.

Runs consoleless (pythonw) from Task Scheduler every 2 minutes.
Starts a service ONLY when it is demonstrably absent. Never kills anything.

Signals used (read-only):
  UI      : TCP connect to 127.0.0.1:8000
  Engine  : mtime of <audit>/copy_poll_state.json within STALE_S

Actions are appended to _launch/logs/guard.log (one line per action only).
"""
import json
import os
import re
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

LAUNCH = Path(r"C:\Users\wigmore\trading_stack\_launch")
LOGS = LAUNCH / "logs"
AUDIT = Path(r"C:\Users\wigmore\hyperliquid-testnet-83863ed1\_archive\hl_stage2\hl_live_copy_audit_testnet")
STATE = AUDIT / "copy_poll_state.json"
UI_STARTER = LAUNCH / "start_ui_detached.ps1"
ENGINE_STARTER = LAUNCH / "start_engine_detached.ps1"
LOG = LOGS / "guard.log"
LOCK = LOGS / "guard.lock"
STALE_S = 240
UI_PORT = 8000
CREATE_NO_WINDOW = 0x08000000


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(line):
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (now(), line))
    except OSError:
        pass


def ui_up():
    try:
        with socket.create_connection(("127.0.0.1", UI_PORT), timeout=3):
            return True
    except OSError:
        return False


def engine_age_s():
    try:
        return time.time() - STATE.stat().st_mtime
    except OSError:
        return None


def run_starter(script, label):
    try:
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
            timeout=60,
            check=False,
        )
        log("STARTED %s" % label)
        return True
    except (OSError, subprocess.SubprocessError) as exc:
        log("START_FAILED %s %s" % (label, type(exc).__name__))
        return False


ENGINE_SCRIPT = "HL_Live_Copy_Service_Core.py"
HEARTBEAT = AUDIT / "live_service_state.json"  # rewritten every few seconds by a live engine
HOLDER = Path(r"C:\ProgramData\HL_Live_Copy_Service_Core\engine-global.lock.holder.json")  # written by the engine
ALARM = LOGS / "engine_hung.alarm"
STALE_LOCK_S = 600  # a guard run takes ~30 s; a lock older than this was left behind by a killed run


ENGINE_EXES = ("python.exe", "pythonw.exe")


def _basename(token):
    return re.split(r"[\\/]", token)[-1].lower()


def is_engine_cmdline(cmd):
    """True only for the engine: a python interpreter whose first argument is exactly the engine script and that has
    --loop. Flags beyond --loop are not compared (runbook and live starts differ). Any other process that merely
    mentions the script (an editor, a --once run, a .py.bak copy) is not the engine."""
    if not cmd or "hl_guard" in cmd:
        return False
    toks = [t.strip('"') for t in re.findall(r'"[^"]*"|\S+', cmd)]
    if len(toks) < 2 or _basename(toks[0]) not in ENGINE_EXES:
        return False
    return _basename(toks[1]) == ENGINE_SCRIPT.lower() and "--loop" in toks[2:]


def engine_pids(rows):
    """Engine pids: the holder sidecar's pid first (the engine's own record of the lock), then a process scan."""
    found = set(pid for pid, cmd in rows if is_engine_cmdline(cmd) and pid)
    try:
        holder = int(json.loads(HOLDER.read_text(encoding="utf-8")).get("pid") or 0)
    except (OSError, ValueError, AttributeError):
        holder = 0
    if holder and any(pid == holder and is_engine_cmdline(cmd) for pid, cmd in rows):
        found.add(holder)
    return sorted(found)


def clear_stale_lock(lock, max_age_s=STALE_LOCK_S):
    """Remove a guard lock left by a killed run. Returns True when one was removed."""
    try:
        if time.time() - lock.stat().st_mtime > max_age_s:
            lock.unlink()
            return True
    except OSError:
        pass
    return False


ENGINE_FILE = AUDIT.parent / ENGINE_SCRIPT  # deployed engine: _archive\hl_stage2\HL_Live_Copy_Service_Core.py


def engine_script_present(path=ENGINE_FILE):
    """Refuse to start the engine from a missing or moved folder, so a wrong deploy shows as a log line, not a loop."""
    return Path(path).is_file()


def alarm_action(decision):
    """Sticky alarm: written when the engine is alive but not writing its heartbeat, cleared on recovery."""
    if decision == "HUNG_NO_START":
        return "write"
    if decision == "NONE":
        return "clear"
    return None


def heartbeat_age():
    try:
        return time.time() - HEARTBEAT.stat().st_mtime
    except OSError:
        return None


def decide_engine(alive, heartbeat_age):
    """START only when no engine process exists. A live process with a stale or missing heartbeat is reported and
    never restarted: a second engine is refused by the single-engine lock, so a restart cannot help."""
    if not alive:
        return "START"
    if heartbeat_age is None or heartbeat_age > STALE_S:
        return "HUNG_NO_START"
    return "NONE"


def process_rows():
    out = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
         "Get-CimInstance Win32_Process | Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"],
        capture_output=True, text=True, timeout=60, creationflags=CREATE_NO_WINDOW).stdout
    try:
        data = json.loads(out) if out.strip() else []
    except ValueError:
        return []
    if isinstance(data, dict):
        data = [data]
    return [(int(r.get("ProcessId") or 0), r.get("CommandLine") or "") for r in data]


def main():
    LOGS.mkdir(parents=True, exist_ok=True)
    if clear_stale_lock(LOCK):
        log("STALE_LOCK_CLEARED")
    try:
        fd = os.open(str(LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except FileExistsError:
        # Another guard run is in flight; leave it alone.
        return 0

    try:
        if not ui_up():
            run_starter(UI_STARTER, "ui")
            time.sleep(8)
            log("UI_VERIFY %s" % ("up" if ui_up() else "still_down"))

        rows = process_rows()
        alive = bool(engine_pids(rows))
        hb = heartbeat_age()
        decision = decide_engine(alive, hb)
        if decision == "START" and not engine_script_present():
            log("ENGINE_SCRIPT_MISSING %s" % ENGINE_FILE)
        elif decision == "START":
            run_starter(ENGINE_STARTER, "engine")
            time.sleep(10)
            log("ENGINE_VERIFY %s" % ("running" if engine_pids(process_rows()) else "not_running_after_start"))
        elif decision == "HUNG_NO_START":
            log("ENGINE_HUNG_NO_START alive=%s heartbeat_age=%s" % (alive, "none" if hb is None else "%.0fs" % hb))
        action = alarm_action(decision)
        if action == "write":
            ALARM.write_text("engine alive but heartbeat stale since %s; not restarted (single-engine lock)\n" % now(),
                             encoding="utf-8")
        elif action == "clear" and ALARM.exists():
            ALARM.unlink()
    finally:
        try:
            LOCK.unlink()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
