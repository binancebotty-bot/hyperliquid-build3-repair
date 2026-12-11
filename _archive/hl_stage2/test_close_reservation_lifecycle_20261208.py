import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["HL_LIVE_ENV_FILE"] = str(Path(__file__).resolve().parent / "no-env-file")
import HL_Live_Copy_Service_Core as c


SLEEVE = "wallet|BTC"
SIZE = 0.00154


def test_set002_four_close_reservations_never_exceed_sleeve(tmp_path, monkeypatch):
    monkeypatch.setenv("HL_LIVE_CLOSE_RESERVATION_MAX_SEC", "300")
    ledger = c.ManualLedger(path=tmp_path / "p.json")

    reserved = [ledger.reserve_close(SLEEVE, f"close-{i}", SIZE, SIZE) for i in range(4)]

    assert sum(reserved) <= SIZE
    assert reserved[0] == SIZE
    assert reserved[1:] == [0.0, 0.0, 0.0]


def test_set004_expired_unproven_reservation_still_caps_sleeve(tmp_path, monkeypatch):
    monkeypatch.setenv("HL_LIVE_CLOSE_RESERVATION_MAX_SEC", "300")
    ledger = c.ManualLedger(path=tmp_path / "p.json")
    assert ledger.reserve_close(SLEEVE, "old", SIZE, SIZE) == SIZE
    ledger._close_reserved()["old"]["ts_ms"] = c.utc_now_ms() - 301_000

    assert ledger.reserve_close(SLEEVE, "new", SIZE, SIZE) == 0.0
    assert "old" in ledger._close_reserved()


def test_set002_booked_size_releases_reservation(tmp_path):
    ledger = c.ManualLedger(path=tmp_path / "p.json")
    assert ledger.reserve_close(SLEEVE, "booked", SIZE, SIZE) == SIZE

    ledger.settle_close("booked", booked=SIZE)

    assert "booked" not in ledger._close_reserved()
    assert ledger.reserve_close(SLEEVE, "next", SIZE, SIZE) == SIZE


def test_set003_proven_final_size_zero_releases_reservation(tmp_path):
    ledger = c.ManualLedger(path=tmp_path / "p.json")
    assert ledger.reserve_close(SLEEVE, "final", SIZE, SIZE) == SIZE

    ledger.settle_close("final", final_size=0)

    assert "final" not in ledger._close_reserved()
    assert ledger.reserve_close(SLEEVE, "next", SIZE, SIZE) == SIZE


def test_set001_hold_ignores_final_size_until_booking(tmp_path):
    ledger = c.ManualLedger(path=tmp_path / "p.json")
    assert ledger.reserve_close(SLEEVE, "held", SIZE, SIZE) == SIZE

    ledger.settle_close("held", final_size=0, hold=True)
    assert ledger.reserve_close(SLEEVE, "blocked", SIZE, SIZE) == 0.0

    ledger.settle_close("held", booked=SIZE)
    assert "held" not in ledger._close_reserved()
    assert ledger.reserve_close(SLEEVE, "next", SIZE, SIZE) == SIZE


def test_set001_new_ledger_sees_unresolved_reservation(tmp_path):
    path = tmp_path / "p.json"
    ledger = c.ManualLedger(path=path)
    assert ledger.reserve_close(SLEEVE, "persisted", SIZE / 2, SIZE) == SIZE / 2

    restarted = c.ManualLedger(path=path)

    assert restarted.reserve_close(SLEEVE, "after-restart", SIZE, SIZE) == SIZE / 2


def _reservation_sender(ledger, send, order_status=None):
    from types import SimpleNamespace

    owner = SimpleNamespace(ledger=ledger, _close_reservation_order_status=order_status)
    return c._settles_close_reservation(send)(owner, SimpleNamespace(intent_id="intent"))


def test_set004_send_exception_keeps_reservation_held_until_exchange_evidence(tmp_path):
    ledger = c.ManualLedger(path=tmp_path / "p.json")
    assert ledger.reserve_close(SLEEVE, "intent", SIZE, SIZE) == SIZE

    def send(_self, _intent, _timing):
        raise RuntimeError("pre-exchange failure")

    try:
        _reservation_sender(ledger, send)
    except RuntimeError as exc:
        assert str(exc) == "pre-exchange failure"
    else:
        raise AssertionError("send exception was swallowed")

    assert "intent" in ledger._close_reserved()
    assert ledger.reserve_close(SLEEVE, "next", SIZE, SIZE) == 0.0


def test_set003_malformed_order_status_is_not_treated_as_absent(monkeypatch):
    from types import SimpleNamespace

    class FakeXnet:
        def post_many(self, *_a, **_k):
            return [{"ok": True, "data": {"status": "order"}}]

    monkeypatch.setattr(c, "_XNET", FakeXnet())
    try:
        c.SenderGateway._close_reservation_order_status(SimpleNamespace(), "123")
    except RuntimeError:
        return
    raise AssertionError("malformed status was read as absent")

def test_set003_unknown_with_all_scope_absence_keeps_reservation_held(tmp_path, monkeypatch):
    ledger = c.ManualLedger(path=tmp_path / "p.json")
    assert ledger.reserve_close(SLEEVE, "intent", SIZE, SIZE) == SIZE
    cloid = "0x" + "1" * 32
    result = {
        "oid": "", "exchange_called": True, "exchange_response": {},
        "timing": {"send_cloid": cloid},
    }
    requests = []

    class FakeXnet:
        def post_many(self, _fetcher, payloads, *_args):
            requests.extend(payloads)
            if payloads[0]["type"] == "orderStatus":
                assert payloads[0]["oid"] == cloid
                return [{"ok": True, "data": {"status": "unknownOid"}}]
            return [{"ok": True, "data": []} for _ in payloads]

    monkeypatch.setattr(c, "_XNET", FakeXnet())
    monkeypatch.setattr(c, "_follower_dex_names", lambda: {"dex-a"})
    gateway = object.__new__(c.SenderGateway)
    _reservation_sender(ledger, lambda *_: (False, "ORDER_UNKNOWN", result), gateway._close_reservation_order_status)

    assert [r["type"] for r in requests] == ["orderStatus", "openOrders", "openOrders"]
    # Open-order absence is not terminal proof of zero fill (rule accepted in 4eae59b1, which removed
    # no_fill_proved from the all-scope absence result). The reservation must stay held, not release capacity.
    assert ledger._close_reserved()["intent"].get("hold") is True
    assert ledger.reserve_close(SLEEVE, "next", SIZE, SIZE) == 0.0


def test_set001_no_oid_reconciliation_keeps_reservation_for_live_cloid(tmp_path, monkeypatch):
    ledger = c.ManualLedger(path=tmp_path / "p.json")
    assert ledger.reserve_close(SLEEVE, "intent", SIZE, SIZE) == SIZE
    cloid = "0x" + "2" * 32
    result = {
        "oid": "", "exchange_called": True, "exchange_response": {},
        "timing": {"send_cloid": cloid},
    }
    requests = []

    class FakeXnet:
        def post_many(self, _fetcher, payloads, *_args):
            requests.extend(payloads)
            return [{
                "ok": True,
                "data": {"order": {"order": {"status": "open", "origSz": str(SIZE), "sz": str(SIZE)}}},
            }]

    monkeypatch.setattr(c, "_XNET", FakeXnet())
    gateway = object.__new__(c.SenderGateway)
    _reservation_sender(ledger, lambda *_: (False, "ORDER_UNKNOWN", result), gateway._close_reservation_order_status)

    assert requests[0]["type"] == "orderStatus" and requests[0]["oid"] == cloid
    assert ledger.reserve_close(SLEEVE, "next", SIZE, SIZE) == 0.0


def test_set001_unknown_with_open_order_keeps_reservation(tmp_path):
    ledger = c.ManualLedger(path=tmp_path / "p.json")
    assert ledger.reserve_close(SLEEVE, "intent", SIZE, SIZE) == SIZE
    result = {"oid": "42", "exchange_called": True, "exchange_response": {}}
    _reservation_sender(ledger, lambda *_: (False, "EXCHANGE_ERROR", result), lambda _oid: {"state": "open", "filled_size": 0.0})

    assert ledger.reserve_close(SLEEVE, "next", SIZE, SIZE) == 0.0


def test_set001_unknown_filled_order_keeps_only_filled_size(tmp_path):
    ledger = c.ManualLedger(path=tmp_path / "p.json")
    assert ledger.reserve_close(SLEEVE, "intent", SIZE, SIZE) == SIZE
    result = {"oid": "42", "exchange_called": True, "exchange_response": {}}
    _reservation_sender(
        ledger,
        lambda *_: (False, "ORDER_UNKNOWN", result),
        lambda _oid: {"state": "filled", "filled_size": SIZE / 2},
    )

    assert ledger.reserve_close(SLEEVE, "next", SIZE, SIZE) == SIZE / 2


def test_set003_unknown_status_read_failure_keeps_reservation(tmp_path):
    ledger = c.ManualLedger(path=tmp_path / "p.json")
    assert ledger.reserve_close(SLEEVE, "intent", SIZE, SIZE) == SIZE
    result = {"oid": "42", "exchange_called": True, "exchange_response": {}}

    def failed_status(_oid):
        raise RuntimeError("status read failed")

    _reservation_sender(ledger, lambda *_: (False, "ORDER_UNKNOWN", result), failed_status)

    assert ledger.reserve_close(SLEEVE, "next", SIZE, SIZE) == 0.0


def test_set003_proven_unknown_reservation_does_not_cap_nonflat_close(tmp_path):
    ledger = c.ManualLedger(path=tmp_path / "p.json")
    fill = c.LeaderFill("open", "wallet", "BTC", "BUY", 100.0, SIZE, c.utc_now_ms(), "TEST", raw={"dir": "Open Long"})
    opening = c.Intent(
        intent_id="opening", fill=fill, copy_side="BUY", copy_size=SIZE, copy_notional=100.0 * SIZE,
        wallet_mode="LIVE", copy_mode="proportional", decision="ENTRY_ALLOWED", reason="test",
        sleeve_id=SLEEVE, position_id="", position_direction_before="LONG", wallet_position_before=SIZE,
        coin_net_before=SIZE, reduce_only_intended=False, reduce_only_sent_planned=False,
    )
    ledger.apply_copy_fill(opening, {"side": "BUY", "size": SIZE, "price": 100.0, "copy_fill_id": "open-copy"})
    assert ledger.sleeve("wallet", "BTC")["signed_size"] == SIZE
    assert ledger.reserve_close(SLEEVE, "intent", SIZE, SIZE) == SIZE
    result = {"oid": "42", "exchange_called": True, "exchange_response": {}}
    _reservation_sender(ledger, lambda *_: (False, "ORDER_UNKNOWN", result), lambda _oid: {
        "state": "absent", "filled_size": 0.0, "no_fill_proved": True
    })

    assert ledger.reserve_close(SLEEVE, "real-close", SIZE, SIZE) == SIZE
