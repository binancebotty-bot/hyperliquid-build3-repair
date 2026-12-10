"""Testnet liquidity floor and global-controls round trip (coordinator 05:40Z). Run: python -u test_core_liquidity_gate.py"""
import json, os, socket, subprocess, sys, tempfile, threading, time as _t
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="liq_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LEADER_NETWORK": "testnet",
                   "HL_FOLLOWER_NETWORK": "testnet", "HL_LIVE_WS_ENABLED": "0"})
import HL_Live_Copy_Service_Core as c
import HL_Copy_App_SSOT as ui

HERE = os.path.dirname(os.path.abspath(__file__))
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
check("NEW_KEY_UNSET_BY_DEFAULT_SO_MAINNET_STAYS_OFF", ui._normalise_global_controls({})["min_24h_notional_usd"] is None)
check("EXPLICIT_ZERO_SURVIVES_SAVE", ui._normalise_global_controls({"min_24h_notional_usd": 0})["min_24h_notional_usd"] == 0.0)

# ---- engine: opens/adds blocked under the floor; closes never ----
c.DAY_VOLUME_FETCHER = lambda: {"BTC": 5000.0, "ETH": 20000.0}
cfg = cfg_with({"min_24h_notional_usd": 10000})
check("UNDER_FLOOR_BLOCKS_OPEN", cfg.liquidity_block("BTC")[0] is False and "ILLIQUID_BELOW_24H_NOTIONAL" in cfg.liquidity_block("BTC")[1])
check("ABOVE_FLOOR_ALLOWS_OPEN", cfg.liquidity_block("ETH") == (True, ""))
# Ruling 10 Dec (Boss): an unreadable 24h notional never blocks a leader's own open or add; it copies with a CRITICAL alert.
check("UNREADABLE_VOLUME_COPIES_OPEN_WITH_CRITICAL", cfg.liquidity_block("NOPE")[0] is True and "CRITICAL" in cfg.liquidity_block("NOPE")[1])
c.DAY_VOLUME_FETCHER = lambda: (_ for _ in ()).throw(RuntimeError("info down"))
check("FETCH_ERROR_COPIES_OPEN_WITH_CRITICAL", cfg.liquidity_block("BTC")[0] is True and "CRITICAL" in cfg.liquidity_block("BTC")[1])
c.DAY_VOLUME_FETCHER = lambda: {"BTC": 5000.0}
check("FLOOR_ZERO_TURNS_IT_OFF", cfg_with({"min_24h_notional_usd": 0}).liquidity_block("BTC") == (True, ""))
check("UNSET_KEY_USES_10000_DEFAULT_ON_TESTNET", cfg_with({}).liquidity_block("BTC")[0] is False)
_net = c.FOLLOWER_NETWORK
c.FOLLOWER_NETWORK = "mainnet"
check("UNSET_KEY_IS_OFF_ON_MAINNET", cfg_with({}).liquidity_block("BTC") == (True, ""))
check("EXPLICIT_10000_STILL_BLOCKS_ON_MAINNET", cfg_with({"min_24h_notional_usd": 10000}).liquidity_block("BTC")[0] is False)
c.FOLLOWER_NETWORK = _net

# ---- hot path: a hung info endpoint never delays an entry (real hang: accepts, never answers) ----
hang = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
hang.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
hang.bind(("127.0.0.1", 0)); hang.listen(16)   # the kernel completes the connect; nothing ever reads or replies
HANG_URL = "http://127.0.0.1:%d/info" % hang.getsockname()[1]
c.DAY_VOLUME_FETCHER = None
c.HL_INFO_URL = HANG_URL
c._DAY_NOTIONAL_CACHE.update(ms=0, vals={})
t0 = _t.time(); outs = [cfg.liquidity_block("BTC") for _ in range(3)]; el = _t.time() - t0
check("HUNG_VOLUME_ENDPOINT_ADDS_NO_HOT_PATH_DELAY", el < 0.5 and all(o[0] is True for o in outs), "%.4fs for 3 entries (HTTP timeout %ss)" % (el, c.HTTP_TIMEOUT_SEC))
hang.close()

# ---- the refresher's real read path, against a stub info server, in a fresh process ----
class _Info(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.dumps([{"universe": [{"name": "BTC"}, {"name": "ETH"}, {"name": "DEADCOIN"}]},
                           [{"dayNtlVlm": "5000.5"}, {"dayNtlVlm": "20000"}, {"dayNtlVlm": "-1"}]]).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a):
        pass
srv = ThreadingHTTPServer(("127.0.0.1", 0), _Info)
threading.Thread(target=srv.serve_forever, daemon=True).start()
stub_url = "http://127.0.0.1:%d/info" % srv.server_address[1]
probe = (
    "import sys, json, time; sys.path.insert(0, sys.argv[1]);"
    "import HL_Live_Copy_Service_Core as c;"
    "c.DAY_VOLUME_FETCHER = None; c.HL_INFO_URL = sys.argv[2]; c.DAY_NOTIONAL_TTL_MS = 50; c.HTTP_TIMEOUT_SEC = 2;"
    "fetched = c._fetch_day_notional_vals();"
    "c._ensure_day_notional_refresher(); t0 = time.time();"
    "[time.sleep(0.02) for _ in range(250) if not c._DAY_NOTIONAL_CACHE.get('vals')];"
    "print(json.dumps({'fetched': fetched, 'cache': c._DAY_NOTIONAL_CACHE.get('vals'),"
    "  'btc': c.day_notional_usd('BTC'), 'dead': c.day_notional_usd('DEADCOIN'), 'missing': c.day_notional_usd('NOPE')}, sort_keys=True))"
)
r = subprocess.run([sys.executable, "-c", probe, HERE, stub_url], capture_output=True, text=True, timeout=120, env=dict(os.environ))
out = {}
try:
    out = json.loads(r.stdout.strip().splitlines()[-1])
except Exception as e:
    print("probe output:", r.stdout[-300:], r.stderr[-300:], e)
check("REFRESHER_FETCH_PARSES_STUB_INFO", out.get("fetched") == {"BTC": 5000.5, "ETH": 20000.0, "DEADCOIN": -1.0}, str(out.get("fetched")))
check("REFRESHER_THREAD_FILLS_CACHE", bool(out.get("cache")), str(out.get("cache")))
check("REFRESHER_VALUE_READS_BACK", out.get("btc") == 5000.5, str(out.get("btc")))
check("REFRESHER_NEGATIVE_VOLUME_IS_UNREADABLE", out.get("dead") is None, str(out.get("dead")))
check("REFRESHER_MISSING_COIN_IS_UNREADABLE", out.get("missing") is None, str(out.get("missing")))
srv.shutdown()

# ---- stale cache fails closed; fresh cache is used (in-process, no thread needed) ----
c.DAY_VOLUME_FETCHER = None
c.HL_INFO_URL = "http://127.0.0.1:9/info"   # refused at once; the refresher keeps the last good read
c._DAY_NOTIONAL_CACHE.update(ms=c.utc_now_ms() - c.DAY_NOTIONAL_STALE_MS - 60_000, vals={"BTC": 5000.0})
check("STALE_CACHE_COPIES_OPEN_WITH_CRITICAL", cfg.liquidity_block("BTC")[0] is True and "CRITICAL" in cfg.liquidity_block("BTC")[1])
c._DAY_NOTIONAL_CACHE.update(ms=c.utc_now_ms(), vals={"BTC": 5000.0})
check("FRESH_CACHE_IS_USED", cfg.liquidity_block("BTC")[0] is False and "ILLIQUID" in cfg.liquidity_block("BTC")[1])

failed = [n for n, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
if __name__ == "__main__":
    raise SystemExit(1 if failed else 0)


def test_recorded_checks_pass():
    # pytest: the checks ran at import; any recorded FAIL is a test failure. Script mode keeps its exit code.
    bad = [n for n, ok in R if not ok]
    assert not bad, "failed checks: %s" % bad
