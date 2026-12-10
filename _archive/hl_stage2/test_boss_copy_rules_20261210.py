"""Boss's core copy rules, through the REAL send path (only exchange reads and the leader equity read are seeded; no gate is stubbed).

  R1 a leader OPEN in fixed mode copies at the fixed notional
  R2 a leader OPEN in proportional mode copies at the proportional size (leader notional x our norm base / leader equity)
  R4 a leader partial CLOSE in proportional mode reduces our sleeve by the leader's fraction of its position
  R3 a leader CLOSE in fixed mode: see the open decision recorded in the test file's report (not asserted here yet)

Script-style: prints RESULT::<name>_PASS/_FAIL and TOTAL=n FAILED=m.
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import _test_isolation  # noqa: F401,E402
import requests  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + str(detail)) if (detail and not cond) else ""))


def offline(*_a, **_k):
    raise RuntimeError("offline test: no network")


LEADER = "0x" + "1a" * 20
FOLLOWER = "0x" + "ab" * 20
ELEVEN = ["0x" + f"{i + 1:040x}" for i in range(11)]


def world(tmp, wallet_cfg, follower_positions, leader_equity):
    import HL_Live_Copy_Service_Core as c
    import _harness_dex_list  # noqa: F401,E402
    c.USER_WALLET = FOLLOWER
    c.MIDS_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else {"BTC": "100.0"}
    c.LEADER_MIDS_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else {"BTC": "100.0"}
    c._LEADER_MIDS.update(px={}, ms=0)
    c.EXPOSURE_FETCHER = lambda payload: [] if payload.get("type") == "perpDexs" else {
        "assetPositions": [{"position": {"coin": "BTC", "szi": str(follower_positions), "positionValue": "0"}}] if follower_positions else [],
        "marginSummary": {"accountValue": "0"}}
    wallets = {w: {"enabled": True, "enabled_at_ms": 1, "sender_alias": f"alias-{i}", "mode": "ON", **wallet_cfg}
               for i, w in enumerate(ELEVEN)}
    wallets[LEADER] = {"enabled": True, "enabled_at_ms": 1, "sender_alias": "alias-leader", "mode": "ON", **wallet_cfg}
    c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON", "marketable_bps": 20},
                                              "wallets": wallets})
    now = int(time.time() * 1000)
    with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "exchange_account_snapshot.json"), "w") as f:
        json.dump({"snapshot_id": "snap-rules", "positions_by_coin": {}, "xyz_read_ok": True}, f)
    with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "copy_poll_state.json"), "w") as f:
        json.dump({"last_copy_poll_ms": now, "last_exchange_snapshot_refresh_ms": now, "last_exchange_snapshot_id": "snap-rules"}, f)
    core = c.LiveCopyCore(source_csv=tmp / "none.csv")
    # Each case starts with no close reservations: an unbooked reservation from an earlier case holds capacity (correctly), so
    # sharing it across cases would be test-world leakage, not behaviour under test.
    c.atomic_write_json(core.ledger.path.with_name(core.ledger.path.stem + ".close_reservations.json"), {})
    return c, core


def seeded_build(c, led, fill, leader_equity):
    """Build the intent with the leader account read seeded (the network boundary); the builder owns that cache."""
    builder = c.IntentBuilder(c.ConfigManager(), led)
    builder._leader_equity[LEADER] = (float(leader_equity), int(time.time() * 1000))
    return builder.build(fill)


def send_through_real_path(c, core, intent):
    class FakeExchange:
        def __init__(self):
            self.calls = []

        def order(self, coin, is_buy, size, px, tif, reduce_only=False, cloid=None):
            self.calls.append({"buy": is_buy, "size": size, "px": px, "tif": tif["limit"]["tif"], "reduce_only": reduce_only})
            return {"status": "ok", "response": {"type": "order", "data": {"statuses": [{"resting": {"oid": 4242}}]}}}

    fake = FakeExchange()
    resolved = {"ok": True, "sdk_coin": "BTC", "sz_decimals": 3, "price_max_decimals": 2, "perp_dexs": [""],
                "sdk_order_compatible": True, "min_order_value_usd": 1.0, "min_size": 0.0, "status": "OK"}
    core.sender._resolve_coin = lambda coin: dict(resolved)
    core.sender._get_exchange_client = lambda *a, **k: fake
    core.sender._exchange_client_for_coin = lambda coin: (fake, "BTC")
    core.sender._exchange_client_has_symbol = lambda *a, **k: True
    os.environ["HL_LIVE_HL_PRIVATE_KEY"] = "0x" + "1" * 64
    saved = c.HLAccount, c.HLExchange
    c.HLAccount, c.HLExchange = object, object
    try:
        status = core.sender.send_if_allowed(intent)
    finally:
        c.HLAccount, c.HLExchange = saved
        os.environ.pop("HL_LIVE_HL_PRIVATE_KEY", None)
    return status, fake.calls


def main():
    tmp = Path(tempfile.mkdtemp(prefix="boss_rules_"))
    os.environ.update({"HL_LIVE_LIQ_PARITY": "0", "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LEADER_NETWORK": "mainnet",
                       "HL_FOLLOWER_NETWORK": "testnet", "HL_LIVE_ENV_FILE": str(tmp / "none.env"),
                       "HL_LIVE_SCOPE_SWEEP_THREAD": "0", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0"})
    requests.post = offline

    # R1 fixed open at the fixed notional: 1000 USD at 100 = 10 BTC
    c, core = world(tmp / "r1", {"copy_mode": "fixed", "fixed_notional": 1000}, 0.0, 100000.0)
    led = c.ManualLedger(path=tmp / "r1_led.json")
    fill = c.LeaderFill("r1-open", LEADER, "BTC", "BUY", 100.0, 10.0, c.utc_now_ms(), "TEST", 0, {"startPosition": "0"})
    intent = seeded_build(c, led, fill, 100000.0)
    status, calls = send_through_real_path(c, core, intent)
    check("R1_FIXED_OPEN_COPIES_AT_FIXED_NOTIONAL", len(calls) == 1 and abs(calls[0]["size"] - 10.0) < 1e-9 and calls[0]["buy"],
          f"decision={intent.decision} status={status} calls={calls}")

    # R2 proportional open: leader notional 100000 (1000 BTC at 100) x norm base 1000 / leader equity 100000 = 1000 USD = 10 BTC
    c, core = world(tmp / "r2", {"copy_mode": "proportional", "norm_base": 1000, "fixed_notional": 1000}, 0.0, 100000.0)
    led = c.ManualLedger(path=tmp / "r2_led.json")
    fill = c.LeaderFill("r2-open", LEADER, "BTC", "BUY", 100.0, 1000.0, c.utc_now_ms(), "TEST", 0, {"startPosition": "0"})
    intent = seeded_build(c, led, fill, 100000.0)
    status, calls = send_through_real_path(c, core, intent)
    check("R2_PROPORTIONAL_OPEN_COPIES_AT_PROPORTIONAL_SIZE", len(calls) == 1 and abs(calls[0]["size"] - 10.0) < 1e-9 and calls[0]["buy"],
          f"decision={intent.decision} copy_notional={getattr(intent, 'copy_notional', None)} status={status} calls={calls}")

    # R4 proportional partial close: leader sells 5 of its 10 (fraction 0.5); our sleeve holds 4, so we reduce 2
    c, core = world(tmp / "r4", {"copy_mode": "proportional", "norm_base": 1000, "fixed_notional": 1000}, 4.0, 100000.0)
    led = core.ledger  # the sender reads the core's own ledger: the sleeve must live there
    led.sleeve(LEADER, "BTC")["signed_size"] = 4.0
    led._recompute_net(led.data)
    fill = c.LeaderFill("r4-close", LEADER, "BTC", "SELL", 100.0, 5.0, c.utc_now_ms(), "TEST", 0, {"startPosition": "10"})
    intent = seeded_build(c, led, fill, 100000.0)
    status, calls = send_through_real_path(c, core, intent)
    check("R4_PROPORTIONAL_CLOSE_REDUCES_BY_LEADER_FRACTION", len(calls) == 1 and abs(calls[0]["size"] - 2.0) < 1e-9 and not calls[0]["buy"],
          f"decision={intent.decision} status={status} calls={calls}")

    # R3 fixed-mode partial close: closes are not sized by the open mode. Leader sells 5 of 10 (fraction 0.5); we hold 4: reduce 2.
    c, core = world(tmp / "r3", {"copy_mode": "fixed", "fixed_notional": 1000}, 4.0, 100000.0)
    led = core.ledger
    led.sleeve(LEADER, "BTC")["signed_size"] = 4.0
    led._recompute_net(led.data)
    fill = c.LeaderFill("r3-close", LEADER, "BTC", "SELL", 100.0, 5.0, c.utc_now_ms(), "TEST", 0, {"startPosition": "10"})
    intent = seeded_build(c, led, fill, 100000.0)
    status, calls = send_through_real_path(c, core, intent)
    check("R3_FIXED_MODE_PARTIAL_CLOSE_REDUCES_BY_LEADER_FRACTION_OF_SLEEVE", len(calls) == 1 and abs(calls[0]["size"] - 2.0) < 1e-9 and not calls[0]["buy"],
          f"decision={intent.decision} status={status} calls={calls}")

    # R3b fixed-mode leader flat: the leader sells all 10; we close our whole sleeve of 4 (not a fixed amount).
    c, core = world(tmp / "r3b", {"copy_mode": "fixed", "fixed_notional": 1000}, 4.0, 100000.0)
    led = core.ledger
    led.sleeve(LEADER, "BTC")["signed_size"] = 4.0
    led._recompute_net(led.data)
    fill = c.LeaderFill("r3b-flat", LEADER, "BTC", "SELL", 100.0, 10.0, c.utc_now_ms(), "TEST", 0, {"startPosition": "10"})
    intent = seeded_build(c, led, fill, 100000.0)
    status, calls = send_through_real_path(c, core, intent)
    check("R3B_FIXED_MODE_LEADER_FLAT_CLOSES_WHOLE_SLEEVE", len(calls) == 1 and abs(calls[0]["size"] - 4.0) < 1e-9 and not calls[0]["buy"],
          f"decision={intent.decision} status={status} calls={calls}")

    total = len(RESULTS)
    failed = sum(1 for _, ok in RESULTS if not ok)
    print("TOTAL=%d FAILED=%d" % (total, failed))


if __name__ == "__main__":
    main()
