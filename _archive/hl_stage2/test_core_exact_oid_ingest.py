from __future__ import annotations
import importlib, os, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

def setup(tmp_path):
    os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp_path), "HL_LIVE_ENV_FILE": str(tmp_path / "none.env"), "HL_LIVE_SCOPE_SWEEP_THREAD": "0"})
    if "HL_Live_Copy_Service_Core" in sys.modules:
        c = importlib.reload(sys.modules["HL_Live_Copy_Service_Core"])
    else:
        import HL_Live_Copy_Service_Core as c
    c.ensure_dirs()
    ledger = c.ManualLedger(path=tmp_path / "ledger.json")
    wallet = "0x" + "a" * 40
    ledger.sleeve(wallet, "BTC")["signed_size"] = 0.0
    ledger._recompute_net(ledger.data)
    ledger.save()
    audit = c.AuditLogWriter()
    matcher = c.CopyFillMatcher(ledger, audit)
    fill = c.LeaderFill("leader-fill", wallet, "BTC", "BUY", 100.0, 0.25, 1000, "test")
    intent = c.Intent("intent-1", fill, "BUY", 0.25, 25.0, "LIVE", "fixed", "ENTRY_ALLOWED", "ENTRY", c.ManualLedger.sleeve_id(wallet, "BTC"), "", "", 0.0, 0.0, False, False)
    return c, ledger, matcher, {intent.intent_id: intent}, intent, wallet

def test_unknown_oid_same_coin_side_time_does_not_book(tmp_path):
    c, ledger, matcher, intents, intent, wallet = setup(tmp_path)
    fill = {"oid": "999", "coin": "BTC", "side": "B", "time": 1000, "sz": "0.25", "px": "100", "hash": "unknown", "tid": 1}
    before = ledger.wallet_coin_position(wallet, "BTC")
    assert not matcher.match_and_apply(fill, intents)
    assert ledger.wallet_coin_position(wallet, "BTC") == before
    assert c.read_csv_rows(c.LIVE_FILLS_CSV) == []
    assert c.ManualLedger(path=tmp_path / "ledger.json").wallet_coin_position(wallet, "BTC") == before

def test_manual_unmatched_fill_is_reconciled_without_booking(tmp_path):
    c, ledger, matcher, intents, intent, wallet = setup(tmp_path)
    # This unmatched-fill path records reconciliation only; it cannot cancel orders.
    fill = {"oid": "manual-oid", "coin": "ETH", "side": "B", "time": 1000, "sz": "0.25", "px": "100", "hash": "manual", "tid": 2}
    before = ledger.wallet_coin_position(wallet, "ETH")
    assert not matcher.match_and_apply(fill, intents)
    assert ledger.wallet_coin_position(wallet, "ETH") == before
    assert c.read_csv_rows(c.LIVE_FILLS_CSV) == []
    assert c.read_csv_rows(c.RECONCILIATION_CSV)[-1]["status"] == "COPY_FILL_UNMATCHED"

def test_proven_oid_books_once_and_replay_does_not_double_book(tmp_path):
    c, ledger, matcher, intents, intent, wallet = setup(tmp_path)
    row={"intent_id": intent.intent_id, "leader_wallet": wallet, "coin":"BTC", "side":"BUY", "leader_fill_id":"leader-fill", "copy_size":"0.25", "copy_notional":"25", "limit_price":"100", "leader_fill_timestamp_ms":"1000", "status":"ORDER_FILLED"}
    matcher.sent_oid_index["123"] = row
    fill={"oid":"123", "coin":"BTC", "side":"B", "time":1000, "sz":"0.25", "px":"100", "hash":"proven", "tid":3}
    assert matcher.match_and_apply(fill, intents)
    after = ledger.wallet_coin_position(wallet, "BTC")
    assert after == 0.25
    persisted = c.ManualLedger(path=tmp_path / "ledger.json")
    assert persisted.wallet_coin_position(wallet, "BTC") == 0.25
    booked = c.read_csv_rows(c.LIVE_FILLS_CSV)
    assert len(booked) == 1
    assert booked[0]["copy_fill_id"] == matcher.copy_fill_id(fill)
    assert not matcher.match_and_apply(fill, intents)
    assert c.read_csv_rows(c.RECONCILIATION_CSV)[-1]["status"] == "COPY_FILL_DUPLICATE"
    assert ledger.wallet_coin_position(wallet, "BTC") == 0.25
    assert c.ManualLedger(path=tmp_path / "ledger.json").wallet_coin_position(wallet, "BTC") == 0.25
    assert len(c.read_csv_rows(c.LIVE_FILLS_CSV)) == 1
