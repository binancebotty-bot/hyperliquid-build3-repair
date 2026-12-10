"""Per-leader sleeve integrity: each leader's sleeve on a coin must match that leader's own fill-proven real position
(raw leader fills). Coin-level netting is never accepted as proof (Boss 12-08: phantom 0x8067 BTC short sleeve while the
leader was long). A mismatch must surface in the integrity payload as RED with a named reason.
Run: python test_sleeve_leader_integrity_20261210.py"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("HL_LIVE_ENV_FILE", str(Path(__file__).resolve().parent / "no-env-file"))
import HL_Live_Copy_Service_Core as c

LEADER_A = "0x" + "a" * 40
LEADER_B = "0x" + "b" * 40


def _raw(wallet, coin, side, size):
    return {"fill_id": f"{wallet}-{coin}-{side}-{size}", "wallet": wallet, "coin": coin, "side": side, "size": str(size)}


def _sleeves(wallet, coin, signed):
    return {wallet: {coin: {"signed_size": signed, "direction": "LONG" if signed > 0 else "SHORT"}}}


def test_phantom_short_sleeve_while_leader_long_is_mismatch():
    net = c.leader_net_from_raw_fills([_raw(LEADER_A, "BTC", "BUY", 0.5)])
    rows = c.sleeve_leader_mismatches(_sleeves(LEADER_A, "BTC", -0.0043), net)
    assert len(rows) == 1
    assert rows[0]["reason"] == "SIGN_MISMATCH"
    assert rows[0]["leader_wallet"] == LEADER_A and rows[0]["coin"] == "BTC"


def test_sleeve_with_leader_flat_or_no_fills_is_mismatch():
    rows = c.sleeve_leader_mismatches(_sleeves(LEADER_A, "ETH", 1.0), {})
    assert len(rows) == 1 and rows[0]["reason"] == "LEADER_FLAT_OR_UNPROVEN"


def test_sleeve_larger_than_leader_position_is_mismatch():
    net = c.leader_net_from_raw_fills([_raw(LEADER_A, "BTC", "BUY", 0.5)])
    rows = c.sleeve_leader_mismatches(_sleeves(LEADER_A, "BTC", 0.75), net)
    assert len(rows) == 1 and rows[0]["reason"] == "SLEEVE_EXCEEDS_LEADER"


def test_matching_sleeve_is_clean():
    net = c.leader_net_from_raw_fills([_raw(LEADER_A, "BTC", "SELL", 0.5), _raw(LEADER_A, "BTC", "SELL", 0.25)])
    assert c.sleeve_leader_mismatches(_sleeves(LEADER_A, "BTC", -0.75), net) == []


def test_coin_netting_across_leaders_does_not_hide_a_phantom_sleeve():
    # Coin net is zero (A short 1, B long 1) but A's own sleeve says long 1: must still fail for A.
    net = c.leader_net_from_raw_fills([_raw(LEADER_A, "BTC", "SELL", 1.0), _raw(LEADER_B, "BTC", "BUY", 1.0)])
    rows = c.sleeve_leader_mismatches(_sleeves(LEADER_A, "BTC", 1.0), net)
    assert len(rows) == 1 and rows[0]["reason"] == "SIGN_MISMATCH"


def test_zero_sleeve_is_never_a_mismatch():
    assert c.sleeve_leader_mismatches(_sleeves(LEADER_A, "BTC", 0.0), {}) == []


def test_payload_carries_sleeve_mismatch_and_goes_red(monkeypatch, tmp_path):
    manual = tmp_path / "manual_live_positions.json"
    manual.write_text('{"by_wallet": {"%s": {"BTC": {"signed_size": -0.0043}}}}' % LEADER_A, encoding="utf-8")
    raw = tmp_path / "raw_live_fills.csv"
    raw.write_text("fill_id,wallet,coin,side,size\nf1,%s,BTC,BUY,0.5\n" % LEADER_A, encoding="utf-8")
    monkeypatch.setattr(c, "MANUAL_LIVE_POSITIONS_FILE", manual)
    monkeypatch.setattr(c, "RAW_LEADER_FILLS_CSV", raw)
    payload = c.build_live_integrity_status()
    found = payload["position_assignment"]["sleeve_leader_mismatches"]
    assert [r["reason"] for r in found] == ["SIGN_MISMATCH"]
    assert payload["status"] == "RED"
    assert any("sleeve/leader mismatch" in r for r in payload["reasons"])


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
