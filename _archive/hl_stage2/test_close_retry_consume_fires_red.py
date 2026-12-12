"""Cycle-level regression for consuming retries superseded by a later KPEPE close."""
import csv
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = tempfile.mkdtemp(prefix="close_retry_consume_")
os.environ.update({
    "HL_LIVE_AUDIT_DIR": TMP,
    "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LIVE_MOCK_SEND": "1",
    "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
})
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as engine

WALLET = "0xdbcb" + "1" * 36
COIN = "KPEPE"
BASE = int(datetime(2026, 12, 7, 6, 30, tzinfo=timezone.utc).timestamp() * 1000)
FILL_MS = int(datetime(2026, 12, 7, 9, 18, 21, tzinfo=timezone.utc).timestamp() * 1000)
INTENTS = [f"kpepe-retry-{i:02d}" for i in range(13)]


def write_csv(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def make_rows():
    retries = []
    for i, intent_id in enumerate(INTENTS):
        # Thirteen retry rows span the reported 06:30–08:55 UTC interval.
        stamp = BASE + int((2 * 60 * 60 + 25 * 60) * 1000 * i / 12)
        retries.append({
            "created_at": datetime.fromtimestamp(stamp / 1000, timezone.utc).isoformat(),
            "created_at_ms": stamp, "event": "SEND_TERMINAL",
            "status": "ENGINE_CLOSE_RETRY_REQUIRED", "leader_wallet": WALLET,
            "leader_fill_id": f"leader-fill-{i:02d}", "intent_id": intent_id,
            "coin": COIN, "action": "EXIT_RECOVERY_PENDING_SDK_RETRY",
            "reject_category": "SDK_UNAVAILABLE", "terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED",
            "engine_can_close": "True", "engine_can_send": "False",
            "notes": "lifecycle=EXIT; exchange_error=real sender unavailable; no exchange call",
        })
    fill = {
        "created_at": datetime.fromtimestamp(FILL_MS / 1000, timezone.utc).isoformat(),
        "created_at_ms": FILL_MS, "copy_fill_id": "copy-fill-66696528361",
        "intent_id": "later-filled-close", "leader_fill_id": "later-leader-close",
        "leader_wallet": WALLET, "sleeve_id": "", "position_id": "", "coin": COIN,
        # Actual exchange close order was filled (66696528361); the close leg is opposite-side.
        "side": "BUY", "fill_price": "0.000001", "fill_size": "1", "fill_notional": "0.000001",
        "source": "LIVE", "exchange_order_id": "66696528361", "ledger_action": "CLOSED",
        "wallet_position_before": "1", "wallet_position_after": "0.0", "coin_net_after": "0.0",
        "live_fill_written_ms": FILL_MS,
    }
    return retries, [fill]


class FakeOwed:
    def clear(self, *_args):
        pass

    def stuck(self, _now_ms):
        return []


def make_cycle():
    sender = object.__new__(engine.SenderGateway)
    sender.owed = FakeOwed()
    sender.ledger = SimpleNamespace(wallet_coin_position=lambda _wallet, _coin: 0.0,
                                    coin_net=lambda _coin: 0.0)
    sender._fresh_exchange_net = lambda _coin: 0.0
    sender.audit = engine.AuditLogWriter()
    sender.sender_key_invalid = ""
    for name in ("refresh_asset_universe", "prune_standing_closes", "escalate_stale_closes",
                 "guard_standing_closes", "kick_watched_books", "_owed_stuck_check"):
        setattr(sender, name, lambda: None)
    sender.resting_entries = lambda: []
    sender.take_withdrawn_late = lambda: []
    cfg = SimpleNamespace(
        stream_wallets=lambda: [], wallet_modes_counts=lambda: {}, wallet_mode_counts=lambda: {},
        master_real_orders_enabled=False, send_block_reason="", active_wallets=lambda: [],
        wallet_mode=lambda _wallet: "OFF", enabled_at_ms=lambda _wallet: 0, send_mode="OFF",
    )
    core = object.__new__(engine.LiveCopyCore)
    core.cfg = cfg
    core.wallets = []
    core.intent_builder = SimpleNamespace(cfg=cfg)
    core.sender = sender
    core.dedupe = engine.DedupeStore(state_dir=Path(TMP))
    core.hot_send_workers = 1
    core.copy_poll_interval_seconds = 0.0
    core.ws = SimpleNamespace(write_health=lambda: {}, drain=lambda: [])
    core.source_csv = ""
    core._daily_loss_block = lambda: ""
    core._scope_sweep_block = lambda: ""
    core._builder_dex_list_block = lambda: ""
    core._retry_close_recovery_rows = lambda: None
    core.hot_backlog = lambda: 0
    core._copy_thread = None
    core.state_writer = SimpleNamespace(
        active_exit_guard_state=lambda *_args: {}, write=lambda *_args: None,
        report_failure=lambda _exc: None,
    )
    return core


def run_cycle(core):
    original = engine.ConfigManager
    engine.ConfigManager = lambda: core.cfg
    try:
        return core.run_cycle(use_source_csv=False, poll_live=False, poll_copy=False, reconcile_exchange=False)
    finally:
        engine.ConfigManager = original


def run_check(name, assertion):
    global failed
    try:
        assertion()
        print(f"RESULT::{name}_PASS")
    except Exception as exc:
        failed += 1
        print(f"RESULT::{name}_FAIL: {type(exc).__name__}: {exc}")


def cycle_consumes_each_retry_once():
    retries, fills = make_rows()
    write_csv(engine.LIVE_FILLS_CSV, engine.LIVE_FILL_FIELDS, fills)
    legacy_fields = engine.RECONCILIATION_FIELDS
    historical_rows = [{
        "created_at": "2026-12-07T06:29:00+00:00", "event": "EXISTING_AUDIT_ROW",
        "status": "PRESERVE", "intent_id": "preexisting", "notes": "must stay byte-for-byte",
    }, *retries]
    write_csv(engine.RECONCILIATION_CSV, legacy_fields, historical_rows)
    prior_rows = engine.RECONCILIATION_CSV.read_bytes().splitlines(keepends=True)[1:]
    summary = run_cycle(make_cycle())
    assert summary.ok, f"periodic cycle failed: {summary}"
    consumers = [r for r in engine.read_csv_rows(engine.RECONCILIATION_CSV)
                 if r.get("action") == "CLOSE_RETRY_CONSUMED"]
    assert len(consumers) == len(INTENTS), f"expected {len(INTENTS)} consumers, got {len(consumers)}"
    consumed_ids = [r.get("notes", "").split(";", 1)[0].removeprefix("consumes_intent_id=") for r in consumers]
    assert set(consumed_ids) == set(INTENTS)
    assert len(set(consumed_ids)) == len(INTENTS), "retry consumed more than once"
    after_rows = engine.RECONCILIATION_CSV.read_bytes().splitlines(keepends=True)[1:1 + len(prior_rows)]
    assert after_rows == prior_rows, "schema extension edited an existing audit row"


failed = 0
run_check("KPEPE_CYCLE_CONSUMES_EACH_RETRY", cycle_consumes_each_retry_once)
print(f"TOTAL=1 FAILED={failed}")
sys.exit(1 if failed else 0)
