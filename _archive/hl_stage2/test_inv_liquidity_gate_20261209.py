"""Testnet-only liquidity gate contracts; all reads are local stubs."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

CORE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(CORE_DIR))


@pytest.fixture
def core(monkeypatch, tmp_path):
    monkeypatch.setenv("HL_LEADER_NETWORK", "testnet")
    monkeypatch.setenv("HL_FOLLOWER_NETWORK", "testnet")
    monkeypatch.setenv("HL_LIVE_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("HL_LIVE_CONFIG_FILE", "C:/Users/wigmore/lanes/_scratch_cfg/live_config.json")
    monkeypatch.setenv("HL_LIVE_ENV_FILE", "C:/Users/wigmore/lanes/_scratch_cfg/nonexistent.env")
    monkeypatch.setenv("HL_LIVE_WS_ENABLED", "0")
    for name in list(os.environ):
        if "KEY" in name or "TOKEN" in name or "SECRET" in name or name.startswith("HL_TESTNET_"):
            monkeypatch.delenv(name, raising=False)
    import HL_Live_Copy_Service_Core as module
    return module


def _config(core, controls):
    config = core.ConfigManager.__new__(core.ConfigManager)
    config.config = {"global_controls": controls}
    return config


def test_mainnet_can_disable_liquidity_reads(core, monkeypatch):
    reads = []
    monkeypatch.setattr(core, "DAY_VOLUME_FETCHER", lambda: reads.append(1) or {"BTC": 1})
    monkeypatch.setattr(core, "FOLLOWER_NETWORK", "mainnet")
    assert _config(core, {"min_24h_notional_usd": 0}).liquidity_block("BTC") == (True, "")
    assert reads == []


def test_liquidity_floor_rejects_opens_and_adds_but_never_closes(core, monkeypatch):
    calls = []
    cfg = type("Config", (), {
        "wallet_enabled": lambda self, _wallet: True,
        "wallet_mode": lambda self, _wallet: "LIVE",
        "is_symbol_allowed": lambda self, _coin: (True, ""),
        "liquidity_block": lambda self, coin: calls.append(coin) or (False, "below floor"),
        "min_notional": lambda self: 0.0,
    })()
    engine = core.IntentBuilder(cfg, ledger=None)
    fill = type("Fill", (), {"coin": "BTC", "raw": {}})()

    for lifecycle in ("ENTRY", "ADD"):
        assert engine._decision("wallet", fill, lifecycle, 20_000, 1.0) == ("SYMBOL_UNAVAILABLE", "below floor")
    for lifecycle in ("REDUCE", "EXIT"):
        assert engine._decision("wallet", fill, lifecycle, 0.0, 1.0) == ("EXIT_ALLOWED", lifecycle)
    assert calls == ["BTC", "BTC"]


def test_volume_provider_is_not_read_again_within_hour(core, monkeypatch):
    """Cache reads across coins after the Core's hourly refresher fills the shared volume snapshot."""
    assert core.DAY_NOTIONAL_TTL_MS == 60 * 60 * 1000
    reads = []
    monkeypatch.setattr(core, "DAY_VOLUME_FETCHER", None)
    monkeypatch.setattr(core, "_fetch_day_notional_vals", lambda: reads.append(1) or {"BTC": 25_000, "ETH": 30_000})
    class AlreadyRunning:
        @staticmethod
        def is_alive():
            return True

    monkeypatch.setattr(core, "_DAY_NOTIONAL_THREAD", AlreadyRunning())
    core._DAY_NOTIONAL_CACHE.update(ms=0, vals={})
    core._refresh_day_notional_once()
    assert core.day_notional_usd("BTC") == 25_000
    assert core.day_notional_usd("BTC") == 25_000
    assert core.day_notional_usd("ETH") == 30_000
    assert reads == [1]
