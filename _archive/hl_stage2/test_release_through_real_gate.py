"""The release sweep runs through send_if_allowed and the real pre-order gate.

The fixture supplies local account/exchange SDK doubles and replaces only the physical
order call with a recorder. It proves dispatch and fill accounting through the final gate;
it does not exercise real SDK credentials, networking, or an exchange.
"""
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
tmp = Path(tempfile.mkdtemp(prefix="release_gate_"))
_test_env = {
    "HL_LIVE_AUDIT_DIR": str(tmp),
    "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LEADER_NETWORK": "testnet",
    "HL_FOLLOWER_NETWORK": "testnet",
}
_old_env = {key: os.environ.get(key) for key in _test_env}
os.environ.update(_test_env)
import sys as _iso_sys, os as _iso_os
_iso_sys.path.insert(0, _iso_os.path.dirname(_iso_os.path.abspath(__file__)))
import _test_isolation  # noqa: F401  (test data and network isolation)
import HL_Live_Copy_Service_Core as c  # noqa: E402
for _key, _value in _old_env.items():
    if _value is None:
        os.environ.pop(_key, None)
    else:
        os.environ[_key] = _value

LEADER = "0x06ee56c1682ee8a6b504a0ebef23ec27766449e0"
NET = {"ARB": -118.6, "ADA": -98.0, "ONDO": -53.0, "POL": -196.0}
MIDS = {"ARB": 0.10628, "ADA": 0.12958, "ONDO": 0.22688, "POL": 0.060888}
ROWS = [("ARB", 83.82043065, 1796721372492), ("ADA", 42.46521932, 1796724151142),
        ("ONDO", 17.80152672, 1796724165985), ("POL", 76.4958124, 1796724177424)]
NOW = 1796800000000
MARKER = c.PENDING_CLOSE_FILE.with_name("pending_close_released.json")


class SDKAccount:
    @staticmethod
    def from_key(private_key):
        return object()


class SDKExchange:
    def __init__(self, account, **kwargs):
        self.session = None
        self.info = None


class RecordingExchange:
    def __init__(self):
        self.orders = []

    def __call__(self, exchange, coin, is_buy, size, price, tif, reduce_only, *args, **kwargs):
        self.orders.append({"coin": coin, "is_buy": is_buy, "size": size, "price": price,
                            "tif": tif, "reduce_only": reduce_only})
        return {"status": "ok", "response": {"data": {"statuses": [{"filled": {
            "oid": f"mock-{len(self.orders)}", "totalSz": str(size), "avgPx": str(price)}}]}}}


def make_world():
    if MARKER.exists():
        MARKER.unlink()
    c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"},
                                             "wallets": {LEADER: {"enabled": True, "mode": "ON"}}})
    ledger = c.ManualLedger(path=tmp / "led_gate.json")
    gateway = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), ledger)
    ledger.coin_net = lambda coin: NET.get(coin, 0.0)
    ledger.sleeve = lambda wallet, coin: {"signed_size": NET.get(coin, 0.0)}
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE,
                        {"positions_by_coin": {coin: {"signed_size": value} for coin, value in NET.items()}})
    gateway.pending_close.clear_all()
    for coin, amount, timestamp in ROWS:
        gateway.pending_close.add(LEADER, coin, "BUY", amount, timestamp)
    gateway._manual_sleeves_for_coin = lambda coin: [(LEADER, {"signed_size": NET.get(coin, 0.0)})]
    # Ownership is fill-proven from durable copy-account fills (strict rule). The fixture records the leader-side shorts
    # as copied fills, so the owned size covers each release. Without them ownership is unknown and the close stays parked.
    import csv as _csv
    c.LIVE_FILLS_CSV.parent.mkdir(parents=True, exist_ok=True)
    with open(c.LIVE_FILLS_CSV, "w", newline="", encoding="utf-8") as fh:
        writer = _csv.DictWriter(fh, fieldnames=c.LIVE_FILL_FIELDS)
        writer.writeheader()
        for coin, value in NET.items():
            writer.writerow({"leader_wallet": LEADER, "coin": coin, "side": "SELL", "fill_size": abs(value),
                             "source": "TEST_FIXTURE"})
    c.atomic_write_json(c.ASSET_UNIVERSE_SNAPSHOT_FILE, {"symbols": {
        coin: {"canonical_coin": coin, "sdk_coin": coin, "szDecimals": 4, "price_max_decimals": 5,
              "tradable_by_sender": True} for coin in NET}})
    gateway._asset_snapshot_loaded = False
    gateway._load_asset_universe_snapshot()
    gateway._ensure_margin_mode = lambda *args, **kwargs: None
    gateway.sender_key_invalid = False
    gateway.cfg.send_mode_now = lambda: "ON"
    gateway.cfg.master_switch_now = lambda: True
    return gateway


def mid(coin):
    return MIDS.get(coin, 0.0)


def test_release_through_real_gate(monkeypatch):
    monkeypatch.setenv("HL_LIVE_HL_PRIVATE_KEY", "mock-sender-configured")
    monkeypatch.setattr(c, "HLAccount", SDKAccount)
    monkeypatch.setattr(c, "HLExchange", SDKExchange)
    monkeypatch.setattr(c, "follower_mid", mid)
    gateway = make_world()
    exchange = RecordingExchange()
    gateway._place_order = exchange

    result = gateway.release_parked_min_notional_closes(mid_fn=mid, now_ms=NOW)

    assert len(exchange.orders) == 4, result
    assert all(order["is_buy"] for order in exchange.orders)
    assert all(order["reduce_only"] is False for order in exchange.orders)
    assert all(order["size"] >= ROWS[index][1] - 1e-9 for index, order in enumerate(exchange.orders))
    assert all(order["size"] <= abs(NET[order["coin"].replace("XYZ:", "")]) + 1e-6
               if order["coin"].replace("XYZ:", "") in NET else True for order in exchange.orders)
    assert all(abs(gateway.pending_close.balance(LEADER, coin)) < 1e-12 for coin in NET)
    marker = c.load_json(MARKER, {})
    assert isinstance(marker, dict) and len(marker) == 4

    second_exchange = RecordingExchange()
    gateway._place_order = second_exchange
    gateway.release_parked_min_notional_closes(mid_fn=mid, now_ms=NOW + 1000)
    assert len(second_exchange.orders) == 0
