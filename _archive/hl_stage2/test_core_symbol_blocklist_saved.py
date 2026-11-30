"""Testnet symbol blocklist: the 96 entries saved on the PC load, round-trip, and block opens/adds (not closes).
Source of the list: hermes-gpt-control PR #8 comment 7270412688 (read-only). Run: python -u test_core_symbol_blocklist_saved.py"""
import json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="blk_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LEADER_NETWORK": "testnet",
                   "HL_FOLLOWER_NETWORK": "testnet", "HL_LIVE_WS_ENABLED": "0"})
import HL_Live_Copy_Service_Core as c
import HL_Copy_App_SSOT as ui

R = []
def check(n, ok, d=""):
    R.append((n, bool(ok))); print(("PASS" if ok else "FAIL"), n, d); print("RESULT::%s_%s" % (n, "PASS" if ok else "FAIL"))

SAVED_96 = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_fixtures_blocklist_96.json")))
INFERRED_10 = {"ENA", "FARTCOIN", "HYPE", "ONDO", "PUMP", "TAO", "VVV", "XMR", "XPL", "ZEC"}

def cfg_with(gc):
    obj = c.ConfigManager.__new__(c.ConfigManager)
    obj.config = {"global_controls": gc}
    return obj

check("LIST_HAS_96_UNIQUE_ENTRIES", len(c.TESTNET_SYMBOL_BLOCKLIST) == 96 and len(set(c.TESTNET_SYMBOL_BLOCKLIST)) == 96,
      str(len(c.TESTNET_SYMBOL_BLOCKLIST)))
check("LIST_MATCHES_SAVED_96", c.TESTNET_SYMBOL_BLOCKLIST == SAVED_96)
check("INFERRED_10_ARE_IN_LIST", INFERRED_10 <= set(c.TESTNET_SYMBOL_BLOCKLIST))

# save / load round trip keeps the saved list exactly, and saving again changes nothing
saved_back = ui._normalise_global_controls({"symbol_blocklist": [s.lower() for s in SAVED_96]})
check("ROUNDTRIP_KEEPS_SAVED_96", saved_back["symbol_blocklist"] == SAVED_96, str(len(saved_back["symbol_blocklist"])))
check("ROUNDTRIP_IDEMPOTENT_96", ui._normalise_global_controls(saved_back) == saved_back)
check("UNSET_STAYS_UNSET_ON_SAVE", ui._normalise_global_controls({})["symbol_blocklist"] is None)
check("EXPLICIT_EMPTY_LIST_SURVIVES_SAVE", ui._normalise_global_controls({"symbol_blocklist": []})["symbol_blocklist"] == [])

# engine: opens/adds blocked for sample entries, including XYZ:MRVL; the saved list wins over the default
cfg_saved = cfg_with({"symbol_blocklist": SAVED_96})
for coin in ["XYZ:MRVL", "HYPE", "ZEC", "ONDO", "ENA"]:
    check("SAVED_LIST_BLOCKS_ADD_%s" % coin.replace(":", "_"), cfg_saved.is_symbol_allowed(coin) == (False, "SYMBOL_BLOCKED"),
          str(cfg_saved.is_symbol_allowed(coin)))
check("SAVED_LIST_LEAVES_UNLISTED_COIN_ALONE", cfg_saved.is_symbol_allowed("ETH") == (True, ""))
check("SAVED_EMPTY_LIST_TURNS_IT_OFF", cfg_with({"symbol_blocklist": []}).is_symbol_allowed("XYZ:MRVL") == (True, ""))

# unset on testnet: the list applies; on mainnet: off unless saved
check("UNSET_ON_TESTNET_BLOCKS_XYZ_MRVL", cfg_with({}).is_symbol_allowed("XYZ:MRVL") == (False, "SYMBOL_BLOCKED"))
_net = c.FOLLOWER_NETWORK
c.FOLLOWER_NETWORK = "mainnet"
check("UNSET_ON_MAINNET_IS_OFF", cfg_with({}).is_symbol_allowed("XYZ:MRVL") == (True, ""))
check("SAVED_LIST_STILL_BLOCKS_ON_MAINNET", cfg_saved.is_symbol_allowed("XYZ:MRVL") == (False, "SYMBOL_BLOCKED"))
c.FOLLOWER_NETWORK = _net

failed = [n for n, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
raise SystemExit(1 if failed else 0)
