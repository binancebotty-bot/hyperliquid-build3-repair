#!/usr/bin/env python3
"""UI open positions must include HIP-3 (XYZ) DEX positions, not only default perps. Red first (20261211)."""
import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["HL_LIVE_ENV_FILE"] = "/nonexistent"
import HL_Copy_App_SSOT as A
R = []
def check(n, ok): R.append(bool(ok)); print("RESULT::", n, "PASS" if ok else "FAIL")
default_raw = {"assetPositions": [{"position": {"coin": "BTC", "szi": "0.002"}}]}
xyz_raw = {"assetPositions": [{"position": {"coin": "xyz:EUR", "szi": "11.1"}}]}
merged = A.merge_asset_positions(default_raw, [xyz_raw])
coins = [i["position"]["coin"] for i in merged["assetPositions"]]
check("merge keeps default perps and adds XYZ EUR", coins == ["BTC", "xyz:EUR"])
check("merge with no DEX reads leaves default perps", A.merge_asset_positions(default_raw, [])["assetPositions"] == default_raw["assetPositions"])
A.DEX_CLEARINGHOUSE_FETCHER = lambda account, dex: xyz_raw if dex == "xyz" else {"assetPositions": []}
A.DEX_NAMES_FETCHER = lambda: ["xyz"]
got = A._fetch_all_dex_raws("0xabc")
check("fetch helper reads each perp DEX", len(got) == 1 and got[0]["assetPositions"][0]["position"]["coin"] == "xyz:EUR")
print("TOTAL=%d FAILED=%d" % (len(R), R.count(False))); sys.exit(1 if False in R else 0)
