#!/usr/bin/env python3
"""Replay one stale leader snapshot fill through the real engine, offline."""
from __future__ import annotations

import os
import sys
import tempfile
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

RESULTS = []
FOLLOWER = "0x" + "c" * 40
LEADER = "0x" + "a" * 40
FILL_ID = "STALE-SNAPSHOT-REPLAY-001"


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL",
                               (" | " + detail) if detail and not cond else ""))


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="stale_snapshot_replay_"))
    os.environ.update({
        "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LEADER_NETWORK": "testnet",
        "HL_FOLLOWER_NETWORK": "testnet", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
        "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_MOCK_SEND": "1",
        "HL_LIVE_HOT_SEND_WORKERS": "1", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
        "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0",
        "HL_LIVE_ENV_FILE": "/nonexistent",
    })

    def offline(*_args, **_kwargs):
        raise RuntimeError("offline test: no network")

    requests = types.ModuleType("requests")
    requests.post = offline
    requests.get = offline
    sys.modules["requests"] = requests
    import HL_Live_Copy_Service_Core as c

    c.requests.post = offline
    c.USER_WALLET = FOLLOWER
    c.MIDS_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else {"BTC": "100"}
    c.LEADER_MIDS_FETCHER = c.MIDS_FETCHER
    exposure = {"assetPositions": [], "marginSummary": {"accountValue": "1000000"}}
    c.EXPOSURE_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else dict(exposure)
    c.LEADER_FETCHER = c.EXPOSURE_FETCHER
    c.atomic_write_json(c.CORE_RUNTIME_STATE_FILE, {"live_start_ms": 1})
    c.atomic_write_json(c.LIVE_CONFIG_FILE, {
        "auto_send_enabled": True,
        "global_controls": {"min_notional": 1, "max_order_notional_usd": 100000},
        "wallets": {LEADER: {"enabled": True, "enabled_at_ms": 1, "sender_alias": "alias-a", "mode": "ON", "copy_mode": "fixed", "fixed_notional": 12}},  # enabled wallet resolves its alias (10 Dec)
    })

    # The snapshot fill exists before the engine starts and is older than any freshness window.
    old = c.LeaderFill(FILL_ID, LEADER, "BTC", "BUY", 100.0, 0.1, 1, "WS_SNAPSHOT", 0,
                       {"oid": "91001", "dir": "Open Long", "created_at_ms": 1})
    # a live cycle always has a fresh validated follower stamp: the per-decision gate fails closed without one (10 Dec)
    import json as _json, time as _time
    with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "copy_poll_state.json"), "w") as _f:
        _json.dump({"last_copy_poll_ms": int(_time.time() * 1000), "last_exchange_snapshot_refresh_ms": int(_time.time() * 1000)}, _f)
    core = c.LiveCopyCore(source_csv=tmp / "none.csv")
    core.sender._pre_send_ownership_gate = lambda _intent: (True, {})
    core._hot_stop_event.set()
    for worker in core._hot_threads:
        worker.join(timeout=2)
    core._hot_stop_event.clear()

    def drain(fill):
        core._dispatch_fill(fill)
        for idx in range(len(core._hot_queues)):
            for q in (core._prio_queues[idx], core._hot_queues[idx]):
                batch = []
                for _ in range(1000):
                    try:
                        batch.append(q.get_nowait())
                    except Exception:
                        break
                if batch:
                    plan = core._plan_batch(batch)
                    core._run_plan(idx, plan)
                    core._release_queued(batch, q)

    def outcome_rows():
        sends = [r for r in c.read_csv_rows(c.SEND_ATTEMPTS_CSV)
                 if str(r.get("leader_fill_id") or "").strip() == FILL_ID
                 and str(r.get("exchange_called") or "").strip().lower() in {"1", "true", "yes"}]
        recs = [r for r in c.read_csv_rows(c.RECONCILIATION_CSV)
                if str(r.get("leader_fill_id") or "").strip() == FILL_ID
                and str(r.get("terminal_state") or "").strip()]
        return sends, recs

    drain(old)
    sends1, recs1 = outcome_rows()
    terminals1 = len(sends1) + len(recs1)
    check("STALE_FILL_HAS_EXACTLY_ONE_REAL_TERMINAL", terminals1 == 1,
          f"exchange_called_sends={len(sends1)} terminal_reconciliations={len(recs1)}")
    check("NO_FILL_LEFT_WITH_ZERO_TERMINAL_ROWS", terminals1 > 0,
          f"send_attempts={len(sends1)} terminal_reconciliations={len(recs1)}")

    drain(old)
    sends2, recs2 = outcome_rows()
    check("SECOND_RUN_ADDS_NO_SECOND_SEND", len(sends2) == len(sends1),
          f"exchange_called_sends {len(sends1)}->{len(sends2)}")
    check("SECOND_RUN_ADDS_NO_DUPLICATE_TERMINAL", len(recs2) == len(recs1)
          and len(sends2) == len(sends1),
          f"terminals {terminals1}->{len(sends2) + len(recs2)}")

    core.stop()
    failed = [name for name, ok in RESULTS if not ok]
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failed)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
