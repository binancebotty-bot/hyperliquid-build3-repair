"""An EXIT without a wallet ownership record is blocked and audited."""
from __future__ import annotations

from types import SimpleNamespace


def test_close_without_ownership_record_sends_nothing_and_alerts(tmp_path, monkeypatch):
    monkeypatch.setenv("HL_LIVE_AUDIT_DIR", str(tmp_path))
    monkeypatch.setenv("HL_LEADER_NETWORK", "testnet")
    monkeypatch.setenv("HL_FOLLOWER_NETWORK", "testnet")
    monkeypatch.setenv("HL_LIVE_ENV_FILE", str(tmp_path / "not-loaded"))
    monkeypatch.setenv("HL_LIVE_SCOPE_SWEEP_THREAD", "0")
    monkeypatch.setenv("HL_LIVE_MOCK_SEND", "1")
    monkeypatch.delenv("HL_LIVE_HL_PRIVATE_KEY", raising=False)

    import HL_Live_Copy_Service_Core as core

    wallet = "0x" + "a" * 40
    fill = core.LeaderFill(
        "c11-no-owner-close", wallet, "BTC", "SELL", 100.0, 1.0,
        core.utc_now_ms(), "TEST", 0, {"dir": "Close Long"},
    )
    intent = core.Intent(
        "c11-no-owner-intent", fill, "SELL", 1.0, 100.0, "ON", "fixed",
        "EXIT_ALLOWED", "EXIT", f"sleeve:{wallet}:BTC", "missing-position",
        "LONG", 1.0, 0.0, True, True, core.utc_now_ms(), "lifecycle=EXIT",
    )

    send_attempts = []
    reconciliations = []
    sender = object.__new__(core.SenderGateway)
    sender.cfg = SimpleNamespace(master_switch_now=lambda: True, send_mode_now=lambda: "ON")
    sender.ledger = SimpleNamespace(coin_net=lambda _coin: 0.0)
    sender.audit = SimpleNamespace(
        append_reconciliation=lambda *args, **kwargs: reconciliations.append((args, kwargs)),
    )
    sender.sender_key_invalid = ""
    sender._audit_proof_block_reason = lambda: ""
    sender._persisted_exchange_positions = lambda: ({}, "")
    sender._manual_sleeves_for_coin = lambda _coin: []
    sender._base_timing = lambda _intent: {}
    sender._reduce_only_for_intent = lambda _intent: False
    sender._append_mock_attempt = lambda *_args, **_kwargs: send_attempts.append("send")

    result = sender.send_if_allowed(intent)

    assert result[0] is False, f"close was not blocked: {result!r}"
    assert send_attempts == [], f"close send was attempted: {send_attempts!r}"
    assert len(reconciliations) == 1, f"missing ownership alert: {reconciliations!r}"
    args, details = reconciliations[0]
    assert args[:2] == ("OWNERSHIP_GATE", "OWNERSHIP_GATE_NO_MATCHING_WALLET_SLEEVE")
    assert details["action"] == "NO_SEND_NO_WALLET_OWNED_POSITION"
    assert details["engine_can_send"] is False
