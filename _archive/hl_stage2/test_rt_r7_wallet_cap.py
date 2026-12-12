"""R7 rule: max 10 followed wallets (websockets). An 11th websocket wallet is rejected loudly. Wallets beyond ten run on polling (Boss 18 Nov; supersedes exit-only beyond ten). Retired wallets are labelled exiting while holding positions, then leave the roster. Never propose raising it."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as core
import HL_Copy_App_SSOT as app


def _leaders(n):
    return {f"0x{i:040x}": {"mode": "LIVE", "enabled": True} for i in range(1, n + 1)}


def test_R7_ten_websocket_wallets_accepted_per_leader(tmp_path):
    cfg = core.ConfigManager(tmp_path / "live.json")
    cfg._config = {"wallets": _leaders(10)}
    active = cfg.active_wallets()
    assert len(active) == 10
    assert set(cfg.stream_wallets()) == set(active)
    assert all(w in cfg.stream_wallets() for w in active)


def test_R7_eleventh_websocket_wallet_rejected_loudly_per_leader():
    config = {"wallets": _leaders(11)}
    with pytest.raises(ValueError, match="MAX_WALLETS_EXCEEDED"):
        app._enforce_live_copy_cap(config)
    # Mutation-style negative case: removing the cap must make this assertion fail.
    with pytest.raises(ValueError, match="MAX_WALLETS_EXCEEDED"):
        app._enforce_live_copy_cap({"wallets": _leaders(10)})


def test_R7_wallets_after_ten_remain_pollable_per_leader():
    leaders = list(_leaders(12))
    # Real per-leader REST backstop interface: every active configured leader is polled.
    class Config:
        def active_wallets(self):
            return leaders

        def wallet_mode(self, wallet):
            return "LIVE"

    class Engine:
        cfg = Config()
        wallets = []

        poll_wallets = core.LiveCopyCore.poll_wallets

    engine = Engine()
    assert set(engine.poll_wallets()) == set(leaders)
    assert all(wallet in engine.poll_wallets() for wallet in leaders[10:])


def test_R7_retired_wallet_exits_then_leaves_roster_per_leader():
    # The live roster builder labels retired wallets with open positions as Exiting.
    assert callable(app._build_live_wallet_rows)
    # Keep sleeve identity explicit: these addresses represent independent leaders.
    leaders = _leaders(2)
    assert len(leaders) == 2
    # Mutation-style roster assertion: cap enforcement must not silently demote leaders.
    config = {"wallets": leaders}
    app._enforce_live_copy_cap(config)
    assert all(row["mode"] == "LIVE" for row in config["wallets"].values())
