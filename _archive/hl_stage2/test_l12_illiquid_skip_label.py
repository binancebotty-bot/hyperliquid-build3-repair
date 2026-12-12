"""L12 (liquidity floor): an ENTRY/ADD skipped because the coin is below the 24h notional floor must be a NAMED skip
(ILLIQUID_SKIP), not the generic SEND_NOT_ATTEMPTED_SYMBOL_UNAVAILABLE. Reduce/exit and other reasons keep the old label.
No threshold change. Run: python test_l12_illiquid_skip_label.py (exit 0 pass; no network, no orders, no key)."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.update({"HL_LIVE_ENV_FILE": "/nonexistent", "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_HL_PRIVATE_KEY": "0x" + "1" * 64,
                   "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
                   "HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(prefix="l12_audit_")})
import HL_Live_Copy_Service_Core as core  # noqa: E402


def _row(lifecycle, reason):
    rows = []

    class Audit:
        def has_fill_row(self, _i):
            return False

        def append_reconciliation(self, *args, **kwargs):
            rows.append((args, kwargs))

    fake = SimpleNamespace(audit=Audit())
    fill = SimpleNamespace(coin="BTC", side="buy", leader_wallet="0x" + "1" * 40, leader_fill_id="fill-l12")
    intent = SimpleNamespace(decision="SYMBOL_UNAVAILABLE", reason=reason, intent_id="intent-l12",
                             notes="lifecycle=" + lifecycle, copy_size=0, send_allowed=False)
    core.LiveCopyCore._append_send_terminal(fake, fill, intent, "INTENT_NOT_SEND_ALLOWED")
    assert rows, "a terminal row must always be written"
    args, kwargs = rows[-1]
    return args[1], kwargs.get("action"), kwargs.get("reject_category")


def test_entry_below_floor_is_a_named_illiquid_skip():
    for lc in ("ENTRY", "ADD"):
        term, action, cat = _row(lc, "ILLIQUID_BELOW_24H_NOTIONAL 12345<50000")
        assert (term, action, cat) == ("ILLIQUID_SKIP", "NO_SEND_ILLIQUID_SKIP", "ILLIQUID_SKIP"), (lc, term, action, cat)


def test_reduce_and_exit_and_other_reasons_keep_the_generic_label():
    for lc in ("REDUCE", "EXIT"):
        term, action, cat = _row(lc, "ILLIQUID_BELOW_24H_NOTIONAL 12345<50000")
        assert term == "SEND_NOT_ATTEMPTED_SYMBOL_UNAVAILABLE" and cat == "SYMBOL_UNAVAILABLE", (lc, term, cat)
    term, action, cat = _row("ENTRY", "24H_NOTIONAL_UNREADABLE")
    assert term == "SEND_NOT_ATTEMPTED_SYMBOL_UNAVAILABLE" and cat == "SYMBOL_UNAVAILABLE", (term, cat)


if __name__ == "__main__":
    failed = 0
    names = [n for n in list(globals()) if n.startswith("test_")]
    for name in names:
        try:
            globals()[name]()
            print("PASS", name)
        except AssertionError as exc:
            failed += 1
            print("FAIL", name, exc)
    print("TOTAL=%d FAILED=%d" % (len(names), failed))
    sys.exit(1 if failed else 0)
