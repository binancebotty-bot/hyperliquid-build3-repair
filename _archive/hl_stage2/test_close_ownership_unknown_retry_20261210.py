"""Unknown ownership on a close: the pending balance is kept for retry, a loud CLOSE_OWNERSHIP_UNKNOWN row is written,
and the close is never sized beyond the leader's own sleeve. Run: python test_close_ownership_unknown_retry_20261210.py"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("HL_LIVE_ENV_FILE", str(Path(__file__).resolve().parent / "no-env-file"))
import HL_Live_Copy_Service_Core as c

LEADER = "0x" + "c" * 40


def _stub(rows, sleeve_signed):
    audit = SimpleNamespace(append_reconciliation=lambda event, reason, **kw: rows.append((event, reason, kw)))
    ledger = SimpleNamespace(sleeve=lambda _w, _k: {"signed_size": sleeve_signed})
    return SimpleNamespace(
        _persisted_exchange_positions=lambda: (None, ""),
        ledger=ledger,
        audit=audit,
        pending_close=SimpleNamespace(clear=lambda *_a: None),
    )


def _intent():
    fill = c.LeaderFill("lf-1", LEADER, "BTC", "SELL", 100.0, 1.0, 1, "TEST")
    return SimpleNamespace(fill=fill, notes="lifecycle=EXIT", reason="EXIT", copy_side="SELL", intent_id="i1")


def test_unknown_ownership_keeps_balance_and_writes_loud_row(monkeypatch):
    rows = []
    gw = _stub(rows, sleeve_signed=2.0)
    monkeypatch.setattr(c.SenderGateway, "_fill_proven_owned_strict", staticmethod(lambda _self, _i: None))
    result = c.SenderGateway._pending_close_eligible(gw, _intent(), 1.0)
    assert result is None  # never sized: the pending balance is retried, not sent beyond the cap
    assert [r[0] for r in rows] == ["CLOSE_OWNERSHIP_UNKNOWN_RETRY"]
    assert rows[0][1] == "CLOSE_OWNERSHIP_UNKNOWN"


def test_unknown_ownership_row_is_rate_limited_per_fault(monkeypatch):
    rows = []
    gw = _stub(rows, sleeve_signed=2.0)
    monkeypatch.setattr(c.SenderGateway, "_fill_proven_owned_strict", staticmethod(lambda _self, _i: None))
    for _ in range(5):
        assert c.SenderGateway._pending_close_eligible(gw, _intent(), 1.0) is None
    assert [r[0] for r in rows] == ["CLOSE_OWNERSHIP_UNKNOWN_RETRY"]  # one row per fault, not per cycle
    monkeypatch.setattr(c.SenderGateway, "_fill_proven_owned_strict", staticmethod(lambda _self, _i: 5.0))
    c.SenderGateway._pending_close_eligible(gw, _intent(), 1.0)  # cleared
    monkeypatch.setattr(c.SenderGateway, "_fill_proven_owned_strict", staticmethod(lambda _self, _i: None))
    c.SenderGateway._pending_close_eligible(gw, _intent(), 1.0)  # a new fault is logged again
    assert [r[0] for r in rows] == ["CLOSE_OWNERSHIP_UNKNOWN_RETRY"] * 2


def test_proven_ownership_caps_at_sleeve(monkeypatch):
    rows = []
    gw = _stub(rows, sleeve_signed=2.0)
    monkeypatch.setattr(c.SenderGateway, "_fill_proven_owned_strict", staticmethod(lambda _self, _i: 5.0))
    assert c.SenderGateway._pending_close_eligible(gw, _intent(), 1.0) == 2.0  # min(sleeve 2.0, owned 5.0)
    assert rows == []


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
