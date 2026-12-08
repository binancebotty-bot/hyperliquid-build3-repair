import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["HL_LIVE_ENV_FILE"] = str(Path(__file__).resolve().parent / "no-env-file")
import HL_Live_Copy_Service_Core as c


SLEEVE = "wallet|BTC"
SIZE = 0.00154


def test_four_close_reservations_never_exceed_sleeve(tmp_path, monkeypatch):
    monkeypatch.setenv("HL_LIVE_CLOSE_RESERVATION_MAX_SEC", "300")
    ledger = c.ManualLedger(path=tmp_path / "p.json")

    reserved = [ledger.reserve_close(SLEEVE, f"close-{i}", SIZE, SIZE) for i in range(4)]

    assert sum(reserved) <= SIZE
    assert reserved[0] == SIZE
    assert reserved[1:] == [0.0, 0.0, 0.0]


def test_expired_unbooked_reservation_releases_sleeve(tmp_path, monkeypatch):
    monkeypatch.setenv("HL_LIVE_CLOSE_RESERVATION_MAX_SEC", "300")
    ledger = c.ManualLedger(path=tmp_path / "p.json")
    assert ledger.reserve_close(SLEEVE, "old", SIZE, SIZE) == SIZE
    ledger._close_reserved()["old"]["ts_ms"] = c.utc_now_ms() - 301_000

    assert ledger.reserve_close(SLEEVE, "new", SIZE, SIZE) == SIZE


def test_booked_size_releases_reservation(tmp_path):
    ledger = c.ManualLedger(path=tmp_path / "p.json")
    assert ledger.reserve_close(SLEEVE, "booked", SIZE, SIZE) == SIZE

    ledger.settle_close("booked", booked=SIZE)

    assert "booked" not in ledger._close_reserved()
    assert ledger.reserve_close(SLEEVE, "next", SIZE, SIZE) == SIZE


def test_final_size_zero_releases_reservation(tmp_path):
    ledger = c.ManualLedger(path=tmp_path / "p.json")
    assert ledger.reserve_close(SLEEVE, "final", SIZE, SIZE) == SIZE

    ledger.settle_close("final", final_size=0)

    assert "final" not in ledger._close_reserved()
    assert ledger.reserve_close(SLEEVE, "next", SIZE, SIZE) == SIZE


def test_hold_ignores_final_size_until_booking(tmp_path):
    ledger = c.ManualLedger(path=tmp_path / "p.json")
    assert ledger.reserve_close(SLEEVE, "held", SIZE, SIZE) == SIZE

    ledger.settle_close("held", final_size=0, hold=True)
    assert ledger.reserve_close(SLEEVE, "blocked", SIZE, SIZE) == 0.0

    ledger.settle_close("held", booked=SIZE)
    assert "held" not in ledger._close_reserved()
    assert ledger.reserve_close(SLEEVE, "next", SIZE, SIZE) == SIZE


def test_new_ledger_sees_unexpired_reservation(tmp_path):
    path = tmp_path / "p.json"
    ledger = c.ManualLedger(path=path)
    assert ledger.reserve_close(SLEEVE, "persisted", SIZE / 2, SIZE) == SIZE / 2

    restarted = c.ManualLedger(path=path)

    assert restarted.reserve_close(SLEEVE, "after-restart", SIZE, SIZE) == SIZE / 2
