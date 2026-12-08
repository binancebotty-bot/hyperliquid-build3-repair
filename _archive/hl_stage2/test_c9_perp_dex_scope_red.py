"""C9 (red-first): every perp market a leader trades joins the follower DEX scope; spot markets do not.

Run in isolation: env -u PYTHONPATH PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python test_c9_perp_dex_scope_red.py < /dev/null
"""
import os, sys, tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="c9_perp_dex_scope_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
    "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0",
    "HL_LIVE_HL_PRIVATE_KEY": "test-stub-key",
})
os.environ.pop("HL_FOLLOWER_DEXES", None)
import HL_Live_Copy_Service_Core as c

RESULTS = []
def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print("RESULT::%s_%s" % (name, "PASS" if ok else "FAIL"))
    if detail and not ok:
        print("DETAIL::%s" % detail)

# Known DEXes on the follower network, and a stub for the lookup so the test never touches the network.
c._follower_dex_names = lambda: {"xyz", "flx"}

# C9a: a HIP-3 perp fill from a leader adds its DEX to the scope.
c._LEARNED_DEXES.clear()
c.learn_follower_dex("xyz:GOLD")
scope = c.follower_dex_scope()
check("C9A_HIP3_PERP_DEX_JOINS_SCOPE", "xyz" in scope, scope)

# C9b: a default-DEX perp (BTC, no DEX prefix) is already covered by the default "" entry and adds nothing spurious.
c._LEARNED_DEXES.clear()
c.learn_follower_dex("BTC")
check("C9B_DEFAULT_PERP_ADDS_NO_DEX", c._LEARNED_DEXES == set(), c._LEARNED_DEXES)

# C9c: a spot market must not add a DEX to the scope. Spot coins show as "@N" or "PURR/USDC".
c._LEARNED_DEXES.clear()
c.learn_follower_dex("@107")
c.learn_follower_dex("PURR/USDC")
check("C9C_SPOT_MARKET_NOT_A_DEX", c._LEARNED_DEXES == set(), c._LEARNED_DEXES)

# C9d: a learned DEX that the follower network does not have is left out (not read), and that is logged.
c._LEARNED_DEXES.clear()
c.learn_follower_dex("io:BTC")
scope_missing = c.follower_dex_scope()
check("C9D_LEADER_ONLY_DEX_LEFT_OUT_ON_FOLLOWER", "io" not in scope_missing, scope_missing)

# C9e: the default DEX is always in the scope, even with nothing learned.
c._LEARNED_DEXES.clear()
check("C9E_DEFAULT_DEX_ALWAYS_IN_SCOPE", "" in c.follower_dex_scope())

print("TOTAL=%d FAILED=%d" % (len(RESULTS), RESULTS.count(False)))
sys.exit(0 if all(RESULTS) else 1)
