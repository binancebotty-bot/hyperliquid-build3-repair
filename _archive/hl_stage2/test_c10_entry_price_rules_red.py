"""C10 regression coverage: entry sends require a fresh follower mid."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
_TMP = Path(tempfile.mkdtemp(prefix="c10_entry_price_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(_TMP / "audit"),
    "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LIVE_WS_ENABLED": "0",
    "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
    "HL_LIVE_PREWARM_SYMBOL_META": "0",
    "HL_LIVE_PREWARM_SDK_CLIENT": "0",
    "HL_LIVE_HOT_SEND_WORKERS": "1",
    "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
    "HL_LIVE_HL_PRIVATE_KEY": "0x" + "1" * 64,
    "HL_LEADER_NETWORK": "testnet",
    "HL_FOLLOWER_NETWORK": "testnet",
    # Keep follower_mid from refreshing the directly seeded cache during this test.
    "HL_LIVE_MIDS_CACHE_TTL_SEC": "60",
})
import HL_Live_Copy_Service_Core as c

LEADER = "0x" + "a" * 40
RESOLVED_BTC = {"ok": True, "sdk_coin": "BTC", "raw_coin": "BTC", "sz_decimals": 3,
                "price_max_decimals": 2, "perp_dexs": [""], "sdk_order_compatible": True,
                "min_order_value_usd": 0.0, "min_size": 0.001, "status": "OK"}

class FakeExchange:
    def __init__(self):
        self.calls = []
    def order(self, coin, is_buy, size, px, tif, reduce_only=False):
        self.calls.append(dict(coin=coin, is_buy=is_buy, size=size, px=px, tif=tif))
        return {"status": "ok", "response": {"data": {"statuses": [{"filled": {"oid": "entry-1"}}]}}}


def make_gateway():
    config_path = _TMP / "config.json"
    c.atomic_write_json(config_path, {
        "auto_send_enabled": True,
        "global_controls": {"send_mode": "ON", "min_notional": 1,
                            "max_order_notional_usd": 100000},
        "wallets": {LEADER: {"enabled": True, "mode": "ON", "copy_mode": "fixed",
                             "fixed_notional": 1000, "enabled_at_ms": c.utc_now_ms() - 10000}},
    })
    ledger = c.ManualLedger(path=_TMP / "ledger.json")
    gateway = c.SenderGateway(c.ConfigManager(config_path), c.AuditLogWriter(), ledger)
    exchange = FakeExchange()
    gateway._resolve_coin = lambda coin: dict(RESOLVED_BTC)
    gateway._get_exchange_client = lambda *a, **k: exchange
    gateway._exchange_client_has_symbol = lambda *a, **k: True
    gateway._pre_exchange_asset_safety = lambda *a, **k: (True, {})
    gateway._validate_final_wire_order = lambda *a, **k: (True, {})
    gateway._begin_pending_send = lambda *a, **k: None
    gateway._finish_pending_send = lambda *a, **k: None
    gateway._ensure_margin_mode = lambda *a, **k: None
    gateway._place_order = lambda exch, coin, side, size, px, tif, reduce_only, *a, **k: (
        exchange.calls.append(dict(coin=coin, is_buy=side, size=size, px=px, tif=tif)) or
        {"status": "ok", "response": {"data": {"statuses": [{"filled": {"oid": "entry-1"}}]}}})
    return gateway, exchange


def make_intent():
    fill = c.LeaderFill("f-c10", LEADER, "BTC", "BUY", 100.0, 1.0,
                        c.utc_now_ms(), "TEST")
    return c.Intent("i-c10", fill, "BUY", 1.0, 100.0, "LIVE", "fixed",
                    "ENTRY_ALLOWED", "ENTRY", "s-c10", "", "LONG", 0.0, 1.0,
                    False, False, c.utc_now_ms(), "lifecycle=ENTRY;")


def seed_mid(timestamp_ms):
    # Directly seed the module cache; do not call follower_mid() to populate it.
    c._FOLLOWER_MIDS.update({"px": {"BTC": 100.0}, "ms": timestamp_ms,
                             "scope": c.follower_dex_scope()})


def test_stale_follower_mid_over_five_seconds_refuses_order():
    gateway, exchange = make_gateway()
    seed_mid(c.utc_now_ms() - 7000)
    ok, status, result = gateway._send_real(make_intent())
    assert not exchange.calls, exchange.calls
    assert not ok and status == "SEND_NOT_ATTEMPTED_FOLLOWER_PRICE_UNAVAILABLE", (status, result)
    assert result.get("status") == "FOLLOWER_PRICE_UNAVAILABLE", result


def test_fresh_follower_mid_places_order():
    gateway, exchange = make_gateway()
    seed_mid(c.utc_now_ms())
    ok, status, result = gateway._send_real(make_intent())
    assert exchange.calls, (status, result)
    assert ok, (status, result)


def test_unset_slippage_uses_twenty_marketable_bps():
    manager = c.ConfigManager(_TMP / "unset_slippage.json")
    assert "marketable_bps" not in manager.global_controls
    assert "marketable_slippage_pct" not in manager.global_controls
    assert manager.marketable_bps() == 20.0
