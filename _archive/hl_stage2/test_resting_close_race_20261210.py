#!/usr/bin/env python3
"""Red-first tests for the resting leader-close race (10 Dec 2026, branch fix/resting-leader-close-20261210).

R1 the guard and a verified leader close that lands between the guard's decision and its cancel cancel an order ONCE.
R2 pending withdrawal retries are per order and run in the background: one blocked order does not hold the others.
R3 a standing close that partly fills during a retried withdrawal reaches the ledger callback and leaves a remainder row.
R4 a verified leader close marks a resting order that another path holds, so the order is never forgotten.
R5 the guard and the prune never bypass a live withdrawal claim on a standing close.

Run: python test_resting_close_race_20261210.py   # RESULT:: markers, exit 0/1. No network, no orders.
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = []
FOLLOWER = "0x" + "c" * 40
LEADER = "0x" + "d" * 40
OID = "777"


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if (detail and not cond) else ""))


def wait_workers(timeout: float = 3.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not [t for t in threading.enumerate() if t.name.startswith("pending-withdrawal") and t.is_alive()]:
            return
        time.sleep(0.02)


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="raceclose_"))
    os.environ.update({"HL_LIVE_LIQ_PARITY": "0", "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LEADER_NETWORK": "testnet",
                       "HL_FOLLOWER_NETWORK": "testnet", "HL_LIVE_ENV_FILE": str(tmp / "none.env"),
                       "HL_LIVE_SCOPE_SWEEP_THREAD": "0", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0"})
    import requests
    import HL_Live_Copy_Service_Core as c

    def offline(*a, **k):
        raise RuntimeError("offline test: no network")
    requests.post = offline
    c.requests.post = offline
    c.USER_WALLET = FOLLOWER
    c.MIDS_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else {"BTC": "100"}
    c.LEADER_MIDS_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else {"BTC": "100"}
    c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": False, "global_controls": {}, "wallets": {
        LEADER: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 1000}}})
    seq = [0]

    def fill(side, size=1.0):
        seq[0] += 1
        return c.LeaderFill(f"rr{seq[0]}", LEADER, "BTC", side, 100.0, size, c.utc_now_ms() + seq[0], "TEST", 0, {})

    class Exchange:
        pass

    def gateway(cancels, responder=None):
        gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter())

        def cancel(exchange, sdk_coin, oid):
            cancels.append(str(oid))
            if responder is not None:
                return responder(str(oid))
            return {"response": {"data": {"statuses": ["success"]}}}
        gw._cancel_order = cancel
        gw._exchange_client_for_coin = lambda coin: (Exchange(), "BTC")
        # the withdrawal reads fills through the strict reader (fills unknown = keep registered); the test reads an
        # exchange that answers, with nothing filled unless a test sets _standing_filled_size itself
        gw._standing_filled_size = lambda oid, size: 0.0
        gw._standing_filled_size_strict = lambda oid, size: gw._standing_filled_size(oid, size)
        return gw

    def standing_row(oid=OID, placed_ms=None, position_id="POS-A"):
        return {"oid": oid, "coin": "BTC", "sdk_coin": "BTC", "side": "SELL", "size": 1.0, "wallet": LEADER,
                "placed_ms": placed_ms if placed_ms is not None else c.utc_now_ms() - 60000,
                "reduce_only": True, "position_id": position_id, "intent_id": "prior-intent",
                "sleeve_signed": 1.0, "sleeve_tol": 0.0}

    def ledger(tag):
        lg = c.ManualLedger(path=tmp / f"ledger_{tag}.json")
        sl = lg.sleeve(LEADER, "BTC")
        sl["signed_size"], sl["position_id"] = 1.0, "POS-A"
        return lg

    # ---- R1: guard decides to cancel, a verified leader close lands before the guard's cancel call -------
    c.atomic_write_json(c.STANDING_CLOSES_FILE, {})
    cancels1 = []
    g1 = gateway(cancels1)
    g1.ledger = ledger("r1")
    g1._standing_closes["sleeve-r1"] = dict(standing_row(placed_ms=c.utc_now_ms() - 7_200_000), reduce_only=False)
    g1._standing_guard_ms = 0
    os.environ["HL_LIVE_STANDING_GUARD_SEC"] = "0"
    os.environ["HL_LIVE_STANDING_CLOSE_MAX_AGE_SEC"] = "3600"
    raced1 = []
    orig_client1 = g1._exchange_client_for_coin

    def client_with_leader_close(coin):
        if not raced1:
            raced1.append(1)
            g1.cancel_resting_entries_against(fill("SELL"))
        return orig_client1(coin)
    g1._exchange_client_for_coin = client_with_leader_close
    g1.guard_standing_closes()
    check("R1_GUARD_AND_LEADER_CLOSE_CANCEL_ORDER_ONCE", cancels1 == [OID] and bool(raced1),
          f"cancels={cancels1} raced={bool(raced1)}")

    # ---- R2: per-order, background retry: a blocked order does not hold the other pending order ------------
    c.atomic_write_json(c.STANDING_CLOSES_FILE, {})
    gate2, entered2 = threading.Event(), threading.Event()

    def blocking_for_801(oid):
        if oid == "801":
            entered2.set()
            gate2.wait(3.0)
        return {"response": {"data": {"statuses": ["success"]}}}
    cancels2 = []
    g2 = gateway(cancels2, blocking_for_801)
    g2.ledger = ledger("r2")
    for oid, sid in (("801", "sid-a"), ("802", "sid-b")):
        row = standing_row(oid=oid)
        row["withdraw_pending"] = True
        g2._standing_closes[sid] = row
    t0 = time.monotonic()
    started2 = g2.queue_pending_withdrawal_retry()
    took2 = time.monotonic() - t0
    entered2.wait(1.0)
    b_done = False
    end = time.monotonic() + 1.5
    while time.monotonic() < end:
        if "sid-b" not in g2._standing_closes:
            b_done = True
            break
        time.sleep(0.02)
    check("R2_QUEUE_RETURNS_WITHOUT_WAITING_FOR_CANCEL", started2 and took2 < 0.5,
          f"started={started2} took={took2:.3f}")
    check("R2_UNBLOCKED_ORDER_FINISHES_WHILE_OTHER_ORDER_BLOCKED",
          b_done and "sid-a" in g2._standing_closes and entered2.is_set(),
          f"b_done={b_done} a_live={'sid-a' in g2._standing_closes}")
    gate2.set()
    wait_workers()
    check("R2_BLOCKED_ORDER_FINISHES_AFTER_RELEASE", "sid-a" not in g2._standing_closes and sorted(cancels2) == ["801", "802"],
          f"cancels={sorted(cancels2)} left={sorted(g2._standing_closes)}")

    # ---- R3: a partial fill during a retried standing withdrawal reaches the ledger callback --------------
    c.atomic_write_json(c.STANDING_CLOSES_FILE, {})
    cancels3 = []
    g3 = gateway(cancels3)
    g3.ledger = ledger("r3")
    recon3 = []
    g3.audit.append_reconciliation = lambda *a, **k: recon3.append(k)
    row3 = standing_row(oid="803")
    row3["withdraw_pending"] = True
    g3._standing_closes["sid-p"] = row3
    g3._standing_filled_size = lambda oid, size: 0.4
    got3 = []
    started3 = g3.queue_pending_withdrawal_retry(lambda rows: got3.extend(rows))
    wait_workers()
    callback_oids = [str(r.get("oid")) for r in got3]
    partial_rows = [k for k in recon3 if k.get("terminal_state") == "STANDING_CLOSE_PARTIAL_DURING_RETRY"]
    check("R3_STANDING_PARTIAL_REACHES_LEDGER_CALLBACK", started3 and "803" in callback_oids,
          f"callback={callback_oids}")
    check("R3_STANDING_PARTIAL_REMAINDER_RECORDED", len(partial_rows) == 1 and "sid-p" not in g3._standing_closes,
          f"partial_rows={len(partial_rows)} left={sorted(g3._standing_closes)}")

    # ---- R4: a verified leader close marks a resting order that another path holds --------------------------
    c.atomic_write_json(c.RESTING_ENTRY_ORDERS_FILE, {})
    cancels4 = []
    g4 = gateway(cancels4)
    g4.ledger = ledger("r4")
    g4._resting_entries["901"] = {"oid": "901", "coin": "BTC", "sdk_coin": "BTC", "side": "BUY", "size": 1.0,
                                  "limit_px": 99.0, "leader_wallet": LEADER, "placed_ms": c.utc_now_ms() - 60000,
                                  "leader_fill_ms": c.utc_now_ms() - 60000, "intent_id": "resting-intent",
                                  "withdrawing": True}
    g4.cancel_resting_entries_against(fill("SELL"))
    marked_live = bool(g4._resting_entries["901"].get("withdraw_pending"))
    marked_disk = bool((c.load_json(c.RESTING_ENTRY_ORDERS_FILE, {}) or {}).get("901", {}).get("withdraw_pending"))
    g4._resting_entries["901"].pop("withdrawing", None)
    g4.retry_pending_withdrawals()
    check("R4_LEADER_CLOSE_MARKS_RESTING_ORDER_HELD_BY_ANOTHER_PATH",
          marked_live and marked_disk and cancels4 == ["901"] and "901" not in g4._resting_entries,
          f"live={marked_live} disk={marked_disk} cancels={cancels4} left={sorted(g4._resting_entries)}")

    # ---- R5a: the guard does not cancel a standing close that another path has claimed ---------------------
    c.atomic_write_json(c.STANDING_CLOSES_FILE, {})
    cancels5 = []
    g5 = gateway(cancels5)
    g5.ledger = ledger("r5a")
    row5 = dict(standing_row(placed_ms=c.utc_now_ms() - 7_200_000), reduce_only=False)
    row5["withdrawing"] = True
    g5._standing_closes["sid-5"] = row5
    g5._standing_guard_ms = 0
    g5.guard_standing_closes()
    check("R5a_GUARD_RESPECTS_LIVE_CLAIM", cancels5 == [] and "sid-5" in g5._standing_closes, f"cancels={cancels5}")

    # ---- R5b: the prune does not drop a standing close that another path has claimed -----------------------
    c.atomic_write_json(c.STANDING_CLOSES_FILE, {})
    g6 = gateway([])
    row6 = standing_row(placed_ms=1)
    row6["withdrawing"] = True
    g6._standing_closes["sid-6"] = row6
    original_post_many = c._XNET.post_many
    c._XNET.post_many = lambda *args, **kwargs: [{"ok": True, "data": []}]
    try:
        g6.prune_standing_closes()
    finally:
        c._XNET.post_many = original_post_many
    check("R5b_PRUNE_RESPECTS_LIVE_CLAIM", "sid-6" in g6._standing_closes, f"left={sorted(g6._standing_closes)}")

    # ---- R6: a verified leader close that partly fills its standing close hands those fills to the ledger ----
    c.atomic_write_json(c.STANDING_CLOSES_FILE, {})
    cancels6 = []
    g6b = gateway(cancels6)
    g6b.ledger = ledger("r6")
    g6b._standing_closes["sid-r6"] = standing_row(oid="806")
    g6b._standing_filled_size = lambda oid, size: 0.4
    recon6 = []
    g6b.audit.append_reconciliation = lambda *a, **k: recon6.append(k)
    returned6 = g6b.cancel_resting_entries_against(fill("SELL"))
    returned_oids6 = [str(r.get("oid")) for r in returned6]
    check("R6_LEADER_CLOSE_STANDING_PARTIAL_REACHES_LEDGER_CALLBACK", cancels6 == ["806"] and "806" in returned_oids6,
          f"cancels={cancels6} returned={returned_oids6}")
    check("R6_LEADER_CLOSE_STANDING_PARTIAL_REMAINDER_RECORDED",
          any(k.get("terminal_state") in {"STANDING_CLOSE_PARTIAL_DURING_RETRY", "STANDING_CLOSE_PARTIAL_OWED"} for k in recon6)
          or any("partial fill" in str(k.get("notes", "")) for k in recon6),
          f"recon={[k.get('terminal_state') for k in recon6]}")

    # ---- R7: a send-path close netted against a pending standing close owes that size if the cancel succeeds --
    c.atomic_write_json(c.STANDING_CLOSES_FILE, {})
    cancels7b = []
    g7 = gateway(cancels7b)
    lg7 = ledger("r7")
    g7.ledger = lg7
    g7.owed = c.OwedCloseQueue(path=tmp / "owed_r7.json")
    g7._standing_filled_size = lambda oid, size: 0.0
    probe7b = c.IntentBuilder(c.ConfigManager(), lg7).build(fill("SELL"))
    if probe7b is None or not getattr(probe7b, "intent_id", ""):
        check("R7_SETUP_CLOSE_INTENT_BUILT", False, repr(probe7b)[:200])
    else:
        sid7 = probe7b.sleeve_id
        row7 = standing_row(oid="807")
        row7["withdraw_pending"] = True
        g7._standing_closes[sid7] = row7
        wire7, _ = g7._withdraw_standing_close(Exchange(), probe7b, 1.0, 3, {})
        netted7 = wire7 == 0.0
        g7.retry_pending_withdrawal("standing", sid7)
        owed7 = g7.owed.get(LEADER, "BTC") or {}
        owed_amt7 = float(owed7.get("owed") or 0.0)
        check("R7_NETTED_CLOSE_REMAINDER_OWED_WHEN_STANDING_CANCEL_SUCCEEDS",
              netted7 and cancels7b == ["807"] and sid7 not in g7._standing_closes and owed_amt7 >= 1.0 - 1e-9,
              f"wire={wire7} cancels={cancels7b} left={sid7 in g7._standing_closes} owed={owed_amt7}")

    failed = [n for n, ok in RESULTS if not ok]
    print("RESULT::SUMMARY_%d_OF_%d_PASS" % (len(RESULTS) - len(failed), len(RESULTS)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
