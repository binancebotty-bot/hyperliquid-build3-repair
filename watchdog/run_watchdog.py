"""Plain-script runner: every 30 s reads the testnet audit files and writes watchdog_status.json. No Claude, no LLM.

Usage: python run_watchdog.py <audit_dir>
Reads: exchange_account_snapshot.json, append_only/reconciliation.csv. Env: required names checked, values never read.
"""
import csv
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

from engine_watchdog import build_status, check_all

REQUIRED_ENV = {"HL_USER_WALLET", "HL_TESTNET_AGENT_PRIVATE_KEY", "HL_TESTNET_ACCOUNT_ADDRESS"}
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


def write_once(audit_dir, now):
    """Compute the checks and write watchdog_status.json atomically. A missing audit file is a red alert."""
    rows = _read_reconciliation(audit_dir)
    send_rows = [r for r in rows if r.get("terminal_state")]
    alerts = check_all(
        snapshot=_read_snapshot(audit_dir),
        send_rows=send_rows,
        close_retry_rows=rows,
        env_names=set(os.environ) & REQUIRED_ENV,
        required_env=REQUIRED_ENV,
        now=now,
    )
    tmp = audit_dir / "watchdog_status.json.tmp"
    tmp.write_text(json.dumps(build_status(alerts, now)), encoding="utf-8")
    os.replace(tmp, audit_dir / "watchdog_status.json")


def main(argv):
    if len(argv) != 2:
        print("usage: run_watchdog.py <audit_dir>", file=sys.stderr)
        return 2
    audit_dir = Path(argv[1])
    while True:
        write_once(audit_dir, dt.datetime.now(dt.timezone.utc))
        time.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
