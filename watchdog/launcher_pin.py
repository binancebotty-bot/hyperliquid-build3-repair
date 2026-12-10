"""Fail-closed interpreter and path pin shared by manual and watchdog starts."""
import hashlib
import importlib
import os
import sys
from pathlib import Path


PINNED_REPO = Path(r"C:\Users\wigmore\lanes\launcher-pin-r2")
PINNED_PYTHON = Path(r"C:\Users\wigmore\lanes\_py314\python.exe")
PINNED_PYTHONW = PINNED_PYTHON.with_name("pythonw.exe")
PINNED_VERSION = (3, 14, 0)
PINNED_CORE_DIR = PINNED_REPO / "_archive" / "hl_stage2"
PINNED_CORE = PINNED_CORE_DIR / "HL_Live_Copy_Service_Core.py"
PINNED_CORE_SHA256 = "643e377d760ea6a4b0572bf874a43584f8977754b6470aff4495801b0984ec64"
PINNED_APP = PINNED_CORE_DIR / "HL_Copy_App_SSOT.py"
PINNED_DATA_DIR = PINNED_CORE_DIR / "hl_copy_output"
PINNED_AUDIT_DIR = PINNED_CORE_DIR / "hl_live_copy_audit_testnet"
PINNED_ENV_FILE = PINNED_CORE_DIR.parent / "hl_stage2.env"
REQUIRED_SDK_MODULES = ("eth_account", "hyperliquid.exchange")


class LauncherPinError(RuntimeError):
    pass


def _same_path(actual, expected):
    return os.path.normcase(str(Path(actual).resolve())) == os.path.normcase(str(Path(expected).resolve()))


def validate_runtime(python_path, version, core_path, data_dir, audit_dir, env_file):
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
    ):
        if not _same_path(actual, expected):
            mismatches.append(f"{label} path mismatch")
    if not PINNED_CORE.is_file() or not PINNED_APP.is_file():
        mismatches.append("pinned engine or UI file is missing")
    elif hashlib.sha256(PINNED_CORE.read_bytes()).hexdigest() != PINNED_CORE_SHA256:
        mismatches.append("pinned engine core hash mismatch")
    if _same_path(__file__, PINNED_REPO / "watchdog" / "launcher_pin.py") is False:
        mismatches.append("launcher pin module location mismatch")
    if mismatches:
        raise LauncherPinError("; ".join(mismatches))
    for module in REQUIRED_SDK_MODULES:
        try:
            importlib.import_module(module)
        except Exception:
            mismatches.append(f"SDK unavailable: {module}")
    if mismatches:
        raise LauncherPinError("; ".join(mismatches))


def validate_current_runtime(audit_dir, env_file):
    validate_runtime(
        python_path=sys.executable,
        version=sys.version_info[:3],
        core_path=PINNED_CORE,
        data_dir=PINNED_DATA_DIR,
        audit_dir=audit_dir,
        env_file=env_file,
    )


def main(argv):
    print(sys.version, flush=True)
    if len(argv) != 5 or argv[0] != "--check":
        print("usage: launcher_pin.py --check <core> <data_dir> <audit_dir> <env_file>", file=sys.stderr)
        return 2
    try:
        validate_runtime(
            python_path=sys.executable,
            version=sys.version_info[:3],
            core_path=argv[1],
            data_dir=argv[2],
            audit_dir=argv[3],
            env_file=argv[4],
        )
    except LauncherPinError as exc:
        print(f"launcher start refused: {exc}", file=sys.stderr)
        return 1
    print("launcher pin OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
