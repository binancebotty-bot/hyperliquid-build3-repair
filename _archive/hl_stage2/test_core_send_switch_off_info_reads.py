#!/usr/bin/env python3
"""Count post-intent information reads for an ENTRY_ALLOWED send with switch OFF."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
A = "0x" + "a" * 40
FOLLOWER = "0x" + "c" * 40


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="switch_off_info_reads_"))
    os.environ.update({
        "HL_LIVE_AUDIT_DIR": str(tmp),
        "HL_LEADER_NETWORK": "testnet",
        "HL_FOLLOWER_NETWORK": "testnet",
        "HL_LIVE_ENV_FILE": str(tmp / "none.env"),
        "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
        "HL_LIVE_MOCK_SEND": "0",
        "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
    })
    os.environ.pop("HL_LIVE_AUTO_SEND_ENABLED", None)
    import requests
    import HL_Live_Copy_Service_Core as c

    def offline(*a, **k):
        raise RuntimeError("offline test: no network")

    requests.post = offline
    c.requests.post = offline
    c.USER_WALLET = FOLLOWER
    c.MIDS_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else {"BTC": "100", "ETH": "100"}
    c.LEADER_MIDS_FETCHER = c.MIDS_FETCHER

    def write_cfg(body: dict) -> None:
        body.setdefault("global_controls", {})
        body.setdefault("wallets", {A: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 12}})
        c.atomic_write_json(c.LIVE_CONFIG_FILE, body)

    write_cfg({"global_controls": {"send_mode": "OFF"}, "auto_send_enabled": True})
    counts = {"info_reads": 0, "order_calls": 0}
    measuring = {"active": False}

    for name in ("follower_mid", "follower_position_mark", "leader_mid"):
        original = getattr(c, name)

        def counted(*args, _original=original, **kwargs):
            if measuring["active"]:
                counts["info_reads"] += 1
            return _original(*args, **kwargs)

        setattr(c, name, counted)

    def gateway():
        g = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), c.ManualLedger(path=tmp / "led.json"))
        g._pre_send_ownership_gate = lambda it: (True, {})
        g.leader_reduced_since = lambda f: 0

        def record_order(*args, **kwargs):
            counts["order_calls"] += 1
            measuring["active"] = False
            return {"status": "ok", "response": {"data": {"statuses": [{"filled": {"oid": "test-only"}}]}}}

        g._place_order = record_order
        return g

    fill = c.LeaderFill("f1", A, "BTC", "BUY", 100.0, 1.0, c.utc_now_ms(), "TEST")
    intent = c.Intent(
        "i1", fill, "BUY", 1.0, 100.0, "ON", "fixed", "ENTRY_ALLOWED", "ENTRY",
        "sleeve:%s:BTC" % A, "", "FLAT", 0.0, 0.0, False, False, c.utc_now_ms(), "lifecycle=ENTRY;",
    )
    measuring["active"] = True
    result = gateway().send_if_allowed(intent)
    measuring["active"] = False

    passed = (
        counts["info_reads"] == 0
        and counts["order_calls"] == 0
        and result == (False, "MASTER_REAL_ORDERS_OFF")
    )
    print("MEASURE:: switch_off_post_intent_info_reads = %d" % counts["info_reads"])
    print("RESULT::SWITCH_OFF_NO_POST_INTENT_INFO_READS_%s" % ("PASS" if passed else "FAIL"))
    print("TOTAL=1 FAILED=%d" % (0 if passed else 1))
    if result[0] is not False or result[1] != "MASTER_REAL_ORDERS_OFF":
        print("DETAIL:: expected MASTER_REAL_ORDERS_OFF, got %r" % (result,))
    if counts["order_calls"]:
        print("DETAIL:: exchange order calls = %d" % counts["order_calls"])
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
