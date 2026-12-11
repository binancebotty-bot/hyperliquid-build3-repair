"""Review fix (10 Dec): after a CONFIRMED standing-close cancel, the reservation is settled with the proved fill
(final_size = the strict filled size), not zero. Red first: 0.4 filled and unbooked was popped to 0.0.
Run: python -m pytest -q -p no:cacheprovider test_withdraw_cancel_fills_20261210.py   (from _archive/hl_stage2)"""
import importlib.util
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
import sys as _iso_sys, os as _iso_os
_iso_sys.path.insert(0, _iso_os.path.dirname(_iso_os.path.abspath(__file__)))
import _test_isolation  # noqa: F401  (test data and network isolation)
_spec = importlib.util.spec_from_file_location("tol_harness_wd", HERE / "test_close_tolerance_20261208.py")
tol = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tol)
c = tol.c


def test_confirmed_cancel_keeps_the_proved_unbooked_fill_reserved(tmp_path):
    led = c.ManualLedger(path=tmp_path / "wd.json")
    assert led.reserve_close("s-tol", "res-wd", 1.0, 1.0) == 1.0
    row = {"oid": "1001", "sdk_coin": "BTC", "side": "SELL", "size": 1.0, "intent_id": "i-old",
           "reservation_id": "res-wd", "placed_ms": c.utc_now_ms(), "sleeve_signed": 1.0, "coin": "BTC",
           "wallet": tol.LEADER}
    stub = SimpleNamespace(
        _resting_lock=threading.RLock(), _standing_closes={"s-tol": dict(row)}, ledger=led,
        audit=SimpleNamespace(append_reconciliation=lambda *a, **k: None),
        _cancel_order=lambda exchange, coin, oid: {"response": {"data": {"statuses": ["success"]}}},
        _standing_filled_size_strict=lambda oid, size: 0.4,  # the exchange proves 0.4 filled, not yet booked
    )
    intent = tol.intent()
    try:
        c.SenderGateway._withdraw_standing_close(stub, None, intent, 1.0, 3, {})
    except Exception:
        pass  # downstream sizing may need more of the live stack; the settle happens before it
    held = led._close_reserved().get("res-wd")
    assert held is not None, "the proved unbooked 0.4 lost its reservation on a confirmed cancel"
    assert abs(held["size"] - 0.4) < 1e-9, held
