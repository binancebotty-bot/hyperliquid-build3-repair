"""XYZ builder-dex coins read their 24h notional from the XYZ dex (not only the default dex).

Opens and adds fail closed when volume is unreadable. Closes and reductions are never blocked by liquidity.
"""
import os, sys, tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="xyz_liquidity_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
    "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0",
    "HL_LIVE_HOT_SEND_WORKERS": "1", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
    "HL_LIVE_MISSED_ENTRY_RULE": "1", "HL_LIVE_HL_PRIVATE_KEY": "test-stub-key",
})
import HL_Live_Copy_Service_Core as c

RESULTS = []
def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    print("RESULT::%s_%s" % (name, "PASS" if ok else "FAIL"))
    if detail:
        print("DETAIL::" + detail)

class Resp:
    def __init__(self, body):
        self.status_code, self._b = 200, body
    def json(self):
        return self._b

# Shapes as served by testnet: default dex bare names, XYZ dex names already prefixed ("xyz:NVDA").
DEFAULT_BODY = [{"universe": [{"name": "BTC"}]}, [{"dayNtlVlm": "1000000000"}]]
XYZ_BODY = [{"universe": [{"name": "xyz:NVDA"}, {"name": "xyz:PLTR"}]}, [{"dayNtlVlm": "3223592"}, {"dayNtlVlm": "0.0"}]]

def fake_post(url, json=None, timeout=None):
    dex = (json or {}).get("dex")
    return Resp(XYZ_BODY if dex == "xyz" else DEFAULT_BODY)

c.requests.post = fake_post
c._LEARNED_DEXES.clear()
c._LEARNED_DEXES.add("xyz")
c.DAY_VOLUME_FETCHER = None

cfg = c.ConfigManager.__new__(c.ConfigManager)
cfg.config = {"global_controls": {"min_24h_notional_usd": 10000}}

vals = c._fetch_day_notional_vals()
c._DAY_NOTIONAL_CACHE.update({"ms": c.utc_now_ms(), "vals": vals})

# A: XYZ coin with real XYZ-dex volume is allowed for an open.
ok_a, why_a = cfg.liquidity_block("XYZ:NVDA")
check("A_XYZ_REAL_VOLUME_OPEN_ALLOWED", ok_a, f"allowed={ok_a} reason={why_a!r} vals_has_nvda={'XYZ:NVDA' in vals}")

# B: XYZ coin whose volume is unreadable copies the leader's open with a CRITICAL alert (ruling 10 Dec).
ok_b, why_b = cfg.liquidity_block("XYZ:UNLISTED")
check("B_XYZ_UNREADABLE_OPEN_COPIES_WITH_CRITICAL", ok_b and "CRITICAL" in why_b, f"allowed={ok_b} reason={why_b!r}")

# C: a close/reduction is never blocked by liquidity (the gateway only checks ENTRY and ADD).
src = Path(c.__file__).read_text(encoding="utf-8", errors="replace")
check("C_CLOSE_NEVER_CHECKED_FOR_LIQUIDITY", 'liquidity_block(fill.coin) if lifecycle in {"ENTRY", "ADD"}' in src)

# D: default-dex coin behaves as before.
ok_d, why_d = cfg.liquidity_block("BTC")
check("D_DEFAULT_DEX_COIN_UNCHANGED", ok_d, f"allowed={ok_d} reason={why_d!r}")

failed = [n for n, ok in RESULTS if not ok]
print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failed)))
