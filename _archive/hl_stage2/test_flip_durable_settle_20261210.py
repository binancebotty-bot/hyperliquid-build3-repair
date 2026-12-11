"""Dash review (PR #8 comment 7579623422, 10 Dec): settlement is recorded in memory only after its durable write succeeds.
A failed write must leave the reservation protected, record no settlement in memory, and keep the flip open ineligible.
Red first: the current code mutates the in-memory reservation and records settlement before the write (settle_close),
and books the close before the sleeve is saved (apply_copy_fill).
Run: python -m pytest -q -p no:cacheprovider test_flip_durable_settle_20261210.py   (from _archive/hl_stage2)"""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
import sys as _iso_sys, os as _iso_os
_iso_sys.path.insert(0, _iso_os.path.dirname(_iso_os.path.abspath(__file__)))
import _test_isolation  # noqa: F401  (test data and network isolation)
_spec = importlib.util.spec_from_file_location("tol_harness_dur", HERE / "test_close_tolerance_20261208.py")
tol = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tol)
c = tol.c


def _fail_writes_to(monkeypatch, target_names):
    real = c.atomic_write_json

    def failing(path, *a, **k):
        if Path(path).name in target_names:
            raise OSError(f"simulated write failure for {Path(path).name}")
        return real(path, *a, **k)

    monkeypatch.setattr(c, "atomic_write_json", failing)


def _reserved_ledger(tmp_path, intent_id):
    led = c.ManualLedger(path=tmp_path / "dur.json")
    assert led.reserve_close("sl-dur", intent_id, 1.0, 1.0) == 1.0
    led._close_reserved()  # set the reserve path
    return led


def test_failed_settlement_write_leaves_the_reservation_untouched(tmp_path, monkeypatch):
    led = _reserved_ledger(tmp_path, "c-dur")
    _fail_writes_to(monkeypatch, {led._reserve_path.name})
    with pytest.raises(OSError):
        led.settle_close("c-dur", booked=1.0)
    row = led._close_reserved().get("c-dur")
    assert row is not None and row["booked"] == 0.0 and row["size"] == 1.0, row


def test_failed_settlement_write_records_no_settlement(tmp_path, monkeypatch):
    led = _reserved_ledger(tmp_path, "c-dur2")
    _fail_writes_to(monkeypatch, {led._reserve_path.name})
    with pytest.raises(OSError):
        led.settle_close("c-dur2", booked=1.0)
    assert "c-dur2" not in led._close_settled_records(), "settlement recorded in memory without a durable write"


def test_flip_open_is_not_eligible_after_a_failed_settlement_write(tmp_path, monkeypatch):
    led = _reserved_ledger(tmp_path, "c-dur3")
    _fail_writes_to(monkeypatch, {led._reserve_path.name})
    with pytest.raises(OSError):
        led.settle_close("c-dur3", booked=1.0)
    led.wallet_coin_position = lambda _w, _c: 0.0  # the sleeve reads flat in memory
    intent = SimpleNamespace(notes="lifecycle=ENTRY;pre_flip_sign=-1;flip_close=c-dur3",
                             fill=SimpleNamespace(leader_wallet=tol.LEADER, coin="BTC"))
    assert c.LiveCopyCore._flip_close_settled(SimpleNamespace(ledger=led), intent) is False


def test_fill_booking_settles_only_after_the_sleeve_is_durable(tmp_path, monkeypatch):
    led = c.ManualLedger(path=tmp_path / "dur_fill.json")
    intent = tol.intent()
    intent.intent_id = "c-dur-fill"
    assert led.reserve_close(intent.sleeve_id, intent.intent_id, 1.0, 1.0) == 1.0
    led._close_reserved()
    _fail_writes_to(monkeypatch, {led.path.name})  # the sleeve save fails
    with pytest.raises(OSError):
        led.apply_copy_fill(intent, {"side": "SELL", "size": 1.0, "price": 100.0, "copy_fill_id": "cf-dur"})
    row = led._close_reserved().get("c-dur-fill")
    assert row is not None and row["booked"] == 0.0, "the close was booked before its sleeve was durable"
    assert "c-dur-fill" not in led._close_settled_records()
