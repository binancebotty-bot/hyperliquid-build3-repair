#!/usr/bin/env python3
"""12-08 tolerance ruling: when the leader closes, every resting unfilled order for that leader/sleeve is
cancelled or resolved. No orphan resting order remains and no remainder is left reserved.

RR1 a resting reduce-only standing close for the leader's sleeve is withdrawn by the leader's close fill
    (today cancel_resting_entries_against only looks at missed-entry limits, so this is RED).

Run: python test_resting_leader_close_20261209.py   # RESULT:: markers, exit 0/1. No network, no orders.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = []
FOLLOWER = "0x" + "c" * 40
LEADER = "0x" + "d" * 40
CLOSE_OID = 777


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if (detail and not cond) else ""))


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="restingclose_"))
    os.environ.update({"HL_LIVE_LIQ_PARITY": "0", "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LEADER_NETWORK": "mainnet",
                       "HL_FOLLOWER_NETWORK": "testnet", "HL_LIVE_ENV_FILE": str(tmp / "none.env"),
                       "HL_LIVE_SCOPE_SWEEP_THREAD": "0", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0"})
    import requests
    import HL_Live_Copy_Service_Core as c

    def offline(*a, **k):
        raise RuntimeError("offline test: no network")
    requests.post = offline
    c.requests.post = offline
    c.USER_WALLET = FOLLOWER

    cancels = []

    class FakeExchange:
        pass

    fake = FakeExchange()
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter())
    gw._exchange_client_for_coin = lambda coin: (fake, "BTC")
    gw._cancel_order = lambda exchange, sdk_coin, oid: (cancels.append((sdk_coin, str(oid)))
                                                       or {"response": {"data": {"statuses": ["success"]}}})

    # the leader's sleeve is long; the engine has a reduce-only standing close resting against it
    gw._standing_closes["sleeve-btc-leader"] = {
        "oid": CLOSE_OID, "coin": "BTC", "side": "SELL", "size": 1.0, "wallet": LEADER,
        "placed_ms": c.utc_now_ms() - 1000, "reduce_only": True,
    }
    close = c.LeaderFill("close-20261209", LEADER, "BTC", "SELL", 100.0, 1.0, c.utc_now_ms(), "TEST", 0, {})

    withdrawn = gw.cancel_resting_entries_against(close)
    check("RR1_LEADER_CLOSE_WITHDRAWS_RESTING_STANDING_CLOSE",
          ("BTC", str(CLOSE_OID)) in cancels and "sleeve-btc-leader" not in gw._standing_closes,
          f"cancels={cancels} standing_closes={sorted(gw._standing_closes)} withdrawn={len(withdrawn)}")

    # RR2: the cancelled close's remainder is released: gone from the registry and from the persisted file
    persisted = c.load_json(c.STANDING_CLOSES_FILE, {}) or {}
    check("RR2_CANCELLED_REMAINDER_RELEASED", "sleeve-btc-leader" not in persisted and not gw._standing_closes,
          str(persisted))

    # RR3: a second leader close finds nothing left to cancel (no double cancel, no reservation left behind)
    n_before = len(cancels)
    gw.cancel_resting_entries_against(close)
    check("RR3_SECOND_CLOSE_NO_DOUBLE_CANCEL", len(cancels) == n_before, str(cancels))

    # RR4: a standing close on another coin, another leader, or placed after the fill survives
    gw._standing_closes["eth"] = {"oid": 801, "coin": "ETH", "side": "SELL", "size": 1.0, "wallet": LEADER,
                                  "placed_ms": c.utc_now_ms() - 1000, "reduce_only": True}
    gw._standing_closes["other"] = {"oid": 802, "coin": "BTC", "side": "SELL", "size": 1.0, "wallet": "0x" + "e" * 40,
                                    "placed_ms": c.utc_now_ms() - 1000, "reduce_only": True}
    gw._standing_closes["later"] = {"oid": 803, "coin": "BTC", "side": "SELL", "size": 1.0, "wallet": LEADER,
                                    "placed_ms": c.utc_now_ms() + 60000, "reduce_only": True}
    n_before = len(cancels)
    gw.cancel_resting_entries_against(close)
    check("RR4_OTHER_COIN_LEADER_LATER_SURVIVE", len(cancels) == n_before and set(gw._standing_closes) == {"eth", "other", "later"},
          str(sorted(gw._standing_closes)))

    # RR5: a failed cancel keeps the close registered, unclaimed, and reports it; a retry then releases it
    gw._standing_closes.clear()
    gw._standing_closes["sleeve-fail"] = {"oid": 810, "coin": "BTC", "side": "SELL", "size": 1.0, "wallet": LEADER,
                                          "placed_ms": c.utc_now_ms() - 1000, "reduce_only": True}
    real_cancel = gw._cancel_order
    gw._cancel_order = lambda exchange, sdk_coin, oid: {"response": {"data": {"statuses": [{"error": "network down"}]}}}
    gw.cancel_resting_entries_against(close)
    kept = gw._standing_closes.get("sleeve-fail", {})
    check("RR5_FAILED_CANCEL_KEPT_UNCLAIMED", "sleeve-fail" in gw._standing_closes and not kept.get("withdrawing"),
          str(kept))
    gw._cancel_order = real_cancel
    gw.cancel_resting_entries_against(close)
    check("RR5_RETRY_RELEASES_REMAINDER", "sleeve-fail" not in gw._standing_closes)

    failed = [n for n, ok in RESULTS if not ok]
    print("RESULT::SUMMARY_%d_OF_%d_PASS" % (len(RESULTS) - len(failed), len(RESULTS)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
