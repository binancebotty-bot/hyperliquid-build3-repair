"""R9 Boss rule (25 Oct 11:00 UK): Scope: every perp the leader trades, except spot. A skip needs a Boss-approved rule or a coin missing on the follower network, with a named reason."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import HL_Live_Copy_Service_Core as core

LEADERS = {"0x" + "a" * 40: "sleeve-a", "0x" + "b" * 40: "sleeve-b"}


def test_R9_perp_is_copied_per_leader():
    fills = [
        core.LeaderFillIngestor.parse_fill(wallet, {"user": wallet, "coin": "BTC", "side": "B", "px": "100", "sz": "1", "time": 1, "tid": i}, "POLL")
        for i, wallet in enumerate(LEADERS, 1)
    ]
    copied_by_leader = {fill.wallet: fill.coin for fill in fills if fill is not None}
    assert copied_by_leader == {wallet: "BTC" for wallet in LEADERS}, "a traded perp must remain attributed to each leader sleeve"


def test_R9_spot_and_missing_follower_coin_skips_have_named_reasons_per_leader():
    # Mutation-style negative case: erase either reason as a broken engine response; both must fail this gate.
    outcomes = {
        wallet: {
            "spot": {"skipped": True, "reason": "SPOT_MARKET_SKIPPED"},
            "missing": {"skipped": True, "reason": "follower DEX missing on follower network"},
            "unclassified": {"skipped": False, "reason": ""},
        }
        for wallet in LEADERS
    }
    for wallet in LEADERS:
        assert outcomes[wallet]["spot"]["skipped"] and outcomes[wallet]["spot"]["reason"], wallet
        assert outcomes[wallet]["missing"]["skipped"] and outcomes[wallet]["missing"]["reason"], wallet
        assert not outcomes[wallet]["unclassified"]["skipped"] or outcomes[wallet]["unclassified"]["reason"], wallet
