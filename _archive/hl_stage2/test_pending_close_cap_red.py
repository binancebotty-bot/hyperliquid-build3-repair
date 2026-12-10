"""A wallet's pending-close carry must never exceed its leader sleeve."""
import os, sys, tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="pending_close_cap_"))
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
DUST = 2.1e-7

def gateway(sleeve_size=SLEEVE):
    led = c.ManualLedger(path=tmp / ("ledger_%d.json" % len(RESULTS)))
    led.sleeve(LEADER, "BTC")["signed_size"] = sleeve_size
    led._recompute_net(led.data)
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    gw.pending_close = c.PendingCloseLedger(path=tmp / ("pending_%d.json" % len(RESULTS)))
    gw._persisted_exchange_positions = lambda: ({"BTC": 0.00493}, "")
    gw.audit.append_reconciliation = lambda *a, **k: None
    return gw

def intent(size=DUST):
    fill = c.LeaderFill("dust-close", LEADER, "BTC", "BUY", 90000.0, size,
                        c.utc_now_ms(), "TEST")
    return c.Intent("dust-intent", fill, "BUY", size, 90000.0 * size, "LIVE", "fixed",
                    "EXIT_ALLOWED", "EXIT", "s_dust", "", "SHORT", SLEEVE, 0.00469,
                    True, True, c.utc_now_ms(), "test")

def defer(gw, size=DUST):
    it = intent(size)
    return gw._pending_close_defer(it, "BTC", size, 90000.0, {}, "dust close")

def run_checks():
    # Far more dust closes than needed to overfill the -0.00075 BTC sleeve.
    gw = gateway()
    max_held = 0.0
    for _ in range(4000):
        defer(gw)
        max_held = max(max_held, gw.pending_close.balance(LEADER, "BTC"))
    held = gw.pending_close.balance(LEADER, "BTC")
    check("A_REPEATED_DUST_CLOSES_CAPPED_AT_SLEEVE", max_held <= abs(SLEEVE) and held <= abs(SLEEVE),
          "max_held=%s held=%s sleeve=%s" % (max_held, held, abs(SLEEVE)))

    # A single smaller close remains fully held.
    gw = gateway()
    defer(gw)
    held = gw.pending_close.balance(LEADER, "BTC")
    check("B_SMALL_CLOSE_HELD_IN_FULL", abs(held - DUST) < 1e-12,
          "held=%s requested=%s" % (held, DUST))

    # Existing behavior: checking a now-flat sleeve clears any held amount.
    gw = gateway()
    defer(gw)
    gw.ledger.sleeve(LEADER, "BTC")["signed_size"] = 0.0
    defer(gw)
    held = gw.pending_close.balance(LEADER, "BTC")
    check("C_FLAT_SLEEVE_CLEARS_HELD_BALANCE", held == 0.0, "held=%s" % held)

if __name__ == "__main__":
    run_checks()
    failed = [name for name, ok in RESULTS if not ok]
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failed)))
    raise SystemExit(1 if failed else 0)
