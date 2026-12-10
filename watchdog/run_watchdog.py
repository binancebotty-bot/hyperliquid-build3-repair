r"""Plain-script runner: every 30 s reads the testnet audit files and writes watchdog_status.json. No Claude, no LLM.

Usage: C:\Users\wigmore\lanes\_py314\python.exe run_watchdog.py <audit_dir>
Reads: exchange_account_snapshot.json, append_only/reconciliation.csv. Env: required names checked, values never read.
"""
import csv
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from engine_watchdog import build_status, check_all
from launcher_pin import PINNED_ENV_FILE, LauncherPinError, check_runtime_version, validate_current_runtime

# Names the launcher requires in the env file. HL_USER_WALLET is derived by the launcher, not read from the file.
REQUIRED_ENV = {"HL_TESTNET_AGENT_PRIVATE_KEY", "HL_TESTNET_ACCOUNT_ADDRESS"}
ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
ENV_LINE_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")
INTERVAL_SECONDS = 30
_DEFAULT_SENDER = object()


def authorized_alert_sender(message):
    """Send through the existing environment-backed Telegram alert route."""
    try:
        config_path = os.environ.get("HL_LIVE_CONFIG_FILE")
        if not config_path:
            return False
        config = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    push_env = config.get("push_env", {}) if isinstance(config, dict) else {}
    if not isinstance(push_env, dict):
        return False
    token_name = str(push_env.get("bot_token", "TELEGRAM_BOT_TOKEN"))
    chat_name = str(push_env.get("chat_id", "TELEGRAM_CHAT_ID"))
    token = os.environ.get(token_name, "").strip()
    chat_id = os.environ.get(chat_name, "").strip()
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


def _read_snapshot(audit_dir):
    try:
        return json.loads((audit_dir / "exchange_account_snapshot.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _read_reconciliation(audit_dir):
    try:
        with (audit_dir / "append_only" / "reconciliation.csv").open(encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))
    except (OSError, ValueError):
        return []


BANNER_STATE_FILE = "banner_red_state.json"  # written by the engine: the banner's red items, atomically, with a timestamp
BANNER_MAX_AGE = dt.timedelta(seconds=90)
BANNER_CLOCK_SKEW = dt.timedelta(seconds=5)


def read_banner_alerts(audit_dir, now):
    """Alerts for the engine banner's red items. Fails loud: missing, unreadable, malformed, future-stamped or stale
    banner state is itself a red alert, so a silent writer can never look like a green banner."""
    try:
        data = json.loads((audit_dir / BANNER_STATE_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ["banner state file missing"]
    except (OSError, ValueError):
        return ["banner state file unreadable"]
    if not isinstance(data, dict) or not isinstance(data.get("red"), list):
        return ["banner state file malformed"]
    try:
        written = dt.datetime.fromtimestamp(float(data["written_at_ms"]) / 1000, dt.timezone.utc)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return ["banner state file has no readable timestamp"]
    if written - now > BANNER_CLOCK_SKEW:
        return ["banner state file timestamp is in the future"]
    if now - written > BANNER_MAX_AGE:
        return ["banner state file stale"]
    return [f"banner red: {str(item.get('text') or 'unnamed item')}" for item in data["red"] if isinstance(item, dict)]


def _read_confirmed_faults(audit_dir):
    try:
        faults = json.loads((audit_dir / "watchdog_notifications.json").read_text(encoding="utf-8")).get("confirmed_faults")
    except (OSError, ValueError, AttributeError):
        return set()
    return set(fault for fault in faults if isinstance(fault, str)) if isinstance(faults, list) else set()


def _write_confirmed_faults(audit_dir, faults):
    tmp = audit_dir / "watchdog_notifications.json.tmp"
    tmp.write_text(json.dumps({"confirmed_faults": sorted(faults)}), encoding="utf-8")
    os.replace(tmp, audit_dir / "watchdog_notifications.json")


def _acquire_instance_lock(audit_dir):
    try:
        audit_dir.mkdir(parents=True, exist_ok=True)
        lock = (audit_dir / "watchdog.lock").open("a+b")
        if os.name == "nt":
            import msvcrt
            lock.seek(0, os.SEEK_END)
            if lock.tell() == 0:
                lock.write(b"\0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return lock
    except (ImportError, OSError):
        if "lock" in locals():
            lock.close()
        return None


def read_env_values(env_file):
    """Name -> value from the env file. Values stay in memory only; never printed or stored."""
    values = {}
    for line in Path(env_file).read_text(encoding="utf-8").splitlines():
        m = ENV_LINE_RE.match(line)
        if m:
            values[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    return values


def env_alerts(values):
    """Alerts name the variable, never its value. Mirrors start_engine_ui.ps1: required names non-empty, address is 0x + 40 hex."""
    alerts = [f"engine env missing or empty name {name}" for name in sorted(REQUIRED_ENV) if not values.get(name)]
    addr = values.get("HL_TESTNET_ACCOUNT_ADDRESS")
    if addr and not ADDRESS_RE.match(addr):
        alerts.append("engine env HL_TESTNET_ACCOUNT_ADDRESS is not a 0x address (value not printed)")
    return alerts


def write_once(audit_dir, now, env_file=None, alert_sender=None):
    """Compute the checks and write watchdog_status.json atomically. A missing audit or env file is a red alert."""
    previously_confirmed = _read_confirmed_faults(audit_dir)
    rows = _read_reconciliation(audit_dir)
    send_rows = [r for r in rows if r.get("terminal_state")]
    try:
        env = env_alerts(read_env_values(env_file)) if env_file else ["engine env file not configured"]
    except OSError:
        env = [f"engine env file unreadable: {env_file}"]
    alerts = check_all(
        snapshot=_read_snapshot(audit_dir),
        send_rows=send_rows,
        close_retry_rows=rows,
        env_names=set(),
        required_env=set(),
        now=now,
    ) + env + read_banner_alerts(audit_dir, now)
    tmp = audit_dir / "watchdog_status.json.tmp"
    tmp.write_text(json.dumps(build_status(alerts, now)), encoding="utf-8")
    os.replace(tmp, audit_dir / "watchdog_status.json")
    active_faults = set(alerts)
    confirmed_faults = previously_confirmed & active_faults
    # Reconciliation is rotated, so a missing historical row is not proof the fault cleared.
    confirmed_faults.update(
        fault for fault in previously_confirmed
        if fault.startswith(("send row ", "close retry ", "unconsumed close retries"))
    )
    pending_faults = sorted(active_faults - confirmed_faults)
    if pending_faults and alert_sender is not None:
        try:
            delivered = alert_sender("Engine watchdog RED: " + "; ".join(pending_faults))
        except Exception:
            delivered = False
        else:
            if delivered is True:
                confirmed_faults.update(pending_faults)
    _write_confirmed_faults(audit_dir, confirmed_faults)


def main(argv, alert_sender=_DEFAULT_SENDER):
    print(sys.version, flush=True)
    if len(argv) not in (2, 3):
        print("usage: run_watchdog.py <audit_dir> [env_file]", file=sys.stderr)
        return 2
    audit_dir = Path(argv[1])
    env_file = Path(argv[2]) if len(argv) == 3 else PINNED_ENV_FILE
    if alert_sender is _DEFAULT_SENDER:
        alert_sender = authorized_alert_sender
    try:
        check_runtime_version()
        validate_current_runtime(audit_dir, env_file)
    except LauncherPinError as exc:
        print(f"watchdog start refused: {exc}", file=sys.stderr)
        return 2
    lock = _acquire_instance_lock(audit_dir)
    if lock is None:
        print("watchdog already running or lock unavailable", file=sys.stderr)
        return 3
    while True:
        try:
            write_once(audit_dir, dt.datetime.now(dt.timezone.utc), env_file, alert_sender)
            time.sleep(INTERVAL_SECONDS)
        except KeyboardInterrupt:
            lock.close()
            return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
