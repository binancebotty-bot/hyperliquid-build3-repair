#!/usr/bin/env python3
"""UI shows ALL exchange open orders; an order is labelled engine only when an existing engine order id matches.
UI-side read only, no core write (coordinator rule, 20261211). Red first."""
import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["HL_LIVE_ENV_FILE"] = "/nonexistent"
import HL_Copy_App_SSOT as A
R = []
def check(n, ok): R.append(bool(ok)); print("RESULT::", n, "PASS" if ok else "FAIL")
rows = [{"oid": 101, "coin": "BTC", "side": "B", "limitPx": "100", "sz": "0.1"},
        {"oid": 202, "coin": "xyz:EUR", "side": "A", "limitPx": "9", "sz": "1"}]
out = A.classify_open_orders(rows, engine_ids={"101"})
check("engine order labelled engine", out[0]["owner"] == "engine")
check("unmatched order labelled not engine-tracked", out[1]["owner"] == "exchange (not engine-tracked)")
check("count covers all exchange orders", len(out) == 2)
A.DEX_OPEN_ORDERS_FETCHER = lambda account, dex: [rows[1]] if dex == "xyz" else []
A.DEX_NAMES_FETCHER = lambda: ["xyz"]
A.OPEN_ORDERS_DEFAULT_FETCHER = lambda account: [rows[0]]
got = A._fetch_all_open_orders("0xabc")
check("fetch reads default perps and each DEX", sorted(int(r["oid"]) for r in got) == [101, 202])
print("TOTAL=%d FAILED=%d" % (len(R), R.count(False))); sys.exit(1 if False in R else 0)
