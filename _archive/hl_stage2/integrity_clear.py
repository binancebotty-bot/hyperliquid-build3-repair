"""Integrity red-row clearing: historical reds clear in one click, active reds need a typed reason.

Nothing is deleted. Every clear appends one audit row. An active red stays a red on the banner
unless it was acknowledged, and a new active red always raises the banner. Clearing is audit-only:
it never changes what the engine sends or records.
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


def _cleared_ids(audit_path):
    return {rid for a in _read_audit(audit_path) if a["action"] == "CLEARED_HISTORICAL" for rid in a["row_ids"]}


def _plain_reason(core_row):
    reason = str(core_row.get("reason") or "").strip() or "no reason recorded by the engine"
    if str(core_row.get("classification") or "") == "HISTORICAL_UNRESOLVED_ACTIVE_RED":
        return "from before the last restart: " + reason
    return reason


def _consequence(core_row):
    lifecycle = str(core_row.get("leader_lifecycle") or "").upper()
    if lifecycle in {"CLOSE", "REDUCE"}:
        return ("a leader close was not confirmed as sent or recovered; the follower position may not match "
                "the leader. Check the position on the exchange.")
    return ("a leader entry was not confirmed as copied or excluded; the follower position is not proven to match. "
            "Check the position on the exchange.")


def _normalise_one(core_row, state):
    return {"row_id": str(core_row.get("intent_id") or ""), "state": state,
            "coin": core_row.get("coin"), "leader_wallet": core_row.get("leader_wallet"),
            "decision": core_row.get("decision"), "leader_lifecycle": core_row.get("leader_lifecycle"),
            "created_at": core_row.get("created_at"), "plain_reason": _plain_reason(core_row),
            "consequence": _consequence(core_row)}


def normalise_rows(hard):
    """Turn the engine's hard_copy_invariant block into clearable rows. Prefers the full lists when the engine has them."""
    hard = hard if isinstance(hard, dict) else {}
    active = hard.get("active_red_rows_all") or hard.get("active_red_rows") or []
    hist = hard.get("historical_unresolved_active_red_rows_all") or hard.get("historical_unresolved_active_red_rows") or []
    rows, seen = [], set()
    for core_row, state in [(r, "ACTIVE_RED") for r in active] + [(r, "HISTORICAL_RED") for r in hist]:
        if not isinstance(core_row, dict):
            continue
        row = _normalise_one(core_row, state)
        if not row["row_id"] or row["row_id"] in seen:
            continue
        seen.add(row["row_id"])
        rows.append(row)
    return rows


def clear_rows(rows, row_ids, who, reason, audit_path):
    by_id = {r["row_id"]: r for r in rows}
    acked, cleared = _acked_ids(audit_path), _cleared_ids(audit_path)
    if row_ids == "ALL_HISTORICAL":
        row_ids = [r["row_id"] for r in rows if r["state"] == "HISTORICAL_RED"]
    # a row already recorded for its current state is not recorded twice; a row cleared as historical that
    # returns as active still needs its own acknowledgement
    targets = [by_id[i] for i in row_ids if i in by_id and not (
        i in acked if by_id[i]["state"] == "ACTIVE_RED" else i in cleared)]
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


def open_counts(rows, audit_path, historical_total=None):
    """What is still open: active reds not acknowledged, and historical reds not cleared.
    historical_total is the engine's own count; it can exceed the rows it lists, and the larger number wins."""
    acked = _acked_ids(audit_path)
    cleared = _cleared_ids(audit_path)
    active_unacked = [r["row_id"] for r in rows if r["state"] == "ACTIVE_RED" and r["row_id"] not in acked]
    listed_hist = [r["row_id"] for r in rows if r["state"] == "HISTORICAL_RED"]
    listed_open = len([i for i in listed_hist if i not in cleared])
    hist_total = max(int(historical_total or 0), len(listed_hist))
    unlisted_open = hist_total - len(listed_hist)
    return {"active_unacked": active_unacked, "historical_open": listed_open + max(0, unlisted_open)}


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
