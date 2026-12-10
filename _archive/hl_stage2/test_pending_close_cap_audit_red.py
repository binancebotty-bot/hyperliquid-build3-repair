"""A capped pending-close audit records held and dropped close quantities."""
import os, sys, tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="pending_close_cap_audit_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
    "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0",
    "HL_LIVE_HOT_SEND_WORKERS": "1", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
    "HL_LIVE_MISSED_ENTRY_RULE": "1", "HL_LIVE_HL_PRIVATE_KEY": "test-stub-key",
    "HL_LIVE_DUST_CLOSE_ATTEMPT": "1",
})
import HL_Live_Copy_Service_Core as c
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from fills_fixture import install_sleeve_owned  # test double: sleeve treated as fill-proven (see fills_fixture.py)
install_sleeve_owned(c)
c.HLAccount = type("StubAccount", (), {"from_key": staticmethod(lambda key: object())})
c.HLExchange = lambda *a, **k: object()
c.HL_SDK_IMPORT_ERROR = None

RESULTS = []
def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    print("RESULT::%s_%s" % (name, "PASS" if ok else "FAIL"))
    if detail:
        print("DETAIL::%s" % detail)

LEADER = "0xa1d4fc32f21d9d77a4c20a6ac4b748815912c07c"
SLEEVE = -0.00075

def gateway(sleeve_size=SLEEVE):
    led = c.ManualLedger(path=tmp / ("ledger_%d.json" % len(RESULTS)))
    led.sleeve(LEADER, "BTC")["signed_size"] = sleeve_size
    led._recompute_net(led.data)
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    gw.pending_close = c.PendingCloseLedger(path=tmp / ("pending_%d.json" % len(RESULTS)))
    gw._persisted_exchange_positions = lambda: ({"BTC": 0.00493}, "")
    gw.audit.append_reconciliation = lambda event, status, **kw: gw.audit_rows.append(
        (event, status, kw))
    gw.audit_rows = []
    return gw

def intent(size):
    fill = c.LeaderFill("audit-cap-close", LEADER, "BTC", "BUY", 90000.0, size,
                        c.utc_now_ms(), "TEST")
    return c.Intent("audit-cap-intent", fill, "BUY", size, 90000.0 * size, "LIVE", "fixed",
                    "EXIT_ALLOWED", "EXIT", "s_dust", "", "SHORT", SLEEVE, 0.00469,
                    True, True, c.utc_now_ms(), "test")

def defer(gw, size):
    return gw._pending_close_defer(intent(size), "BTC", size, 90000.0, {}, "dust close")

def run_checks():
    # The requested close exceeds the remaining short sleeve and must be split in the audit.
    gw = gateway()
    # Isolate the pending-ledger cap: the normal close-eligibility guard rejects oversize closes.
    gw._pending_close_eligible = lambda *a, **k: abs(SLEEVE)
    defer(gw, 0.001)
    notes = gw.audit_rows[-1][2]["notes"]
    capped_notes = notes
    check("A_CAPPED_AUDIT_RECORDS_ADDED_HELD_AND_DROPPED",
          "added=0.00075" in notes and "held=0.00075" in notes
          and "dropped_excess=0.00025" in notes
          and abs(0.00075 + 0.00025 - 0.001) < 1e-12,
          "notes=%s requested=0.001" % notes)

    # A smaller close is fully held and reports no dropped excess.
    gw = gateway()
    defer(gw, 2.1e-7)
    notes = gw.audit_rows[-1][2]["notes"]
    check("B_UNCAPPED_AUDIT_DROPPED_EXCESS_ZERO",
          "added=2.1e-07" in notes and "held=2.1e-07" in notes
          and "dropped_excess=0" in notes,
          "notes=%s" % notes)

    # A capped request must never be described as fully held.
    check("C_CAPPED_AUDIT_DOES_NOT_CLAIM_FULL_SIZE_HELD",
          "close 0.001 held" not in capped_notes,
          "notes=%s" % capped_notes)

if __name__ == "__main__":
    run_checks()
    failed = [name for name, ok in RESULTS if not ok]
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failed)))
    raise SystemExit(1 if failed else 0)
