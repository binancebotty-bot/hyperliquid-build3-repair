from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from HL_Live_Copy_Service_Core import ConfigManager, MAX_WALLETS, WSManager, LeaderFillIngestor, LiveCopyCore


def test_ws_manager_caps_subscriptions_at_ten_without_mutating_config():
    original = {f"0x{i:040x}": {"enabled": True, "mode": "LIVE"} for i in range(11)}
    before = {k: dict(v) for k, v in original.items()}
    manager = WSManager(list(original), LeaderFillIngestor())
    assert MAX_WALLETS == 10
    assert len(manager.wallets_now()) == 10
    assert original == before


def test_excess_active_wallets_are_included_in_poll_backstop(monkeypatch):
    wallets = [f"0x{i:040x}" for i in range(11)]
    core = LiveCopyCore.__new__(LiveCopyCore)
    class Config:
        def active_wallets(self): return wallets
        def wallet_mode(self, wallet): return "LIVE"
    core.cfg = Config()
    monkeypatch.setenv("HL_LIVE_POLL_ALL_ACTIVE", "1")
    assert core.poll_wallets() == wallets


@pytest.mark.xfail(strict=True, reason="Missing retired-wallet EXITING label; add in HL_Live_Copy_Service_Core.py near LiveCopyCore.stream_wallets (3349-3361) / UI wallet status derivation.")
def test_retired_wallets_are_labelled_exiting():
    pytest.fail("No retired-wallet exiting label exists in engine or service")
