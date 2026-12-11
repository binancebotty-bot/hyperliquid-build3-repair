"""Lane 7 (Astra P0 items 1, 5, 7) red-first tests.

Item 1 (ORD-005, ENG-014): one exchange transaction (hash) can carry several executions (tids); they are
distinct leader fills and must both book, in both orders, and across a restart.
Item 5 (SET-004, ENG-017): an IOC entry/add that only part-fills leaves its unfilled remainder represented
by an owned working limit, so filled + represented converges to the requested size.
Item 7 (ORD-006, ENG-011): a failed durable write must not leave RAM ahead of disk; a retry books exactly once.

Run from _archive/hl_stage2:  python -m pytest test_lane7_astra_p0_20261211.py -q
No network: the exchange boundary and the price feeds are faked.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="lane7_astra_"))
os.environ.update(
    {
        "HL_LIVE_AUDIT_DIR": str(TMP),
        "HL_LIVE_CONFIG_FILE": str(TMP / "live-config.json"),
        "HL_LIVE_ENV_FILE": str(TMP / "missing.env"),
        "HL_LEADER_NETWORK": "testnet",
        "HL_FOLLOWER_NETWORK": "testnet",
        "HL_LIVE_WS_ENABLED": "0",
        "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
        "HL_LIVE_PREWARM_SYMBOL_META": "0",
        "HL_LIVE_PREWARM_SDK_CLIENT": "0",
        "HL_LIVE_HOT_SEND_WORKERS": "1",
        "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
        "HL_LIVE_MISSED_ENTRY_RULE": "1",
        "HL_LIVE_HL_PRIVATE_KEY": "test-stub-key",
    }
)
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as c  # noqa: E402

c.HLAccount = type("StubAccount", (), {"from_key": staticmethod(lambda key: object())})
c.HLExchange = lambda *a, **k: object()
c.HL_SDK_IMPORT_ERROR = None

LEADER = "0x" + "a" * 40
RESOLVED_BTC = {
    "ok": True,
    "sdk_coin": "BTC",
    "raw_coin": "BTC",
    "sz_decimals": 3,
    "price_max_decimals": 2,
    "perp_dexs": [""],
    "sdk_order_compatible": True,
    "min_order_value_usd": 10.0,
    "min_size": 0.001,
    "status": "OK",
}


# ---- Item 1: one hash, several tids are distinct leader fills -----------------------------------------
def _leader_fill(raw):
    return c.LeaderFillIngestor.parse_fill(LEADER, raw, "TEST")


def _hash_tid(tid):
    return {
        "hash": "0xh",
        "oid": 9,
        "tid": tid,
        "coin": "BTC",
        "side": "B",
        "px": "100",
        "sz": "1",
        "time": 1000,
    }


def test_item1_same_hash_two_tids_are_two_identities():
    f1, f2 = _leader_fill(_hash_tid(1)), _leader_fill(_hash_tid(2))
    assert f1 is not None and f2 is not None
    assert f1.leader_fill_id != f2.leader_fill_id, (
        f1.leader_fill_id,
        f2.leader_fill_id,
    )


def test_item1_both_book_in_both_orders_and_across_restart():
    ids = [
        c.LeaderFillIngestor.stable_leader_fill_id(LEADER, _hash_tid(t)) for t in (1, 2)
    ]
    assert ids[0] != ids[1], ids
    for order in ((0, 1), (1, 0)):
        store = c.DedupeStore()
        for i in order:
            assert (
                store.accept_leader(ids[i]) is True
            ), f"order={order} id={ids[i]} was not accepted"
            store.confirm_leader(ids[i])

    # Restart: only the first id is persisted; the second execution must still be accepted.
    store = c.DedupeStore()
    store.accept_leader(ids[0])
    store.confirm_leader(ids[0])
    restarted = c.DedupeStore(state=store.export())
    assert restarted.accept_leader(ids[0]) is False
    assert restarted.accept_leader(ids[1]) is True


# ---- Item 5: a partial entry/add leaves its residual represented --------------------------------------
def _gateway(ledger_path):
    gw = c.SenderGateway(
        c.ConfigManager(), c.AuditLogWriter(), c.ManualLedger(path=ledger_path)
    )
    gw._resolve_coin = lambda coin: dict(RESOLVED_BTC)
    gw._get_exchange_client = lambda *a, **k: object()
    gw._exchange_client_has_symbol = lambda *a, **k: True
    gw._validate_final_wire_order = lambda *a, **k: (True, {})
    gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
    gw._exchange_client_for_coin = lambda coin: (object(), "BTC")
    gw._pre_send_ownership_gate = lambda intent: (True, {})
    gw._fresh_exchange_net = lambda coin: 0.0
    gw._begin_pending_send = lambda *a, **k: None
    gw.cfg.marketable_bps = lambda: 20.0
    return gw


def _entry_intent(size):
    fill = c.LeaderFill(
        "fill-1", LEADER, "BTC", "BUY", 100.0, size, c.utc_now_ms(), "TEST"
    )
    return c.Intent(
        "intent-1",
        fill,
        "BUY",
        size,
        size * 100.0,
        "LIVE",
        "fixed",
        "ENTRY_ALLOWED",
        "ENTRY",
        "w|BTC",
        "",
        "LONG",
        0.0,
        0.0,
        False,
        False,
        c.utc_now_ms(),
        "test",
    )


def test_item5_partial_entry_residual_is_represented(monkeypatch):
    gw = _gateway(TMP / "ledger_item5.json")
    calls = []

    def place(exchange, sdk_coin, is_buy, size, px, tif, reduce_only, *a, **k):
        calls.append({"size": size, "px": px, "tif": tif, "reduce_only": reduce_only})
        if len(calls) == 1:
            return {
                "status": "ok",
                "response": {
                    "data": {"statuses": [{"filled": {"oid": "o1", "totalSz": "4"}}]}
                },
            }
        return {
            "status": "ok",
            "response": {"data": {"statuses": [{"resting": {"oid": "rest-6"}}]}},
        }

    gw._place_order = place
    monkeypatch.setattr(c, "follower_mid", lambda coin: 100.0)
    monkeypatch.setattr(c, "leader_mid", lambda coin, use_cached=False: 100.0)

    ok, status, result = gw._send_real(_entry_intent(10.0))
    assert ok is True and status == "ORDER_FILLED", (ok, status, result)

    owed = gw.owed.get(LEADER, "BTC")
    owed_size = float((owed or {}).get("owed") or 0.0)
    resting = [
        r
        for r in gw.resting_entries()
        if r.get("coin") == "BTC" and r.get("side") == "BUY"
    ]
    resting_size = sum(float(r.get("size") or 0.0) for r in resting)

    represented = owed_size + resting_size
    assert abs(4.0 + represented - 10.0) <= 1e-9, {
        "filled": 4.0,
        "owed": owed_size,
        "resting": resting_size,
        "calls": calls,
    }


# ---- Item 7: failed writes never leave RAM ahead of disk ----------------------------------------------
def _disk_full(path, data):
    raise OSError(28, "No space left on device")


def test_item7_reserve_close_disk_full_leaves_ram_equal_disk(tmp_path, monkeypatch):
    ledger = c.ManualLedger(path=tmp_path / "ledger.json")
    real_write = c.atomic_write_json
    monkeypatch.setattr(c, "atomic_write_json", _disk_full)
    failed = False
    try:
        ledger.reserve_close("w|BTC", "i1", 1.0, 5.0)
    except OSError:
        failed = True
    assert failed, "a failed reservation write must surface, not be swallowed"
    assert (
        "i1" not in ledger._close_reserved()
    ), "RAM holds a reservation the disk refused"
    assert not ledger._reserve_path.exists() or "i1" not in (
        c.load_json(ledger._reserve_path, {}) or {}
    ), "disk somehow holds the refused reservation"

    monkeypatch.setattr(c, "atomic_write_json", real_write)
    assert ledger.reserve_close("w|BTC", "i1", 1.0, 5.0) == 1.0
    assert ledger._close_reserved()["i1"]["size"] == 1.0


def _entry_copy_intent():
    fill = c.LeaderFill("f1", LEADER, "BTC", "BUY", 100.0, 1.0, 1, "TEST")
    return c.Intent(
        "i1",
        fill,
        "BUY",
        1.0,
        100.0,
        "LIVE",
        "fixed",
        "ENTRY_ALLOWED",
        "ENTRY",
        "s1",
        "",
        "LONG",
        0.0,
        0.0,
        False,
        False,
        1,
        "test",
    )


def test_item7_apply_copy_fill_disk_full_then_books_once(tmp_path, monkeypatch):
    ledger = c.ManualLedger(path=tmp_path / "ledger.json")
    intent = _entry_copy_intent()
    copy_fill = {"copy_fill_id": "c1", "side": "BUY", "size": 1.0, "price": 100.0}
    real_write = c.atomic_write_json
    monkeypatch.setattr(c, "atomic_write_json", _disk_full)
    failed = False
    try:
        ledger.apply_copy_fill(intent, copy_fill)
    except OSError:
        failed = True
    assert failed, "a failed booking write must surface, not be swallowed"
    assert (
        ledger.wallet_coin_position(LEADER, "BTC") == 0.0
    ), "RAM booked a fill the disk refused"
    assert (
        ledger.has_applied_copy_fill("c1") is False
    ), "a refused fill is reported as applied"

    monkeypatch.setattr(c, "atomic_write_json", real_write)
    ledger.apply_copy_fill(intent, copy_fill)
    assert ledger.wallet_coin_position(LEADER, "BTC") == 1.0
    sleeve = ledger.sleeve(LEADER, "BTC")
    assert (sleeve.get("applied_copy_fill_ids") or []).count("c1") == 1
