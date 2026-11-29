"""AREA B: API payload -> actual renderBanner/renderCards JavaScript, offline."""
import json
import os
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = Path(os.environ.get("AREA_B_SOURCE", HERE / "HL_Copy_App_SSOT.py"))


def _payload(**overrides):
    value = {
        "follower_network": "testnet",
        "status_banner": {"account_value": 1234.5, "net_pnl_since_start": -12.34,
                           "open_positions": 2, "send_mode": "OFF"},
        "live_top_status": {},
        "exchange_account_snapshot": {"available": True, "unrealized_pnl": 45.67,
                                      "realized_pnl_selected": -8.9,
                                      "open_positions": [{"coin": "BTC"}, {"coin": "ETH"}]},
        "pnl_tally": {"available": False},
        "manual_live_summary": {"manual_live_exposure_estimate": 250},
    }
    value.update(overrides)
    return value


def _render(payload, monkeypatch):
    import HL_Copy_App_SSOT as ui
    monkeypatch.setattr(ui, "_live_audit_summary", lambda: payload)
    from fastapi.testclient import TestClient
    ui._AUDIT_SUMMARY_CACHE.clear()
    response = TestClient(ui.app).get("/api/live-audit-summary")
    assert response.status_code == 200
    server_payload = response.json()
    source = SOURCE.read_text(encoding="utf-8-sig")
    script = source[source.index("function renderCards(){"):source.index("function renderTopStatus(){")]
    script += source[source.index("function renderBanner(){"):source.index("function renderTally(){")]
    script += source[source.index("function signCls(v){"):source.index("function pnlLabel(", source.index("function signCls(v){"))]
    harness = r"""
const lcAudit=JSON.parse(process.env.AREA_B_PAYLOAD);
const els={}; const root={querySelector:s=>els[s]||(els[s]={innerHTML:'',textContent:'',className:'',title:''})};
const h=v=>String(v==null?'':v).replace(/[&<>\"']/g,'');
const dash=()=>'<span class=\"lc-grey\">—</span>';
const moneyFmt=v=>v!=null?'$'+Number(v).toLocaleString(undefined,{maximumFractionDigits:2}):null;
const fmtWhen=()=> '—',
 signedMoney=v=>v==null?null:(v>0?'+':v<0?'−':'')+'$'+Math.abs(Number(v)).toFixed(2);
const levelCls=()=>''; function renderGraph(){}
""" + script + "\nrenderCards();renderBanner();console.log(JSON.stringify(els));"
    env = dict(os.environ, AREA_B_PAYLOAD=json.dumps(server_payload))
    result = subprocess.run(["node", "-e", harness], capture_output=True, text=True, env=env)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _empty_fixture(tmp_path, monkeypatch):
    os.environ.pop("HL_LIVE_HL_ACCOUNT_ADDRESS", None)
    os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp_path), "HL_FOLLOWER_NETWORK": "testnet",
                       "HL_LIVE_ENV_FILE": str(tmp_path / "absent-env-file")})


def _run(payload, monkeypatch, tmp_path):
    _empty_fixture(tmp_path, monkeypatch)
    return _render(payload, monkeypatch)


def _text(html):
    import re
    return re.sub(r"<[^>]*>", "", html)



def test_unreadable_positions_render_dash_not_zero(tmp_path, monkeypatch):
    payload = _payload(status_banner={"open_positions": None},
                      exchange_account_snapshot={"available": False, "open_positions": None})
    out = _run(payload, monkeypatch, tmp_path)
    assert _text(out["#lcBannerOpen"]["innerHTML"]) == "—"
    assert _card(out["#lcRealCards"]["innerHTML"], "Open Positions") == "—"


def test_unknown_values_render_dash_not_numeric_zero(tmp_path, monkeypatch):
    payload = _payload(status_banner={"account_value": None, "net_pnl_since_start": None,
                                     "open_positions": None},
                       exchange_account_snapshot={"available": False, "unrealized_pnl": None,
                                                  "realized_pnl_selected": None, "open_positions": None})
    out = _run(payload, monkeypatch, tmp_path)
    assert _card(out["#lcRealCards"]["innerHTML"], "Open positions PL (unrealised)") == "—"
    assert _card(out["#lcRealCards"]["innerHTML"], "Closed PL (realised)") == "—"
    assert _card(out["#lcRealCards"]["innerHTML"], "Open Positions") == "—"
    assert _text(out["#lcBannerAcct"]["innerHTML"]) == "—"

def _card(html, label):
    import re
    match = re.search(r"<div class=\"label\">" + re.escape(label) + r"</div><div class=\"value[^>]*>(.*?)</div>", html)
    assert match, html
    return _text(match.group(1))


def test_known_nonzero_pnl_keeps_correct_sign(tmp_path, monkeypatch):
    out = _run(_payload(), monkeypatch, tmp_path)
    cards = out["#lcRealCards"]["innerHTML"]
    upnl = _card(cards, "Open positions PL (unrealised)")
    rpnl = _card(cards, "Closed PL (realised)")
    assert upnl.startswith("$45.67") and "lc-pos" in cards
    assert rpnl.startswith("$-8.9") and "lc-neg" in cards


def test_readable_open_position_count_matches_payload_list(tmp_path, monkeypatch):
    positions = [{"coin": c} for c in ("BTC", "ETH", "SOL")]
    payload = _payload(status_banner={"open_positions": len(positions)},
                       exchange_account_snapshot={"available": True, "open_positions": positions})
    out = _run(payload, monkeypatch, tmp_path)
    assert _card(out["#lcRealCards"]["innerHTML"], "Open Positions") == str(len(positions))
    assert _text(out["#lcBannerOpen"]["innerHTML"]) == str(len(positions))
