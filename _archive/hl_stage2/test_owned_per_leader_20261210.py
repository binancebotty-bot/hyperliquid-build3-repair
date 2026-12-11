"""Owned size for a close is this leader's own fill-proven quantity on this coin (Boss 12-07 ruling: a close never exceeds
the leader's own opened quantity). A second leader's fills on the same coin must not raise it.
Run: python test_owned_per_leader_20261210.py"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("HL_LIVE_ENV_FILE", str(Path(__file__).resolve().parent / "no-env-file"))
import HL_Live_Copy_Service_Core as c

LEADER_A = "0x" + "a" * 40
LEADER_B = "0x" + "b" * 40


def _fills_file(tmp_path, rows):
    path = tmp_path / "live_fills.csv"
    fields = ["leader_wallet", "coin", "side", "fill_size", "source"]
    lines = [",".join(fields)] + [",".join(str(r.get(f, "")) for f in fields) for r in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _intent(wallet):
    fill = c.LeaderFill("lf-1", wallet, "BTC", "SELL", 100.0, 1.0, 1, "TEST")
    return SimpleNamespace(fill=fill, copy_side="SELL", intent_id="i1", sleeve_id=f"{wallet}|BTC")


def test_second_leader_same_coin_does_not_raise_owned(monkeypatch, tmp_path):
    rows = [
        {"leader_wallet": LEADER_A, "coin": "BTC", "side": "BUY", "fill_size": "1.0", "source": "COPY"},
        {"leader_wallet": LEADER_B, "coin": "BTC", "side": "BUY", "fill_size": "5.0", "source": "COPY"},
    ]
    monkeypatch.setattr(c, "LIVE_FILLS_CSV", _fills_file(tmp_path, rows))
    owned_a = c.SenderGateway._fill_proven_owned_strict(SimpleNamespace(), _intent(LEADER_A))
    assert owned_a == 1.0  # A's own 1.0, not A+B (6.0)


def test_other_leaders_fills_alone_prove_nothing_owned(monkeypatch, tmp_path):
    rows = [{"leader_wallet": LEADER_B, "coin": "BTC", "side": "BUY", "fill_size": "5.0", "source": "COPY"}]
    monkeypatch.setattr(c, "LIVE_FILLS_CSV", _fills_file(tmp_path, rows))
    assert c.SenderGateway._fill_proven_owned_strict(SimpleNamespace(), _intent(LEADER_A)) == 0.0


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
