#!/usr/bin/env python3
"""Clean-restart UI cell guards."""
from __future__ import annotations
import re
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


def test_home_renders_activity_counts_from_model_rows():
    ui.get_model_state_cached = lambda max_age_sec=5.0: {}
    page = ui.render_home({"wallet_rows": [{"wallet": "0x" + "a" * 40, "fill_count": 7,
        "exit_count": 3, "open_position_count": 2, "include_in_portfolio": True}]})
    assert '<span>FILLS</span><b class="' in page and ">7</b>" in page
    assert '<span>EXITS</span><b class="' in page and ">3</b>" in page
    assert '<span>OPEN POS</span><b class="' in page and ">2</b>" in page


def test_home_empty_restart_renders_zero_activity_counts():
    ui.get_model_state_cached = lambda max_age_sec=5.0: {}
    page = ui.render_home({})
    assert '<span>FILLS</span><b class="' in page and ">0</b>" in page
    assert '<span>EXITS</span><b class="' in page and ">0</b>" in page
    assert '<span>OPEN POS</span><b class="' in page and ">0</b>" in page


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


def test_live_copy_clean_restart_cells_are_zero_or_truthfully_unavailable():
    panel = ui.render_live_copy_control_panel()
    for marker in (
        "function renderBanner()", "b.open_positions!=null?String(b.open_positions):dash(",
        "function renderTally()", "if(!t.start_available)", "function renderCards()",
        "snap.available?((snap.open_positions||[]).length)", "function renderTopStatus()",
        "st.live_wallets||0} live / ${st.active_wallets||0} followed", "function renderPositions()",
        "No copy positions.", "No owned copy sleeves in manual_live_positions.json.",
        "None — every exchange position is explained by the engine.", "function renderExecQuality()",
        "nz('filled_count',filled.length)", "nz('exchange_rejected_count',exchRej.length)",
        "nz('local_blocked_count',localBlk.length)", "lastFill.created_at?", "lastSend.created_at?",
        "lastReject.created_at?",
    ):
        assert marker in panel, f"clean-restart renderer contract missing: {marker}"
    assert 'exchange not readable">—' in panel

if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q"]))
