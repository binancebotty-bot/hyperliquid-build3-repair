"""Integrity red-row clearing: historical reds clear in one click, active reds need a typed reason.

Nothing is deleted. Every clear appends one audit row. An active red stays a red on the banner
unless it was acknowledged, and a new active red always raises the banner.
"""
import json
from datetime import datetime, timezone
from pathlib import Path


def _read_audit(audit_path):
    p = Path(audit_path)
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def _acked_ids(audit_path):
    return {rid for a in _read_audit(audit_path) if a["action"] == "ACTIVE_ACK" for rid in a["row_ids"]}


def clear_rows(rows, row_ids, who, reason, audit_path):
    by_id = {r["row_id"]: r for r in rows}
    if row_ids == "ALL_HISTORICAL":
        row_ids = [r["row_id"] for r in rows if r["state"] == "HISTORICAL_RED"]
    targets = [by_id[i] for i in row_ids if i in by_id]
    active = [r["row_id"] for r in targets if r["state"] == "ACTIVE_RED"]
    if active and not (reason or "").strip():
        return {"ok": False, "error": "ACTIVE_RED_NEEDS_REASON", "cleared": []}
    action = "ACTIVE_ACK" if active else "CLEARED_HISTORICAL"
    ids = [r["row_id"] for r in targets]
    if not ids:
        return {"ok": True, "cleared": []}
    row = {"at_utc": datetime.now(timezone.utc).isoformat(), "who": who, "row_ids": ids,
           "action": action, "reason": (reason or "").strip()}
    with Path(audit_path).open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
    return {"ok": True, "cleared": ids}


def view_status(rows, audit_path):
    acked = _acked_ids(audit_path)
    out = {}
    for r in rows:
        if r["row_id"] in acked and r["state"] == "ACTIVE_RED":
            display = "acknowledged"
        else:
            display = "red"
        out[r["row_id"]] = {"display": display, "plain_reason": r["plain_reason"]}
    return out


def banner(rows, audit_path):
    acked = _acked_ids(audit_path)
    unacked = [r["row_id"] for r in rows if r["state"] == "ACTIVE_RED" and r["row_id"] not in acked]
    level = "red" if unacked else "green"
    return {"level": level, "unacknowledged_active": unacked}
