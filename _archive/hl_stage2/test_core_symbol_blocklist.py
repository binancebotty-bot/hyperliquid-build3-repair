"""Symbol blocklist (header Global Controls): a saved list blocks opens and adds only; closes are never blocked here.
Unset means no list, on testnet and mainnet. Run: python -u test_core_symbol_blocklist.py"""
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

def cfg_with(gc):
    obj = c.ConfigManager.__new__(c.ConfigManager)
    obj.config = {"global_controls": gc}
    return obj

# no default list: unset blocks nothing, on testnet and on mainnet
check("UNSET_BLOCKS_NOTHING_ON_TESTNET", cfg_with({}).is_symbol_allowed("XYZ:MRVL") == (True, "") and c.effective_symbol_blocklist({}) == [])
_net = c.FOLLOWER_NETWORK
c.FOLLOWER_NETWORK = "mainnet"
check("UNSET_BLOCKS_NOTHING_ON_MAINNET", cfg_with({}).is_symbol_allowed("HYPE") == (True, ""))
c.FOLLOWER_NETWORK = _net

# a saved list blocks opens and adds for those symbols and nothing else
gc = {"symbol_blocklist": ["XYZ:MRVL", "HYPE"]}
check("SAVED_LIST_BLOCKS_XYZ_MRVL", cfg_with(gc).is_symbol_allowed("XYZ:MRVL") == (False, "SYMBOL_BLOCKED"))
check("SAVED_LIST_BLOCKS_HYPE", cfg_with(gc).is_symbol_allowed("hype") == (False, "SYMBOL_BLOCKED"))
check("SAVED_LIST_LEAVES_UNLISTED_COIN_ALONE", cfg_with(gc).is_symbol_allowed("ETH") == (True, ""))
check("SAVED_EMPTY_LIST_TURNS_IT_OFF", cfg_with({"symbol_blocklist": []}).is_symbol_allowed("HYPE") == (True, ""))

# the header save writes the key the engine reads: UI save -> file -> engine config
config_path = tmp / "live_config.json"
config_path.write_text(json.dumps({"wallets": {}, "global_controls": {"send_mode": "OFF"}}), encoding="utf-8")
ui.LIVE_COPY_CONFIG_FILE = config_path
from fastapi.testclient import TestClient
with TestClient(ui.app) as client:
    r = client.post("/api/global-controls", json={"symbol_blocklist": ["eth"]})
saved = json.loads(config_path.read_text(encoding="utf-8"))["global_controls"]
check("HEADER_SAVE_WRITES_LIST", r.status_code == 200 and saved.get("symbol_blocklist") == ["ETH"], str(saved.get("symbol_blocklist")))
engine_cfg = c.ConfigManager(config_path)
check("ENGINE_READS_HEADER_SAVED_LIST_AND_BLOCKS_ADD", engine_cfg.is_symbol_allowed("ETH") == (False, "SYMBOL_BLOCKED"))

# round trip through the normaliser keeps the saved list
check("ROUNDTRIP_KEEPS_LIST", ui._normalise_global_controls({"symbol_blocklist": ["xyz:mrvl"]})["symbol_blocklist"] == ["XYZ:MRVL"])

failed = [n for n, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
if __name__ == "__main__":
    raise SystemExit(1 if failed else 0)


def test_recorded_checks_pass():
    # pytest: the checks ran at import; any recorded FAIL is a test failure. Script mode keeps its exit code.
    bad = [n for n, ok in R if not ok]
    assert not bad, "failed checks: %s" % bad
