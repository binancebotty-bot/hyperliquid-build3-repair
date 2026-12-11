#!/usr/bin/env python3
"""UI table: the banner payload carries exchange open-order rows with owner labels, and the page has a table to show them.
INVARIANT: backlog item 1 (table rendering; UI-side only), coordinator 20261211 12:36Z. Red first."""
import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["HL_LIVE_ENV_FILE"] = "/nonexistent"
import HL_Copy_App_SSOT as A
R = []
def check(n, ok): R.append(bool(ok)); print("RESULT::", n, "PASS" if ok else "FAIL")
src = Path(A.__file__).read_text(encoding="utf-8")
check("page has an exchange orders table", 'id="lcExchangeOrdersTable"' in src)
check("page script fills the table from banner rows", "exchange_open_orders_rows" in src and "lcExchangeOrdersTable" in src)
rows = A.classify_open_orders([{"oid": 7, "coin": "BTC", "side": "B", "limitPx": "1", "sz": "2"}], set())
check("rows keep owner label", rows[0]["owner"] == "exchange (not engine-tracked)")
print("TOTAL=%d FAILED=%d" % (len(R), R.count(False))); sys.exit(1 if False in R else 0)
