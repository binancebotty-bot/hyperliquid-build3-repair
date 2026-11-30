"""Global-controls blocklist in the UI (header Global Controls): the saved list is shown; a save that would clear a
non-empty list is refused unless it says so; the input sits in the header controls. Run:
python test_ui_blocklist_effective_and_clear_guard.py   (isolated temp config; no network, no orders)"""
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

_net = ui.FOLLOWER_NETWORK
for net in ("testnet", "mainnet"):
    ui.FOLLOWER_NETWORK = net
    check("UNSET_SHOWS_EMPTY_ON_%s" % net.upper(), ui._global_controls_for_ui({}).get("symbol_blocklist") == [])
ui.FOLLOWER_NETWORK = _net
check("SAVED_LIST_IS_SHOWN", ui._global_controls_for_ui({"symbol_blocklist": ["xyz:mrvl"]}).get("symbol_blocklist") == ["XYZ:MRVL"])
check("SAVED_EMPTY_SHOWS_EMPTY", ui._global_controls_for_ui({"symbol_blocklist": []}).get("symbol_blocklist") == [])

config_path = tmp / "live_config.json"
ui.LIVE_COPY_CONFIG_FILE = config_path
def seed(gc):
    config_path.write_text(json.dumps({"wallets": {}, "global_controls": gc}), encoding="utf-8")
def written_blocklist():
    return json.loads(config_path.read_text(encoding="utf-8"))["global_controls"].get("symbol_blocklist", "ABSENT")

with TestClient(ui.app) as client:
    seed({"send_mode": "OFF", "symbol_blocklist": ["XYZ:MRVL", "HYPE"]})
    r = client.post("/api/global-controls", json={"symbol_blocklist": []})
    check("BLANK_SAVE_REFUSED_WHEN_LIST_NON_EMPTY", r.status_code == 409, str(r.status_code))
    check("REFUSED_SAVE_LEAVES_LIST_UNCHANGED", written_blocklist() == ["XYZ:MRVL", "HYPE"], str(written_blocklist()))

    r = client.post("/api/global-controls", json={"symbol_blocklist": ["XYZ:MRVL", "HYPE", "ETH"]})
    check("ADD_FROM_HEADER_IS_SAVED", r.status_code == 200 and written_blocklist() == ["XYZ:MRVL", "HYPE", "ETH"], str(written_blocklist()))

    r = client.post("/api/global-controls", json={"symbol_blocklist": [], "confirm_clear_blocklist": True})
    check("CONFIRMED_CLEAR_IS_ACCEPTED", r.status_code == 200 and written_blocklist() == [], str(r.status_code))

    seed({"send_mode": "OFF"})
    r = client.post("/api/global-controls", json={"symbol_blocklist": []})
    check("BLANK_SAVE_ON_UNSET_IS_ACCEPTED", r.status_code == 200, str(r.status_code))

    seed({"send_mode": "OFF", "symbol_blocklist": ["XYZ:MRVL"]})
    r = client.post("/api/global-controls", json={"max_order_notional_usd": 50})
    check("OMITTED_LIST_IS_KEPT", r.status_code == 200 and written_blocklist() == ["XYZ:MRVL"], str(written_blocklist()))

src = (HERE / "HL_Copy_App_SSOT.py").read_text(encoding="utf-8-sig")
check("PAGE_HAS_CLEAR_CONFIRMATION", "confirm_clear_blocklist" in src)
header_at = src.find('class="lc-header-actions"')
check("BLOCKLIST_INPUT_IS_IN_HEADER_CONTROLS", header_at > 0 and src.find('id="gcBlocklist"') > header_at and src.find('id="lcGcToggle"') > header_at)

failed = [n for n, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
if __name__ == "__main__":
    raise SystemExit(1 if failed else 0)


def test_recorded_checks_pass():
    # pytest: the checks ran at import; any recorded FAIL is a test failure. Script mode keeps its exit code.
    bad = [n for n, ok in R if not ok]
    assert not bad, "failed checks: %s" % bad
