"""Operator acknowledgement of a recorded malformed leader fill.

A malformed fill keeps integrity RED until an operator acknowledges it. Acknowledging does not change sending (no send gate reads
the integrity risk); it only clears the RED for that key, on a live engine and after a restart. The engine writes its own
resolved CRITICAL row.

  python tools/ack_malformed_fill.py --list
  python tools/ack_malformed_fill.py <key> --operator "<name>"

Uses the same audit folder as the engine (HL_LIVE_AUDIT_DIR, as the engine reads it).
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import HL_Live_Copy_Service_Core as c  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("key", nargs="?", help="the malformed fill key, as --list prints it")
    ap.add_argument("--list", action="store_true", help="list recorded malformed fills and whether each is acknowledged")
    ap.add_argument("--operator", default="", help="who acknowledges (written to the audit row)")
    args = ap.parse_args(argv)
    if args.list or not args.key:
        acked = c._malformed_leader_fill_acked()
        keys = sorted(c._malformed_leader_fill_keys())
        for k in keys:
            print(f"{'ACKED  ' if k in acked else 'ACTIVE '} {k}")
        if not keys:
            print("no malformed leader fills recorded")
        return 0
    if c.ack_malformed_leader_fill(args.key, operator=args.operator):
        print(f"acknowledged: {args.key}")
        return 0
    print(f"refused: {args.key} is not a recorded malformed fill", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
