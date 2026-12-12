"""Regression checks for periodic owed-sweep wiring."""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = tempfile.mkdtemp(prefix="owed_sweep_wiring_")
os.environ.update({
    "HL_LIVE_AUDIT_DIR": TMP,
    "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LIVE_MOCK_SEND": "1",
    "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
})
sys.path.insert(0, str(HERE))
# Positive "no fills recorded" marker: a missing fills file is UNKNOWN ownership (owed kept), so tests that expect a
# confirmed-zero ownership write an explicit header-only live_fills.csv into the audit dir first.
_fills_dir = os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "append_only")
os.makedirs(_fills_dir, exist_ok=True)
with open(os.path.join(_fills_dir, "live_fills.csv"), "w", encoding="utf-8") as _fh:
    _fh.write("leader_wallet,coin,side,fill_size,source\n")
import HL_Live_Copy_Service_Core as engine

WALLET = "0x8067cd23db56738d1c08fc6225846d2fd4b05261"
COIN = "BTC"
KEY = f"{WALLET}|{COIN}"
INTENT_ID = "d46f4dd784296f4d3c760d1a2a09dc2c"


class FakeOwed:
    def __init__(self):
        self._data = {KEY: {"held": True, "side": "SELL", "owed": 0.00154,
                            "created_ms": engine.utc_now_ms(), "intent_ids": [INTENT_ID]}}

    def clear(self, wallet, coin):
        self._data.pop(f"{wallet}|{coin}", None)

    def stuck(self, _now_ms):
        return []


class FakeAudit:
    def __init__(self):
        self.rows = []
        self.send_attempts = []

    def append_reconciliation(self, *args, **kwargs):
        self.rows.append((args, kwargs))


def make_cycle(exchange_net=0.00544, ledger_net=0.00544):
    ledger = SimpleNamespace(
        wallet_coin_position=lambda _wallet, _coin: 0.0,
        coin_net=lambda _coin: ledger_net,
    )
    sender = object.__new__(engine.SenderGateway)
    sender.owed = FakeOwed()
    sender.ledger = ledger
    sender._fresh_exchange_net = lambda _coin: exchange_net
    sender.audit = FakeAudit()
    sender.sender_key_invalid = ""
    for name in ("refresh_asset_universe", "prune_standing_closes", "escalate_stale_closes",
                 "guard_standing_closes", "kick_watched_books"):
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
    return core, sender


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


def matching_flat_sleeve_is_cleared_by_cycle():
    # Clear only when the coin is flat on the exchange (per-leader rule; decision 20261211 13:37Z). A matching non-zero
    # coin net is NOT proof and is covered by mismatched_net_keeps_record_once below.
    core, sender = make_cycle(exchange_net=0.0, ledger_net=0.0)
    summary = run_cycle(core)
    assert summary.ok, f"periodic cycle failed: {summary}"
    assert KEY not in sender.owed._data, "held flat record remains after periodic cycle"
    rows = [(args, kw) for args, kw in sender.audit.rows
            if args and args[0] == "OWED_HELD_CLEARED_SLEEVE_FLAT"]
    assert len(rows) == 1, f"expected one clear row, got {len(rows)}"
    assert sender.audit.send_attempts == [], "periodic cycle attempted a send"


def mismatched_net_keeps_record_once():
    core, sender = make_cycle(exchange_net=0.00544, ledger_net=0.004)
    summary = run_cycle(core)
    assert summary.ok, f"periodic cycle failed: {summary}"
    assert KEY in sender.owed._data, "held record cleared despite exchange/ledger mismatch"
    rows = [(args, kw) for args, kw in sender.audit.rows if args and args[0] == "OWED_HELD_MISMATCH"]
    assert len(rows) == 1, f"expected one mismatch row, got {len(rows)}"
    assert sender.audit.send_attempts == [], "periodic cycle attempted a send"


def matching_nonzero_net_keeps_record():
    # Coin nets equal but the exchange still holds a position: keep and alert, never clear on coin net alone.
    core, sender = make_cycle(exchange_net=0.00544, ledger_net=0.00544)
    summary = run_cycle(core)
    assert summary.ok, f"periodic cycle failed: {summary}"
    assert KEY in sender.owed._data, "held record cleared on matching coin nets while the exchange holds a position"
    assert not any(args and args[0] == "OWED_HELD_CLEARED_SLEEVE_FLAT" for args, _ in sender.audit.rows), "coin-net-only clear row"
    assert sender.audit.send_attempts == [], "periodic cycle attempted a send"


def sweep_exception_does_not_stop_cycle():
    core, sender = make_cycle()
    logged = []
    original = engine.log_error
    engine.log_error = lambda context, exc: logged.append((context, str(exc)))
    sender._owed_stuck_check = lambda: (_ for _ in ()).throw(RuntimeError("sweep exploded"))
    try:
        summary = run_cycle(core)
    finally:
        engine.log_error = original
    assert summary.ok, f"periodic cycle did not return normally: {summary}"
    assert any(context == "owed_sweep_cycle" and "sweep exploded" in message
               for context, message in logged), f"cycle sweep error was not logged: {logged}"


failed = 0
run_check("CYCLE_MATCHING_FLAT_CLEARED_NO_SEND", matching_flat_sleeve_is_cleared_by_cycle)
run_check("CYCLE_MATCHING_NONZERO_NET_KEPT", matching_nonzero_net_keeps_record)
run_check("CYCLE_MISMATCH_KEPT_ONCE", mismatched_net_keeps_record_once)
run_check("CYCLE_SWEEP_EXCEPTION_CONTAINED", sweep_exception_does_not_stop_cycle)
print(f"TOTAL=3 FAILED={failed}")
sys.exit(1 if failed else 0)