"""Held owed settlement fails closed when the sleeve is flat."""
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent))
import HL_Live_Copy_Service_Core as c


def _held_sender(sleeve):
    wallet = "0x" + "a" * 40
    sender = c.SenderGateway.__new__(c.SenderGateway)
    sender.owed = c.OwedCloseQueue(Path(tempfile.mkdtemp()) / "owed.json")
    sender._sleeve_now = lambda _intent: sleeve
    intent = SimpleNamespace(fill=SimpleNamespace(leader_wallet=wallet, coin="BTC"), copy_side="SELL")
    sender.owed.add(wallet, "BTC", "SELL", 0.8, "intent-1", 1, sleeve_after=0.5, held=True)
    return sender, intent, wallet


def test_zero_sleeve_keeps_held_owed_after_positive_drain():
    sender, intent, wallet = _held_sender(0.0)
    c.SenderGateway._settle_owed_drain(sender, intent, {"owed_drain": 0.3}, 0.3)
    assert sender.owed.get(wallet, "BTC")["owed"] == 0.8


def test_nonzero_sleeve_preserves_cap_settlement():
    sender, intent, wallet = _held_sender(0.5)
    c.SenderGateway._settle_owed_drain(sender, intent, {"owed_drain": 0.3}, 0.3)
    assert sender.owed.get(wallet, "BTC")["owed"] == 0.2
