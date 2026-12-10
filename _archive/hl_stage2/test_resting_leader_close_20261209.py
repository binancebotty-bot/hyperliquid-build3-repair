#!/usr/bin/env python3
"""12-08 ruling (coordinator decision 2026-12-09): a leader close that REACHES the send path resolves the sleeve's
resting standing close exactly once. A blocked or unsent leader close does not cancel it (closes are sacred); that
path stays as it is. These are caller-level tests through SenderGateway._withdraw_standing_close, the send-path gate.

C1 a close that reaches the send path cancels the sleeve's standing close once and releases it from the registry.
C2 a replayed or duplicate close does not cancel it again.
C3 a partial fill during the cancel shrinks the close by what filled (owned remainder), it does not over-close.
C4 a failed cancel keeps the standing close registered and the close continues with its reserved remainder.
C5 a restart loads the persisted standing close and the send path still resolves it once.
C6 a leader fill on the add side (open/add) never cancels a standing close (leader-fill layer).
C7 another leader's standing close on the same coin is untouched by this leader's close.
C8 INFO only: a standing close from a prior position generation (different position_id) - observed behaviour.

Run: python test_resting_leader_close_20261209.py   # RESULT:: markers, exit 0/1. No network, no orders.
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = []
FOLLOWER = "0x" + "c" * 40
LEADER = "0x" + "d" * 40
OTHER = "0x" + "e" * 40
OID = 777


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if (detail and not cond) else ""))


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="restingclose_"))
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

    def fill(side, size=1.0, ts=None):
        seq[0] += 1
        return c.LeaderFill(f"rc{seq[0]}", LEADER, "BTC", side, 100.0, size, ts or c.utc_now_ms() + seq[0], "TEST", 0, {})

    class Exchange:
        pass

    def gateway(cancels, cancel_error=False):
        ex = Exchange()
        gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter())

        def cancel(exchange, sdk_coin, oid):
            cancels.append(str(oid))
            if cancel_error:
                return {"response": {"data": {"statuses": [{"error": "network down"}]}}}
            return {"response": {"data": {"statuses": ["success"]}}}
        gw._cancel_order = cancel
        gw._exchange_client_for_coin = lambda coin: (ex, "BTC")
        # the withdrawal reads fills through the strict reader (fills unknown = keep registered); the test reads an
        # exchange that answers, with nothing filled unless a test sets _standing_filled_size itself
        gw._standing_filled_size = lambda oid, size: 0.0
        gw._standing_filled_size_strict = lambda oid, size: gw._standing_filled_size(oid, size)
        return gw

    def close_intent(gw_ledger_path, sleeve_signed=1.0, side="SELL"):
        led = c.ManualLedger(path=gw_ledger_path)
        led.sleeve(LEADER, "BTC")["signed_size"] = sleeve_signed
        return c.IntentBuilder(c.ConfigManager(), led), led

    def standing_row(oid=OID, placed_ms=None, wallet=LEADER, position_id="POS-A", side="SELL"):
        return {"oid": oid, "coin": "BTC", "sdk_coin": "BTC", "side": side, "size": 1.0, "wallet": wallet,
                "placed_ms": placed_ms if placed_ms is not None else c.utc_now_ms() - 60000,
                "reduce_only": True, "position_id": position_id, "intent_id": "prior-intent"}

    def send_path_close(gw, led, close_fill, wire_size=1.0):
        """The exact send-path gate: an intent for the close, then _withdraw_standing_close before it is sent."""
        intent = c.IntentBuilder(c.ConfigManager(), led).build(close_fill)
        if intent is None or not getattr(intent, "intent_id", ""):
            return None, None
        sleeve_id = intent.sleeve_id
        gw.ledger = led
        new_wire, _ = gw._withdraw_standing_close(gw._exchange_client_for_coin("BTC")[0], intent, wire_size, 3,
                                                  {"send_cloid": "x"})
        return new_wire, sleeve_id

    # ---- C1, C2: reaches the send path: cancelled once, released, replay does not re-cancel ----------------
    cancels = []
    gw = gateway(cancels)
    led = c.ManualLedger(path=tmp / "led1.json")
    led.sleeve(LEADER, "BTC")["signed_size"] = 1.0
    probe = c.IntentBuilder(c.ConfigManager(), led).build(fill("SELL"))
    check("SETUP_CLOSE_INTENT_BUILT", probe is not None and bool(getattr(probe, "intent_id", "")),
          repr(probe)[:200])
    if probe is not None and getattr(probe, "intent_id", ""):
        sid = probe.sleeve_id
        gw._standing_closes[sid] = standing_row()
        _, _ = send_path_close(gw, led, fill("SELL"))
        check("C1_SEND_PATH_CLOSE_CANCELS_STANDING_ONCE", cancels == [str(OID)] and sid not in gw._standing_closes,
              f"cancels={cancels} left={sorted(gw._standing_closes)}")
        persisted = c.load_json(c.STANDING_CLOSES_FILE, {}) or {}
        check("C1_RELEASED_FROM_PERSISTED_REGISTRY", sid not in persisted, str(sorted(persisted)))
        n = len(cancels)
        send_path_close(gw, led, fill("SELL"))
        check("C2_REPLAY_DOES_NOT_CANCEL_AGAIN", len(cancels) == n, str(cancels))

        # ---- C3: partial fill during the cancel: close is reduced by what filled, not over-closed ----------
        cancels3 = []
        gw3 = gateway(cancels3)
        led3 = c.ManualLedger(path=tmp / "led3.json")
        led3.sleeve(LEADER, "BTC")["signed_size"] = 1.0
        gw3._standing_closes[sid] = standing_row()
        gw3._standing_filled_size = lambda oid, size: 0.4
        gw3.truth_refresh = None
        new_wire, _ = send_path_close(gw3, led3, fill("SELL"), wire_size=1.0)
        check("C3_PARTIAL_FILL_DURING_CANCEL_NOT_OVER_CLOSED",
              new_wire is not None and new_wire <= 0.6 + 1e-9 and sid not in gw3._standing_closes,
              f"wire={new_wire} left={sorted(gw3._standing_closes)}")

        # ---- C4: failed cancel: row kept, not claimed, the close continues with its reserved remainder -----
        cancels4 = []
        gw4 = gateway(cancels4, cancel_error=True)
        led4 = c.ManualLedger(path=tmp / "led4.json")
        led4.sleeve(LEADER, "BTC")["signed_size"] = 1.0
        failed_cancel_row = standing_row()
        gw4._standing_closes[sid] = failed_cancel_row
        c.atomic_write_json(c.STANDING_CLOSES_FILE, {sid: failed_cancel_row})
        new_wire4, _ = send_path_close(gw4, led4, fill("SELL"), wire_size=1.5)
        kept = gw4._standing_closes.get(sid, {})
        persisted = c.load_json(c.STANDING_CLOSES_FILE, {}) or {}
        check("C4_FAILED_CANCEL_KEPT_AND_REMAINDER_RESERVED",
              sid in gw4._standing_closes and kept == failed_cancel_row and persisted.get(sid) == failed_cancel_row
              and new_wire4 == 0.5,
              f"wire={new_wire4} kept_fields={sorted(kept)} persisted={sid in persisted}")

        # ---- C5: restart: the persisted standing close is loaded and resolved once by the send path ------
        cancels5 = []
        c.atomic_write_json(c.STANDING_CLOSES_FILE, {sid: standing_row()})
        gw5 = gateway(cancels5)
        gw5._standing_closes = c.load_json(c.STANDING_CLOSES_FILE, {}) or {}
        led5 = c.ManualLedger(path=tmp / "led5.json")
        led5.sleeve(LEADER, "BTC")["signed_size"] = 1.0
        send_path_close(gw5, led5, fill("SELL"))
        check("C5_RESTART_RESOLVES_PERSISTED_CLOSE_ONCE", cancels5 == [str(OID)] and sid not in gw5._standing_closes,
              str(cancels5))

    # ---- C6: an add-side leader fill never cancels a standing close -----------------------------------------
    cancels6 = []
    gw6 = gateway(cancels6)
    gw6._standing_closes["sleeve-add"] = standing_row(side="BUY")
    gw6.cancel_resting_entries_against(fill("BUY"))
    check("C6_ADD_SIDE_FILL_KEEPS_STANDING_CLOSE", cancels6 == [] and "sleeve-add" in gw6._standing_closes, str(cancels6))

    # ---- C7: another leader's standing close on the same coin is untouched by this leader's close -----------
    cancels7 = []
    gw7 = gateway(cancels7)
    led7 = c.ManualLedger(path=tmp / "led7.json")
    led7.sleeve(LEADER, "BTC")["signed_size"] = 1.0
    probe7 = c.IntentBuilder(c.ConfigManager(), led7).build(fill("SELL"))
    if probe7 is not None and getattr(probe7, "intent_id", ""):
        gw7._standing_closes["other-leader"] = standing_row(oid=901, wallet=OTHER)
        send_path_close(gw7, led7, fill("SELL"))
        check("C7_SHARED_COIN_OTHER_LEADER_UNTOUCHED", "901" not in cancels7 and "other-leader" in gw7._standing_closes,
              str(cancels7))

    # ---- C8: INFO: prior-generation standing close (position_id differs) - observed, not asserted ----------
    cancels8 = []
    gw8 = gateway(cancels8)
    led8 = c.ManualLedger(path=tmp / "led8.json")
    led8.sleeve(LEADER, "BTC")["signed_size"] = 1.0
    probe8 = c.IntentBuilder(c.ConfigManager(), led8).build(fill("SELL"))
    if probe8 is not None and getattr(probe8, "intent_id", ""):
        gw8._standing_closes[probe8.sleeve_id] = standing_row(position_id="POS-OLD")
        send_path_close(gw8, led8, fill("SELL"))
        print("INFO::C8_PRIOR_GENERATION_CANCELLED=%s (intent position_id=%s)" % (
            bool(cancels8), probe8.position_id))

    # ---- V: a VERIFIED leader close resolves the standing close even when our send is blocked (no send here) ---
    def verified_case(tag, sleeve_pos=1.0, row_gen="POS-A", fill_size=1.0, ledger=True, row_side="SELL", fill_side="SELL"):
        cs = []
        g = gateway(cs)
        lg = c.ManualLedger(path=tmp / f"v_{tag}.json")
        lg.sleeve(LEADER, "BTC")["signed_size"] = sleeve_pos
        lg.sleeve(LEADER, "BTC")["position_id"] = "POS-A"
        g.ledger = lg if ledger else None
        g._standing_closes["sleeve-v"] = standing_row(position_id=row_gen, side=row_side)
        g.cancel_resting_entries_against(fill(fill_side, size=fill_size))
        return cs, g

    cs9, g9 = verified_case("close")
    check("V9_VERIFIED_LEADER_CLOSE_RESOLVES_WHEN_SEND_BLOCKED", cs9 == [str(OID)] and "sleeve-v" not in g9._standing_closes,
          str(cs9))
    cs10, g10 = verified_case("partial", fill_size=0.4)
    check("V10_PARTIAL_REDUCE_PRESERVED", cs10 == [] and "sleeve-v" in g10._standing_closes, str(cs10))
    cs11, g11 = verified_case("gen", row_gen="POS-OLD")
    check("V11_DIFFERENT_GENERATION_PRESERVED", cs11 == [] and "sleeve-v" in g11._standing_closes, str(cs11))
    cs12, g12 = verified_case("noledger", ledger=False)
    check("V12_NO_LEDGER_PRESERVED", cs12 == [] and "sleeve-v" in g12._standing_closes, str(cs12))
    cs13, g13 = verified_case("add", sleeve_pos=1.0, row_side="BUY", fill_side="BUY")
    check("V13_ADD_SIDE_PRESERVED", cs13 == [] and "sleeve-v" in g13._standing_closes, str(cs13))

    # ---- durable close withdrawal: pending, retry, race and terminal -------------------------------
    def durable_case(tag):
        c.atomic_write_json(c.STANDING_CLOSES_FILE, {})
        lg = c.ManualLedger(path=tmp / f"durable_{tag}.json")
        sleeve = lg.sleeve(LEADER, "BTC")
        sleeve["signed_size"], sleeve["position_id"] = 1.0, "POS-A"
        g = gateway([])
        g.ledger = lg
        g._standing_closes[f"sleeve-{tag}"] = standing_row()
        return g, lg, f"sleeve-{tag}"

    # D1: record close intent durably before making the cancel call.
    gp, _, sidp = durable_case("pending")
    pending_seen = []
    def observe_pending(*args):
        saved = c.load_json(c.STANDING_CLOSES_FILE, {}) or {}
        pending_seen.append(bool((saved.get(sidp) or {}).get("withdraw_pending")))
        return {"response": {"data": {"statuses": [{"error": "network down"}]}}}
    gp._cancel_order = observe_pending
    gp.cancel_resting_entries_against(fill("SELL"))
    pending_live = gp._standing_closes.get(sidp, {})
    pending_disk = (c.load_json(c.STANDING_CLOSES_FILE, {}) or {}).get(sidp, {})
    check("D1_CLOSE_WITHDRAWAL_PENDING_IS_DURABLE_BEFORE_CANCEL",
          pending_seen == [True] and pending_live.get("withdraw_pending") and pending_disk.get("withdraw_pending"),
          f"seen={pending_seen} live={pending_live.get('withdraw_pending')} disk={pending_disk.get('withdraw_pending')}")

    # D2: a cycle retries a failed close withdrawal even when no new leader fill arrives.
    gr, _, sidr = durable_case("retry")
    retry_calls = []
    def fail_then_retry(*args):
        retry_calls.append("cancel")
        if len(retry_calls) == 1:
            return {"response": {"data": {"statuses": [{"error": "network down"}]}}}
        return {"response": {"data": {"statuses": ["success"]}}}
    gr._cancel_order = fail_then_retry
    gr.cancel_resting_entries_against(fill("SELL"))
    gr_restart = gateway([])
    gr_restart.ledger = gr.ledger
    gr_restart._cancel_order = fail_then_retry
    gr_restart.retry_pending_withdrawals()
    retry_disk = c.load_json(c.STANDING_CLOSES_FILE, {}) or {}
    check("D2_PENDING_CLOSE_WITHDRAWAL_RETRIES_TO_TERMINAL",
          retry_calls == ["cancel", "cancel"] and sidr not in gr_restart._standing_closes and sidr not in retry_disk,
          f"calls={len(retry_calls)} restarted_live={sidr in gr_restart._standing_closes} disk={sidr in retry_disk}")

    # D3: a simultaneous send-path withdrawal cannot race a verified leader-close withdrawal.
    gx, ledx, _ = durable_case("race")
    probe_x = c.IntentBuilder(c.ConfigManager(), ledx).build(fill("SELL"))
    sidx = str(probe_x.sleeve_id) if probe_x is not None else ""
    gx._standing_closes = {sidx: standing_row()}
    race_calls, cancel_entered, allow_cancel = [], threading.Event(), threading.Event()
    def racing_cancel(*args):
        race_calls.append("cancel")
        cancel_entered.set()
        allow_cancel.wait(2.0)
        return {"response": {"data": {"statuses": ["success"]}}}
    gx._cancel_order = racing_cancel
    gx._exchange_client_for_coin = lambda coin: (Exchange(), "BTC")
    gx.ledger = ledx
    worker = threading.Thread(target=lambda: gx.cancel_resting_entries_against(fill("SELL")))
    worker.start()
    entered = cancel_entered.wait(1.0)
    race_wire = None
    if entered and probe_x is not None:
        race_wire, _ = gx._withdraw_standing_close(Exchange(), probe_x, 1.0, 3, {})
    allow_cancel.set()
    worker.join(3.0)
    check("D3_SEND_AND_LEADER_CLOSE_WITHDRAWALS_DO_NOT_RACE",
          entered and not worker.is_alive() and len(race_calls) == 1 and race_wire == 0.0,
          f"entered={entered} calls={len(race_calls)} wire={race_wire} alive={worker.is_alive()}")

    # D4: exchange-confirmed cancellation writes a terminal audit and cannot be retried after restart.
    gt, _, sidt = durable_case("terminal")
    terminal_rows = []
    gt.audit.append_reconciliation = lambda *args, **kwargs: terminal_rows.append(kwargs)
    terminal_calls = []
    def terminal_cancel(*args):
        terminal_calls.append("cancel")
        return {"response": {"data": {"statuses": ["success"]}}}
    gt._cancel_order = terminal_cancel
    terminal_fill = fill("SELL")
    gt.cancel_resting_entries_against(terminal_fill)
    gt.cancel_resting_entries_against(terminal_fill)
    terminal_disk = c.load_json(c.STANDING_CLOSES_FILE, {}) or {}
    check("D4_CLOSE_WITHDRAWAL_TERMINAL_IS_DURABLE_AND_IDEMPOTENT",
          terminal_calls == ["cancel"] and sidt not in gt._standing_closes and sidt not in terminal_disk
          and any(row.get("terminal_state") == "STANDING_CLOSE_WITHDRAWN" for row in terminal_rows),
          f"calls={len(terminal_calls)} live={sidt in gt._standing_closes} disk={sidt in terminal_disk} "
          f"terminals={[row.get('terminal_state') for row in terminal_rows]}")

    # ---- D5/D6: pending close marker survives the guard and exchange-open-order prune ----------------------
    gg, _, sidg = durable_case("guard-pending")
    pending_guard_row = standing_row()
    pending_guard_row.update({"withdraw_pending": True, "withdraw_pending_fill_id": "guard-fill",
                              "sleeve_signed": 0.5, "sleeve_tol": 0.0})
    gg._standing_closes[sidg] = pending_guard_row
    gg._standing_guard_ms = 0
    gg._fresh_exchange_net = lambda coin: -1.0
    guard_calls = []
    gg._cancel_order = lambda *args: guard_calls.append("cancel") or {"response": {"data": {"statuses": ["success"]}}}
    c.os.environ["HL_LIVE_STANDING_GUARD_SEC"] = "0"
    c.os.environ["HL_LIVE_STANDING_CLOSE_MAX_AGE_SEC"] = "3600"
    gg.guard_standing_closes()
    check("D5_GUARD_PRESERVES_PENDING_WITHDRAWAL",
          not guard_calls and gg._standing_closes.get(sidg, {}).get("withdraw_pending") is True,
          f"calls={guard_calls} live={gg._standing_closes.get(sidg)}")

    gp2, _, sidp2 = durable_case("prune-pending")
    pending_prune_row = standing_row(placed_ms=1)
    pending_prune_row.update({"withdraw_pending": True, "withdraw_pending_fill_id": "prune-fill"})
    gp2._standing_closes[sidp2] = pending_prune_row
    original_post_many = c._XNET.post_many
    c._XNET.post_many = lambda *args, **kwargs: [{"ok": True, "data": []}]
    try:
        gp2.prune_standing_closes()
    finally:
        c._XNET.post_many = original_post_many
    check("D6_PRUNE_PRESERVES_PENDING_WITHDRAWAL",
          gp2._standing_closes.get(sidp2, {}).get("withdraw_pending") is True,
          f"live={gp2._standing_closes.get(sidp2)}")

    # ---- D7: retry scheduling returns while the retry worker is still running ------------------------------
    gb, _, sidb = durable_case("background-retry")
    gb._standing_closes[sidb]["withdraw_pending"] = True
    retry_entered, retry_release, retry_finished, callback_finished = (
        threading.Event(), threading.Event(), threading.Event(), threading.Event())
    callback_rows, callback_threads = [], []
    def blocked_retry():
        retry_entered.set()
        retry_release.wait(2.0)
        retry_finished.set()
        return [{"oid": "801"}]
    gb.retry_pending_withdrawal = lambda kind, key: blocked_retry()  # per-order contract (10 Dec)
    def on_retried(rows):
        callback_rows.extend(rows)
        callback_threads.append(threading.get_ident())
        callback_finished.set()
    queue_retry = getattr(gb, "queue_pending_withdrawal_retry", None)
    scheduled = queue_retry(on_retried) if callable(queue_retry) else False
    entered = retry_entered.wait(1.0)
    duplicate_not_started = callable(queue_retry) and not queue_retry()
    returned_while_running = scheduled and entered and not retry_finished.is_set() and duplicate_not_started
    retry_release.set()
    retry_thread = next(iter(gb._retry_workers.values()), None)
    if retry_thread is not None:
        retry_thread.join(3.0)
    check("D7_PENDING_WITHDRAWAL_RETRY_QUEUED_IN_BACKGROUND",
          returned_while_running and retry_finished.is_set() and callback_finished.is_set()
          and callback_rows == [{"oid": "801"}] and callback_threads != [threading.get_ident()]
          and retry_thread is not None and not retry_thread.is_alive(),
          f"scheduled={scheduled} entered={entered} finished={retry_finished.is_set()} callback={callback_rows}")

    failed = [n for n, ok in RESULTS if not ok]
    print("RESULT::SUMMARY_%d_OF_%d_PASS" % (len(RESULTS) - len(failed), len(RESULTS)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
