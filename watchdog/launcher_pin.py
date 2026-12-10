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


def scheduler_evidence(task_name=None):
    """STUB: records that no scheduler query was made. Not wired to any real scheduler yet."""
    return {"task": task_name, "status": "STUB_NOT_QUERIED"}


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
    if not _dir_exists(data_dir):
        mismatches.append("effective data directory is missing")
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
    )


def main(argv):
    print(sys.version, flush=True)
    if len(argv) != 5 or argv[0] != "--check":
        print("usage: launcher_pin.py --check <core> <data_dir> <audit_dir> <env_file>", file=sys.stderr)
        return 2
    try:
        identity = validate_runtime(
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
    for name, path in identity.items():
        print(f"sdk identity: {name} = {path}")
    print(f"scheduler evidence: {scheduler_evidence()}")
    print("launcher pin OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
