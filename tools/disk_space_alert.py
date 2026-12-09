"""Alert once when the engine audit volume is low or cannot be read."""
import argparse
import json
import math
import os
import shutil
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = Path(__file__).with_name("hl_monitor.json")
AUDIT_POINTER = ROOT / "CURRENT_AUDIT_DIR"
STATE_PATH = Path(__file__).with_name("disk_space_alert_state.json")
GIB = 1024**3


class DeliveryError(RuntimeError):
    pass


def resolve_audit_dir(pointer_path=None):
    if pointer_path is None:
        pointer_path = AUDIT_POINTER
    pointed = Path(pointer_path).read_text(encoding="utf-8-sig").strip().splitlines()[0].strip()
    if not pointed:
        raise ValueError("CURRENT_AUDIT_DIR is empty")
    audit_dir = Path(pointed).expanduser()
    return audit_dir if audit_dir.is_absolute() else (ROOT / audit_dir).resolve()


def _save_state(path, active_fault):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump({"active_fault": active_fault}, stream)
            stream.write("\n")
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _load_state(path):
    try:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not isinstance(state, dict) or state.get("active_fault") not in (None, "low", "unreadable"):
        raise ValueError("disk alert state is invalid")
    return state["active_fault"]


def check_and_alert(audit_dir, state_path, send, threshold_gb=50.0, disk_usage=shutil.disk_usage):
    threshold = float(threshold_gb)
    if not math.isfinite(threshold) or threshold < 0:
        raise ValueError("disk threshold must be a finite non-negative number")

    try:
        if audit_dir is None:
            raise ValueError("engine audit directory is unavailable")
        free = disk_usage(audit_dir).free
        if isinstance(free, bool) or not isinstance(free, (int, float)) or not math.isfinite(free) or free < 0:
            raise ValueError("invalid free-space reading")
    except (OSError, TypeError, ValueError, AttributeError, OverflowError):
        fault = "unreadable"
        message = "HL RED: engine audit volume free-space reading unavailable"
    else:
        free_gb = free / GIB
        if free_gb >= threshold:
            if _load_state(state_path) is not None:
                _save_state(state_path, None)
            return None
        fault = "low"
        message = "HL RED: engine audit volume has %.1f GB free, below %.1f GB" % (free_gb, threshold)

    if _load_state(state_path) == fault:
        return message
    if send(message) is not True:
        raise DeliveryError("disk alert delivery did not confirm success")
    _save_state(state_path, fault)
    return message


def telegram_push_text(message):
    """Use the same environment-backed Telegram route as the live monitor."""
    try:
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    values = config.get("push_env", {}) if isinstance(config, dict) else {}
    if not isinstance(values, dict) or not values:
        return False
    token = os.environ.get(str(values.get("bot_token", "TELEGRAM_BOT_TOKEN")), "").strip()
    chat_id = os.environ.get(str(values.get("chat_id", "TELEGRAM_CHAT_ID")), "").strip()
    if not token or not chat_id:
        return False
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": message}).encode("utf-8")
    request = urllib.request.Request(
        "https://api.telegram.org/bot%s/sendMessage" % token,
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return 200 <= response.status < 300
    except Exception:
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--threshold-gb", type=float, default=50.0)
    args = parser.parse_args()
    try:
        audit_dir = resolve_audit_dir()
    except (OSError, IndexError, ValueError):
        audit_dir = None
    check_and_alert(audit_dir, STATE_PATH, telegram_push_text, args.threshold_gb)


if __name__ == "__main__":
    main()
