"""R15: Dust: no engine dust left when the asset goes flat on the exchange. (29 Oct 16:10Z: as long as when the asset goes flat on the exchange there is no dust leftover that is all that matters.)"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

FOLLOWER = "0x" + "c" * 40
LEADERS = ("0x" + "a" * 40, "0x" + "b" * 40)


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setenv("HL_LIVE_AUDIT_DIR", str(tmp_path))
    monkeypatch.setenv("HL_LEADER_NETWORK", "testnet")
    monkeypatch.setenv("HL_FOLLOWER_NETWORK", "testnet")
    monkeypatch.setenv("HL_LIVE_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setenv("HL_LIVE_SCOPE_SWEEP_THREAD", "0")
    import _test_isolation  # noqa: F401
    import _harness_dex_list  # noqa: F401
    import HL_Live_Copy_Service_Core as c

    ledger = c.ManualLedger(path=tmp_path / "ledger.json")
    ledger.sleeve(LEADERS[0], "BTC")["signed_size"] = 1.0
    ledger.sleeve(LEADERS[1], "BTC")["signed_size"] = 0.6
    ledger._recompute_net(ledger.data)
    return c, ledger


def _leader_fill(c, wallet, side, size, start, fill_id):
    direction = "Close Long" if side == "SELL" else "Close Short"
    return c.LeaderFill(fill_id, wallet, "BTC", side, 100.0, size, c.utc_now_ms(), "TEST", 0,
                        {"dir": direction, "startPosition": str(start)})


def _assert_each_sleeve_flat(ledger):
    for wallet in LEADERS:
        assert ledger.sleeve(wallet, "BTC")["signed_size"] == 0.0, f"residual in leader sleeve {wallet}"


def test_R15_flat_exchange_closes_each_leader_sleeve_per_leader(engine):
    c, ledger = engine
    builder = c.IntentBuilder(c.ConfigManager(), ledger)
    for index, (wallet, position) in enumerate(zip(LEADERS, (1.0, 0.6))):
        fill = _leader_fill(c, wallet, "SELL", position, position, f"flat-{index}")
        intent = builder.build(fill)
        assert intent.copy_size == position
        ledger.apply_copy_fill(intent, {"side": "SELL", "size": position, "price": 100.0,
                                        "copy_fill_id": f"exchange-flat-{index}"})
        assert ledger.sleeve(wallet, "BTC")["signed_size"] == 0.0
    assert ledger.coin_net("BTC") == 0.0

    # Mutation-style negative control: a phantom residual on one leader must trip the per-leader invariant.
    ledger.sleeve(LEADERS[1], "BTC")["signed_size"] = 1e-7
    with pytest.raises(AssertionError, match="residual in leader sleeve"):
        _assert_each_sleeve_flat(ledger)


def test_R15_partial_fill_sequence_leaves_no_per_leader_dust_when_exchange_flat(engine):
    c, ledger = engine
    builder = c.IntentBuilder(c.ConfigManager(), ledger)
    # Leader A's exchange close arrives in two fills. Leader B shares the same asset and closes independently.
    first = builder.build(_leader_fill(c, LEADERS[0], "SELL", 0.4, 1.0, "part-a1"))
    ledger.apply_copy_fill(first, {"side": "SELL", "size": 0.4, "price": 100.0, "copy_fill_id": "copy-a1"})
    assert ledger.sleeve(LEADERS[0], "BTC")["signed_size"] == pytest.approx(0.6)

    second = builder.build(_leader_fill(c, LEADERS[0], "SELL", 0.6, 0.6, "part-a2"))
    ledger.apply_copy_fill(second, {"side": "SELL", "size": 0.6, "price": 100.0, "copy_fill_id": "copy-a2"})
    close_b = builder.build(_leader_fill(c, LEADERS[1], "SELL", 0.6, 0.6, "flat-b"))
    ledger.apply_copy_fill(close_b, {"side": "SELL", "size": 0.6, "price": 100.0, "copy_fill_id": "copy-b"})

    _assert_each_sleeve_flat(ledger)
    assert ledger.coin_net("BTC") == 0.0
