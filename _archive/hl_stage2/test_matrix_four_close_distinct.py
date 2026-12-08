"""Four DISTINCT full-sleeve EXIT intents for one leader sleeve (12-07 20:00:25-31, leader 0x8067, 0.00154 BTC).

Invariant (Boss 2026-12-07 sleeve cap): a close must never exceed the owned remaining sleeve, including across
concurrent distinct close intents. Drives the real SenderGateway.send_if_allowed with only the final order placement
faked. Fixture stubs (from test_close_missing_follower_mid.gateway): _pre_exchange_asset_safety,
_pre_send_ownership_gate and _validate_final_wire_order are permissive; the pending-exit guard, close plan and
reservation logic are REAL. Fills are NOT booked into the ledger between sends (copy-poll lag), as on 12-07.
Expected: ad532a1f RED (4 orders reach the seam), integ/fixbatch 717de075 GREEN (1 order).
"""
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_close_missing_follower_mid as h  # noqa: E402

c = h.c
LEADER = "0x8067" + "0" * 36
OWNED = 0.00154
h.LEADER = LEADER  # the fixture seeds the sleeve for h.LEADER; without this the sleeve is empty and the test is vacuous


def _intent(n):
    fill = c.LeaderFill("f%d" % n, LEADER, "BTC", "SELL", 100.0, OWNED, c.utc_now_ms(), "TEST")
    sid = c.ManualLedger.sleeve_id(LEADER, "BTC")
    return c.Intent("intent%d" % n, fill, "SELL", OWNED, OWNED * 100.0, "LIVE", "fixed", "EXIT_ALLOWED", "EXIT",
                    sid, "", "LONG", OWNED, OWNED, True, True, c.utc_now_ms(), "lifecycle=EXIT;")


def _setup():
    h.LEADER = LEADER
    c.FOLLOWER_NETWORK = "testnet-other"
    c.follower_mid = lambda coin: 100.0
    c.follower_position_mark = lambda coin: 100.0
    c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True,
        "global_controls": {"send_mode": "ON", "marketable_bps": 100},
        "wallets": {LEADER: {"enabled": True, "mode": "LIVE", "copy_mode": "fixed", "fixed_notional": 100.0}}})
    gw = h.gateway(size_held=OWNED)
    gw._fresh_exchange_net = lambda coin: OWNED
    h.CALLS.clear()
    return gw


def _restore(old):
    c.follower_mid, c.follower_position_mark, c.FOLLOWER_NETWORK = old


def test_four_distinct_closes_sequential_never_exceed_owned_sleeve():
    old = (c.follower_mid, c.follower_position_mark, c.FOLLOWER_NETWORK)
    try:
        gw = _setup()
        res = [gw.send_if_allowed(_intent(n)) for n in range(1, 5)]
        sold = sum(x["size"] for x in h.CALLS)
        assert len(h.CALLS) >= 1, "vacuous: no close reached the seam (the first owned close must place); statuses=%s" % (res,)
        assert sold <= OWNED + 1e-12, "sold %s of owned %s in %d orders; statuses=%s" % (sold, OWNED, len(h.CALLS), res)
        assert len(h.CALLS) <= 1, "distinct closes reached the order seam: %d; statuses=%s" % (len(h.CALLS), res)
    finally:
        _restore(old)


def test_four_distinct_closes_concurrent_never_exceed_owned_sleeve():
    old = (c.follower_mid, c.follower_position_mark, c.FOLLOWER_NETWORK)
    try:
        gw = _setup()
        res, bar = [], threading.Barrier(4)

        def run(n):
            bar.wait()
            res.append(gw.send_if_allowed(_intent(n)))
        ths = [threading.Thread(target=run, args=(n,)) for n in range(1, 5)]
        [t.start() for t in ths]
        [t.join() for t in ths]
        sold = sum(x["size"] for x in h.CALLS)
        assert len(h.CALLS) >= 1, "vacuous: no close reached the seam (the first owned close must place); statuses=%s" % (res,)
        assert sold <= OWNED + 1e-12, "sold %s of owned %s in %d orders; statuses=%s" % (sold, OWNED, len(h.CALLS), res)
        assert len(h.CALLS) <= 1, "distinct closes reached the order seam: %d; statuses=%s" % (len(h.CALLS), res)
    finally:
        _restore(old)
