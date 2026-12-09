"""Plain-script runner: every 30 s reads the testnet audit files and writes watchdog_status.json. No Claude, no LLM.

Usage: python run_watchdog.py <audit_dir>
Reads: exchange_account_snapshot.json, append_only/reconciliation.csv. Env: required names checked, values never read.
"""
import csv
import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path

from engine_watchdog import build_status, check_all

# Names the launcher requires in the env file. HL_USER_WALLET is derived by the launcher, not read from the file.
REQUIRED_ENV = {"HL_TESTNET_AGENT_PRIVATE_KEY", "HL_TESTNET_ACCOUNT_ADDRESS"}
ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
ENV_LINE_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")
INTERVAL_SECONDS = 30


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


def _read_previous_alerts(audit_dir):
    try:
        alerts = json.loads((audit_dir / "watchdog_status.json").read_text(encoding="utf-8")).get("alerts")
    except (OSError, ValueError, AttributeError):
        return set()
    return set(alert for alert in alerts if isinstance(alert, str)) if isinstance(alerts, list) else set()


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
    previous_alerts = _read_previous_alerts(audit_dir)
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
    ) + env
    tmp = audit_dir / "watchdog_status.json.tmp"
    tmp.write_text(json.dumps(build_status(alerts, now)), encoding="utf-8")
    os.replace(tmp, audit_dir / "watchdog_status.json")
    new_alerts = sorted(set(alerts) - previous_alerts)
    if new_alerts and alert_sender is not None:
        alert_sender("Engine watchdog RED: " + "; ".join(new_alerts))


def main(argv):
    if len(argv) not in (2, 3):
        print("usage: run_watchdog.py <audit_dir> [env_file]", file=sys.stderr)
        return 2
    audit_dir = Path(argv[1])
    env_file = argv[2] if len(argv) == 3 else None
    while True:
        write_once(audit_dir, dt.datetime.now(dt.timezone.utc), env_file)
        time.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
