"""Close in-flight sleeve cap, four-closes 12-07 fault (moved from test_close_inflight_sleeve_cap.py) and sell-while-long reduce-only-in-sleeve behaviour.

12-07 20:00Z fault: four distinct closes for one leader sleeve (0x8067 BTC, sleeve 0.00154) were each planned against
the full sleeve before any of them booked a fill, so the account sold the full sleeve four times.

Test 1 (IN_FLIGHT_CLOSES_NEVER_EXCEED_SLEEVE): plan four close intents before any fill is booked. The total planned
for sending must not exceed the sleeve, and applying the planned fills must never take the sleeve negative.
Test 2 (LEADER_SELL_WHILE_LONG_NEVER_SHORTS): a leader's sell that is smaller than its long sleeve reduces it and
never creates a short; a close planned for it never sends more than the sleeve.

Run: python3 test_close_inflight_sleeve_cap.py   (from the hl_stage2 directory of the build under test)
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
tmp = Path(tempfile.mkdtemp(prefix="close_inflight_cap_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": str(tmp / "none.env")})

import HL_Live_Copy_Service_Core as c  # noqa: E402

RESULTS: list = []
LEADER = "0x" + "8" * 40
SLEEVE = 0.00154
EPS = 1e-12


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok)))
    print("RESULT::%s_%s%s" % (name, "PASS" if ok else "FAIL", (" | " + detail) if detail and not ok else ""))


def leader_fill(fid: str, side: str, size: float, price: float, ts: int, direction: str) -> c.LeaderFill:
    return c.LeaderFill(fid, LEADER, "BTC", side, price, size, ts, "TEST", raw={"dir": direction})


def intent_for(iid: str, f: c.LeaderFill, reduce_only: bool) -> c.Intent:
    return c.Intent(
        intent_id=iid, fill=f, copy_side=f.side, copy_size=f.size, copy_notional=f.price * f.size,
        wallet_mode="LIVE", copy_mode="proportional", decision="EXIT_ALLOWED" if reduce_only else "ENTRY_ALLOWED",
        reason="test", sleeve_id=c.ManualLedger.sleeve_id(f.leader_wallet, f.coin), position_id="",
        position_direction_before="LONG", wallet_position_before=SLEEVE, coin_net_before=SLEEVE,
        reduce_only_intended=reduce_only, reduce_only_sent_planned=reduce_only,
    )


def gateway(ledger: c.ManualLedger, ex_net: float, name: str) -> c.SenderGateway:
    g = c.SenderGateway.__new__(c.SenderGateway)
    g.ledger = ledger
    g.owed = c.OwedCloseQueue(path=tmp / ("owed_%s.json" % name))
    g._fresh_exchange_net = lambda coin, _v=ex_net: _v
    return g


def open_long(ledger: c.ManualLedger, size: float) -> None:
    f = leader_fill("open", "BUY", size, 60000.0, 1, "Open Long")
    ledger.apply_copy_fill(intent_for("open-intent", f, False),
                           {"side": "BUY", "size": size, "price": 60000.0, "copy_fill_id": "open-cid"})


def test_in_flight_closes_never_exceed_sleeve() -> None:
    led = c.ManualLedger(path=tmp / "inflight.json")
    open_long(led, SLEEVE)
    g = gateway(led, ex_net=SLEEVE, name="inflight")
    # four distinct leader closes, each for the whole sleeve, planned before any of them books a fill
    planned = []
    for i in range(4):
        f = leader_fill("close-%d" % i, "SELL", SLEEVE, 60000.0, 10 + i, "Close Long")
        reduce_only, size, reason = g._close_wire_plan(intent_for("close-intent-%d" % i, f, True), SLEEVE, 5)
        planned.append(size)
    total = sum(planned)
    check("IN_FLIGHT_CLOSES_TOTAL_NEVER_EXCEEDS_SLEEVE", total <= SLEEVE + EPS,
          "planned=%s total=%.8f sleeve=%.8f" % (planned, total, SLEEVE))
    # booking the planned fills in order must never take the sleeve negative
    for i, size in enumerate(planned):
        if size <= 0:
            continue
        f = leader_fill("close-%d" % i, "SELL", size, 60000.0, 10 + i, "Close Long")
        led.apply_copy_fill(intent_for("close-intent-%d" % i, f, True),
                            {"side": "SELL", "size": size, "price": 60000.0, "copy_fill_id": "cf-%d" % i})
    final = led.wallet_coin_position(LEADER, "BTC")
    check("SLEEVE_NEVER_NEGATIVE_AFTER_IN_FLIGHT_CLOSES", final >= -EPS, "sleeve after fills=%s" % final)


def test_leader_sell_while_long_only_reduces() -> None:
    led = c.ManualLedger(path=tmp / "sell_long.json")
    open_long(led, SLEEVE)
    part = SLEEVE / 2.0
    f = leader_fill("sell-part", "SELL", part, 60000.0, 20, "Close Long")
    led.apply_copy_fill(intent_for("sell-part-intent", f, True),
                        {"side": "SELL", "size": part, "price": 60000.0, "copy_fill_id": "sp-cid"})
    s = led.sleeve(LEADER, "BTC")
    check("PARTIAL_SELL_REDUCES_LONG_SLEEVE", abs(s["signed_size"] - (SLEEVE - part)) < 1e-12 and s["direction"] == "LONG",
          str(s))
    # the close planned for the rest of the sell never sends more than what is left in the sleeve
    g = gateway(led, ex_net=SLEEVE - part, name="sell_long")
    rest = leader_fill("sell-rest", "SELL", SLEEVE, 60000.0, 21, "Close Long")
    _, size, _ = g._close_wire_plan(intent_for("sell-rest-intent", rest, True), SLEEVE, 5)
    check("PLANNED_CLOSE_NEVER_EXCEEDS_REMAINING_LONG", size <= (SLEEVE - part) + EPS, "sent=%s" % size)


def main() -> None:
    test_in_flight_closes_never_exceed_sleeve()
    test_leader_sell_while_long_only_reduces()
    passed = sum(1 for _, ok in RESULTS if ok)
    print("TOTAL=%d PASSED=%d FAILED=%d" % (len(RESULTS), passed, len(RESULTS) - passed))


if __name__ == "__main__":
    main()
