"""Hourly script check: every per-leader sleeve must match that leader's fill-proven real position.
Exit 0 = clean, 1 = mismatch found (one CRITICAL line per mismatch), 2 = cannot read inputs (fail loud).
Run: python check_sleeve_vs_leader.py  (headless; reads manual_live_positions.json and raw_live_fills.csv)."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("HL_LIVE_ENV_FILE", str(Path(__file__).resolve().parent / "no-env-file"))
import HL_Live_Copy_Service_Core as c


def main() -> int:
    if not c.RAW_LEADER_FILLS_CSV.is_file():
        print(f"CRITICAL SLEEVE_LEADER_INPUT_MISSING raw leader fills not found: {c.RAW_LEADER_FILLS_CSV}")
        return 2
    manual = c.load_json_strict(c.MANUAL_LIVE_POSITIONS_FILE, None)
    if not isinstance(manual, dict):
        print(f"CRITICAL SLEEVE_LEADER_INPUT_UNREADABLE {c.MANUAL_LIVE_POSITIONS_FILE}")
        return 2
    net = c.leader_net_from_raw_fills(c.read_csv_rows(c.RAW_LEADER_FILLS_CSV))
    rows = c.sleeve_leader_mismatches(manual.get("by_wallet") or {}, net)
    for r in rows:
        print(f"CRITICAL SLEEVE_LEADER_MISMATCH {r['reason']} leader={r['leader_wallet']} coin={r['coin']} "
              f"sleeve={r['sleeve_signed_size']} leader_net={r['leader_fill_proven_net']}")
    if not rows:
        print("OK sleeves match leader fill-proven positions")
    return 1 if rows else 0


if __name__ == "__main__":
    raise SystemExit(main())
