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


class FakeOwed:
    def __init__(self, held=True):
        self._data = {KEY: {"held": held, "side": "SELL", "owed": 0.00154,
                            "created_ms": engine.utc_now_ms(), "intent_ids": ["d46f4dd7"]}}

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


def make_core(held=True, position=0.0, exchange_net=0.0, ledger_net=0.0):
    core = object.__new__(engine.SenderGateway)
    core.owed = FakeOwed(held)
    core.ledger = SimpleNamespace(
        wallet_coin_position=lambda _wallet, _coin: position,
        coin_net=lambda _coin: ledger_net,
    )
    core._fresh_exchange_net = lambda _coin: exchange_net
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



def held_flat_exchange_mismatch_is_kept_and_audited_once():
    core = make_core(held=True, position=0.0, exchange_net=0.00544, ledger_net=0.004)
    logged = []
    original_log_error = engine.log_error
    engine.log_error = lambda context, exc: logged.append((context, str(exc)))
    try:
        core._owed_stuck_check()
        core._owed_stuck_check()
    finally:
        engine.log_error = original_log_error
    assert KEY in core.owed._data, "held flat record was cleared despite exchange/ledger mismatch"
    assert not any(args and args[0] == "OWED_HELD_CLEARED_SLEEVE_FLAT" for args, _ in core.audit.rows), "mismatched record got a clear row"
    mismatch_rows = [(args, kwargs) for args, kwargs in core.audit.rows if args and args[0] == "OWED_HELD_MISMATCH"]
    assert len(mismatch_rows) == 1, f"expected one mismatch row, got {len(mismatch_rows)}"
    args, kwargs = mismatch_rows[0]
    assert kwargs.get("action") == "OWED_HELD_MISMATCH", f"unexpected mismatch action: {kwargs}"
    assert kwargs.get("engine_can_send") == "False", f"mismatch row can send: {kwargs}"
    details = repr((args, kwargs))
    for expected in (WALLET, COIN, "0.00154", "0.00544", "0.004", "False"):
        assert expected in details, f"mismatch row omits {expected!r}: {details}"
    assert any(context == "owed_held_mismatch" for context, _ in logged), f"mismatch was not logged: {logged}"
    log_text = " ".join(message for _, message in logged)
    for expected in (WALLET, COIN, "0.00154", "0.00544", "0.004"):
        assert expected in log_text, f"mismatch log omits {expected!r}: {log_text}"


def held_flat_matching_nonzero_exchange_net_is_kept():
    # Per-leader, not coin-net-only ownership (Boss rule, 12-08; decision 20261211 13:37Z): matching coin nets while the
    # exchange still holds a position must NOT clear the owed close. Keep it and alert.
    core = make_core(held=True, position=0.0, exchange_net=0.00544, ledger_net=0.00544)
    core._owed_stuck_check()
    assert KEY in core.owed._data, "held record cleared on matching coin nets while the exchange still holds a position"
    assert not any(args and args[0] == "OWED_HELD_CLEARED_SLEEVE_FLAT" for args, _ in core.audit.rows), "coin-net-only clear row written"
    assert any(args and args[0] == "OWED_HELD_MISMATCH" for args, _ in core.audit.rows), "no keep-and-alert row for a live exchange position"


def held_flat_unreadable_exchange_is_kept():
    core = make_core(held=True, position=0.0, exchange_net=None, ledger_net=0.00544)
    core._owed_stuck_check()
    assert KEY in core.owed._data, "held record was cleared when exchange net was unreadable"
    assert not any(args and args[0] == "OWED_HELD_CLEARED_SLEEVE_FLAT" for args, _ in core.audit.rows), "unreadable exchange got a clear row"


def wallet_coin_position_read_does_not_create_sleeve():
    ledger = engine.ManualLedger(path=Path(TMP) / "empty_ledger.json")
    before = {wallet: dict(coins) for wallet, coins in ledger.data["by_wallet"].items()}
    assert ledger.wallet_coin_position(WALLET, COIN) == 0.0
    assert ledger.data["by_wallet"] == before, "wallet_coin_position created a wallet or coin sleeve"


def d46f4dd7_flat_sweep_records_evidence():
    wallet = "0x8067cd23db56738d1c08fc6225846d2fd4b05261"
    key = f"{wallet}|BTC"
    # Evidence is recorded only for a CLEAR, which now requires the coin to be flat on the exchange (decision 20261211 13:37Z).
    core = make_core(held=True, position=0.0, exchange_net=0.0, ledger_net=0.0)
    entry = dict(core.owed._data.pop(KEY))
    entry["intent_ids"] = ["d46f4dd784296f4d3c760d1a2a09dc2c"]
    core.owed._data[key] = entry
    core._owed_stuck_check()
    assert key not in core.owed._data, "held record remains although the coin is flat on the exchange"
    assert len(core.audit.rows) == 1, f"expected exactly one reconciliation row, got {len(core.audit.rows)}"
    args, row = core.audit.rows[0]
    assert row.get("action") == "CLEARED", f"unexpected clear action: {row}"
    for field, expected in (("exchange_net", 0.0), ("ledger_net", 0.0),
                            ("sleeve_signed", 0.0), ("owed", 0.00154),
                            ("intent_ids", "d46f4dd784296f4d3c760d1a2a09dc2c")):
        assert row.get(field) == expected, f"clear row {field} expected {expected!r}, got {row.get(field)!r}"
    notes = row.get("notes", "")
    for expected in ("signed 0.0", "d46f4dd784296f4d3c760d1a2a09dc2c", "no order sent"):
        assert expected in notes, f"clear notes omit {expected!r}: {notes!r}"
    assert core.audit.send_attempts == [], "a send attempt was recorded"


failed = 0
run_check("HELD_FLAT_CLEARED", held_flat_is_cleared)
run_check("HELD_NONFLAT_KEPT", held_nonflat_is_kept)
run_check("NONHELD_FLAT_KEPT", nonheld_flat_is_kept)
run_check("CLEAR_AUDITED_NO_SEND", clear_is_audited_without_sending)
run_check("HELD_FLAT_MISMATCH_KEPT_LOGGED_ONCE", held_flat_exchange_mismatch_is_kept_and_audited_once)
run_check("HELD_FLAT_MATCHING_NONZERO_NET_KEPT", held_flat_matching_nonzero_exchange_net_is_kept)
run_check("HELD_FLAT_UNREADABLE_NET_KEPT", held_flat_unreadable_exchange_is_kept)
run_check("WALLET_COIN_POSITION_READ_NO_CREATE", wallet_coin_position_read_does_not_create_sleeve)
run_check("D46F4DD7_CLEAR_RECORDS_EVIDENCE", d46f4dd7_flat_sweep_records_evidence)
print(f"TOTAL=9 FAILED={failed}")
sys.exit(1 if failed else 0)
