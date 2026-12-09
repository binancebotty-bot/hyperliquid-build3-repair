"""24h notional refreshes are limited to one per hour."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import HL_Live_Copy_Service_Core as core


def test_background_refresh_fetches_once_per_hour(monkeypatch):
    calls = []
    elapsed = 0.0

    def fetch():
        calls.append(1)
        return {"BTC": 123.0}

    class StopRefresh(Exception):
        pass

    def advance(seconds):
        nonlocal elapsed
        elapsed += seconds
        if elapsed < 3600:
            assert len(calls) == 1, "refreshed again before one hour elapsed"
        elif elapsed >= 7200:
            raise StopRefresh

    monkeypatch.setattr(core, "DAY_VOLUME_FETCHER", fetch)
    monkeypatch.setattr(core, "_DAY_NOTIONAL_CACHE", {"ms": 0, "vals": {}})
    monkeypatch.setattr(core.time, "sleep", advance)

    with pytest.raises(StopRefresh):
        core._day_notional_refresher()

    assert len(calls) == 2
    assert core._DAY_NOTIONAL_CACHE["vals"]["BTC"] == 123.0


def test_zero_liquidity_floor_skips_notional_fetch(monkeypatch):
    def fail_if_fetched():
        raise AssertionError("liquidity gate fetched notional while disabled")

    monkeypatch.setattr(core, "DAY_VOLUME_FETCHER", fail_if_fetched)
    engine = SimpleNamespace(global_controls={"min_24h_notional_usd": 0})

    assert core.ConfigManager.liquidity_block(engine, "BTC") == (True, "")
