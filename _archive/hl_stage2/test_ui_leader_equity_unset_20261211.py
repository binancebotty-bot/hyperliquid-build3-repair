#!/usr/bin/env python3
"""UI model copy notional: an unset leader_equity_base is not silently 10,000; the model shows 0 (not sized).
INVARIANT: backlog item 6 (silent numeric default removed, UI side only), coordinator 20261211 12:46Z. Red first."""
import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["HL_LIVE_ENV_FILE"] = "/nonexistent"
import HL_Copy_App_SSOT as A
R = []
def check(n, ok): R.append(bool(ok)); print("RESULT::", n, "PASS" if ok else "FAIL")
fill = A.RawFill(fill_id="f1", wallet="0xabc", coin="BTC", side="B", price=100.0, size=2.0,
                 signed_size_delta=2.0, start_position=0.0, end_position=2.0, closed_pnl=0.0, fee=0.0,
                 timestamp_ms=1, timestamp_iso="2026-12-11T00:00:00Z")
ui_unset = {"norm_base": 1000.0, "copy_mode": "proportional", "wallet_config": {}}
try:
    v = A.model_copy_notional(fill, ui_unset)
except Exception as exc:
    v = "RAISED:" + type(exc).__name__
check("unset leader equity models as 0, not a 10,000 default", v == 0.0)
ui_set = {"norm_base": 1000.0, "copy_mode": "proportional", "leader_equity_base": 10000.0, "wallet_config": {}}
check("set leader equity still models proportionally", abs(A.model_copy_notional(fill, ui_set) - 20.0) < 1e-9)
print("TOTAL=%d FAILED=%d" % (len(R), R.count(False))); sys.exit(1 if False in R else 0)
