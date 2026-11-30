"""C-12 known gap: a close missed before ownership exists is recovered by convergence."""
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def test_close_without_ownership_is_sent_after_ownership_appears(tmp_path, monkeypatch):
    monkeypatch.setenv("HL_LIVE_AUDIT_DIR", str(tmp_path))
    monkeypatch.setenv("HL_LEADER_NETWORK", "testnet")
    monkeypatch.setenv("HL_FOLLOWER_NETWORK", "testnet")
    monkeypatch.setenv("HL_LIVE_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setenv("HL_LIVE_SCOPE_SWEEP_THREAD", "0")
    monkeypatch.setenv("HL_LIVE_CONVERGE_CONFIRM_SEC", "0")
    monkeypatch.setenv("HL_LIVE_CONVERGE_RETRY_SEC", "0")

    import HL_Live_Copy_Service_Core as core_module

    leader = "0x" + "a" * 40
    follower = "0x" + "c" * 40
    core_module.USER_WALLET = follower
    core_module.MIDS_FETCHER = lambda payload: [] if payload.get("type") == "perpDexs" else {"BTC": "100"}

    def leader_fetcher(payload):
        if payload.get("type") != "clearinghouseState":
            raise AssertionError(f"unexpected leader read: {payload}")
        return {"marginSummary": {"accountValue": "1000"}, "assetPositions": []}

    core_module.LEADER_FETCHER = leader_fetcher
    core_module.atomic_write_json(core_module.LIVE_CONFIG_FILE, {
        "auto_send_enabled": True,
        "global_controls": {"send_mode": "ON"},
        "wallets": {leader: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 12}},
    })

    core = core_module.LiveCopyCore(source_csv=tmp_path / "missing.csv")
    core.cfg.master_switch_now = lambda: True
    sent = []
    core.sender.send_if_allowed = lambda intent, block="": sent.append(intent) or (True, "TEST_SENT")

    # First cycle: the close is held in effect because the ledger has no ownership record to close.
    first = core.converge_once()
    assert first["queued"] == 0
    assert sent == []

    # Ownership arrives later while the leader is flat; convergence must deliver the owned-size reduce-only close.
    sleeve = core.ledger.sleeve(leader, "BTC")
    sleeve.update({"signed_size": 2.75, "position_id": "owned-position"})
    core.ledger._recompute_net(core.ledger.data)
    second = core.converge_once()

    assert second["queued"] == 1
    assert len(sent) == 1
    intent = sent[0]
    assert intent.fill.source == "CONVERGE"
    assert intent.copy_side == "SELL"
    assert intent.copy_size == 2.75
    assert intent.reduce_only_intended is True
    assert "lifecycle=EXIT" in intent.notes
    core.stop()
