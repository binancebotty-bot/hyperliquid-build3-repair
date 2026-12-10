"""Unreadable 24h volume must remain visible until that coin is readable again."""
from __future__ import annotations

import os
import sys
import time
import csv
import json
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.update({
    "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LIVE_WS_ENABLED": "0",
    "HL_LIVE_HL_PRIVATE_KEY": "0x" + "1" * 64,
    "HL_LEADER_NETWORK": "testnet",
    "HL_FOLLOWER_NETWORK": "testnet",
    # Harness (12-10): a fresh audit dir. Unset, the core stamps the repo's shared testnet audit folder at import, and a
    # network.json left there by another run (leader mainnet) refuses this start with NETWORK_STAMP_MISMATCH.
    "HL_LIVE_AUDIT_DIR": __import__("tempfile").mkdtemp(prefix="notional_audit_"),
})

import HL_Live_Copy_Service_Core as core  # noqa: E402
import HL_Copy_App_SSOT as app  # noqa: E402


def test_unreadable_open_add_is_named_in_integrity_and_banner(monkeypatch, tmp_path):
    audit_dir = tmp_path / "audit"
    append_dir = audit_dir / "append_only"
    append_dir.mkdir(parents=True)
    monkeypatch.setattr(core, "AUDIT_DIR", audit_dir)
    monkeypatch.setattr(core, "APPEND_ONLY_DIR", append_dir)
    monkeypatch.setattr(core, "ORDER_INTENTS_CSV", append_dir / "order_intents.csv")
    monkeypatch.setattr(core, "SEND_ATTEMPTS_CSV", append_dir / "send_attempts.csv")
    monkeypatch.setattr(core, "LIVE_FILLS_CSV", append_dir / "live_fills.csv")
    monkeypatch.setattr(core, "RECONCILIATION_CSV", append_dir / "reconciliation.csv")
    monkeypatch.setattr(core, "SERVICE_STATE_FILE", audit_dir / "live_service_state.json")
    monkeypatch.setattr(core, "LIVE_CONFIG_FILE", audit_dir / "live_config.json")
    monkeypatch.setattr(core, "MANUAL_LIVE_POSITIONS_FILE", audit_dir / "manual_live_positions.json")
    monkeypatch.setattr(core, "EXCHANGE_ACCOUNT_SNAPSHOT_FILE", audit_dir / "exchange_account_snapshot.json")
    monkeypatch.setattr(core, "ASSET_UNIVERSE_SNAPSHOT_FILE", audit_dir / "asset_universe_snapshot.json")
    monkeypatch.setattr(core, "LIVE_INTEGRITY_STATUS_FILE", audit_dir / "live_integrity_status.json")

    class Audit:
        def has_fill_row(self, _leader_fill_id):
            return False

        def append_reconciliation(self, *args, **kwargs):
            fields = {"created_at_ms": int(time.time() * 1000), "event": args[0], "status": args[1], **kwargs}
            with (append_dir / "reconciliation.csv").open("w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(fields))
                writer.writeheader()
                writer.writerow(fields)

    fake_engine = SimpleNamespace(audit=Audit())
    fill = SimpleNamespace(coin="BTC", side="buy", leader_wallet="0x" + "1" * 40, leader_fill_id="fill-1")
    intent = SimpleNamespace(decision="SYMBOL_UNAVAILABLE", reason="24H_NOTIONAL_UNREADABLE",
                             intent_id="intent-1", notes="lifecycle=ENTRY", copy_size=0)
    core._DAY_NOTIONAL_UNREADABLE_ALERTED.clear()
    # Ruling 10 Dec: an unreadable notional copies the leader's open or add with a CRITICAL alert. The alert
    # state is set by the liquidity check itself, which is the path a real open takes.
    cfg = core.ConfigManager.__new__(core.ConfigManager)
    cfg.config = {"global_controls": {"min_24h_notional_usd": 10000}}
    allowed, msg = cfg.liquidity_block("BTC")
    assert allowed is True and "24H_NOTIONAL_UNREADABLE" in msg, msg

    # The ordinary readable-but-below-floor case must not enter the unreadable alert state.
    reasons = core.build_live_integrity_status()["reasons"]
    assert any("24H_NOTIONAL_UNREADABLE" in r and "BTC" in r for r in reasons), reasons

    monkeypatch.setattr(app, "LIVE_COPY_SERVICE_STATE_FILE", tmp_path / "service.json")
    monkeypatch.setattr(app, "LIVE_COPY_INTEGRITY_STATUS_FILE", tmp_path / "integrity.json")
    app.LIVE_COPY_SERVICE_STATE_FILE.write_text("{}", encoding="utf-8")
    app.LIVE_COPY_INTEGRITY_STATUS_FILE.write_text(
        json.dumps({"status": "RED", "available": True, "reasons": reasons}),
        encoding="utf-8",
    )
    assert "24H_NOTIONAL_UNREADABLE" in app._engine_alert()
    assert "BTC" in app._engine_alert()

    monkeypatch.setattr(core, "DAY_VOLUME_FETCHER", lambda: {"BTC": 1})
    assert core.day_notional_usd("BTC") == 1
    assert "BTC" not in core._DAY_NOTIONAL_UNREADABLE_ALERTED
    assert not any("24H_NOTIONAL_UNREADABLE" in r for r in core.build_live_integrity_status()["reasons"])


def test_successful_background_refresh_clears_unreadable_latch_without_fill_lookup(monkeypatch):
    monkeypatch.setattr(core, "DAY_VOLUME_FETCHER", lambda: {"BTC": 123.0})
    core._DAY_NOTIONAL_UNREADABLE_ALERTED.add("BTC")
    try:
        core._refresh_day_notional_once()
        assert core._DAY_NOTIONAL_CACHE["vals"]["BTC"] == 123.0
        assert "BTC" not in core._DAY_NOTIONAL_UNREADABLE_ALERTED
    finally:
        core._DAY_NOTIONAL_UNREADABLE_ALERTED.discard("BTC")
