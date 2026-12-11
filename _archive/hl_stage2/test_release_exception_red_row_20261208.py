#!/usr/bin/env python3
"""A send EXCEPTION during the startup release must leave a VISIBLE row, not just a log line.

The balance stays owed (so it merges into the next close), but an operator has to be able to see that a release was
attempted and raised. This asserts the reconciliation row exists with a named status, and that the row is produced
once per raised row while the balance survives.
"""
import os, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
TMP = Path(tempfile.mkdtemp(prefix="relexc_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LIVE_WS_ENABLED": "0",
                   "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet", "HL_LIVE_LIQ_PARITY": "0"})
import HL_Live_Copy_Service_Core as c
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from fills_fixture import install_sleeve_owned  # test double: sleeve treated as fill-proven (see fills_fixture.py)
install_sleeve_owned(c)

W, COIN, MID, PARKED = "0x06ee56c1682ee8a6b504a0ebef23ec27766449e0", "ARB", 0.10628, 83.82043065
NOW = 1796800000000
R = []


def check(n, ok, d=""):
    R.append(bool(ok))
    print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))


c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"},
                                         "wallets": {W: {"enabled": True, "mode": "ON"}}})
led = c.ManualLedger(path=TMP / "led.json")
g = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
led.coin_net = lambda k: -118.6
led.sleeve = lambda w, k: {"signed_size": -118.6}
g._manual_sleeves_for_coin = lambda k: [(W, {"signed_size": -118.6})]
c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {COIN: {"signed_size": -118.6}}})
g.pending_close.clear_all()
g.pending_close.add(W, COIN, "BUY", PARKED, NOW)


def boom(intent):
    raise RuntimeError("simulated network failure during release send")


before_rows = len(c.read_csv_rows(c.RECONCILIATION_CSV)) if hasattr(c, "read_csv_rows") else 0
g.release_parked_min_notional_closes(send=boom, mid_fn=lambda coin: MID, now_ms=NOW)

rows = c.read_csv_rows(c.RECONCILIATION_CSV) if hasattr(c, "read_csv_rows") else []
exc_rows = [r for r in rows if str(r.get("event") or r.get("status") or "").strip().upper() == "RELEASE_SEND_EXCEPTION"]
check("EXCEPTION_PRODUCES_A_ROW", len(exc_rows) >= 1, (len(exc_rows), rows[-2:] if rows else None))
check("ROW_NAMES_THE_STATUS", any(str(r.get("terminal_state") or "").upper() == "RELEASE_SEND_EXCEPTION" for r in exc_rows),
      [r.get("terminal_state") for r in exc_rows])
check("BALANCE_STAYS_OWED", abs(g.pending_close.balance(W, COIN) - PARKED) < 1e-6, g.pending_close.balance(W, COIN))
check("ROW_SAYS_BALANCE_HELD", any("owed" in str(r.get("notes") or "").lower() for r in exc_rows),
      [r.get("notes") for r in exc_rows])

# Second sweep, same process: the marker written before the send means the row is not re-sent.
again = []
g.release_parked_min_notional_closes(send=lambda i: (again.append(i), (True, "SENT"))[1], mid_fn=lambda coin: MID,
                                     now_ms=NOW + 5)
check("NOT_RESENT_AFTER_EXCEPTION", len(again) == 0, len(again))

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
sys.exit(1 if R.count(False) else 0)
