"""Fail-closed interpreter and path pin shared by manual and watchdog starts."""
import hashlib
import csv
import importlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path


PINNED_REPO = Path(r"C:\Users\wigmore\hyperliquid-testnet-83863ed1")
PINNED_PYTHON = Path(r"C:\Users\wigmore\lanes\_py314\python.exe")
PINNED_PYTHONW = PINNED_PYTHON.with_name("pythonw.exe")
PINNED_VERSION = (3, 14, 0)
PINNED_CORE_DIR = PINNED_REPO / "_archive" / "hl_stage2"
PINNED_CORE = PINNED_CORE_DIR / "HL_Live_Copy_Service_Core.py"
PINNED_CORE_SHA256 = "320d0b0287258796b2a0f54de3e9e2470d0619fdcf08102ab95db9621276f9cb"
PINNED_APP = PINNED_CORE_DIR / "HL_Copy_App_SSOT.py"
PINNED_DATA_DIR = PINNED_CORE_DIR / "hl_copy_output"
PINNED_AUDIT_DIR = PINNED_CORE_DIR / "hl_live_copy_audit_testnet"
PINNED_ENV_FILE = Path(r"C:\Users\wigmore\hl-prod-base\.env.testnet")  # path only; never read here
# Engine reads this file when HL_LIVE_CONFIG_FILE is unset, so the pin sets it explicitly.
PINNED_LIVE_CONFIG = PINNED_CORE_DIR / "live_config.json"
SCHEDULER_TASK_ENV = "HL_SCHEDULER_TASK"
DEFAULT_SCHEDULER_TASK = "HL_Copy_Engine_UI_Guard"
ACTIVE_SCHEDULER_STATES = ("Ready", "Running")
PINNED_LAUNCHER = r"C:\Users\wigmore\hyperliquid-testnet-83863ed1\start_engine_ui.ps1"
LAUNCHER_CONFIG = PINNED_REPO / "launcher_config.json"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
REQUIRED_SDK_MODULES = ("eth_account", "hyperliquid.exchange")


class LauncherPinError(RuntimeError):
    pass


# Filesystem and hashing seams. Tests replace these with stubs so the pin logic
# runs without the Windows tree present.
def _file_exists(path):
    return Path(path).is_file()


def _dir_exists(path):
    return Path(path).is_dir()


def _sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _same_path(actual, expected):
    return os.path.normcase(str(Path(actual).resolve())) == os.path.normcase(str(Path(expected).resolve()))


def check_runtime_version(version=None):
    """Refuse before any work if the running interpreter is not the pinned 3.14.0."""
    version = sys.version_info[:3] if version is None else version
    if tuple(version) != PINNED_VERSION:
        raise LauncherPinError("Python version mismatch (requires 3.14.0)")


def sdk_identity(module_names=REQUIRED_SDK_MODULES):
    """Import each required SDK module and record where it was loaded from."""
    identity = {}
    for name in module_names:
        try:
            module = importlib.import_module(name)
        except Exception as exc:
            raise LauncherPinError(f"SDK unavailable: {name}") from exc
        identity[name] = str(getattr(module, "__file__", None) or "<no file>")
    return identity


def load_launcher_config(path=None):
    return json.loads(Path(LAUNCHER_CONFIG if path is None else path).read_text(encoding="utf-8-sig"))


def durable_launcher_problem():
    """Path and expected SHA-256 of the PC durable launcher come from launcher_config.json."""
    try:
        durable = load_launcher_config()["durable_launcher"]
    except (OSError, ValueError, KeyError):
        return "launcher config missing or unreadable"
    expected = (durable.get("sha256") or "").lower()
    if not expected:
        return "durable launcher hash not pinned in launcher_config.json"
    if not _file_exists(durable["path"]):
        return "durable launcher is missing"
    if _sha256_file(durable["path"]) != expected:
        return "durable launcher hash mismatch"
    return None


def _scheduler_action(task_name):
    try:
        completed = subprocess.run(
            ["schtasks", "/query", "/tn", task_name, "/v", "/fo", "LIST"],
            capture_output=True, text=True, timeout=20, creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    for line in completed.stdout.splitlines():
        if line.strip().startswith("Task To Run:"):
            return line.split(":", 1)[1].strip()
    return None


def scheduler_evidence(task_name=None):
    """Query the real Windows scheduler task. UNPROVEN unless a task is found."""
    if task_name is None:
        task_name = os.environ.get(SCHEDULER_TASK_ENV) or DEFAULT_SCHEDULER_TASK
    try:
        completed = subprocess.run(
            ["schtasks", "/query", "/tn", task_name, "/fo", "CSV", "/nh"],
            capture_output=True, text=True, timeout=20, creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"task": task_name, "status": "UNPROVEN", "reason": f"schtasks failed: {exc}"}
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    if completed.returncode != 0 or not lines:
        return {"task": task_name, "status": "UNPROVEN", "reason": "scheduler task not found"}
    fields = next(csv.reader(io.StringIO(lines[0])))
    state = fields[2] if len(fields) > 2 else "unknown"
    if state not in ACTIVE_SCHEDULER_STATES:
        return {"task": task_name, "status": "UNPROVEN", "reason": f"scheduler task state is {state}, not Ready or Running"}
    action = _scheduler_action(task_name) or ""
    if PINNED_LAUNCHER.lower() not in action.replace("/", "\\").lower():
        return {"task": task_name, "status": "UNPROVEN", "reason": "scheduler action does not point at pinned launcher"}
    return {"task": task_name, "status": "FOUND", "state": state}


def validate_runtime(python_path, version, core_path, data_dir, audit_dir, env_file, live_config):
    mismatches = []
    if not any(_same_path(python_path, path) for path in (PINNED_PYTHON, PINNED_PYTHONW)):
        mismatches.append("Python executable path mismatch")
    if tuple(version) != PINNED_VERSION:
        mismatches.append("Python version mismatch (requires 3.14.0)")
    for label, actual, expected in (
        ("Core", core_path, PINNED_CORE),
        ("data directory", data_dir, PINNED_DATA_DIR),
        ("audit directory", audit_dir, PINNED_AUDIT_DIR),
        ("env file path", env_file, PINNED_ENV_FILE),
        ("live config", live_config, PINNED_LIVE_CONFIG),
    ):
        if not _same_path(actual, expected):
            mismatches.append(f"{label} path mismatch")
    if not _dir_exists(data_dir):
        mismatches.append("effective data directory is missing")
    if not _file_exists(live_config):
        mismatches.append("live config file is missing")
    durable = durable_launcher_problem()
    if durable:
        mismatches.append(durable)
    scheduler = scheduler_evidence()
    if scheduler["status"] != "FOUND":
        mismatches.append(f"scheduler evidence unproven: {scheduler.get('reason', 'unknown')}")
    if not _file_exists(PINNED_CORE) or not _file_exists(PINNED_APP):
        mismatches.append("pinned engine or UI file is missing")
    elif _sha256_file(PINNED_CORE) != PINNED_CORE_SHA256:
        mismatches.append("pinned engine core hash mismatch")
    if not _same_path(__file__, PINNED_REPO / "watchdog" / "launcher_pin.py"):
        mismatches.append("launcher pin module location mismatch")
    if mismatches:
        raise LauncherPinError("; ".join(mismatches))
    return sdk_identity()


def validate_current_runtime(audit_dir, env_file):
    return validate_runtime(
        python_path=sys.executable,
        version=sys.version_info[:3],
        core_path=PINNED_CORE,
        data_dir=PINNED_DATA_DIR,
        audit_dir=audit_dir,
        env_file=env_file,
        live_config=PINNED_LIVE_CONFIG,
    )


def main(argv):
    print(sys.version, flush=True)
    if len(argv) == 2 and argv[0] == "--hash":
        # Hashes whatever Core path is given; the deploy step records the PC copy this way.
        print(_sha256_file(argv[1]))
        return 0
    if len(argv) != 6 or argv[0] != "--check":
        print("usage: launcher_pin.py --check <core> <data_dir> <audit_dir> <env_file> <live_config>", file=sys.stderr)
        return 2
    try:
        identity = validate_runtime(
            python_path=sys.executable,
            version=sys.version_info[:3],
            core_path=argv[1],
            data_dir=argv[2],
            audit_dir=argv[3],
            env_file=argv[4],
            live_config=argv[5],
        )
    except LauncherPinError as exc:
        print(f"launcher start refused: {exc}", file=sys.stderr)
        return 1
    for name, path in identity.items():
        print(f"sdk identity: {name} = {path}")
    print(f"scheduler evidence: {scheduler_evidence()}")
    print("launcher pin OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
