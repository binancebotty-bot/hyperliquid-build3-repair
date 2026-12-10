"""Identity check for the engine core, shared by manual and watchdog starts.

The one fail-closed rule: the core file the launcher runs must hash to PINNED_CORE_SHA256. Everything else about the
running setup (interpreter, live config, env file, data and audit folders, SDK location) is read from the launcher's own
environment and recorded, not compared against machine paths. No scheduler evidence is required.
"""
import hashlib
import importlib
import os
import sys
from pathlib import Path


WATCHDOG_DIR = Path(__file__).resolve().parent
CORE_DIR = WATCHDOG_DIR.parent / "_archive" / "hl_stage2"
CORE = CORE_DIR / "HL_Live_Copy_Service_Core.py"
PINNED_CORE_SHA256 = "75a56deda715ee31b0b13d1659859e998a87cfc174632b5eef86dc0fd37ea9f1"
REQUIRED_SDK_MODULES = ("eth_account", "hyperliquid.exchange")
LIVE_CONFIG_ENV = "HL_LIVE_CONFIG_FILE"
ENV_FILE_ENV = "HL_LIVE_ENV_FILE"


class LauncherPinError(RuntimeError):
    pass


# Filesystem and hashing seams, replaceable in tests.
def _file_exists(path):
    return Path(path).is_file()


def _sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def core_sha256(core_path=CORE):
    """Fail closed: the core must exist and hash to the pinned value."""
    if not _file_exists(core_path):
        raise LauncherPinError("core file missing")
    actual = _sha256_file(core_path)
    if actual != PINNED_CORE_SHA256:
        raise LauncherPinError(f"core hash mismatch: {actual}")
    return actual


def sdk_identity(module_names=REQUIRED_SDK_MODULES):
    """Record where each SDK module loads from. Recorded only; a missing SDK is reported, not refused here."""
    identity = {}
    for name in module_names:
        try:
            module = importlib.import_module(name)
            identity[name] = str(getattr(module, "__file__", None) or "<no file>")
        except Exception as exc:
            identity[name] = f"UNAVAILABLE: {type(exc).__name__}"
    return identity


def runtime_identity(audit_dir, env_file, core_path=CORE):
    """What is actually running: core hash from the file, live config and env file from the launcher's environment."""
    core_hash = core_sha256(core_path)
    live_config = os.environ.get(LIVE_CONFIG_ENV) or str(CORE_DIR / "live_config.json")
    return {
        "core": str(core_path),
        "core_sha256": core_hash,
        "live_config": live_config,
        "env_file": str(env_file) if env_file else (os.environ.get(ENV_FILE_ENV) or "<unset>"),
        "audit_dir": str(audit_dir),
        "python": sys.executable,
        "python_version": ".".join(str(p) for p in sys.version_info[:3]),
        "sdk": sdk_identity(),
    }


def validate_current_runtime(audit_dir, env_file=None):
    """Called by the watchdog before any work. Raises LauncherPinError only on a missing core or a core hash mismatch."""
    identity = runtime_identity(audit_dir, env_file)
    for name, value in identity.items():
        print(f"runtime identity: {name} = {value}", flush=True)
    return identity


def main(argv):
    print(sys.version, flush=True)
    if len(argv) == 2 and argv[0] == "--hash":
        print(_sha256_file(argv[1]))
        return 0
    if len(argv) != 6 or argv[0] != "--check":
        print("usage: launcher_pin.py --check <core> <data_dir> <audit_dir> <env_file> <live_config>", file=sys.stderr)
        return 2
    core, data_dir, audit_dir, env_file, live_config = argv[1:]
    os.environ[LIVE_CONFIG_ENV] = live_config
    try:
        identity = runtime_identity(audit_dir, env_file, Path(core))
    except LauncherPinError as exc:
        print(f"launcher start refused: {exc}", file=sys.stderr)
        return 1
    identity["data_dir"] = data_dir
    for name, value in identity.items():
        print(f"runtime identity: {name} = {value}")
    print("launcher pin OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
