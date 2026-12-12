"""L7 joined ordinary flip witness (offline, single full-fill branch).

Reuse the existing no-start flip-settlement scaffold. Real builder, held
drainer, sender wrapper, close sizing, mocked SDK boundary and journal.
Exchange inputs/replies, booking inputs, configuration admission and
unrelated external risk gates are synthetic or stubbed.
External process confinement is mandatory; no credentials or real SDK.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    if os.environ.get("L7_OFFLINE_SANDBOX") != "1" or not sys.dont_write_bytecode:
        raise SystemExit("SETUP: external confinement and python -I -B required")
sys.path.insert(0, str(HERE))
import test_flip_close_gate_20261211 as base
c, W = base.c, base.W
OTHER = "0x" + "b" * 40


class L7SplitBoundary(unittest.TestCase):
    def test_ordinary_flip_conserves_each_leader_and_journalled_wire(self):
        # Same parent as existing reviewed scaffold: leader +4 sells 6.
        # Follower has its own +10 sleeve; fixed $12 at $100 opens 0.12.
        # A different leader owns +3 BTC: never borrow that sleeve.
        with tempfile.TemporaryDirectory(prefix="l7_split_") as directory:
            root = Path(directory)
            core, parent, _, _ = base._flip_core("sent")
            core._held_path = root / "held.json"
            core._send_attempts_path = root / "send.csv"
            core.dedupe = c.DedupeStore(state_dir=root)
            ledger = c.ManualLedger(root / "ledger.json")
            for w, size in ((W, 10.0), (OTHER, 3.0)):
                ledger.sleeve(w, "BTC").update(
                    signed_size=size, direction="LONG",
                    position_id="p-" + w, opened_by_intent_id="seed-" + w)
            ledger.save(touched_sleeves=[(W, "BTC"), (OTHER, "BTC")])
            core.ledger = ledger
            builder = base._pr.ProportionalReductionRegression().setup_builder(10.0)
            builder.ledger = ledger
            cfg = builder.cfg
            # Sender switches are stubbed ON. Stored cfg.auto_send_enabled
            # is unchanged and may be OFF, bypassing builder external risk
            # checks (L5733-37). This is not a configuration/risk-gate test.
            cfg.master_switch_now = lambda: True
            cfg.send_mode_now = lambda: "ON"
            cfg.liq_parity_enabled = lambda: False
            # Supply liquid synthetic market, not an alternate sizing formula.
            cfg.liquidity_block = lambda _coin: (True, "")
            legs, submissions, wires, replies = [], [], [], []
            ex_net = [13.0]
            audit = c.AuditLogWriter()
            core.audit = audit

            def build_all(f, reason=""):
                legs[:] = builder.build_all(f, reason)
                return legs[:]

            core.intent_builder.build_all = build_all
            core.intent_builder.build = builder.build

            def held():
                return json.loads(core._held_path.read_text(encoding="utf-8"))

            def order(coin, buy, qty, px, order_type, reduce_only=False, cloid=None):
                # Observe the prepared journal BEFORE the synthetic SDK reply.
                rows = c.read_csv_rows(c.SEND_ATTEMPTS_CSV)
                pending = [r for r in rows if r["cloid"] == cloid and
                           r["status"] == "pending_send"]
                self.assertEqual(len(pending), 1)
                row = pending[0]
                iid = row["intent_id"]
                registered = core.intents_by_id.get(iid)
                self.assertIsNotNone(registered)
                self.assertEqual((registered.intent_id, registered.fill.leader_wallet,
                                  registered.fill.leader_fill_id, registered.sleeve_id),
                                 (iid, W, row["leader_fill_id"], row["sleeve_id"]))
                self.assertEqual(registered.copy_size, qty)
                self.assertEqual(cloid, c.generate_cloid(iid))
                irows = [r for r in c.read_csv_rows(c.ORDER_INTENTS_CSV)
                         if r["intent_id"] == iid]
                self.assertEqual(len(irows), 1)
                self.assertEqual((irows[0]["leader_wallet"], irows[0]["leader_fill_id"],
                                  irows[0]["sleeve_id"]),
                                 (W, registered.fill.leader_fill_id, registered.sleeve_id))
                self.assertEqual(float(irows[0]["copy_size"]), qty)
                at_wire = held()
                self.assertEqual(len(at_wire), 1)
                self.assertEqual(at_wire[0]["intent"]["intent_id"], legs[1].intent_id)
                self.assertEqual(at_wire[0]["fill"]["leader_wallet"], W)
                self.assertEqual(at_wire[0]["fill"]["leader_fill_id"], legs[1].fill.leader_fill_id)
                self.assertIn("flip_close=" + legs[0].intent_id + ";", at_wire[0]["intent"]["notes"])
                if wires:
                    self.assertEqual(c.classify_send_lifecycle(registered), "ENTRY")
                    self.assertIn("flip_rebuilt_intent=" + iid + ";",
                                  at_wire[0]["intent"]["notes"])
                else:
                    self.assertEqual(c.classify_send_lifecycle(registered), "EXIT")
                    self.assertEqual(iid, legs[0].intent_id)
                wires.append((coin, buy, qty, px, order_type, reduce_only,
                              cloid, dict(row), at_wire))
                oid = 7101 if len(wires) == 1 else 7102
                execution = {"totalSz": str(qty), "avgPx": str(px), "oid": oid}
                replies.append((iid, cloid, dict(execution)))
                return {"status": "ok", "response": {"data": {"statuses": [
                    {"filled": execution}
                ]}}}

            fake = SimpleNamespace(order=order)
            env = {
                "HL_LIVE_HL_PRIVATE_KEY": "synthetic-presence-marker-not-a-key",
                "HL_LIVE_MOCK_SEND": "0",
                "HL_LIVE_CLOSE_TO_TARGET": "1",
                "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
                "HL_LIVE_MISSED_ENTRY_RULE": "1",
            }
            with patch.dict(os.environ, env), patch.multiple(
                c, ORDER_INTENTS_CSV=root / "intent.csv",
                SEND_ATTEMPTS_CSV=core._send_attempts_path,
                LIVE_FILLS_CSV=root / "fills.csv",
                RECONCILIATION_CSV=root / "recon.csv",
                EXCHANGE_ACCOUNT_SNAPSHOT_FILE=root / "exchange.json",
                COPY_POLL_STATE_FILE=root / "copy.json",
                RESTING_ENTRY_ORDERS_FILE=root / "resting.json",
                STANDING_CLOSES_FILE=root / "standing.json",
                LEADER_NETWORK="testnet", FOLLOWER_NETWORK="testnet",
                HLAccount=object, HLExchange=object,
                follower_mid=lambda *_a, **_k: 100.0,
                follower_position_mark=lambda *_a, **_k: 100.0,
                follower_mid_snapshot=lambda *_a, **_k: (
                    100.0, (c.utc_now_ms(), c.utc_now_ms() + 5000)),
                _sdk_cloid=lambda value: value,
            ):
                c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE,
                                    {"snapshot_id": "l7-synthetic"})
                c.atomic_write_json(c.COPY_POLL_STATE_FILE, {
                    "last_exchange_snapshot_id": "l7-synthetic",
                    "last_exchange_snapshot_refresh_ms": c.utc_now_ms(),
                    "last_copy_poll_ms": c.utc_now_ms(),
                })
                for w, size in ((W, 10), (OTHER, 3)):
                    c.append_csv(c.LIVE_FILLS_CSV, c.LIVE_FILL_FIELDS, {
                        "leader_wallet": w, "coin": "BTC", "side": "BUY",
                        "fill_size": size, "source": "TEST",
                        "copy_fill_id": "seed-" + w,
                        "sleeve_id": ledger.sleeve_id(w, "BTC"),
                    })
                gw = c.SenderGateway(cfg, audit, ledger)
                # No background recovery thread or real external services.
                # These are the unrelated gate/market seams of existing R10
                # and close-wire fixtures; no stub of sizing, journalling,
                # actual SDK call, response parser or split/held logic.
                gw._kick_close_reservation_recovery = lambda: None
                gw._resolve_coin = lambda coin: dict(
                    ok=True, sdk_coin=coin, raw_coin=coin, sz_decimals=3,
                    price_max_decimals=2, sdk_order_compatible=True,
                    min_order_value_usd=10.0, min_size=0.001,
                    perp_dexs=[""], status="OK")
                gw._get_exchange_client = lambda *_a, **_k: fake
                gw._exchange_client_has_symbol = lambda *_a: True
                gw._pre_exchange_asset_safety = lambda *_a: (True, {})
                gw._validate_final_wire_order = lambda *_a: (True, {})
                gw._pre_send_ownership_gate = lambda _i: (True, {})
                gw._fresh_exchange_net = lambda _coin: ex_net[0]
                gw._one_sided_book_block = lambda _i: ""
                gw.leader_reduced_since = lambda _f: 0
                gw._symbol_reject_circuit_active = lambda _r: False
                gw._append_latency_warning_if_needed = lambda *_a: None
                gw._flag_entry_filled_after_reduce = lambda *_a: None
                gw._reserve_exchange_order_slot = lambda paced: None

                def send(intent, reason):
                    if c.classify_send_lifecycle(intent) == "EXIT":
                        self.assertEqual(gw._fill_proven_owned_strict(intent), 10.0)
                    submissions.append((intent, gw.send_if_allowed(intent, reason)))
                    return submissions[-1][1]

                core.sender.send_if_allowed = send
                ok, status, actual_close = core._process_leader_fill_inner(parent, None, "")
                self.assertEqual((ok, status), (True, "ORDER_FILLED"))
                self.assertEqual(len(legs), 2)
                close, opening = legs
                self.assertEqual(actual_close.intent_id, close.intent_id)
                self.assertEqual((close.fill.size, opening.fill.size, parent.size),
                                 (4.0, 2.0, 6.0))
                self.assertEqual(close.fill.size + opening.fill.size, parent.size)
                self.assertEqual((close.fill.leader_fill_id, opening.fill.leader_fill_id),
                                 (parent.leader_fill_id + ":close", parent.leader_fill_id + ":open"))
                self.assertEqual((close.copy_size, opening.copy_size), (10.0, 0.12))
                self.assertEqual((c.classify_send_lifecycle(close),
                                  c.classify_send_lifecycle(opening)), ("EXIT", "ENTRY"))
                self.assertEqual(len(wires), 1)
                self.assertEqual(len(submissions), 1)
                self.assertEqual(ledger.wallet_coin_position(W, "BTC"), 10.0)
                self.assertEqual(ledger.wallet_coin_position(OTHER, "BTC"), 3.0)

                # Actual held drainer cannot send open on SDK response alone.
                core._retry_held_entries()
                self.assertEqual(len(wires), 1)
                self.assertEqual(len(held()), 1)
                self.assertEqual(held()[0]["intent"]["intent_id"], opening.intent_id)

                # Same fake copy-poll booking seam as existing OrdinaryFlipSettlement:
                # give the actual close intent its own full synthetic fill.
                # Not a claim that the real matcher/poll emitted this booking.
                def book(intent, idx, expected_qty, expected_oid):
                    iid, cloid, execution = replies[idx]
                    wire = wires[idx]
                    qty, px, oid = (float(execution["totalSz"]),
                                    float(execution["avgPx"]), str(execution["oid"]))
                    self.assertEqual((iid, cloid), (intent.intent_id, wire[6]))
                    self.assertEqual((qty, px, oid), (wire[2], wire[3], expected_oid))
                    self.assertEqual(qty, expected_qty)
                    terminal = [r for r in c.read_csv_rows(c.SEND_ATTEMPTS_CSV)
                                if r["intent_id"] == iid and r["status"] == "ORDER_FILLED"]
                    self.assertEqual(len(terminal), 1)
                    t = terminal[0]
                    self.assertEqual((t["leader_wallet"], t["leader_fill_id"],
                                      t["sleeve_id"], t["cloid"], t["exchange_order_id"]),
                                     (W, intent.fill.leader_fill_id,
                                      intent.sleeve_id, cloid, oid))
                    self.assertEqual((float(t["copy_size"]), float(t["limit_price"])), (qty, px))
                    self.assertEqual(json.loads(t["exchange_response"])["response"]["data"]
                                     ["statuses"][0]["filled"], execution)
                    copy_id = "l7-copy-" + oid
                    ledger.apply_copy_fill(intent, {
                        "copy_fill_id": copy_id, "side": "SELL",
                        "size": qty, "price": px})
                    c.append_csv(c.LIVE_FILLS_CSV, c.LIVE_FILL_FIELDS, {
                        "copy_fill_id": copy_id,
                        "leader_wallet": intent.fill.leader_wallet,
                        "leader_fill_id": intent.fill.leader_fill_id,
                        "intent_id": intent.intent_id, "coin": "BTC",
                        "side": "SELL", "fill_size": qty, "fill_price": px,
                        "sleeve_id": intent.sleeve_id, "exchange_order_id": oid,
                        "source": "TEST",
                    })
                    booked = [r for r in c.read_csv_rows(c.LIVE_FILLS_CSV)
                              if r["copy_fill_id"] == copy_id]
                    self.assertEqual(len(booked), 1)
                    r = booked[0]
                    self.assertEqual((r["leader_wallet"], r["leader_fill_id"], r["intent_id"],
                                      r["sleeve_id"], r["exchange_order_id"]),
                                     (W, intent.fill.leader_fill_id, iid, intent.sleeve_id, oid))
                    self.assertEqual((float(r["fill_size"]), float(r["fill_price"])), (qty, px))

                book(close, 0, 10.0, "7101")
                ex_net[0] = 3.0
                self.assertEqual(ledger.wallet_coin_position(W, "BTC"), 0.0)
                self.assertEqual(ledger.wallet_coin_position(OTHER, "BTC"), 3.0)
                self.assertEqual(ledger._close_settled_records()[close.intent_id]["booked"], 10.0)
                # No fabricated opening intent: original retained fill re-enters
                # the real builder via _resize_flip_open/_retry_held_entries.
                core._retry_held_entries()
                self.assertEqual(len(wires), 2)
                self.assertEqual(len(submissions), 2)
                rebuilt, outcome = submissions[1]
                self.assertEqual(outcome, (True, "ORDER_FILLED"))
                self.assertEqual(rebuilt.fill.leader_fill_id, opening.fill.leader_fill_id)
                self.assertEqual(rebuilt.copy_size, 0.12)
                self.assertEqual(c.classify_send_lifecycle(rebuilt), "ENTRY")
                self.assertEqual(held(), [])
                core._retry_held_entries()
                self.assertEqual(len(wires), 2)

                rows = c.read_csv_rows(c.SEND_ATTEMPTS_CSV)
                self.assertEqual(len(rows), 4)
                intent_rows = c.read_csv_rows(c.ORDER_INTENTS_CSV)
                self.assertEqual(len(intent_rows), 2)
                for idx, (intent, size, oid) in enumerate((
                    (close, 10.0, "7101"), (rebuilt, 0.12, "7102")
                )):
                    coin, buy, qty, px, tif, ro, cloid, pending, at_wire = wires[idx]
                    self.assertEqual((coin, buy, qty, tif, ro),
                                     ("BTC", False, size, {"limit": {"tif": "Ioc"}}, False))
                    self.assertEqual(cloid, c.generate_cloid(intent.intent_id))
                    self.assertEqual(len(at_wire), 1)
                    self.assertEqual(at_wire[0]["fill"]["leader_wallet"], W)
                    self.assertEqual(at_wire[0]["fill"]["leader_fill_id"], opening.fill.leader_fill_id)
                    self.assertIn("flip_close=" + close.intent_id + ";", at_wire[0]["intent"]["notes"])
                    irow = [r for r in intent_rows if r["intent_id"] == intent.intent_id]
                    self.assertEqual(len(irow), 1)
                    self.assertEqual(irow[0]["leader_wallet"], W)
                    pair = [r for r in rows if r["intent_id"] == intent.intent_id]
                    self.assertEqual([r["status"] for r in pair], ["pending_send", "ORDER_FILLED"])
                    self.assertEqual(pending["attempt_id"], c.generate_attempt_id(intent.intent_id))
                    for r in pair:
                        self.assertEqual((r["leader_wallet"], r["leader_fill_id"],
                                          r["sleeve_id"], r["attempt_id"], r["cloid"]),
                                         (W, intent.fill.leader_fill_id,
                                          ledger.sleeve_id(W, "BTC"),
                                          pending["attempt_id"], cloid))
                        self.assertEqual(float(r["copy_size"]), size)
                    self.assertEqual(pair[1]["exchange_order_id"], oid)
                    self.assertEqual(pair[1]["terminal_state"], "FILLED_AWAITING_COPY_POLL")
                    self.assertEqual(pair[1]["operator_action"], "WAIT_FOR_COPY_POLL")
                self.assertNotEqual(wires[0][6], wires[1][6])
                self.assertAlmostEqual(sum(w[2] for w in wires), 10.12)
                book(rebuilt, 1, 0.12, "7102")
                self.assertAlmostEqual(ledger.wallet_coin_position(W, "BTC"), -0.12)
                self.assertEqual(ledger.wallet_coin_position(OTHER, "BTC"), 3.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
