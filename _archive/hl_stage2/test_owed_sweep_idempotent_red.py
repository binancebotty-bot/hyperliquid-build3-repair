"""Regression checks for idempotent held-owed clearing across replay/restart."""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = tempfile.mkdtemp(prefix="owed_sweep_idempotent_")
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

WALLET = "0x" + "a" * 40
COIN = "BTC"
KEY = f"{WALLET}|{COIN}"
INTENT = "87a1cbb19f420f67752a3caadc3b93ec"


class FakeAudit:
    def __init__(self):
        self.rows = []
        self.send_attempts = []

    def append_reconciliation(self, *args, **kwargs):
        self.rows.append((args, kwargs))

    def append_send_attempt(self, *args, **kwargs):
        self.send_attempts.append((args, kwargs))


def make_core(owed, position=0.0, exchange_net=0.0, ledger_net=0.0):
    core = object.__new__(engine.SenderGateway)
    core.owed = owed
    core.ledger = SimpleNamespace(
        wallet_coin_position=lambda _wallet, _coin: position,
        coin_net=lambda _coin: ledger_net,
    )
    core._fresh_exchange_net = lambda _coin: exchange_net
    core.audit = FakeAudit()
    core.send_if_allowed = lambda *_args, **_kwargs: core.audit.send_attempts.append("send")
    return core


def queue(path, intent_id=INTENT):
    owed = engine.OwedCloseQueue(path)
    owed.add(WALLET, COIN, "SELL", 0.00154, intent_id, engine.utc_now_ms(), held=True)
    return owed


def clear_rows(core):
    return [(args, kwargs) for args, kwargs in core.audit.rows
            if args and args[0] == "OWED_HELD_CLEARED_SLEEVE_FLAT"]


def case_a_same_record_replay_is_idempotent():
    path = Path(TMP) / "case_a_owed_closes.json"
    core = make_core(queue(path))
    core._owed_stuck_check()
    assert len(clear_rows(core)) == 1, "first flat sweep did not append exactly one clear row"

    # Simulate restart plus replay of the same close intent from durable input.
    restarted = engine.OwedCloseQueue(path)
    assert not restarted.add(WALLET, COIN, "SELL", 0.00154, INTENT,
                             engine.utc_now_ms(), held=True), "same cleared intent was re-added"
    core.owed = engine.OwedCloseQueue(path)
    core._owed_stuck_check()
    assert len(clear_rows(core)) == 1, f"same record emitted {len(clear_rows(core))} clear rows"
    assert KEY not in core.owed._data, "cleared record remained active"
    assert INTENT in core.owed._cleared_intent_ids, "cleared intent state did not persist"
    assert core.audit.send_attempts == [], "a send attempt was recorded"


def case_b_nonflat_record_is_not_cleared():
    path = Path(TMP) / "case_b_owed_closes.json"
    core = make_core(queue(path), position=0.5)
    core._owed_stuck_check()
    core._owed_stuck_check()
    assert not clear_rows(core), "non-flat record emitted a clear row"
    entry = core.owed.get(WALLET, COIN)
    assert entry and entry.get("held"), "non-flat held record was not retained"


def case_c_new_close_is_cleared_once():
    path = Path(TMP) / "case_c_owed_closes.json"
    core = make_core(queue(path))
    core._owed_stuck_check()
    assert len(clear_rows(core)) == 1, "original held record did not clear"

    new_intent = "new-close-intent-2"
    restarted = engine.OwedCloseQueue(path)
    assert restarted.add(WALLET, COIN, "SELL", 0.00071, new_intent,
                         engine.utc_now_ms(), held=True), "new close was not recorded"
    core.owed = engine.OwedCloseQueue(path)
    core._owed_stuck_check()
    core.owed = engine.OwedCloseQueue(path)
    assert not core.owed.add(WALLET, COIN, "SELL", 0.00071, new_intent,
                             engine.utc_now_ms(), held=True), "new cleared intent was re-added"
    core._owed_stuck_check()
    rows = clear_rows(core)
    assert len(rows) == 2, f"expected one row per close, got {len(rows)}"
    assert rows[1][1].get("intent_ids") == new_intent, "new clear row does not identify the new close"
    assert KEY not in core.owed._data, "new cleared record remained active"
    assert new_intent in core.owed._cleared_intent_ids, "new cleared intent state did not persist"
    assert core.audit.send_attempts == [], "a send attempt was recorded"


failed = 0
for name, case in (
    ("SAME_RECORD_REPLAY_IDEMPOTENT", case_a_same_record_replay_is_idempotent),
    ("NONFLAT_RECORD_RETAINED", case_b_nonflat_record_is_not_cleared),
    ("NEW_CLOSE_CLEARED_ONCE", case_c_new_close_is_cleared_once),
):
    try:
        case()
        print(f"RESULT::{name}_PASS")
    except Exception as exc:
        failed += 1
        print(f"RESULT::{name}_FAIL: {type(exc).__name__}: {exc}")
print(f"TOTAL=3 FAILED={failed}")
sys.exit(1 if failed else 0)
