"""Backfill missing wallet enable timestamps from audit rows or the fixed run start."""
import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import HL_Live_Copy_Service_Core as core  # noqa: E402

RUN_START_MS = 1796411280000  # run start 2026-12-04T19:08:00Z
AUDIT_FILES = ("reconciliation.csv", "order_intents.csv", "send_attempts.csv", "live_fills.csv")


def _timestamp_ms(value, column):
    value = str(value or "").strip()
    if not value:
        return None
    try:
        number = float(value)
        return int(number if column.endswith("_ms") or number >= 100_000_000_000 else number * 1000)
    except ValueError:
        return None


def earliest_audit_times(audit_dir, wallets):
    earliest = {}
    for filename in AUDIT_FILES:
        path = Path(audit_dir) / "append_only" / filename
        if not path.is_file():
            continue
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            columns = reader.fieldnames or []
            if "created_at_ms" not in columns:
                continue
            for row in reader:
                timestamp = _timestamp_ms(row.get("created_at_ms"), "created_at_ms")
                if timestamp is None:
                    continue
                cells = [str(value or "").lower() for value in row.values()]
                for wallet in wallets:
                    key = wallet.lower()
                    if any(key in cell for cell in cells):
                        earliest[key] = min(timestamp, earliest.get(key, timestamp))
    return earliest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--audit-dir", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", dest="dry_run", action="store_true", default=True)
    mode.add_argument("--apply", dest="dry_run", action="store_false")
    args = parser.parse_args()

    config = json.loads(args.config.read_text(encoding="utf-8-sig"))
    wallets = config.get("wallets", {})
    if not isinstance(wallets, dict):
        raise ValueError("config wallets must be an object")
    audits = earliest_audit_times(args.audit_dir, wallets)
    updated = core.backfill_enable_times(wallets, audits, RUN_START_MS)
    changed = []
    for wallet, old_cfg in wallets.items():
        old_value = old_cfg.get("enabled_at_ms") if isinstance(old_cfg, dict) else None
        new_value = updated[wallet].get("enabled_at_ms")
        if old_value != new_value:
            source = "audit row" if wallet.lower() in audits else "run start"
            print(f"{wallet}: current={old_value!r} set={new_value} source={source}")
            changed.append(wallet)
        else:
            print(f"{wallet}: current={old_value!r} set={new_value} source=unchanged")
    print(f"wallets={len(wallets)} changed={len(changed)} mode={'dry-run' if args.dry_run else 'apply'}")

    if not args.dry_run and changed:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup = Path(str(args.config) + ".bak_" + stamp)
        shutil.copy2(args.config, backup)
        config["wallets"] = updated
        args.config.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        print(f"backup={backup}")
        print(f"updated={args.config}")


if __name__ == "__main__":
    main()
