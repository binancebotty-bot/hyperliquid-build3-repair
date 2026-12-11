#!/usr/bin/env python3
"""XYZ cancel symbol resolution (12-11). The cancel path raised "symbol unresolved for cancel: XYZ:EUR" forever
for a resting entry that had already filled. _fetch_builder_meta latches a DEX as fetched before it fetches, and
the resolver never fetches a latched DEX again, so a market listed after the first fetch can never resolve.
Fix under test: a cancel that cannot resolve a prefixed coin forces one refresh of that DEX (at most once per
60 s per DEX) and resolves again.

Run: python test_xyz_cancel_symbol_20261211.py   # RESULT:: markers, exit 0/1. No network, no orders.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if (detail and not cond) else ""))


def main() -> None:
    tmp = tempfile.mkdtemp(prefix="xyz_cancel_")
    os.environ["HL_LIVE_AUDIT_DIR"] = tmp
    os.environ["HL_LIVE_HL_PRIVATE_KEY"] = ""  # no real sender: the test never reaches the exchange
    import HL_Live_Copy_Service_Core as c

    gw = object.__new__(c.SenderGateway)
    gw._meta_cache = {}
    gw._index_cache = {}
    gw._asset_snapshot_loaded = True
    gw._meta_fetched = True
    gw._core_meta_fetched = True
    gw._builder_meta_fetched = {"xyz": True}  # latched before XYZ:EUR was listed
    gw._alert_unknown_asset = lambda *a, **k: None
    calls = []

    def fake_fetch(dex_name: str) -> None:
        calls.append(dex_name)
        if dex_name == "xyz":
            gw._meta_cache["XYZ:EUR"] = {
                "canonical_coin": "XYZ:EUR", "canonical_symbol": "XYZ:EUR", "sdk_coin": "xyz:EUR",
                "symbol_source": "builder_meta", "perp_dex": "xyz", "perp_dexs": ["", "xyz"],
                "tradable_by_sender": True, "szDecimals": 1, "price_max_decimals": 4,
            }

    gw._fetch_builder_meta = fake_fetch

    def resolves(raw: str) -> bool:
        try:
            gw._exchange_client_for_coin(raw)
            return True
        except ValueError as exc:
            return "symbol unresolved" not in str(exc)

    # 1. A latched DEX whose listing appeared later must resolve on the cancel path.
    check("latched_dex_listing_resolves_for_cancel", resolves("XYZ:EUR"), "still 'symbol unresolved'")
    check("refresh_forced_exactly_once", calls == ["xyz"], f"fetch calls={calls}")

    # 2. A second cancel attempt inside the 60 s window must not refetch every cycle.
    calls.clear()
    gw._meta_cache.pop("XYZ:EUR", None)  # still missing: the refresh is rate-limited
    resolves("XYZ:EUR")
    check("refresh_rate_limited_within_window", calls == [], f"fetch calls={calls}")

    failed = [n for n, ok in RESULTS if not ok]
    print("RESULT::SUMMARY_%d_of_%d" % (len(RESULTS) - len(failed), len(RESULTS)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
