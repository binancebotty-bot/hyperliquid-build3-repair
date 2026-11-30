from __future__ import annotations

import os
import sys
from pathlib import Path


def test_refused_close_rests_at_leader_price_and_stays_red_until_flat(tmp_path: Path) -> None:
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    os.environ.update({
        "HL_LIVE_AUDIT_DIR": str(tmp_path),
        "HL_LIVE_ENV_FILE": str(tmp_path / "no-env"),
        "HL_LEADER_NETWORK": "testnet",
        "HL_FOLLOWER_NETWORK": "testnet",
        "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
        "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
    })

    import HL_Live_Copy_Service_Core as c

    leader = "0x" + "a" * 40
    follower = "0x" + "c" * 40
    c.USER_WALLET = follower
    c.MIDS_FETCHER = lambda payload: [] if payload.get("type") == "perpDexs" else {"BTC": "100"}
    c.atomic_write_json(c.LIVE_CONFIG_FILE, {
        "auto_send_enabled": True,
        "global_controls": {"send_mode": "ON", "marketable_bps": 0},
        "wallets": {leader: {"enabled": True, "mode": "LIVE", "copy_mode": "fixed", "fixed_notional": 100}},
    })
    ledger = c.ManualLedger(path=tmp_path / "ledger.json")
    ledger.sleeve(leader, "BTC")["signed_size"] = 2.0
    ledger._recompute_net(ledger.data)
    fill = c.LeaderFill(
        "close-c05", leader, "BTC", "SELL", 100.0, 2.0, c.utc_now_ms(), "TEST", 0,
        {"dir": "Close Long", "startPosition": "2.0"},
    )
    intent = c.IntentBuilder(c.ConfigManager(), ledger).build(fill)
    assert intent.reduce_only_intended

    class FakeExchange:
        calls: list[tuple[str, float, float, bool]] = []

    exchange = FakeExchange()
    gateway = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), ledger)
    gateway.cfg.master_switch_now = lambda: True
    gateway._place_order = lambda _exchange, _coin, _buy, size, px, tif, reduce_only, *args, **kwargs: (
        exchange.calls.append((tif, px, size, reduce_only))
        or {"status": "ok", "response": {"type": "order", "data": {"statuses": [{"resting": {"oid": 4242}}]}}}
    )

    gateway._queue_exit_recovery_if_needed(
        exchange, "BTC", intent, fill.price, intent.copy_size,
        {"status": "ok"}, "Order could not immediately match",
    )

    assert exchange.calls == [("Gtc", fill.price, intent.copy_size, True)]
    assert ledger.sleeve(leader, "BTC")["signed_size"] == 2.0
    assert intent.sleeve_id in gateway._standing_closes

    matcher = c.CopyFillMatcher(ledger, c.AuditLogWriter())
    owned = matcher.match_and_apply({
        "coin": "BTC", "side": "A", "px": str(fill.price), "sz": str(intent.copy_size),
        "oid": 4242, "hash": "0xc05", "tid": 5, "time": c.utc_now_ms(), "dir": "Close Long",
    }, {})
    assert owned
    assert abs(ledger.sleeve(leader, "BTC")["signed_size"]) < 1e-9
