"""An EXIT with no usable startPosition and no flat proof is a reduce-only close capped at the follower's sleeve.
With the send switch OFF it must make zero exchange order calls and zero info reads after the intent."""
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
    tmp = Path(tempfile.mkdtemp(prefix="close_unproven_send_off_"))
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
    import _harness_dex_list  # noqa: F401  (test harness: no network to perpDexs)

    def offline(*a, **k):
        raise RuntimeError("offline test: no network")

    requests.post = offline
    c.requests.post = offline
    c.USER_WALLET = FOLLOWER
    c.MIDS_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else {"BTC": "100", "ETH": "100"}
    c.LEADER_MIDS_FETCHER = c.MIDS_FETCHER
    c.atomic_write_json(c.LIVE_CONFIG_FILE, {
        "global_controls": {"send_mode": "OFF"}, "auto_send_enabled": True,
        "wallets": {A: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 12}},
    })

    cfg = c.ConfigManager()
    ledger = c.ManualLedger(path=tmp / "led.json")
    sleeve = ledger.sleeve(A, "BTC")
    sleeve.update({"signed_size": 10.0, "direction": "LONG", "position_id": "p", "opened_by_intent_id": "i"})
    ledger._recompute_net(ledger.data)  # keep the whole-coin net consistent with the sleeve (as in the O2 fix)
    builder = c.IntentBuilder(cfg, ledger)
    fill = c.LeaderFill("unproven-close", A, "BTC", "SELL", 100.0, 2.0, c.utc_now_ms(), "TEST", 0, {"dir": "Close Long"})
    intent = builder.build(fill)
    intent_ok = (intent.decision == "EXIT_ALLOWED" and intent.copy_size == 10.0 and intent.reduce_only_intended)

    counts = {"info_reads": 0, "order_calls": 0}
    measuring = {"active": False}
    for name in ("follower_mid", "follower_position_mark", "leader_mid"):
        original = getattr(c, name)

        def counted(*args, _original=original, **kwargs):
            if measuring["active"]:
                counts["info_reads"] += 1
            return _original(*args, **kwargs)
        setattr(c, name, counted)

    g = c.SenderGateway(cfg, c.AuditLogWriter(), ledger)
    g._pre_send_ownership_gate = lambda it: (True, {})
    g.leader_reduced_since = lambda f: 0

    def record_order(*args, **kwargs):
        counts["order_calls"] += 1
        return {"status": "ok", "response": {"data": {"statuses": [{"filled": {"oid": "test-only"}}]}}}
    g._place_order = record_order

    measuring["active"] = True
    result = g.send_if_allowed(intent)
    measuring["active"] = False

    # Positive control (coordinator F-b): the same close with the switch ON must send exactly one reduce-only order.
    # Without it, the zero-calls result above proves nothing about the send path.
    c.atomic_write_json(c.LIVE_CONFIG_FILE, {
        "global_controls": {"send_mode": "ON"}, "auto_send_enabled": True,
        "wallets": {A: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 12}},
    })
    counts_on = {"order_calls": 0}
    sent_payloads = []

    def record_order_on(*args, **kwargs):
        counts_on["order_calls"] += 1
        sent_payloads.append(args[:1] + tuple(kwargs.items()))
        return {"status": "ok", "response": {"data": {"statuses": [{"filled": {"oid": "test-only-on"}}]}}}
    g_on = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), ledger)
    g_on._pre_send_ownership_gate = lambda it: (True, {})
    g_on.leader_reduced_since = lambda f: 0
    g_on._place_order = record_order_on
    # the positive control needs a resolvable symbol and a configured key; the key is a dummy and the order call is stubbed
    g_on._resolve_coin = lambda coin: {"ok": True, "status": "OK", "sdk_coin": "BTC", "sz_decimals": 5, "name": "BTC",
                                       "price_max_decimals": 6, "perp_dexs": [""], "sdk_order_compatible": True}
    os.environ["HL_LIVE_HL_PRIVATE_KEY"] = "0x" + "1" * 64
    # the SDK (eth_account) is not needed for the stubbed order call; stub the account and exchange classes
    c.HLAccount = type("StubAccount", (), {"from_key": staticmethod(lambda k: object())})
    c.HLExchange = lambda *a, **k: object()
    c.HL_SDK_IMPORT_ERROR = None
    on_intent = builder.build(c.LeaderFill("unproven-close-on", A, "BTC", "SELL", 100.0, 2.0, c.utc_now_ms(), "TEST", 0, {"dir": "Close Long"}))
    on_result = g_on.send_if_allowed(on_intent)
    positive_ok = counts_on["order_calls"] == 1 and on_result[0] is True and on_intent.reduce_only_intended

    results = [
        ("UNPROVEN_CLOSE_IS_A_REDUCE_ONLY_CAPPED_INTENT", intent_ok, str(intent.decision)),
        ("SEND_OFF_NO_ORDER_CALL", counts["order_calls"] == 0, str(counts)),
        ("SEND_OFF_NO_POST_INTENT_INFO_READS", counts["info_reads"] == 0, str(counts)),
        ("SEND_OFF_RESULT_IS_BLOCKED", result[0] is False, str(result)),
        ("POSITIVE_CONTROL_SEND_ON_SENDS_ONE_REDUCE_ONLY_CLOSE", positive_ok,
         f"calls={counts_on['order_calls']} result={on_result} reduce_only={on_intent.reduce_only_intended}"),
    ]
    failed = 0
    for name, ok, detail in results:
        print("RESULT::%s_%s%s" % (name, "PASS" if ok else "FAIL", "" if ok else " | " + detail))
        failed += 0 if ok else 1
    print("TOTAL=%d FAILED=%d" % (len(results), failed))
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
