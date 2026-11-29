"""Per-wallet table cells must not invent zero when a P&L, drawdown or rate value is missing.

Cell order in render_row: wallet, PNL lead, PNL copy, realised lead, realised copy, unrealised lead, unrealised copy,
drawdown lead, drawdown copy, maxdd lead, maxdd copy, delta, PNL/HR, avg trade %, win %, ...
"""
from __future__ import annotations

import re

import HL_Copy_App_SSOT as ui

REAL_LEAD, DD_LEAD, WIN = 3, 7, 14


def _cells(row):
    out = ui.render_row(row, 100.0, {}, {})
    return [re.sub(r"<[^>]+>", "", m).strip() for m in re.findall(r"<td[^>]*>(.*?)</td>", out, re.S)]


def _row(lead, copy=None, active=False, **extra):
    base = {"wallet": "0x" + "a" * 40, "alloc": 100.0, "include_in_portfolio": True,
            "fill_count": 3 if active else 0, "exit_count": 2 if active else 0,
            "copy": copy if copy is not None else {"equity": 100.0, "realized": 0.0, "unrealized": 0.0},
            "lead": lead, "delta": {}}
    base.update(extra)
    return base


def test_missing_realised_on_active_row_is_an_explicit_marker_not_zero():
    cells = _cells(_row({"equity": 100.0, "realized": None, "unrealized": 0.0}, active=True))
    assert cells[REAL_LEAD] in ("UNKNOWN", "WIRE_ERR"), cells[REAL_LEAD]


def test_missing_realised_on_inactive_row_renders_unknown_not_zero():
    cells = _cells(_row({"equity": 100.0, "realized": None, "unrealized": 0.0}))
    assert cells[REAL_LEAD] == "UNKNOWN", cells[REAL_LEAD]


def test_true_zero_realised_still_renders_dollar_zero():
    cells = _cells(_row({"equity": 100.0, "realized": 0.0, "unrealized": 0.0}))
    assert cells[REAL_LEAD] == "$0.00 (+0.00%)", cells[REAL_LEAD]


def test_missing_drawdown_on_inactive_row_renders_unknown_not_zero():
    cells = _cells(_row({"equity": None, "realized": 0.0, "unrealized": 0.0}))
    assert cells[DD_LEAD] == "UNKNOWN", cells[DD_LEAD]


def test_missing_win_rate_on_active_row_is_an_explicit_marker_not_zero():
    cells = _cells(_row({"equity": 100.0, "realized": 0.0, "unrealized": 0.0}, active=True, win_rate=None))
    assert cells[WIN] in ("UNKNOWN", "WIRE_ERR"), cells[WIN]
