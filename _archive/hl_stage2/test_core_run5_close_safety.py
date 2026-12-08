#!/usr/bin/env python3
"""Regression checks for leader-fill close handling, dust closes, and fill batching."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = []
FOLLOWER = "0x" + "c" * 40
A = "0x" + "a" * 40
B = "0x" + "b" * 40


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if (detail and not cond) else ""))


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="run5_"))
    os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
                       "HL_LIVE_ENV_FILE": str(tmp / "none.env"), "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
                       "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0"})
    os.environ.pop("HL_LIVE_DUST_CLOSE_ATTEMPT", None)
    import requests
    import HL_Live_Copy_Service_Core as c

    def offline(*a, **k):
        raise RuntimeError("offline test: no network")
    requests.post = offline
    c.requests.post = offline
    c.USER_WALLET = FOLLOWER
    c.MIDS_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else {"BTC": "100", "ETH": "100", "DOGE": "100"}
    c.LEADER_MIDS_FETCHER = c.MIDS_FETCHER
    def config(send=True, **gc):
        c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": send,
                                                  "global_controls": {**({"send_mode": "ON"} if send else {}), **gc}, "wallets": {
            w: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 12} for w in (A, B)}})

    # D: dust closes reach the exchange; dust entries do not
    g = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), None)
    resolved = {"ok": True, "sdk_coin": "BTC", "raw_coin": "BTC", "sz_decimals": 3, "min_order_value_usd": 10.0}
    fill = c.LeaderFill("d1", A, "BTC", "SELL", 100.0, 0.05, c.utc_now_ms(), "TEST", 0, {})

    def intent(lifecycle, ro):
        return c.Intent("i-" + lifecycle, fill, "SELL", 0.05, 5.0, "ON", "fixed", "EXIT_ALLOWED", "", "s", "p", "LONG",
                        0.05, 0.05, ro, ro, notes=f"lifecycle={lifecycle}")
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {"BTC": {"signed_size": 0.05}}})
    ok_exit, blk_exit = g._validate_final_wire_order(intent("EXIT", True), resolved, "BTC", 0.05, 100.0, {})
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {"BTC": {"signed_size": 0.5}}})
    ok_sliver, _ = g._validate_final_wire_order(intent("EXIT", True), resolved, "BTC", 0.05, 100.0, {})
    check("D4_SLIVER_OF_A_LARGER_ACCOUNT_POSITION_STAYS_BLOCKED", not ok_sliver)
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {"BTC": {"signed_size": 0.05}}})
    ok_entry, blk_entry = g._validate_final_wire_order(intent("ENTRY", False), resolved, "BTC", 0.05, 100.0, {})
    check("D1_WHOLE_POSITION_DUST_CLOSE_REACHES_THE_EXCHANGE", ok_exit, str(blk_exit))
    check("D1_DUST_ENTRY_STILL_BLOCKED", not ok_entry and blk_entry.get("terminal_state") == "DUST_BELOW_MIN_NOTIONAL")
    os.environ["HL_LIVE_DUST_CLOSE_ATTEMPT"] = "0"
    ok_off, _ = g._validate_final_wire_order(intent("EXIT", True), resolved, "BTC", 0.05, 100.0, {})
    os.environ.pop("HL_LIVE_DUST_CLOSE_ATTEMPT", None)
    check("D2_SWITCH_RESTORES_THE_OLD_BLOCK", not ok_off)
    # D3: a close that is not a reduce-only close is not exempt from the minimum
    g._reduce_only_for_intent = lambda intent: False
    ok_net, _ = g._validate_final_wire_order(intent("EXIT", True), resolved, "BTC", 0.05, 100.0, {})
    check("D3_NON_REDUCE_ONLY_CLOSE_KEEPS_THE_MINIMUM", not ok_net)

    # P: a real leader exit uses the priority lane ahead of waiting fills.
    import threading as _t
    import time as _time
    config(send=True)
    core = c.LiveCopyCore(source_csv=tmp / "none.csv")
    core._hot_stop_event.set()
    for t in core._hot_threads:
        t.join(timeout=2)
    core._hot_stop_event.clear()
    core.async_dispatch = True
    core.cfg.master_switch_now = lambda: True
    core.ledger.sleeve(B, "DOGE")["signed_size"] = 2.0
    core.ledger.sleeve(B, "DOGE")["position_id"] = "pd"
    core.ledger._recompute_net(core.ledger.data)
    got = []
    first_entry_started = _t.Event()
    release = _t.Event()

    def slow_process(f, s=None, b=""):
        got.append((f.source, f.coin))
        if f.source == "TEST":
            first_entry_started.set()
            release.wait(2)
        return False, "T", None
    core._process_leader_fill = slow_process
    t0 = c.utc_now_ms()
    shard = core._shard(c.LeaderFill("x", B, "DOGE", "SELL", 1, 1, t0, "TEST", 0, {}))
    entries = [c.LeaderFill(f"e{i}", B if i % 2 else A, "DOGE", "BUY", 100.0, 0.1, t0 + i, "TEST", 0,
                            {"oid": str(100 + i), "dir": "Open Long"}) for i in range(6)]
    for e in entries:
        core._hot_queues[shard].put(e)
    th = _t.Thread(target=core._hot_send_loop, args=(shard,), daemon=True)
    th.start()
    first_entry_started.wait(2)
    xfill = c.LeaderFill("x2", B, "DOGE", "SELL", 100.0, 1.0, t0 + 50, "WS_CAPTURED", 0,
                         {"oid": "999", "dir": "Close Long"})
    core._dispatch_fill(xfill)
    check("P1_LEADER_EXIT_GOES_TO_THE_PRIORITY_LANE",
          core._prio_queues[shard].qsize() == 1 and core._hot_queues[shard].qsize() == 0)
    release.set()
    deadline = _time.time() + 5
    while len(got) < 2 and _time.time() < deadline:
        _time.sleep(0.02)
    core._hot_stop_event.set()
    th.join(timeout=2)
    check("P2_PRIORITY_WORKER_PROCESSES_THE_LEADER_EXIT", any(x[0] == "WS_CAPTURED" for x in got), str(got))
    core.stop()

    # F: fixed sizing merges a leader's run into fewer orders carrying the same amount
    config(send=False, max_order_notional_usd=50)
    core = c.LiveCopyCore(source_csv=tmp / "none.csv")
    t0 = c.utc_now_ms() - 100000
    run = [c.LeaderFill(f"r{i}", A, "BTC", "BUY", 100.0, 0.5, t0 + i, "TEST", 0, {"oid": "9", "dir": "Open Long"})
           for i in range(7)]
    plan = core._plan_batch(run)
    amounts = [core.intent_builder._copy_notional(A, p) for p in plan]
    # expected values come from the fixture: 7 leader fills, 3 orders, $12 each, so $36 in total
    check("F1_FIXED_RUN_SENT_AS_FEWER_ORDERS_SAME_AMOUNT",
          len(run) == 7 and len(plan) == 3 and sum(int(p.raw.get("merged_fill_count", 1)) for p in plan) == len(run)
          and abs(sum(amounts) - 3 * 12.0) < 1e-9 and max(amounts) <= 50, f"{len(plan)} {amounts}")
    core.stop()

    failed = sum(1 for _n, ok in RESULTS if not ok)
    print(f"TOTAL={len(RESULTS)} FAILED={failed}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
