"""Dynamic wallet/detail/positions UI contract tests; no network or engine imports."""
import json
import os
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = Path(os.environ.get("G3_UI_SOURCE", HERE / "HL_Copy_App_SSOT.py"))


def _function(source, name, next_name):
    start = source.index(f"function {name}(")
    end = source.index(f"function {next_name}(", start)
    return source[start:end]


def _render(name, audit, wallet="0x" + "a" * 40, config=None):
    source = SOURCE.read_text(encoding="utf-8-sig")
    nxt = {"renderWallets": "walletDetailHtml", "walletDetailHtml": "netByCoin",
           "renderPositions": "renderExecQuality"}[name]
    fn = _function(source, name, nxt)
    if name == "renderPositions":
        fn = _function(source, "netByCoin", "renderPositions") + fn
    helpers = r'''
const h=x=>String(x==null?'':x), dash=x=>'<span>—</span>', moneyFmt=x=>x==null?'':String(x),
 moneyOrDash=(x,r)=>x==null?dash(r):String(x), signedMoney=x=>String(x),
 shortWallet=x=>String(x), tiny=x=>String(x), pill=x=>String(x), signCls=()=>'',
 pnlLabel=()=>'', decisionPill=x=>String(x);
'''
    config = config or {"wallets": {wallet: {"mode": "OFF"}}}
    boot = f"""let lcAudit={json.dumps(audit)};
let lcConfig={json.dumps(config)};
const slots={{}}; const root={{querySelector:s=>({{set innerHTML(v){{slots[s]=v}},get innerHTML(){{return slots[s]||''}}}})}};
"""
    call = f"const result={name}({json.dumps(wallet)}); console.log(JSON.stringify({{result,slots}}));"
    run = subprocess.run(["node", "-e", helpers + boot + fn + call], capture_output=True, text=True, check=True)
    return json.loads(run.stdout)


def test_wallet_without_fills_shows_zero_counts_and_unknown_pnl_dash():
    out = _render("renderWallets", {"live_wallet_rows": [{"wallet": "0x" + "a" * 40,
        "filled_count": 0, "exits_count": 0, "recent_reject_count": 0,
        "recent_block_count": 0, "net_pnl": None, "net_pnl_reason": "not available"}]})["slots"]["#lcWalletRows"]
    assert "0 filled / 0 exits" in out
    assert "0 recent rejects" in out and "0 recent blocks" in out
    assert "<td><span>—</span></td>" in out and "$0" not in out


def test_owned_and_orphan_positions_render_in_separate_complete_lists():
    owned = [{"leader_wallet": "0x" + "a" * 40, "coin": "OWNED", "signed_size": 2}]
    orphan = [{"coin": "ORPHAN", "exchange_signed_size": 3}]
    slots = _render("renderPositions", {"owned_copy_positions": owned,
        "orphan_exchange_positions": orphan})["slots"]
    owned_rows, orphan_rows = slots["#lcOwnedPositionRows"], slots["#lcOrphanPositionRows"]
    assert owned_rows.count("<tr>") == len(owned) and "OWNED" in owned_rows and "ORPHAN" not in owned_rows
    assert orphan_rows.count("<tr>") == len(orphan) and "ORPHAN" in orphan_rows and "OWNED" not in orphan_rows


def test_empty_positions_show_explicit_empty_states():
    slots = _render("renderPositions", {"owned_copy_positions": [],
        "orphan_exchange_positions": []})["slots"]
    assert "No owned copy sleeves in manual_live_positions.json." in slots["#lcOwnedPositionRows"]
    assert "None — every exchange position is explained by the engine." in slots["#lcOrphanPositionRows"]


def test_detail_counts_match_performance_and_attempt_sources():
    wallet = "0x" + "a" * 40
    statuses = ["ORDER_FILLED", "ORDER_FILLED", "ORDER_REJECTED", "LOCAL_BLOCKED"]
    attempts = [{"leader_wallet": wallet, "status": s, "coin": "BTC"} for s in statuses]
    perf = {"filled_count": 2, "exits_count": 1, "exchange_rejected_count": 3,
            "local_blocked_count": 4, "recent_reject_count": 3, "recent_block_count": 4}
    html = _render("walletDetailHtml", {"live_leader_performance": {wallet: perf},
        "recent_send_attempts": attempts}, wallet=wallet)["result"]
    assert "Filled: 2" in html and "Exits: 1" in html
    assert "Recent rejects: 3" in html and "Recent blocks: 4" in html
    assert "Cumulative rejects: <b>3</b>" in html and "cumulative local blocks: <b>4</b>" in html
    assert "Exchange rejected (1)" in html and "Local blocked (1)" in html
