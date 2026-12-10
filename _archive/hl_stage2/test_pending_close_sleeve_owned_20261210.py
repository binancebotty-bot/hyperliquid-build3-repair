"""Red-first: _pending_close_eligible uses THIS leader's sleeve and fill-proven ownership only (Boss 2026-12-07 sleeve-cap
rule). The account's aggregate net must not cap, clear, or veto a netted close. Unknown ownership keeps the pending balance;
only a confirmed zero (fills read, nothing owned) and a flat sleeve may clear it.
Run: python -I -u test_pending_close_sleeve_owned_20261210.py   (from _archive/hl_stage2)"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
os.environ.setdefault("HL_LIVE_AUDIT_DIR", tempfile.mkdtemp(prefix="pc_sleeve_owned_"))
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as core  # noqa: E402

WALLET = "leader"
COIN = "BTC"


def exit_intent(copy_side="SELL", size=4.0):
    fill = core.LeaderFill("fill-pc-sleeve", WALLET, COIN, "SELL", 1.0, size, 1, "TEST")
    return core.Intent(
        intent_id="intent-pc-sleeve", fill=fill, copy_side=copy_side, copy_size=size, copy_notional=size,
        wallet_mode="LIVE", copy_mode="fixed", decision="EXIT_ALLOWED", reason="EXIT", sleeve_id="leader|BTC",
        position_id="position-pc-sleeve", position_direction_before="LONG", wallet_position_before=10.0,
        coin_net_before=10.0, reduce_only_intended=True, reduce_only_sent_planned=True,
    )


class Pending:
    def __init__(self):
        self.cleared = []

    def clear(self, wallet, coin):
        self.cleared.append((wallet, coin))

    def balance(self, wallet, coin):
        return 0.0


def gateway(sleeve, ex_net, led_net, cleared_log):
    pending = Pending()
    g = SimpleNamespace(
        _persisted_exchange_positions=lambda: ({COIN: ex_net}, ""),
        ledger=SimpleNamespace(sleeve=lambda w, c: {"signed_size": sleeve}, coin_net=lambda c: led_net),
        pending_close=pending,
    )
    g._pending = pending
    return g


class PendingCloseSleeveOwnedTests(unittest.TestCase):
    def run_eligible(self, *, sleeve, ex_net, led_net, owned, size=4.0):
        g = gateway(sleeve, ex_net, led_net, None)
        real = core.SenderGateway._fill_proven_owned_strict
        core.SenderGateway._fill_proven_owned_strict = lambda _self, _intent: owned
        try:
            result = core.SenderGateway._pending_close_eligible(g, exit_intent(size=size), size)
        finally:
            core.SenderGateway._fill_proven_owned_strict = real
        return result, g._pending.cleared

    def test_netted_close_is_not_vetoed_by_aggregate_short(self):
        # Our long sleeve 10 closes 4; another leader's sleeve nets the account to -5. The close is ours and must be eligible.
        result, _ = self.run_eligible(sleeve=10.0, ex_net=-5.0, led_net=-5.0, owned=10.0)
        # The function returns the cap (our sleeve/ownership, 10); the caller takes min(close size, cap).
        self.assertEqual(result, 10.0, "netted close vetoed or capped by aggregate net")

    def test_aggregate_flat_does_not_clear_owned_pending(self):
        # Account reads flat only because another sleeve offsets ours. Our owned balance must not be cleared.
        result, cleared = self.run_eligible(sleeve=10.0, ex_net=0.0, led_net=0.0, owned=10.0)
        self.assertEqual(cleared, [], "aggregate flat cleared an owned pending balance")
        self.assertEqual(result, 10.0)

    def test_cap_is_this_leaders_fill_proven_ownership(self):
        result, _ = self.run_eligible(sleeve=10.0, ex_net=50.0, led_net=50.0, owned=3.0, size=8.0)
        self.assertEqual(result, 3.0, "cap must be the fill-proven owned size, not the aggregate or sleeve")

    def test_unknown_ownership_keeps_pending_and_blocks(self):
        result, cleared = self.run_eligible(sleeve=0.0, ex_net=0.0, led_net=0.0, owned=None)
        self.assertIsNone(result)
        self.assertEqual(cleared, [], "unknown ownership cleared pending")

    def test_confirmed_zero_and_flat_sleeve_clears(self):
        result, cleared = self.run_eligible(sleeve=0.0, ex_net=0.0, led_net=0.0, owned=0.0)
        self.assertIsNone(result)
        self.assertEqual(cleared, [("leader", "BTC")])

    def test_ledger_flat_but_fills_show_owned_does_not_clear(self):
        result, cleared = self.run_eligible(sleeve=0.0, ex_net=0.0, led_net=0.0, owned=2.0)
        self.assertIsNone(result)
        self.assertEqual(cleared, [], "ledger lag cleared an owned balance")


if __name__ == "__main__":
    unittest.main(verbosity=2)
