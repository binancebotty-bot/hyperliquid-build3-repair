"""A critical close fallback stays owed until the evidence-based flat sweep."""
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="critical_flat_ledger_repair_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
    "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0",
    "HL_LIVE_HOT_SEND_WORKERS": "1", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
    "HL_LIVE_MISSED_ENTRY_RULE": "1", "HL_LIVE_HL_PRIVATE_KEY": "test-stub-key",
    "HL_LIVE_CLOSE_MAX_ATTEMPTS": "3",
})
sys.path.insert(0, str(HERE))
# Positive "no fills recorded" marker: a missing fills file is UNKNOWN ownership (owed kept), so tests that expect a
# confirmed-zero ownership write an explicit header-only live_fills.csv into the audit dir first.
_fills_dir = os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "append_only")
os.makedirs(_fills_dir, exist_ok=True)
with open(os.path.join(_fills_dir, "live_fills.csv"), "w", encoding="utf-8") as _fh:
    _fh.write("leader_wallet,coin,side,fill_size,source\n")
import HL_Live_Copy_Service_Core as c

c.HLAccount = type("StubAccount", (), {"from_key": staticmethod(lambda key: object())})
c.HLExchange = lambda *a, **k: object()
c.HL_SDK_IMPORT_ERROR = None

WALLET = "0x" + "a" * 40
COIN = "BTC"
KEY = f"{WALLET}|{COIN}"
RESOLVED_BTC = {"ok": True, "sdk_coin": "BTC", "raw_coin": "BTC", "sz_decimals": 3,
                "price_max_decimals": 2, "perp_dexs": [""], "sdk_order_compatible": True,
                "min_order_value_usd": 10.0, "min_size": 0.001, "status": "OK"}


class RejectingExchange:
    def __init__(self):
        self.calls = []

    def __call__(self, exchange, coin, is_buy, size, price, tif, reduce_only, *args, **kwargs):
        self.calls.append((coin, size, price, tif, reduce_only))
        return {"status": "ok", "response": {"data": {"statuses": [{"error": "could not immediately match"}]}}}


def make_gateway(name):
    ledger = c.ManualLedger(path=TMP / (name + "_ledger.json"))
    ledger.sleeve(WALLET, COIN)["signed_size"] = 1.0
    ledger._recompute_net(ledger.data)
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), ledger)
    gw.owed = c.OwedCloseQueue(path=TMP / (name + "_owed.json"))
    gw._resolve_coin = lambda coin: dict(RESOLVED_BTC)
    gw._get_exchange_client = lambda *a, **k: object()
    gw._exchange_client_has_symbol = lambda *a, **k: True
    gw._validate_final_wire_order = lambda *a, **k: (True, {})
    gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
    gw._exchange_client_for_coin = lambda coin: (object(), "BTC")
    gw._pre_send_ownership_gate = lambda intent: (True, {})
    gw._fresh_exchange_net = lambda coin: 1.0
    gw._begin_pending_send = lambda *a, **k: None
    gw._queue_exit_recovery_if_needed = lambda *a, **k: None
    gw.cfg.marketable_bps = lambda: 25.0
    gw.owed.add(WALLET, COIN, "SELL", 0.00154, "critical-close", c.utc_now_ms(), held=True)
    return gw


def make_intent():
    fill = c.LeaderFill("critical-fill", WALLET, COIN, "SELL", 100.0, 1.0, c.utc_now_ms(), "TEST")
    return c.Intent("critical-close", fill, "SELL", 1.0, 100.0, "LIVE", "fixed",
                    "EXIT_ALLOWED", "EXIT", "sleeve", "", "LONG", 1.0, 1.0, True, True,
                    c.utc_now_ms(), "test")


def write_critical_fallback(gw, name):
    rows = []
    gw.audit.append_reconciliation = lambda event, status, **row: rows.append((event, status, row))
    calls = RejectingExchange()
    gw._place_order = calls
    old_mid, old_mark = c.follower_mid, c.follower_position_mark
    try:
        c.follower_mid = lambda coin: 0.0
        c.follower_position_mark = lambda coin: 0.0
        gw._send_real(make_intent())
    finally:
        c.follower_mid, c.follower_position_mark = old_mid, old_mark
    critical = [(event, status, row) for event, status, row in rows
                if event == "EXIT_RECOVERY" and status == "EXIT_RECOVERY_REQUIRED"
                and row.get("severity") == "CRITICAL"]
    assert critical, f"{name}: close fallback did not write a CRITICAL row: {rows}"
    assert KEY in gw.owed._data and gw.owed._data[KEY].get("held"), f"{name}: CRITICAL row cleared held owed"
    return rows, calls


def flat_account_critical_is_cleared_with_evidence_without_sending():
    gw = make_gateway("flat")
    rows, calls = write_critical_fallback(gw, "flat")
    gw.ledger.sleeve(WALLET, COIN)["signed_size"] = 0.0
    gw.ledger._recompute_net(gw.ledger.data)
    gw._fresh_exchange_net = lambda coin: 0.0
    calls_before_sweep = len(calls.calls)
    gw._owed_stuck_check()
    assert KEY not in gw.owed._data, "held flat record remains in owed store"
    clear_rows = [(event, status, row) for event, status, row in rows
                  if event == "OWED_HELD_CLEARED_SLEEVE_FLAT"]
    assert len(clear_rows) == 1, f"expected one evidence-backed clear row, got {clear_rows}"
    event, status, row = clear_rows[0]
    assert status == "CLEARED" and row.get("action") == "CLEARED", f"unexpected clear row: {row}"
    for field, expected in (("exchange_net", 0.0), ("ledger_net", 0.0), ("sleeve_signed", 0.0),
                            ("owed", 0.00154), ("intent_ids", "critical-close")):
        assert row.get(field) == expected, f"clear row {field} expected {expected!r}, got {row.get(field)!r}"
    assert "no order sent" in row.get("notes", ""), f"clear row omits no-send evidence: {row}"
    assert len(calls.calls) == calls_before_sweep, "owed-flat sweep sent another order"


def ledger_flat_but_exchange_nonzero_is_kept_and_mismatch_audited_once():
    gw = make_gateway("mismatch")
    rows, _ = write_critical_fallback(gw, "mismatch")
    gw.ledger.sleeve(WALLET, COIN)["signed_size"] = 0.0
    gw.ledger._recompute_net(gw.ledger.data)
    gw._fresh_exchange_net = lambda coin: 0.00544
    gw._owed_stuck_check()
    assert KEY in gw.owed._data and gw.owed._data[KEY].get("held"), "held owed was cleared despite nonflat exchange"
    mismatch_rows = [(event, status, row) for event, status, row in rows if event == "OWED_HELD_MISMATCH"]
    assert len(mismatch_rows) == 1, f"expected one mismatch row, got {mismatch_rows}"
    event, status, row = mismatch_rows[0]
    assert status == "KEPT" and row.get("action") == "OWED_HELD_MISMATCH", f"unexpected mismatch row: {row}"
    assert row.get("exchange_net") == 0.00544 and row.get("ledger_net") == 0.0, f"mismatch row lacks net evidence: {row}"


def critical_row_alone_does_not_clear_held_owed():
    gw = make_gateway("critical_only")
    rows, _ = write_critical_fallback(gw, "critical_only")
    assert any(event == "EXIT_RECOVERY" and status == "EXIT_RECOVERY_REQUIRED"
               and row.get("severity") == "CRITICAL" for event, status, row in rows)
    assert KEY in gw.owed._data and gw.owed._data[KEY].get("held"), "CRITICAL row alone cleared held owed"


failed = 0


def run_check(name, assertion):
    global failed
    try:
        assertion()
        print(f"RESULT::{name}_PASS")
    except Exception as exc:
        failed += 1
        print(f"RESULT::{name}_FAIL: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    run_check("FLAT_CRITICAL_CLEARED_WITH_EVIDENCE_NO_SEND", flat_account_critical_is_cleared_with_evidence_without_sending)
    run_check("LEDGER_FLAT_EXCHANGE_NONZERO_KEPT_MISMATCH", ledger_flat_but_exchange_nonzero_is_kept_and_mismatch_audited_once)
    run_check("CRITICAL_ALONE_DOES_NOT_CLEAR_OWED", critical_row_alone_does_not_clear_held_owed)
    print(f"TOTAL=3 FAILED={failed}")
    sys.exit(1 if failed else 0)
