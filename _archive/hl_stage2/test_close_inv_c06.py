from __future__ import annotations

import os
from pathlib import Path


def test_flat_leader_open_follower_queues_owned_close(monkeypatch, tmp_path):
    here = Path(__file__).resolve().parent
    monkeypatch.syspath_prepend(str(here))
    monkeypatch.setenv("HL_LIVE_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("HL_LIVE_ENV_FILE", str(tmp_path / "none.env"))
    monkeypatch.setenv("HL_LEADER_NETWORK", "testnet")
    monkeypatch.setenv("HL_FOLLOWER_NETWORK", "testnet")
    monkeypatch.setenv("HL_LIVE_AUTO_SEND_ENABLED", "0")
    monkeypatch.setenv("HL_LIVE_DISABLE_NETWORK_REFRESH", "1")
    monkeypatch.setenv("HL_LIVE_PREWARM_SYMBOL_META", "0")
    monkeypatch.setenv("HL_LIVE_CONVERGE_CONFIRM_SEC", "0")
    monkeypatch.setenv("HL_LIVE_CONVERGE_RETRY_SEC", "0")

    import HL_Live_Copy_Service_Core as core_module

    wallet = "0x" + "a" * 40
    monkeypatch.setattr(core_module, "LEADER_FETCHER", lambda payload: {
        "marginSummary": {"accountValue": "1000"}, "assetPositions": []
    })
    monkeypatch.setattr(core_module, "follower_mid", lambda _coin: 100.0)

    core = core_module.LiveCopyCore(source_csv=tmp_path / "none.csv")
    try:
        core.cfg.master_switch_now = lambda: True
        core.sender.sender_key_invalid = False
        owned_size = 1.25
        sleeve = core.ledger.sleeve(wallet, "BTC")
        sleeve["signed_size"] = owned_size
        sleeve["position_id"] = "owned-btc-long"
        core.ledger._recompute_net(core.ledger.data)
        core.async_dispatch = True
        queued = []
        core._dispatch_fill = lambda fill: queued.append(fill) or True

        result = core.converge_once()

        assert result["queued"] == 1
        assert len(queued) == 1
        close = queued[0]
        assert close.leader_wallet == wallet
        assert close.coin == "BTC"
        assert close.side == "SELL"
        assert close.size == owned_size
        assert close.raw["position_id"] == "owned-btc-long"
        assert close.raw["sleeve_size"] == owned_size
    finally:
        core.stop()
