"""L21 strict synthetic row oracle: no Core import, no I/O, no real fills.

Narrow single-leg fixture only. Expected inputs and held inventory are
independently declared. This is a verifier of supplied synthetic facts,
NOT proof the engine emitted them, durable booking, or a general classifier.
"""
import hashlib
import re
import unittest
from collections import Counter
from copy import deepcopy
from decimal import Decimal


A, B = "0x" + "a" * 40, "0x" + "b" * 40
# key: (coin, side, expected synthetic copy quantity, prior held)
INPUT = {
    (A, "head"): ("BTC", "BUY", Decimal("1"), True),
    (A, "sibling"): ("BTC", "BUY", Decimal("2"), True),
    (B, "head"): ("BTC", "SELL", Decimal("1"), False),
    (B, "limit"): ("ETH", "BUY", Decimal("1"), False),
    (A, "spot"): ("@41", "BUY", Decimal("1"), False),
}
# Independently known fixture plan: only this one merge; exact owner.
MERGE = {(A, "sibling"): (A, "head")}
EXPECTED = {
    (A, "head"): "REPLAYED",
    (A, "sibling"): "REPLAYED",
    (B, "head"): "COPIED",
    (B, "limit"): "LIMIT_PLUS_DIFF",
    (A, "spot"): "NAMED_SKIP",
}
# This is fixture-supplied spot identity, NOT inferred from the raw index
# or from the terminal label. No broad skip catalog is invented.
KNOWN_SPOT = {(A, "spot")}
PRIMARY = set(INPUT) - set(MERGE)
# Explicit POLL source survives deferred re-offer (Core L15133); not REPLAY.
# Synthetic symbol map has no @41 override/alias; canonical_coin_key returns @41.
# Synthetic independently declared facts; NOT acquired from journal rows.
# (intent, oid, pending-created, physical start, reply, terminal-written, live-written)
PHYSICAL = {
    (A, "head"): ("ia", "101", 1000, 1010, 1020, 1030, 1040),
    (B, "head"): ("ib", "102", 2000, 2010, 2020, 2030, 2040),
    (B, "limit"): ("il", "103", 3000, 3010, 3020, 3030, None),
}
LEADER_PRICE, MARKET_PRICE, TOLERANCE_BPS = Decimal("100"), Decimal("101"), Decimal("20")
REST_WHY = "price moved beyond tolerance before the copy"
HOLD_NOTE = ("entry held, not lost: unreadable; retried every 5s until readable; "
             "alert after 300s")
SPOT_DETAIL = ("raw_coin=@41; reason=spot/index market not copyable by perp sender; "
               "leader_wallet=%s; leader_fill_id=spot; intent_id=is" % A)


def positive_decimal(value):
    d = Decimal(value)
    require(d.is_finite() and d > 0, "nonpositive/nonfinite decimal")
    return d


def expected_attempt_id(iid):
    return hashlib.sha256(("attempt|" + iid).encode("utf-8")).hexdigest()[:32]


def expected_cloid(iid):
    return "0x" + hashlib.sha256(iid.encode("utf-8")).hexdigest()[:32]


def diff_note(oid):
    adverse = (MARKET_PRICE - LEADER_PRICE) / LEADER_PRICE * 10000
    require(adverse > TOLERANCE_BPS, "not outside tolerance")
    return ("adverse_bps=%.2f; limit=%s; leader_px=%s; market_px=%s; oid=%s; %s" %
            (adverse, float(LEADER_PRICE), float(LEADER_PRICE), float(MARKET_PRICE), oid, REST_WHY))


def key(row):
    return row["leader_wallet"], row["leader_fill_id"]


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


def exact_one(rows, predicate, reason):
    found = [r for r in rows if predicate(r)]
    require(len(found) == 1, reason)
    return found[0]


def positive_oid(value):
    return isinstance(value, str) and re.fullmatch(r"[1-9][0-9]*", value)


def record(k, **fields):
    return dict(leader_wallet=k[0], leader_fill_id=k[1],
                coin=INPUT[k][0], **fields)


def verify(data):
    intents, sends, live, recon = (data[n] for n in
                                    ("intents", "sends", "live", "recon"))
    # Scope all rows to the independently enumerated synthetic input set.
    # No wallet-only or fill-id-only matching, no ignore of unknown rows.
    for rows in (intents, sends, live, recon):
        require(all(key(r) in INPUT and r["coin"] == INPUT[key(r)][0]
                    for r in rows), "unknown input/coin")
    prior = {k for k, v in INPUT.items() if v[3]}
    require(Counter(data["held_before"]) == Counter(prior),
            "prior custody inventory mismatch")
    require(not data["held_after"], "still held/unresolved")
    held_rows = [r for r in recon if r["event"] == "REPLAY_DEFERRED"]
    require(Counter(map(key, held_rows)) == Counter(prior),
            "missing/duplicate prior hold row")
    for r in held_rows:
        k = key(r)
        require(r["status"] == r["terminal_state"] ==
                "REPLAY_DEFERRED_TRUTH_UNREADABLE" and
                r["engine_can_send"] == "False", "invalid prior hold")
        if k in MERGE:
            require(r["action"] == "HELD_WITH_MERGED_HEAD" and
                    r["notes"] == "merged_into=head; held with its head fill for a retry, not lost",
                    "held sibling wrong head")
        else:
            require(r["action"] == "RETRY_WHEN_READABLE" and r["notes"] == HOLD_NOTE,
                    "held primary not owned")
    # Reject extra/unmapped intents, attempts, live rows and reconciliation
    # outcomes. Explicitly paired pending+terminal rows are one attempt.
    require(Counter(map(key, intents)) == Counter(PRIMARY),
            "intent missing/duplicate/unmapped")
    require(len({r["intent_id"] for r in intents}) == len(intents),
            "intent identity reused")
    expected_counts = {k: 2 for k in PRIMARY - KNOWN_SPOT}
    require(data["physical"] == PHYSICAL, "independent physical inventory mismatch")
    require(Counter(map(key, sends)) == Counter(expected_counts),
            "attempt missing/duplicate/unmapped")
    require(Counter(map(key, live)) == Counter({(A, "head"), (B, "head")}),
            "live execution missing/duplicate/unmapped")
    require(len({r["copy_fill_id"] for r in live}) == len(live),
            "duplicate copy execution")
    used_recon = set(id(r) for r in held_rows)
    outcomes, orders, attempts, cloids = {}, set(), set(), set()
    for k in sorted(PRIMARY):
        coin, side, qty, was_held = INPUT[k]
        i = exact_one(intents, lambda r: key(r) == k, "intent")
        iid = i["intent_id"]
        children = sorted(c for c, head in MERGE.items() if head == k)
        total = qty + sum((INPUT[c][2] for c in children), Decimal(0))
        note = "lifecycle=ENTRY"
        if children:
            require(all(c[0] == k[0] and INPUT[c][:2] == INPUT[k][:2]
                        for c in children), "merged owner/side")
            note += ";merged_leader_fills=%d:%s" % (
                1 + len(children), ",".join(c[1] for c in children))
        require(iid and i["source"] == "POLL" and i["notes"] == note and i["copy_side"] == side and
                i["sleeve_id"] == k[0] + "::" + coin and
                positive_decimal(i["copy_size"]) == total, "intent/merge quantity")
        for c in children:
            m = exact_one(recon, lambda r: key(r) == c and
                          r["event"] == "FILL_MERGED", "merge row")
            require(m["intent_id"] == iid and
                    m["status"] == "LEADER_FILL_MERGED_INTO_ORDER" and
                    m["action"] == "COPIED_WITH_MERGED_ORDER" and
                    m["engine_can_send"] == "False" and
                    not m["terminal_state"] and
                    m["notes"] == "merged with leader fill %s into one copy order (intent %s)" %
                    (k[1], iid), "merge wrong owner/intent/head")
            used_recon.add(id(m))
        rows = [r for r in sends if key(r) == k]
        require(all(r["intent_id"] == iid and r["side"] == side and
                    r["sleeve_id"] == i["sleeve_id"] and
                    positive_decimal(r["copy_size"]) == total and
                    positive_decimal(r["limit_price"]) == LEADER_PRICE for r in rows),
                "attempt owner/quantity")
        if k in KNOWN_SPOT:
            require(not children and not rows and k not in data["physical"],
                    "spot has physical claim")
            r = exact_one(recon, lambda r: key(r) == k and
                          r["event"] == "SEND_TERMINAL", "spot terminal")
            require(r["intent_id"] == iid and
                    r["status"] == r["terminal_state"] == r["reject_category"] ==
                    "SPOT_MARKET_SKIPPED" and r["action"] == "NO_ACTION_SPOT_SKIP" and
                    r["engine_can_send"] == r["engine_can_close"] == "False" and
                    not r.get("exchange_order_id") and
                    not r.get("exchange_call_started_ms") and
                    not r.get("exchange_call_finished_ms") and
                    r["notes"] == SPOT_DETAIL, "named no-wire skip not proven")
            used_recon.add(id(r))
            out = "NAMED_SKIP"
        else:
            t = exact_one(rows, lambda r: r["status"] != "pending_send",
                          "one terminal attempt required")
            require(t["attempt_id"] and t["attempt_id"] not in attempts,
                    "duplicate attempt identity")
            attempts.add(t["attempt_id"])
            p = exact_one(rows, lambda r: r["status"] == "pending_send",
                          "pending pair")
            piid, poid, prepared, started, replied, written, live_written = data["physical"][k]
            expected_types = (("REAL_GTC", "REAL_GTC_MISSED_ENTRY_LIMIT")
                              if k == (B, "limit") else ("REAL_IOC", "REAL_IOC"))
            require(p["terminal_state"] == "PENDING_SEND" and
                    not p["exchange_order_id"] and
                    p["attempt_id"] == t["attempt_id"] == expected_attempt_id(iid) and
                    p["cloid"] == t["cloid"] == expected_cloid(iid) and
                    t["cloid"] not in cloids and
                    (p["order_type"], t["order_type"]) == expected_types and
                    p["limit_price"] == t["limit_price"] and
                    not p.get("exchange_call_started_ms") and
                    not p.get("exchange_call_finished_ms") and
                    not p.get("send_attempt_written_ms") and
                    not p["reject_category"] and not t["reject_category"] and
                    not p["error"] and not t["error"], "pending/terminal mismatch")
            cloids.add(t["cloid"])
            require(piid == iid and
                    (int(p["created_at_ms"]), int(t["exchange_call_started_ms"]),
                     int(t["exchange_call_finished_ms"]), int(t["send_attempt_written_ms"])) ==
                    (prepared, started, replied, written) and
                    0 < prepared < started < replied < written ==
                    int(t["created_at_ms"]), "physical chronology mismatch")
            oid = t["exchange_order_id"]
            require(positive_oid(oid) and oid == poid and oid not in orders,
                    "OID invalid/reused")
            orders.add(oid)
            if t["status"] == "ORDER_FILLED":
                require(t["terminal_state"] == "FILLED_AWAITING_COPY_POLL" and
                        t["order_type"] == "REAL_IOC" and
                        t["operator_action"] == "WAIT_FOR_COPY_POLL", "filled terminal")
                f = exact_one(live, lambda r: key(r) == k, "exact live row")
                require(f["intent_id"] == iid and f["exchange_order_id"] == oid and
                        f["sleeve_id"] == i["sleeve_id"] and f["side"] == side and
                        f["copy_fill_id"] and f["exchange_hash"] and
                        positive_decimal(f["fill_size"]) == total and
                        positive_decimal(f["fill_price"]) == LEADER_PRICE and
                        live_written is not None and
                        written < int(f["created_at_ms"]) <= int(f["live_fill_written_ms"]) == live_written and
                        f["ledger_action"] == "UPDATED", "booking not proven")
                r = exact_one(recon, lambda r: key(r) == k and
                              r["event"] == "COPY_FILL", "copy reconciliation")
                require(r["status"] == "MATCHED_BY_EXCHANGE_ORDER_ID" and
                        r["action"] == "APPLIED_TO_LEDGER" and r["intent_id"] == iid and
                        r["copy_fill_id"] == f["copy_fill_id"] and
                        r["exchange_order_id"] == oid, "copy reconciliation mismatch")
                used_recon.add(id(r))
                out = "REPLAYED" if was_held else "COPIED"
            elif t["status"] == "ORDER_RESTING":
                require(not children and side == "BUY" and
                        t["terminal_state"] == "ENTRY_LIMIT_RESTING_PRICE_MOVED" and
                        t["order_type"] == "REAL_GTC_MISSED_ENTRY_LIMIT" and
                        t["operator_action"] == "MISSED_ENTRY_RECOVERY_LIMIT_RESTING" and
                        positive_decimal(t["limit_price"]) == positive_decimal(i["leader_price"]) ==
                        LEADER_PRICE and live_written is None, "limit not leader price")
                r = exact_one(recon, lambda r: key(r) == k and
                              r["event"] == "MISSED_ENTRY_TOLERANCE", "missing diff")
                require(r["status"] == "OPEN_OUTSIDE_TOLERANCE_REST_AT_LEADER" and
                        r["intent_id"] == iid and
                        r["notes"] == diff_note(oid), "limit diff mismatch")
                used_recon.add(id(r))
                out = "LIMIT_PLUS_DIFF"
            else:
                raise AssertionError("unapproved terminal")
        if out == "LIMIT_PLUS_DIFF":
            r = exact_one(recon, lambda r: key(r) == k and
                          r["event"] == "SEND_TERMINAL", "named terminal row")
            require(r["intent_id"] == iid and
                    r["status"] == r["terminal_state"] == t["terminal_state"] and
                    r["action"] == t["operator_action"] and
                    r["reject_category"] == t["reject_category"] == "", "named terminal mismatch")
            used_recon.add(id(r))
        outcomes[k] = out
        for c in children:
            require(out == "REPLAYED" and c in prior, "merge not resolved by primary")
            outcomes[c] = out
    require(len(used_recon) == len(recon), "unmapped reconciliation row")
    require(outcomes == EXPECTED, "per-leader outcome conservation")
    return outcomes


def fixture():
    d = dict(intents=[], sends=[], live=[], recon=[],
             held_before=[(A, "head"), (A, "sibling")], held_after=[],
             physical=deepcopy(PHYSICAL))
    # Explicit source-shaped rows, not verifier-generated outcomes.
    for k, iid, oid, size, status, state, order_type in (
        ((A, "head"), "ia", "101", "3", "ORDER_FILLED",
         "FILLED_AWAITING_COPY_POLL", "REAL_IOC"),
        ((B, "head"), "ib", "102", "1", "ORDER_FILLED",
         "FILLED_AWAITING_COPY_POLL", "REAL_IOC"),
        ((B, "limit"), "il", "103", "1", "ORDER_RESTING",
         "ENTRY_LIMIT_RESTING_PRICE_MOVED", "REAL_GTC_MISSED_ENTRY_LIMIT"),
        ((A, "spot"), "is", "", "1", "", "SPOT_MARKET_SKIPPED", ""),
    ):
        coin, side = INPUT[k][:2]
        sleeve = k[0] + "::" + coin
        d["intents"].append(record(k, intent_id=iid, source="POLL", copy_side=side, sleeve_id=sleeve,
                                   leader_price="100", copy_size=size,
                                   notes="lifecycle=ENTRY" +
                                   (";merged_leader_fills=2:sibling" if iid == "ia" else "")))
        base = record(k, intent_id=iid, side=side, sleeve_id=sleeve,
                      copy_size=size, limit_price="100", order_type=order_type,
                      attempt_id=expected_attempt_id(iid), cloid=expected_cloid(iid))
        action = {"il": "MISSED_ENTRY_RECOVERY_LIMIT_RESTING",
                  "is": "NO_ACTION_SPOT_SKIP"}.get(iid, "WAIT_FOR_COPY_POLL")
        if oid:
            # Literal independently selected observations are represented in row fields.
            stamp = {"ia": 1000, "ib": 2000, "il": 3000}[iid]
            d["sends"].append(dict(base, status="pending_send",
                                   order_type="REAL_GTC" if iid == "il" else "REAL_IOC",
                                   terminal_state="PENDING_SEND", exchange_order_id="",
                                   created_at_ms=str(stamp), reject_category="",
                                   error="", exchange_call_started_ms="",
                                   exchange_call_finished_ms="", send_attempt_written_ms=""))
            d["sends"].append(dict(base, status=status, terminal_state=state,
                                   exchange_order_id=oid, operator_action=action,
                                   reject_category="", error="",
                                   created_at_ms=str(stamp + 30),
                                   exchange_call_started_ms=str(stamp + 10),
                                   exchange_call_finished_ms=str(stamp + 20),
                                   send_attempt_written_ms=str(stamp + 30)))
        if iid in ("ia", "ib"):
            d["live"].append(record(k, intent_id=iid, exchange_order_id=oid,
                                   sleeve_id=sleeve, side=side, copy_fill_id="cf-" + oid,
                                   exchange_hash="hash-" + oid, fill_size=size,
                                   fill_price="100", ledger_action="UPDATED",
                                   created_at_ms=str(stamp + 40), live_fill_written_ms=str(stamp + 40)))
            d["recon"].append(record(k, event="COPY_FILL",
                                     status="MATCHED_BY_EXCHANGE_ORDER_ID",
                                     action="APPLIED_TO_LEDGER", intent_id=iid,
                                     copy_fill_id="cf-" + oid, exchange_order_id=oid))
        elif iid == "is":
            d["recon"].append(record(k, event="SEND_TERMINAL", status=state,
                                     terminal_state=state, intent_id=iid, action=action,
                                     reject_category="SPOT_MARKET_SKIPPED",
                                     engine_can_send="False", engine_can_close="False",
                                     notes=SPOT_DETAIL))
        else:
            d["recon"].append(record(k, event="SEND_TERMINAL", status=state,
                                     terminal_state=state, intent_id=iid, action=action,
                                     reject_category=""))
        if iid == "il":
            d["recon"].append(record(k, event="MISSED_ENTRY_TOLERANCE",
                                     status="OPEN_OUTSIDE_TOLERANCE_REST_AT_LEADER",
                                     intent_id=iid, notes="adverse_bps=100.00; limit=100.0; leader_px=100.0; market_px=101.0; oid=103; price moved beyond tolerance before the copy"))
    for k, action, note in (
        ((A, "head"), "RETRY_WHEN_READABLE", HOLD_NOTE),
        ((A, "sibling"), "HELD_WITH_MERGED_HEAD",
         "merged_into=head; held with its head fill for a retry, not lost"),
    ):
        d["recon"].append(record(k, event="REPLAY_DEFERRED",
                                 status="REPLAY_DEFERRED_TRUTH_UNREADABLE",
                                 terminal_state="REPLAY_DEFERRED_TRUTH_UNREADABLE",
                                 engine_can_send="False", action=action, notes=note))
    d["recon"].append(record((A, "sibling"), event="FILL_MERGED",
                             status="LEADER_FILL_MERGED_INTO_ORDER", intent_id="ia",
                             action="COPIED_WITH_MERGED_ORDER", engine_can_send="False",
                             terminal_state="",
                             notes="merged with leader fill head into one copy order (intent ia)"))
    return d


class StrictL21SyntheticOracle(unittest.TestCase):
    def test_exact_per_leader_outcomes_and_conservation(self):
        self.assertEqual(verify(fixture()), EXPECTED)

    def test_missing_decision_pending_unknown_and_arbitrary_names(self):
        for status in ("ORDER_UNKNOWN", "PENDING_SEND", "MOCK_ORDER_SENT",
                       "SEND_OUTCOME_REVIEW_REQUIRED", "MISSED_ENTRY_ARBITRARY",
                       "SEND_NOT_ATTEMPTED_ARBITRARY"):
            with self.subTest(status=status):
                d = fixture()
                d["sends"][1]["status"] = status
                with self.assertRaises(AssertionError):
                    verify(d)
        d = fixture()
        del d["sends"][1]
        with self.assertRaises(AssertionError):
            verify(d)

    def test_wrong_leader_same_id_and_unmapped_duplicates(self):
        for table, index in (("sends", 1), ("live", 0), ("intents", 0)):
            with self.subTest(table=table):
                d = fixture()
                d[table][index]["leader_wallet"] = B
                with self.assertRaises(AssertionError):
                    verify(d)
        for table in ("sends", "live", "recon", "intents"):
            with self.subTest(table=table):
                d = fixture()
                d[table].append(deepcopy(d[table][0]))
                with self.assertRaises(AssertionError):
                    verify(d)
        d = fixture()
        extra = deepcopy(d["sends"][1])
        extra["leader_fill_id"] = "not-in-input"
        d["sends"].append(extra)
        with self.assertRaises(AssertionError):
            verify(d)

    def test_merge_cannot_launder_pending_or_wrong_primary(self):
        for change in ("wrong_intent", "wrong_head", "missing", "size", "pending"):
            with self.subTest(change=change):
                d = fixture()
                m = d["recon"][-1]
                if change == "wrong_intent":
                    m["intent_id"] = "ib"
                elif change == "wrong_head":
                    m["notes"] = m["notes"].replace("head", "unknown")
                elif change == "missing":
                    d["recon"].pop()
                elif change == "size":
                    d["intents"][0]["copy_size"] = "1"
                else:
                    d["sends"][1]["status"] = "ORDER_UNKNOWN"
                with self.assertRaises(AssertionError):
                    verify(d)

    def test_hold_booking_limit_and_skip_are_not_labels_alone(self):
        for change in ("missing_hold", "still_held", "no_live", "wrong_sleeve",
                       "no_diff", "bad_diff", "arbitrary_skip"):
            with self.subTest(change=change):
                d = fixture()
                if change == "missing_hold":
                    d["held_before"].pop()
                elif change == "still_held":
                    d["held_after"].append((A, "sibling"))
                elif change == "no_live":
                    d["live"].pop(0)
                elif change == "wrong_sleeve":
                    d["live"][0]["sleeve_id"] = B + "::BTC"
                elif change == "no_diff":
                    d["recon"] = [r for r in d["recon"]
                                  if r["event"] != "MISSED_ENTRY_TOLERANCE"]
                elif change == "bad_diff":
                    next(r for r in d["recon"] if r["event"] ==
                         "MISSED_ENTRY_TOLERANCE")["notes"] = "arbitrary diff"
                else:
                    next(r for r in d["recon"] if key(r) == (A, "spot"))["terminal_state"] = "ILLIQUID_SKIP"
                with self.assertRaises(AssertionError):
                    verify(d)

    def test_physical_chronology_and_spot_no_wire(self):
        for change in ("reused_cloid", "late_pending", "early_reply", "early_live",
                       "infinite_price", "spot_wire_stamp", "spot_physical_row",
                       "spot_physical_observation", "spot_wrong_category",
                       "spot_send_allowed", "gtc_wrong_prepared_type",
                       "wrong_attempt_pair", "pending_error", "filled_wrong_action",
                       "gtc_wrong_reject_category"):
            with self.subTest(change=change):
                d = fixture()
                spot = next(r for r in d["recon"] if key(r) == (A, "spot"))
                if change == "reused_cloid":
                    d["sends"][2]["cloid"] = d["sends"][3]["cloid"] = d["sends"][0]["cloid"]
                elif change == "late_pending":
                    d["sends"][0]["created_at_ms"] = "1025"
                elif change == "early_reply":
                    d["sends"][1]["exchange_call_finished_ms"] = "1005"
                elif change == "early_live":
                    d["live"][0]["created_at_ms"] = d["live"][0]["live_fill_written_ms"] = "1005"
                elif change == "infinite_price":
                    d["live"][0]["fill_price"] = "Infinity"
                elif change == "spot_wire_stamp":
                    spot["exchange_call_started_ms"] = "4000"
                elif change == "spot_physical_row":
                    d["sends"].append(record((A, "spot"), status="ORDER_FILLED"))
                elif change == "spot_physical_observation":
                    d["physical"][(A, "spot")] = ("is", "104", 4000, 4010, 4020, 4030, 4040)
                elif change == "spot_wrong_category":
                    spot["reject_category"] = "UNKNOWN"
                elif change == "spot_send_allowed":
                    spot["engine_can_send"] = "True"
                elif change == "wrong_attempt_pair":
                    d["sends"][0]["attempt_id"] = d["sends"][1]["attempt_id"] = "wrong-attempt"
                elif change == "pending_error":
                    d["sends"][0]["error"] = "unexpected pending error"
                elif change == "filled_wrong_action":
                    d["sends"][1]["operator_action"] = "MANUAL_REVIEW_CHECK_OPEN_ORDERS"
                elif change == "gtc_wrong_reject_category":
                    next(r for r in d["recon"] if key(r) == (B, "limit") and
                         r["event"] == "SEND_TERMINAL")["reject_category"] = "EXCHANGE_REJECTED_UNKNOWN"
                else:
                    d["sends"][4]["order_type"] = "REAL_GTC_MISSED_ENTRY_LIMIT"
                with self.assertRaises(AssertionError):
                    verify(d)


if __name__ == "__main__":
    unittest.main(verbosity=2)
