"""Testnet liquidity floor and global-controls round trip (coordinator 05:40Z). Run: python -u test_core_liquidity_gate.py"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="liq_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LEADER_NETWORK": "testnet",
                   "HL_FOLLOWER_NETWORK": "testnet", "HL_LIVE_WS_ENABLED": "0"})
import HL_Live_Copy_Service_Core as c
import HL_Copy_App_SSOT as ui

R = []
def check(n, ok, d=""):
    R.append((n, bool(ok))); print(("PASS" if ok else "FAIL"), n, d); print("RESULT::%s_%s" % (n, "PASS" if ok else "FAIL"))

class Cfg:
    def __init__(self, gc):
        self.global_controls = gc
    liquidity_block = c.ConfigManager.liquidity_block

def cfg_with(gc):
    # global_controls is a property over config; build the same shape the engine reads
    obj = c.ConfigManager.__new__(c.ConfigManager)
    obj.config = {"global_controls": gc}
    return obj

# ---- normaliser round trip (save and load keep what they must) ----
saved = ui._normalise_global_controls({"symbol_blocklist": ["sol", " doge "], "min_24h_notional_usd": 5000, "send_mode": "ON"})
check("ROUNDTRIP_KEEPS_BLOCKLIST_UPPERCASED", saved["symbol_blocklist"] == ["SOL", "DOGE"], str(saved.get("symbol_blocklist")))
check("ROUNDTRIP_KEEPS_MIN_24H_NOTIONAL", saved["min_24h_notional_usd"] == 5000.0, str(saved.get("min_24h_notional_usd")))
check("ROUNDTRIP_KEEPS_UNOWNED_KEY", saved.get("send_mode") == "ON", str(saved.get("send_mode")))
again = ui._normalise_global_controls(saved)
check("ROUNDTRIP_IDEMPOTENT", again == saved)
check("NEW_KEY_DEFAULTS_TO_10000", ui._normalise_global_controls({})["min_24h_notional_usd"] == 10000.0)

# ---- engine: opens/adds blocked under the floor; closes never ----
c.DAY_VOLUME_FETCHER = lambda: {"BTC": 5000.0, "ETH": 20000.0}
cfg = cfg_with({"min_24h_notional_usd": 10000})
check("UNDER_FLOOR_BLOCKS_OPEN", cfg.liquidity_block("BTC")[0] is False and "ILLIQUID_BELOW_24H_NOTIONAL" in cfg.liquidity_block("BTC")[1])
check("ABOVE_FLOOR_ALLOWS_OPEN", cfg.liquidity_block("ETH") == (True, ""))
check("UNREADABLE_VOLUME_FAILS_CLOSED_FOR_OPENS", cfg.liquidity_block("NOPE")[0] is False and "UNREADABLE" in cfg.liquidity_block("NOPE")[1])
c.DAY_VOLUME_FETCHER = lambda: (_ for _ in ()).throw(RuntimeError("info down"))
c._DAY_NOTIONAL_CACHE.update(ms=0, vals={})
check("FETCH_ERROR_IS_UNREADABLE", cfg.liquidity_block("BTC")[0] is False)
c.DAY_VOLUME_FETCHER = lambda: {"BTC": 5000.0}
c._DAY_NOTIONAL_CACHE.update(ms=0, vals={})
check("FLOOR_ZERO_TURNS_IT_OFF", cfg_with({"min_24h_notional_usd": 0}).liquidity_block("BTC") == (True, ""))
check("UNSET_KEY_USES_10000_DEFAULT", cfg_with({}).liquidity_block("BTC")[0] is False)

failed = [n for n, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
raise SystemExit(1 if failed else 0)
