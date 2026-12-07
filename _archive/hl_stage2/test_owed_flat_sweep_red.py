"""Regression checks for clearing held owed closes after a sleeve goes flat."""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = tempfile.mkdtemp(prefix="owed_flat_sweep_")
os.environ.update({
    "HL_LIVE_AUDIT_DIR": TMP,
    "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LIVE_MOCK_SEND": "1",
    "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
})
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as engine

WALLET = "0x" + "a" * 40
COIN = "BTC"
KEY = f"{WALLET}|{COIN}"


class FakeOwed:
    def __init__(self, held=True):
        self._data = {KEY: {"held": held, "side": "SELL", "owed": 0.00154,
                            "created_ms": engine.utc_now_ms(), "intent_ids": ["held-close"]}}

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

    def append_send_attempt(self, *args, **kwargs):
        self.send_attempts.append((args, kwargs))


def make_core(held=True, position=0.0):
    core = object.__new__(engine.SenderGateway)
    core.owed = FakeOwed(held)
    core.ledger = SimpleNamespace(wallet_coin_position=lambda _wallet, _coin: position)
    core.audit = FakeAudit()
    core.send_if_allowed = lambda *_args, **_kwargs: core.audit.send_attempts.append("send")
    return core


def run_check(name, assertion):
    global failed
    try:
        assertion()
        print(f"RESULT::{name}_PASS")
    except Exception as exc:
        failed += 1
        print(f"RESULT::{name}_FAIL: {type(exc).__name__}: {exc}")


def held_flat_is_cleared():
    core = make_core(held=True, position=0.0)
    core._owed_stuck_check()
    assert KEY not in core.owed._data, "held flat record remains in owed store"


def held_nonflat_is_kept():
    core = make_core(held=True, position=0.5)
    core._owed_stuck_check()
    assert KEY in core.owed._data, "held non-flat record was cleared"


def nonheld_flat_is_kept():
    core = make_core(held=False, position=0.0)
    core._owed_stuck_check()
    assert KEY in core.owed._data, "non-held flat record was cleared"


def clear_is_audited_without_sending():
    core = make_core(held=True, position=0.0)
    core._owed_stuck_check()
    assert len(core.audit.rows) == 1, f"expected one reconciliation row, got {len(core.audit.rows)}"
    args, kwargs = core.audit.rows[0]
    assert args and args[0] == "OWED_HELD_CLEARED_SLEEVE_FLAT", f"unexpected reconciliation event: {args}"
    details = repr((args, kwargs)).lower()
    assert "no order sent" in details, "reconciliation row does not say no order was sent"
    assert core.audit.send_attempts == [], "a send attempt was recorded"


failed = 0
run_check("HELD_FLAT_CLEARED", held_flat_is_cleared)
run_check("HELD_NONFLAT_KEPT", held_nonflat_is_kept)
run_check("NONHELD_FLAT_KEPT", nonheld_flat_is_kept)
run_check("CLEAR_AUDITED_NO_SEND", clear_is_audited_without_sending)
print(f"TOTAL=4 FAILED={failed}")
sys.exit(1 if failed else 0)