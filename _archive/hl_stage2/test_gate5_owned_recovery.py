"""Gate 5 regressions: check leader ownership before clearing owed or recovering a close."""
import csv
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="gate5_owned_recovery_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(TMP),
    "HL_LIVE_ENV_FILE": str(TMP / "missing.env"),
    "HL_LIVE_MOCK_SEND": "1",
    "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
})
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as engine

WALLET = "0x" + "a" * 40
COIN = "BTC"
KEY = f"{WALLET}|{COIN}"


class Owed:
    def __init__(self):
        self._data = {KEY: {"held": True, "side": "SELL", "owed": 0.002,
                            "created_ms": 1, "intent_ids": ["owed-1"]}}

    def clear(self, wallet, coin):
        self._data.pop(f"{wallet}|{coin}", None)

    def stuck(self, _now):
        return []


class Audit:
    def __init__(self):
        self.rows = []

    def append_reconciliation(self, *args, **kwargs):
        self.rows.append((args, kwargs))

    def append_send_attempt(self, *args, **kwargs):
        pass


def write_owned_fill(path):
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=engine.LIVE_FILL_FIELDS)
        writer.writeheader()
        writer.writerow({"leader_wallet": WALLET, "coin": COIN, "side": "BUY",
                         "fill_size": "0.004", "source": "copy_account_poll"})


def test_held_owed_not_cleared_until_leader_ownership_is_checked():
    fills_path = TMP / "held_fills.csv"
    write_owned_fill(fills_path)
    old_path = engine.LIVE_FILLS_CSV
    engine.LIVE_FILLS_CSV = fills_path
    core = object.__new__(engine.SenderGateway)
    core.owed = Owed()
    core.ledger = SimpleNamespace(wallet_coin_position=lambda *_: 0.0, coin_net=lambda *_: 0.0,
                                  sleeve=lambda *_: {"signed_size": 0.0})
    core._fresh_exchange_net = lambda _coin: 0.0
    core.audit = Audit()
    try:
        core._owed_stuck_check()
    finally:
        engine.LIVE_FILLS_CSV = old_path
    assert KEY in core.owed._data, "held owed close was cleared despite durable leader-owned fills"
    assert not core.audit.rows, f"flat reconciliation was recorded before ownership check: {core.audit.rows}"


def test_flat_ledger_exit_recovery_uses_fill_proven_leader_cap():
    core = object.__new__(engine.SenderGateway)
    core.ledger = SimpleNamespace(sleeve=lambda *_: {"signed_size": 0.0}, coin_net=lambda *_: 0.0)
    core._fill_proven_owned = lambda _intent: 0.004
    core._exit_recovery_exists = lambda _intent: False
    core.cfg = SimpleNamespace(master_switch_now=lambda: True)
    core._resolve_coin = lambda _coin: {"ok": True}
    core._effective_symbol_min_notional = lambda _resolved: 0.0
    planner_calls = []
    core._close_wire_plan = lambda _intent, size, *_a, **_k: (planner_calls.append(size) or False, size, "")
    order_calls = []
    core._place_order = lambda *args, **_kwargs: order_calls.append(args) or {"ok": True}
    core._parse_hl_response = lambda _response: (True, "ORDER_ACCEPTED", None, "")
    core._record_placed_order = lambda *args, **_kwargs: None
    core.audit = Audit()
    core._recovery_intent_ids = set()
    intent = SimpleNamespace(
        fill=SimpleNamespace(leader_wallet=WALLET, coin=COIN, price=100.0, leader_fill_id="fill-1"),
        reduce_only_intended=True, copy_side="SELL", copy_size=0.01,
        intent_id="intent-1", sleeve_id="sleeve-1", position_id="position-1",
    )
    core._queue_exit_recovery_if_needed(object(), "BTC", intent, 99.0, 0.01, {}, "IOC no match")
    assert planner_calls == [0.004], f"planner did not receive the leader fill cap: {planner_calls}"
    assert len(order_calls) == 1, "flat aggregate/ledger vetoed a fill-proven owned close recovery"
    assert order_calls[0][3] == 0.004, f"recovery exceeded or lost leader ownership cap: {order_calls[0]}"


def test_lagging_flat_planner_checks_ownership_before_clearing_owed():
    fills_path = TMP / "planner_fills.csv"
    write_owned_fill(fills_path)
    old_path = engine.LIVE_FILLS_CSV
    engine.LIVE_FILLS_CSV = fills_path
    cleared = []
    core = object.__new__(engine.SenderGateway)
    core._is_close_intent = lambda _intent: True
    core._sleeve_now = lambda _intent: 0.0
    core._fill_proven_owned = lambda _intent: 0.004
    core.owed = SimpleNamespace(clear=lambda *args: cleared.append(args))
    core.ledger = SimpleNamespace(coin_net=lambda _coin: 0.0)
    core._fresh_exchange_net = lambda _coin: 0.0
    core._floor_wire_size = lambda size, _dec: size
    core._cap_close_wire_size = lambda _intent, size, _dec, owned=None: min(
        abs(size), abs(owned if owned is not None else size))
    core._held_resend = lambda *_args: 0.0
    intent = SimpleNamespace(fill=SimpleNamespace(leader_wallet=WALLET, coin=COIN), copy_side="SELL")
    try:
        result = core._close_wire_plan(intent, 0.004, 3, None, {}, ledger_may_lag=True)
    finally:
        engine.LIVE_FILLS_CSV = old_path
    assert not cleared, f"owed was cleared before durable ownership was checked: {cleared}"
    assert result == (False, 0.004, ""), f"aggregate flat vetoed a proven owned close: {result}"


def run(name, fn):
    try:
        fn()
        print(f"PASS {name}")
    except Exception as exc:
        print(f"FAIL {name}: {type(exc).__name__}: {exc}")
        return False
    return True


if __name__ == "__main__":
    results = [
        run("HELD_OWED_OWNERSHIP_CHECK", test_held_owed_not_cleared_until_leader_ownership_is_checked),
        run("FLAT_LEDGER_EXIT_RECOVERY", test_flat_ledger_exit_recovery_uses_fill_proven_leader_cap),
        run("LAGGING_FLAT_PLANNER", test_lagging_flat_planner_checks_ownership_before_clearing_owed),
    ]
    failed = results.count(False)
    print(f"TOTAL={len(results)} PASSED={len(results) - failed} FAILED={failed}")
    raise SystemExit(bool(failed))
