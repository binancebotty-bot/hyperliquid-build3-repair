"""Global-controls blocklist in the UI: the form shows the effective list (96 on testnet when unset), and a save that
would clear a non-empty list is refused unless it says so explicitly. Run: python test_ui_blocklist_effective_and_clear_guard.py
Isolated temp config; no network, no orders."""
import json, os, sys, tempfile
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
tmp = Path(tempfile.mkdtemp(prefix="ui_blk_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp / "audit"), "HL_LIVE_AUTO_SEND_ENABLED": "0", "HL_LIVE_POLL_ENABLED": "0"})
import HL_Copy_App_SSOT as ui
from fastapi.testclient import TestClient

R = []
def check(n, ok, d=""):
    R.append((n, bool(ok))); print(("PASS" if ok else "FAIL"), n, d); print("RESULT::%s_%s" % (n, "PASS" if ok else "FAIL"))

SAVED_96 = json.loads((HERE / "test_fixtures_blocklist_96.json").read_text(encoding="utf-8"))
default = getattr(ui, "TESTNET_SYMBOL_BLOCKLIST_DEFAULT", None)
check("UI_HAS_96_TESTNET_DEFAULT", default == SAVED_96, str(len(default or [])))
import HL_Live_Copy_Service_Core as _core
check("UI_LIST_EQUALS_ENGINE_LIST", default == list(_core.TESTNET_SYMBOL_BLOCKLIST), "engine %d" % len(_core.TESTNET_SYMBOL_BLOCKLIST))
_net = ui.FOLLOWER_NETWORK
ui.FOLLOWER_NETWORK = "testnet"
check("UNSET_SHOWS_EFFECTIVE_96_ON_TESTNET", ui._global_controls_for_ui({}).get("symbol_blocklist") == SAVED_96)
ui.FOLLOWER_NETWORK = "mainnet"
check("UNSET_SHOWS_EMPTY_ON_MAINNET", ui._global_controls_for_ui({}).get("symbol_blocklist") == [])
ui.FOLLOWER_NETWORK = "testnet"
check("SAVED_EMPTY_SHOWS_EMPTY", ui._global_controls_for_ui({"symbol_blocklist": []}).get("symbol_blocklist") == [])

config_path = tmp / "live_config.json"
ui.LIVE_COPY_CONFIG_FILE = config_path
def seed(gc):
    config_path.write_text(json.dumps({"wallets": {}, "global_controls": gc}), encoding="utf-8")
def written_blocklist():
    return json.loads(config_path.read_text(encoding="utf-8"))["global_controls"].get("symbol_blocklist", "ABSENT")

with TestClient(ui.app) as client:
    seed({"send_mode": "OFF"})   # blocklist unset: effective 96 on testnet
    r = client.post("/api/global-controls", json={"symbol_blocklist": []})
    check("BLANK_SAVE_REFUSED_WHEN_EFFECTIVE_LIST_NON_EMPTY", r.status_code == 409, str(r.status_code))
    check("REFUSED_SAVE_LEAVES_CONFIG_UNCHANGED", written_blocklist() == "ABSENT", str(written_blocklist())[:60])

    r = client.post("/api/global-controls", json={"symbol_blocklist": SAVED_96})
    check("SAVE_OF_SHOWN_LIST_IS_ACCEPTED", r.status_code == 200 and written_blocklist() == SAVED_96)

    r = client.post("/api/global-controls", json={"symbol_blocklist": [], "confirm_clear_blocklist": True})
    check("CONFIRMED_CLEAR_IS_ACCEPTED", r.status_code == 200 and written_blocklist() == [], str(r.status_code))

    seed({"send_mode": "OFF", "symbol_blocklist": ["XYZ:MRVL"]})
    r = client.post("/api/global-controls", json={"max_order_notional_usd": 50})
    check("OMITTED_LIST_IS_KEPT", r.status_code == 200 and written_blocklist() == ["XYZ:MRVL"], str(written_blocklist()))

check("PAGE_HAS_CLEAR_CONFIRMATION", "confirm_clear_blocklist" in (HERE / "HL_Copy_App_SSOT.py").read_text(encoding="utf-8-sig"))
ui.FOLLOWER_NETWORK = _net

failed = [n for n, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
raise SystemExit(1 if failed else 0)
