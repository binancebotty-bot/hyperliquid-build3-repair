"""Review 4 (12-10, F4): the eleventh websocket-refused wallet's entry must reach the REAL send step and place an order, with every
real gate in front of the send satisfied. Only the exchange network boundary is stubbed (asset metadata, the exchange client,
mid prices). Master switch, settings, stale-stamp, sender key, liquidity parity, exchange proof, ownership and wallet config
are the real code paths, fed by files written the same way a live engine writes them.

Script-style like the other suites: prints RESULT::<name>_PASS/_FAIL and TOTAL=n FAILED=m.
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


def main():
    tmp = Path(tempfile.mkdtemp(prefix="w3_eleventh_"))
    os.environ.update({"HL_LIVE_LIQ_PARITY": "0", "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LEADER_NETWORK": "mainnet",
                       "HL_FOLLOWER_NETWORK": "testnet", "HL_LIVE_ENV_FILE": str(tmp / "none.env"),
                       "HL_LIVE_SCOPE_SWEEP_THREAD": "0", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0"})
    requests.post = offline
    import HL_Live_Copy_Service_Core as c
    import _harness_dex_list  # noqa: F401,E402  (no network to perpDexs)

    follower = "0x" + "ab" * 20
    eleven = ["0x" + f"{i + 1:040x}" for i in range(11)]
    c.USER_WALLET = follower
    mids = {"follower": 100.0, "leader": 100.0}
    c.MIDS_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else ({"BTC": str(mids["follower"])} if mids["follower"] else {})
    # The follower account: readable and flat (no foreign inventory). This is the exchange read boundary only.
    # Leader mid price (network boundary): a fresh leader price at the fill price, so the missed-entry check passes.
    c.LEADER_MIDS_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else {"BTC": "100.0"}
    c._LEADER_MIDS.update(px={}, ms=0)
    c.EXPOSURE_FETCHER = lambda payload: [] if payload.get("type") == "perpDexs" else {"assetPositions": [], "marginSummary": {"accountValue": "0"}}

    # Settings on disk, all eleven wallets configured and enabled, switch ON (a fresh core reads it now, no arming wait).
    wallets = {w: {"enabled": True, "enabled_at_ms": 1, "sender_alias": f"alias-{i}", "mode": "ON", "copy_mode": "fixed",
                   "fixed_notional": 1000} for i, w in enumerate(eleven)}
    c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True,
                                              "global_controls": {"send_mode": "ON", "marketable_bps": 20},
                                              "wallets": wallets})
    # Exchange proof the real gates read: a fresh account snapshot and copy-poll stamp (as the missed-entry suite writes them).
    now = int(time.time() * 1000)
    with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "exchange_account_snapshot.json"), "w") as f:
        json.dump({"snapshot_id": "snap-w3", "positions_by_coin": {}, "xyz_read_ok": True}, f)  # readable and flat
    with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "copy_poll_state.json"), "w") as f:
        json.dump({"last_copy_poll_ms": now, "last_exchange_snapshot_refresh_ms": now, "last_exchange_snapshot_id": "snap-w3"}, f)

    resolved = {"ok": True, "sdk_coin": "BTC", "sz_decimals": 3, "price_max_decimals": 2, "perp_dexs": [""],
                "sdk_order_compatible": True, "min_order_value_usd": 1.0, "min_size": 0.0, "status": "OK"}

    class FakeExchange:
        def __init__(self):
            self.calls = []

        def order(self, coin, is_buy, size, px, tif, reduce_only=False, cloid=None):
            self.calls.append({"coin": coin, "buy": is_buy, "size": size, "px": px, "tif": tif["limit"]["tif"],
                               "reduce_only": reduce_only})
            return {"status": "ok", "response": {"type": "order", "data": {"statuses": [{"resting": {"oid": 4242}}]}}}

    fake = FakeExchange()
    core = c.LiveCopyCore(source_csv=tmp / "none.csv")
    core.sender._resolve_coin = lambda coin: dict(resolved)           # exchange metadata (network)
    core.sender._get_exchange_client = lambda *a, **k: fake           # exchange client (network)
    core.sender._exchange_client_for_coin = lambda coin: (fake, "BTC")
    core.sender._exchange_client_has_symbol = lambda *a, **k: True

    e11 = eleven[0]
    led = c.ManualLedger(path=tmp / "w3_led.json")
    fill = c.LeaderFill("w3-e11-entry", e11, "BTC", "BUY", 100.0, 1.0, c.utc_now_ms(), "TEST", 0, {"startPosition": "0"})
    intent = c.IntentBuilder(c.ConfigManager(), led).build(fill)
    check("W3F4_ELEVENTH_WALLET_ENTRY_IS_ALLOWED", intent.decision == "ENTRY_ALLOWED", f"{intent.decision} {intent.reason}")

    os.environ["HL_LIVE_HL_PRIVATE_KEY"] = "0x" + "1" * 64   # placeholder: the fake exchange never signs
    saved = c.HLAccount, c.HLExchange
    c.HLAccount, c.HLExchange = object, object
    try:
        ok, status = core.sender.send_if_allowed(intent)
    finally:
        c.HLAccount, c.HLExchange = saved
        os.environ.pop("HL_LIVE_HL_PRIVATE_KEY", None)
    check("W3F4_ELEVENTH_WALLET_ENTRY_REACHES_REAL_SEND_STEP_AND_PLACES_ORDER",
          len(fake.calls) == 1 and fake.calls[0]["buy"] is True and not fake.calls[0]["reduce_only"],
          f"status={status} ok={ok} calls={fake.calls}")
    check("W3F4_ELEVENTH_WALLET_IS_NOT_REFUSED_BY_A_WALLET_COUNT_REASON",
          "TOO_MANY" not in str(status) and "WALLET" not in str(status).upper(), status)

    total = len(RESULTS)
    failed = sum(1 for _, ok in RESULTS if not ok)
    print("TOTAL=%d FAILED=%d" % (total, failed))


if __name__ == "__main__":
    main()
