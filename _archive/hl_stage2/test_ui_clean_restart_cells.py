#!/usr/bin/env python3
"""Clean-restart UI cell guards."""
from __future__ import annotations
import json
import re
import subprocess
import sys
from html import unescape
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import HL_Copy_App_SSOT as ui


def _metrics(page: str, title: str) -> dict[str, str]:
    match = re.search(rf'<div class="card group-card[^\"]*"><div class="label">{re.escape(title)}</div>', page)
    assert match, f"missing {title} card"
    end = page.find('<div class="card group-card', match.end())
    section = page[match.end():end if end >= 0 else len(page)]
    return {unescape(k): re.sub(r"<[^>]*>", "", unescape(v)).strip()
            for k, v in re.findall(r'<div class="metric-line"><span>(.*?)</span><b[^>]*>(.*?)</b></div>', section, re.S)}


def test_home_renders_activity_counts_from_model_rows(monkeypatch):
    monkeypatch.setattr(ui, "get_model_state_cached", lambda max_age_sec=5.0: {})
    page = ui.render_home({"wallet_rows": [{"wallet": "0x" + "a" * 40, "fill_count": 7,
        "exit_count": 3, "open_position_count": 2, "include_in_portfolio": True}]})
    assert _metrics(page, "ACTIVITY") == {"FILLS": "7", "EXITS": "3", "OPEN POS": "2", "WIN": "0.0%"}


def test_home_empty_restart_renders_zero_activity_counts(monkeypatch):
    monkeypatch.setattr(ui, "get_model_state_cached", lambda max_age_sec=5.0: {})
    page = ui.render_home({})
    assert _metrics(page, "ACTIVITY") == {"FILLS": "0", "EXITS": "0", "OPEN POS": "0", "WIN": "0.0%"}


def test_home_clean_restart_pnl_positions_and_exposure_cells_are_zero(monkeypatch):
    monkeypatch.setattr(ui, "_account_card_lines", lambda: [])
    monkeypatch.setattr(ui, "_engine_wallet_summary", lambda: (0, 0, "0 FIXED"))
    monkeypatch.setattr(ui, "health_status_label", lambda: ("OK", "clean restart"))
    page = ui.render_home({})
    cards = {
        "PNL": ("LEAD", "COPY", "Δ"), "REALISED": ("LEAD", "COPY"),
        "UNREALISED": ("LEAD", "COPY"), "DRAWDOWN": ("LEAD DD", "COPY DD", "COPY MAX"),
        "MAX DD": ("LEAD", "COPY"), "EXPOSURE": ("OPEN", "MAX", "BASE"),
        "COPYABILITY": ("AVG TRADE %", "AVG TRADE $", "AVG POS", "REQ LEV"),
        "ACTIVITY": ("FILLS", "EXITS", "OPEN POS", "WIN"),
    }
    for name, labels in cards.items():
        metrics = _metrics(page, name)
        for label in labels:
            assert label in metrics, f"missing {name}/{label} cell"
            assert ui.extract_num(metrics[label]) == 0, f"stale {name}/{label}: {metrics[label]!r}"


def _run_live_copy_renderer(panel: str) -> dict[str, str]:
    script_match = re.search(r"<script>(.*?)</script>", panel, re.S)
    assert script_match, "live-copy page must contain its executable renderer"
    harness = r"""
const vm = require('node:vm');
let input = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', chunk => input += chunk);
process.stdin.on('end', async () => {
  const {script, responses} = JSON.parse(input);
  const elements = new Map();
  const element = selector => {
    if (!elements.has(selector)) elements.set(selector, {
      innerHTML: '', textContent: '', className: '', title: '', hidden: false, value: '',
      dataset: {}, classList: {add(){}, remove(){}, toggle(){return false}, contains(){return false}},
      setAttribute(){}, addEventListener(){}, contains(){return false}
    });
    return elements.get(selector);
  };
  const root = {querySelector: element, querySelectorAll: () => []};
  const document = {getElementById: id => id === 'liveCopyPanel' ? root : null,
    addEventListener(){}};
  const window = {confirm: () => false};
  const fetch = async url => ({ok: true, statusText: 'OK', json: async () => responses[url]});
  vm.runInNewContext(script, {document, window, fetch, console, setTimeout, clearTimeout});
  await new Promise(resolve => setImmediate(resolve));
  await new Promise(resolve => setImmediate(resolve));
  const ids = ['#lcBannerSending','#lcBannerHealth','#lcBannerOpen','#lcTally',
    '#lcTruthStatus','#lcRealCards','#lcWalletRows','#lcNetByCoinRows',
    '#lcOwnedPositionRows','#lcOrphanPositionRows','#lcExecQualChips','#lcExecQualRows'];
  console.log(JSON.stringify(Object.fromEntries(ids.map(id => {
    const el = element(id); return [id, el.innerHTML || el.textContent];
  }))));
});
"""
    responses = {
        "/api/live-config": {"config": {"wallets": {}, "archived_wallets": {}}},
        "/api/live-ws-health": {"health": {"wallets": {}}},
        "/api/live-audit-summary": {
            "follower_network": "testnet",
            "status_banner": {"send_mode": "OFF", "health": {"text": "OK", "level": "green"},
                              "account_value": None, "account_value_reason": "no account value"},
            "live_top_status": {"live_wallets": 0, "active_wallets": 0, "send_mode": "OFF",
                                "health": {"text": "OK", "level": "green"}},
            "pnl_tally": {"start_available": False, "reason": "No exchange history after restart"},
            "follower_account": {"ok": False, "reason": "ACCOUNT_ADDRESS_UNAVAILABLE"},
            "exchange_account_snapshot": {"available": False},
            "manual_live_summary": {"manual_live_exposure_estimate": 0},
            "live_wallet_rows": [], "execution_quality_rows": [],
            "owned_copy_positions": [], "orphan_exchange_positions": [],
        },
        "/api/global-controls": {"global_controls": {}, "networks": {}},
    }
    completed = subprocess.run(
        ["node", "-e", harness], input=json.dumps(
            {"script": script_match.group(1), "responses": responses}),
        text=True, capture_output=True, check=True,
    )
    return json.loads(completed.stdout)


def _rendered_text(fragment: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]*>", " ", fragment))).strip()


def _rendered_cards(fragment: str, css_class: str) -> dict[str, str]:
    cards = re.findall(rf'<div class="{css_class}"><div class="label">(.*?)</div><div class="value[^\"]*"[^>]*>(.*?)</div>', fragment, re.S)
    return {_rendered_text(label): _rendered_text(value) for label, value in cards}


def _rendered_chips(fragment: str) -> dict[str, str]:
    return {_rendered_text(label): _rendered_text(value) for label, value in re.findall(
        r'<span class="lc-pill[^\"]*">(.*?):\s*<b>(.*?)</b></span>', fragment, re.S)}


def test_live_copy_clean_restart_renders_empty_fixture_values_and_statuses():
    rendered = _run_live_copy_renderer(ui.render_live_copy_control_panel())
    assert _rendered_text(rendered["#lcBannerSending"]) == "OFF"
    assert _rendered_text(rendered["#lcBannerHealth"]) == "OK"
    assert _rendered_text(rendered["#lcBannerOpen"]) == "—"
    assert "No exchange history after restart" in _rendered_text(rendered["#lcTally"])
    assert _rendered_cards(rendered["#lcTruthStatus"], "lc-stat") == {
        "Health": "OK", "Leader feed": "Polling (normal)", "Follower account read": "—",
        "Wallets": "0 live / 0 followed", "Last send": "—", "Last fill": "—",
        "Last reject": "—", "Last latency warning": "—",
    }
    assert _rendered_cards(rendered["#lcRealCards"], "lc-stat") == {
        "Portfolio Value (TESTNET)": "—", "Open positions P&L (unrealised)": "—",
        "Closed P&L (realised)": "—", "Open Positions": "—", "Live Exposure": "$0",
    }
    assert "No live-copy wallets configured." in rendered["#lcWalletRows"]
    assert "No copy positions." in rendered["#lcNetByCoinRows"]
    assert "No owned copy sleeves in manual_live_positions.json." in rendered["#lcOwnedPositionRows"]
    assert "None — every exchange position is explained by the engine." in rendered["#lcOrphanPositionRows"]
    assert _rendered_chips(rendered["#lcExecQualChips"]) == {
        "Active red": "0", "Active amber": "0", "Adopted / reconciled": "0",
        "Historical separated": "0", "Filled": "0", "Exchange rejected": "0",
        "Local blocked": "0", "Queued previews / would-send records": "0",
        "Avg fill-vs-limit": "n/a", "Worst fill-vs-limit": "n/a", "Last fill": "none",
    }
    assert "No execution data." in rendered["#lcExecQualRows"]

if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q"]))
