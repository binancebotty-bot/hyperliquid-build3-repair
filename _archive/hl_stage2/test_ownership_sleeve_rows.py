"""Per-leader OWNERSHIP and SLEEVE behaviour tests (certification rows ENG-001/002/005/015/016/018, TEST-002/006,
F-LOGIC-006, F-ARCH-008, F-EXC-006/018, INC-05, B4-I11/I14/I25, TN-F11/F17, SET-009, Boss 2026-12-07 sleeve cap).

Behaviour, not source-name greps: every check drives the ledger or the close planner with real fills and reads the
resulting per-leader sleeves and per-coin net. Per leader, not per coin: each sleeve is checked on its own.

Run: python3 -I test_ownership_sleeve_rows.py   (headless, writes only to a temp dir)
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
tmp = Path(tempfile.mkdtemp(prefix="ownership_sleeve_rows_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": str(tmp / "none.env")})

import HL_Live_Copy_Service_Core as c  # noqa: E402

RESULTS: list = []
ALPHA = "0x" + "a" * 40
BETA = "0x" + "b" * 40
GAMMA = "0x" + "c" * 40


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok)))
    print("RESULT::%s_%s%s" % (name, "PASS" if ok else "FAIL", (" | " + detail) if detail and not ok else ""))


def fill(fid: str, wallet: str, side: str, price: float, size: float, ts: int, direction: str = "", coin: str = "BTC") -> c.LeaderFill:
    d = direction or ("Open Long" if side == "BUY" else "Open Short")
    return c.LeaderFill(fid, wallet, coin, side, price, size, ts, "TEST", raw={"dir": d})


def intent_for(iid: str, f: c.LeaderFill, reduce_only: bool = False) -> c.Intent:
    return c.Intent(
        intent_id=iid, fill=f, copy_side=f.side, copy_size=f.size, copy_notional=f.price * f.size,
        wallet_mode="LIVE", copy_mode="proportional", decision="EXIT_ALLOWED" if reduce_only else "ENTRY_ALLOWED",
        reason="test", sleeve_id=c.ManualLedger.sleeve_id(f.leader_wallet, f.coin), position_id="",
        position_direction_before="FLAT", wallet_position_before=0.0, coin_net_before=0.0,
        reduce_only_intended=reduce_only, reduce_only_sent_planned=reduce_only,
    )


def apply(ledger: c.ManualLedger, f: c.LeaderFill, iid: str, cid: str) -> None:
    ledger.apply_copy_fill(intent_for(iid, f), {"side": f.side, "size": f.size, "price": f.price, "copy_fill_id": cid})


def sum_sleeves(ledger: c.ManualLedger, coin: str, wallets: list) -> float:
    return sum(ledger.wallet_coin_position(w, coin) for w in wallets)


def gateway(ledger: c.ManualLedger, ex_net, name: str) -> c.SenderGateway:
    """A SenderGateway wired only to a ledger and an owed queue; the fresh exchange net is a fixed reading."""
    g = c.SenderGateway.__new__(c.SenderGateway)
    g.ledger = ledger
    g.owed = c.OwedCloseQueue(path=tmp / ("owed_%s.json" % name))
    g._fresh_exchange_net = lambda coin, _v=ex_net: _v
    return g


def plan_close(g: c.SenderGateway, leader_fill: c.LeaderFill, size: float):
    f = c.LeaderFill(leader_fill.leader_fill_id, leader_fill.leader_wallet, leader_fill.coin, leader_fill.side,
                     leader_fill.price, size, leader_fill.timestamp_ms, "TEST", raw=dict(leader_fill.raw))
    it = intent_for("close-" + leader_fill.leader_fill_id, f, reduce_only=True)
    return g._close_wire_plan(it, size, 5)  # sz_dec=5 (BTC-like)


def main() -> None:
    # ---- per-leader isolation and per-coin net (ENG-005, SET-009 ledger side) ----
    led = c.ManualLedger(path=tmp / "iso.json")
    apply(led, fill("a1", ALPHA, "BUY", 100, 2, 1), "ia1", "ca1")
    apply(led, fill("b1", BETA, "BUY", 100, 3, 2), "ib1", "cb1")
    check("SLEEVE_ISOLATED_PER_LEADER", led.wallet_coin_position(ALPHA, "BTC") == 2.0
          and led.wallet_coin_position(BETA, "BTC") == 3.0 and led.wallet_coin_position(GAMMA, "BTC") == 0.0,
          "alpha=%s beta=%s" % (led.wallet_coin_position(ALPHA, "BTC"), led.wallet_coin_position(BETA, "BTC")))
    check("COIN_NET_EQUALS_SUM_OF_SLEEVES_SAME_SIDE", led.coin_net("BTC") == sum_sleeves(led, "BTC", [ALPHA, BETA, GAMMA]) == 5.0)

    # ---- opposite leaders net on the coin, attribution kept (ENG-018, TEST-006, F-LOGIC-006) ----
    led = c.ManualLedger(path=tmp / "opp.json")
    apply(led, fill("a1", ALPHA, "BUY", 100, 2, 1), "ia1", "ca1")
    apply(led, fill("b1", BETA, "SELL", 100, 5, 2), "ib1", "cb1")
    check("OPPOSITE_LEADERS_NET_ON_COIN", led.coin_net("BTC") == -3.0, "coin_net=%s" % led.coin_net("BTC"))
    check("OPPOSITE_LEADERS_ATTRIBUTION_KEPT", led.wallet_coin_position(ALPHA, "BTC") == 2.0
          and led.wallet_coin_position(BETA, "BTC") == -5.0)
    check("OPPOSITE_LEADER_SLEEVE_STAYS_OWN_DIRECTION", led.sleeve(BETA, "BTC")["direction"] == "SHORT"
          and led.sleeve(ALPHA, "BTC")["direction"] == "LONG")

    # ---- repeated same-direction adds mint nothing beyond the fills (ENG-001, TEST-002 ledger part) ----
    led = c.ManualLedger(path=tmp / "adds.json")
    for i in range(100):
        apply(led, fill("add%d" % i, ALPHA, "BUY", 100, 0.01, 10 + i), "iadd%d" % i, "cadd%d" % i)
    check("HUNDRED_ADDS_SUM_TO_FILLS_NOT_MORE", abs(led.wallet_coin_position(ALPHA, "BTC") - 1.0) < 1e-9
          and abs(led.coin_net("BTC") - 1.0) < 1e-9, "sleeve=%s" % led.wallet_coin_position(ALPHA, "BTC"))

    # ---- flip through zero: reduce leg then new open owned by the crossing intent (ENG-015, EXC-006) ----
    led = c.ManualLedger(path=tmp / "flip.json")
    apply(led, fill("a1", ALPHA, "BUY", 100, 2, 1), "ia1", "ca1")
    cross = fill("a2", ALPHA, "SELL", 110, 5, 2)
    apply(led, cross, "icross", "ccross")
    s = led.sleeve(ALPHA, "BTC")
    check("FLIP_NEW_OPEN_OWNED_BY_CROSSING_INTENT", s["direction"] == "SHORT" and s["signed_size"] == -3.0
          and s["opened_by_intent_id"] == "icross" and s["avg_entry_px"] == 110.0, str(s))

    # ---- a read of an unknown wallet or coin never creates ownership (ENG-016, INC-05, B4-I25) ----
    led = c.ManualLedger(path=tmp / "readonly.json")
    apply(led, fill("a1", ALPHA, "BUY", 100, 1, 1), "ia1", "ca1")
    before = led.coin_net("BTC")
    pos = led.wallet_coin_position(GAMMA, "BTC")
    check("UNKNOWN_WALLET_READ_ADOPTS_NOTHING", pos == 0.0 and led.coin_net("BTC") == before == 1.0)

    # ---- merge rules: only one leader, one side, one direction (ENG-018 ownership at booking) ----
    a_open = fill("m1", ALPHA, "BUY", 100, 1, 1)
    b_open = fill("m2", BETA, "BUY", 100, 1, 2)
    a_close = fill("m3", ALPHA, "SELL", 100, 1, 3, direction="Close Long")
    a_open2 = fill("m4", ALPHA, "BUY", 101, 1, 4)
    check("MERGE_NEVER_ACROSS_LEADERS", not c.mergeable_fills(a_open, b_open, proportional=True))
    check("MERGE_NEVER_OPEN_WITH_CLOSE", not c.mergeable_fills(a_open, a_close, proportional=True))
    check("MERGE_SAME_LEADER_SAME_DIRECTION", c.mergeable_fills(a_open, a_open2, proportional=True))

    # ---- merged fills = one open intent with summed size, ids carried (merged fills rule) ----
    parts = [fill("p%d" % i, ALPHA, "BUY", 100 + i, 1.0, 10 + i) for i in range(3)]
    merged = c.merge_leader_fills(parts)
    check("MERGED_FILLS_ONE_INTENT_SUMMED", merged.size == 3.0 and merged.leader_wallet == ALPHA
          and set(merged.raw.get("merged_fill_ids") or []) == {"p1", "p2"}, str(merged.raw))

    # ---- sleeve cap: a close never exceeds the leader's own sleeve, whatever other leaders hold (Boss 2026-12-07) ----
    led = c.ManualLedger(path=tmp / "cap.json")
    apply(led, fill("a1", ALPHA, "BUY", 100, 1, 1), "ia1", "ca1")
    apply(led, fill("b1", BETA, "BUY", 100, 4, 2), "ib1", "cb1")
    g = gateway(led, ex_net=5.0, name="cap")  # exchange holds both leaders: net 5
    ok_size, sz, reason = plan_close(g, fill("ac", ALPHA, "SELL", 100, 3, 9, direction="Close Long"), 3.0)
    check("CLOSE_CAPPED_TO_OWN_SLEEVE_NOT_NET", abs(sz - 1.0) < 1e-9, "sent=%s reason=%s" % (sz, reason))

    # ---- a close never sends more than the leader's own sleeve even when the leader has a small sleeve and the net is large ----
    g = gateway(led, ex_net=5.0, name="cap2")
    _, sz2, _ = plan_close(g, fill("bc", BETA, "SELL", 100, 10, 9, direction="Close Long"), 10.0)
    check("CLOSE_CAPPED_TO_OWN_SLEEVE_BETA", abs(sz2 - 4.0) < 1e-9, "sent=%s" % sz2)

    # ---- unowned exchange exposure is never adopted or closed: a leader with no sleeve sends no close (ENG-016, INC-05) ----
    led = c.ManualLedger(path=tmp / "unowned.json")
    g = gateway(led, ex_net=7.0, name="unowned")  # 7 BTC on the account, none of it ours
    _, sz3, reason3 = plan_close(g, fill("gc", GAMMA, "SELL", 100, 1, 9, direction="Close Long"), 1.0)
    check("UNOWNED_EXPOSURE_NEVER_CLOSED", sz3 == 0.0 and led.wallet_coin_position(GAMMA, "BTC") == 0.0, "sent=%s" % sz3)

    # ---- readable flat exchange net: nothing sent even if our sleeve says long (ORD-002 / sleeve truth) ----
    led = c.ManualLedger(path=tmp / "flatnet.json")
    apply(led, fill("a1", ALPHA, "BUY", 100, 1, 1), "ia1", "ca1")
    g = gateway(led, ex_net=0.0, name="flatnet")
    _, sz4, reason4 = plan_close(g, fill("ac2", ALPHA, "SELL", 100, 1, 9, direction="Close Long"), 1.0)
    check("FLAT_EXCHANGE_NET_SENDS_NOTHING", sz4 == 0.0 and "flat" in (reason4 or ""), "sent=%s reason=%s" % (sz4, reason4))

    # ---- leader fills never change another leader's sleeve on a cross (TN-F17 ledger side) ----
    led = c.ManualLedger(path=tmp / "cross_iso.json")
    apply(led, fill("a1", ALPHA, "BUY", 100, 2, 1), "ia1", "ca1")
    apply(led, fill("b1", BETA, "BUY", 100, 2, 2), "ib1", "cb1")
    apply(led, fill("a2", ALPHA, "SELL", 100, 6, 3), "ia2", "ca2")
    check("CROSS_BY_ONE_LEADER_LEAVES_OTHER_UNCHANGED", led.wallet_coin_position(BETA, "BTC") == 2.0
          and led.wallet_coin_position(ALPHA, "BTC") == -4.0 and led.coin_net("BTC") == -2.0)

    # ---- existing regression suites in this area: run and record ----
    print("RESULT::END_OF_NEW_BEHAVIOUR_TESTS")
    passed = sum(1 for _, ok in RESULTS if ok)
    print("TOTAL=%d PASSED=%d FAILED=%d" % (len(RESULTS), passed, len(RESULTS) - passed))
    sys.exit(0 if passed == len(RESULTS) else 1)


if __name__ == "__main__":
    main()
