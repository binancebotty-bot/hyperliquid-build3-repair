"""Astra P1 (PR #8, Reviewer A 7623026589): an ordinary flip must never submit the opening leg after its close leg
failed, was refused, raised, or was held. The close is the only leg that may go first; the opening leg is held durably
(never terminal-dropped) and waits for the close to settle. A settled, owned close releases the held open in order.
Driven through the real replay caller (_process_leader_fill_inner) with the real DedupeStore and a fake wire.
Run: python -m pytest -q -p no:cacheprovider test_flip_close_gate_20261211.py   (from _archive/hl_stage2)"""
import csv, os, tempfile, threading, unittest
from dataclasses import replace
from unittest.mock import patch
import _test_isolation  # noqa: F401 (network and test-data isolation)
from pathlib import Path
os.environ.update({"HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(), "HL_LIVE_ENV_FILE": "missing.env", "HL_LIVE_SCOPE_SWEEP_THREAD": "0"})
import json as _json, time as _time
from types import SimpleNamespace
with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "exchange_account_snapshot.json"), "w") as _f:
    _json.dump({"snapshot_id": "snap-seed"}, _f)
with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "copy_poll_state.json"), "w") as _f:
    _json.dump({"last_copy_poll_ms": int(_time.time() * 1000), "last_exchange_snapshot_refresh_ms": int(_time.time() * 1000), "last_exchange_snapshot_id": "snap-seed"}, _f)
import HL_Live_Copy_Service_Core as c
import test_core_proportional_reduction as _pr
W = _pr.W


def _flip_core(close_outcome):
    """close_outcome: 'refused' -> (False, status); 'raise' -> exception; 'sent' -> (True, 'SENT'); 'audit_hold' -> the
    A1 audit-hold status. The opening leg (reduce_only_intended False) always answers (True, 'SENT') when it is sent."""
    builder = _pr.ProportionalReductionRegression().setup_builder(10.0)
    fill = c.LeaderFill("flip-gate", W, "BTC", "SELL", 100.0, 6.0, c.utc_now_ms(), "TEST", 0,
                        {"startPosition": "4", "dir": "Open Short"})
    sent, appended = [], []

    class Builder:
        def build_all(self, _fill, entry_block_reason=""): return builder.build_all(_fill, entry_block_reason)
        def build(self, _fill, reason=""): return builder.build(_fill)
        def blocked_locally(self, *_args): return ""

    class Audit:
        def append_order_intent(self, intent): appended.append(intent.reduce_only_intended)
        def append_reconciliation(self, *_a, **_k): pass
        def has_fill_row(self, _fill_id): return True

    class Sender:
        def resting_entries_against(self, _fill): return []
        def cancel_resting_entries_against(self, _fill): return []
        def _persisted_exchange_positions(self): return ({}, "")
        def send_if_allowed(self, intent, _reason):
            sent.append(intent.reduce_only_intended)
            if not intent.reduce_only_intended:
                return True, "SENT"
            if close_outcome == "raise":
                raise RuntimeError("ambiguous: exchange call state unknown")
            if close_outcome == "sent":
                return True, "SENT"
            if close_outcome == "audit_hold":
                return False, c.LiveCopyCore._CLOSE_AUDIT_HOLD
            return False, "BLOCKED_TEST"

    core = c.LiveCopyCore.__new__(c.LiveCopyCore)
    core.intent_builder = Builder()
    core.intents_by_id = {}
    core.dedupe = c.DedupeStore()
    core.audit = Audit()
    core.sender = Sender()
    core._intent_inserts = 0
    core._past_send_keys = set()
    core._guard_key = lambda _fill: "guard"
    core._defer_unreadable_truth = lambda *_args: False
    core._append_send_terminal = lambda *_args: None
    core.cfg = type("Cfg", (), {"send_mode_now": lambda _self: "ON", "wallet_admission": lambda _self, _w: "",
                                "wallet_mode": lambda _self, _w: "LIVE", "copy_mode": lambda _self, _w: "fixed"})()
    core.ledger = type("Ledger", (), {"classify_leader_side_for_wallet": lambda *_args: ("OPEN", ""),
                                      "sleeve": lambda _self, *_a: {}, "sleeve_id": lambda _self, *_a: "leader|BTC",
                                      "wallet_coin_position": lambda _self, *_a: 0.0})()
    core._leader_fill_seen_locked = lambda *_args: False
    core._send_lock = threading.Lock()
    core._idem_lock = threading.Lock()
    core._idem_accepted = set()
    core._admission_hold_logged = set()
    core._idem_duplicate_audited = set()
    core._prewarm_with_parity = lambda *_args: None
    core._read_fills_of_withdrawn_limits = lambda *_args: None
    core._apply_fills_of_withdrawn_limits = lambda *_args: None
    core._deferred_lock = threading.Lock()
    core._held_path = Path(os.environ["HL_LIVE_AUDIT_DIR"]) / "held_gate.json"
    core._start_held_entry_thread = lambda: None
    core._FLIP_OPEN_NOTE = c.LiveCopyCore._FLIP_OPEN_NOTE
    return core, fill, sent, appended


class FlipCloseGate(unittest.TestCase):
    def test_refused_close_never_lets_the_opening_leg_out(self):
        core, fill, sent, _ = _flip_core("refused")
        core._process_leader_fill_inner(fill, None, "")
        self.assertEqual(sent, [True], "the opening leg was sent after a refused close")  # red: [True, False]
        self.assertEqual(len(core.__dict__.get("_held_entries", {})), 1, "the opening leg must be held durably")

    def test_raised_close_never_lets_the_opening_leg_out(self):
        core, fill, sent, _ = _flip_core("raise")
        core._process_leader_fill_inner(fill, None, "")
        self.assertEqual(sent, [True], "the opening leg was sent after an ambiguous close")

    def test_audit_held_close_never_lets_the_opening_leg_out(self):
        core, fill, sent, _ = _flip_core("audit_hold")
        core._process_leader_fill_inner(fill, None, "")
        self.assertEqual(sent, [True], "the opening leg was sent after the close was audit-held")

    def test_failed_durable_hold_never_confirms_or_sends_and_releases_for_replay(self):
        with tempfile.TemporaryDirectory(prefix="flip_fail_") as tmp:
            core, fill, sent, _ = _flip_core("sent")
            core._held_path = Path(tmp) / "held.json"
            core.dedupe = c.DedupeStore(state_dir=Path(tmp))
            fill.raw["merged_fill_ids"] = ["merged-flip-gate"]
            confirms = []
            core.dedupe.confirm_leader = confirms.append
            real_write = c.atomic_write_json

            def fail_held(path, data):
                if path == core._held_path:
                    raise OSError("isolated disk-write failure")
                return real_write(path, data)

            with patch.object(c, "atomic_write_json", fail_held):
                _, status, _ = core._process_leader_fill_inner(fill, None, "")
            self.assertEqual(status, "FLIP_OPEN_NOT_DURABLE")
            self.assertEqual(confirms, [])
            self.assertEqual(sent, [])
            self.assertFalse(core._held_path.exists())
            self.assertTrue(core.dedupe.accept_leader(fill.leader_fill_id))
            self.assertTrue(core.dedupe.accept_leader("merged-flip-gate"))


class OrdinaryFlipSettlement(unittest.TestCase):
    def _exercise(self, close_kind, directory):
        root = Path(directory)
        core, fill, _sent, _appended = _flip_core("sent")
        core._held_path = root / "held.json"
        core.dedupe = c.DedupeStore(state_dir=root)
        ledger_path = root / "ledger.json"
        ledger = c.ManualLedger(ledger_path)
        ledger.sleeve(W, "BTC").update(signed_size=10.0, direction="LONG", position_id="p", opened_by_intent_id="i")
        ledger.save(touched_sleeves=[(W, "BTC")])
        core.ledger = ledger
        builder = _pr.ProportionalReductionRegression().setup_builder(10)
        builder.ledger = ledger
        trace, legs = [], []
        order_path, send_path = root / "order_intents.csv", root / "send_attempts.csv"
        c.append_csv(send_path, c.SEND_ATTEMPT_FIELDS, {"intent_id": "unrelated"})
        core.audit = c.AuditLogWriter()

        def build(fill, reason=""):
            legs[:] = builder.build_all(fill, reason)
            return legs[:]

        def held_on_disk():
            if core._held_path.exists():
                return _json.loads(core._held_path.read_text(encoding="utf-8"))
            return []

        confirm = core.dedupe.confirm_leader

        def confirm_with_snapshot(fid):
            trace.append(("confirm", fid, held_on_disk()))
            return confirm(fid)

        def book(led, intent, fid, size):
            led.apply_copy_fill(intent, {"copy_fill_id": fid, "side": "SELL", "size": size, "price": 100})

        def close_sender(intent, reason):
            if not intent.reduce_only_intended:
                trace.append(("premature-open", intent.intent_id))
                return True, "SENT"
            trace.append(("close", intent.intent_id, held_on_disk()))
            response = {"status": "ok", "response": {"data": {"statuses": [{close_kind: {"oid": 101}}]}}}
            sent, status, _oid, _error = c.SenderGateway._parse_hl_response(response)
            size = intent.copy_size
            ledger.reserve_close(intent.sleeve_id, intent.intent_id, size, ledger.wallet_coin_position(W, "BTC"))
            if close_kind == "filled":
                # Fake exchange producer: it supplies the exact half-quantity separately from the boolean parser.
                # Keep the unfilled remainder under the same close ID; production ID-transfer lineage is out of scope.
                book(ledger, intent, "owned-close-partial", size / 2)
            return sent, status

        core.intent_builder.build_all = build
        core.dedupe.confirm_leader = confirm_with_snapshot
        core.sender.send_if_allowed = close_sender
        with patch.object(c, "ORDER_INTENTS_CSV", order_path), patch.object(c, "RECONCILIATION_CSV", root / "recon.csv"):
            core._process_leader_fill_inner(fill, None, "")
            close, opening = legs
            self.assertGreater(close.copy_size, 0)
            self.assertEqual(close.copy_size, 10)
            self.assertEqual(opening.copy_side, "SELL")
            expected = (opening.intent_id, opening.fill.leader_fill_id, W, "BTC", "SELL")
            # All interaction traces are collected before asserting. Red proves both custody and premature open.
            snapshots = [x[2] for x in trace if x[0] in {"confirm", "close"}]
            actual = []
            for rows in snapshots:
                entries = []
                for row in rows:
                    i, f = row["intent"], row["fill"]
                    entries.append((i["intent_id"], f["leader_fill_id"], f["leader_wallet"], f["coin"],
                                    i["copy_side"], i["notes"]))
                actual.append(entries)
            issues = []
            if [x[0] for x in trace] != ["confirm", "close"]:
                issues.append(f"open-before-settlement or wrong order: {[(x[0], x[1]) for x in trace]}")
            if len(actual) != 2 or any(len(rows) != 1 or rows[0][:5] != expected
                                       or "lifecycle=ENTRY;" not in rows[0][5]
                                       or f"flip_close={close.intent_id};" not in rows[0][5]
                                       or "pre_flip_sign=1;" not in rows[0][5] for rows in actual):
                issues.append(f"not in durable custody at confirm/close: {actual}")
            self.assertFalse(issues, "; ".join(issues))

            def fresh_holder():
                h, calls, terminal, _alerts = _held.make_holder(core._held_path)
                h.ledger = c.ManualLedger(ledger_path)
                h.audit = c.AuditLogWriter()
                h._send_attempts_path = send_path
                h.intents_by_id = {}
                def rebuild(f, _reason=""):
                    return replace(opening, intent_id="rebuilt-opening", fill=f, copy_size=2.0,
                                   copy_notional=200.0, decision="ENTRY_ALLOWED", reason="ENTRY",
                                   notes="lifecycle=ENTRY")
                h.intent_builder.build = rebuild
                def send(intent, _reason):
                    with order_path.open(newline="", encoding="utf-8") as fh:
                        durable = [row for row in csv.DictReader(fh) if row["intent_id"] == intent.intent_id]
                    trace.append(("opening-send", durable, h.intents_by_id.get(intent.intent_id) == intent))
                    calls.append(intent)
                    c.append_csv(send_path, c.SEND_ATTEMPT_FIELDS, {"intent_id": intent.intent_id})
                    return True, "SENT"
                h.sender.send_if_allowed = send
                return h, calls, terminal, h._load_held_entries()

            h, calls, terminal, restored = fresh_holder()
            self.assertEqual(restored, 1)
            self.assertIn(close.intent_id, h.ledger._close_reserved())
            remainder = close.copy_size if close_kind == "resting" else close.copy_size / 2
            self.assertEqual(h.ledger.wallet_coin_position(W, "BTC"), remainder)
            for _ in range(2):
                h._retry_held_entries()
            self.assertEqual(calls, [])
            self.assertEqual(terminal, [])
            self.assertEqual(held_on_disk()[0]["intent"]["intent_id"], opening.intent_id)

            foreign_wallet = "0x" + "b" * 40
            other = replace(close, intent_id="foreign-close", fill=replace(close.fill, leader_wallet=foreign_wallet),
                            sleeve_id=h.ledger.sleeve_id(foreign_wallet, "BTC"))
            h.ledger.sleeve(foreign_wallet, "BTC").update(signed_size=1.0, direction="LONG")
            h.ledger.save(touched_sleeves=[(foreign_wallet, "BTC")])
            self.assertEqual(h.ledger.reserve_close(other.sleeve_id, other.intent_id, 1, 1), 1)
            book(h.ledger, other, "foreign-close-fill", 1)
            self.assertIn(other.intent_id, h.ledger._close_settled_records())
            h._retry_held_entries()
            self.assertEqual(calls, [])
            self.assertEqual(held_on_disk()[0]["intent"]["intent_id"], opening.intent_id)

            book(h.ledger, close, "owned-close-final", remainder)
            h, calls, terminal, restored = fresh_holder()
            self.assertEqual(restored, 1)
            self.assertEqual(h.ledger.wallet_coin_position(W, "BTC"), 0)
            self.assertNotIn(close.intent_id, h.ledger._close_reserved())
            self.assertEqual(h.ledger._close_settled_records()[close.intent_id]["booked"], close.copy_size)
            h._retry_held_entries()
            h._retry_held_entries()
            self.assertEqual([intent.intent_id for intent in calls], ["rebuilt-opening"])
            opening_events = [e for e in trace if e[0] == "opening-send"]
            self.assertEqual(len(opening_events), 1)
            _, durable, registered = opening_events[0]
            self.assertTrue(registered)
            self.assertEqual(len(durable), 1)
            row = durable[0]
            self.assertEqual((row["leader_fill_id"], row["leader_wallet"], row["coin"], row["copy_side"], row["sleeve_id"]),
                             (opening.fill.leader_fill_id, W, "BTC", "SELL", opening.sleeve_id))
            self.assertEqual(terminal, [])
            self.assertEqual(held_on_disk(), [])
            h, calls, _terminal, restored = fresh_holder()
            self.assertEqual(restored, 0)
            h._retry_held_entries()
            self.assertEqual(calls, [])

    def test_resting_or_partially_filled_close_waits_for_own_durable_settlement(self):
        for kind in ("resting", "filled"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(prefix="flip_settle_") as path:
                self._exercise(kind, path)


# Drainer (Dash PR #8 blocker 1): the re-sized held opening leg is on record and registered BEFORE it can be sent.
import importlib.util as _ilu
_held_spec = _ilu.spec_from_file_location("held_drainer_20261211", os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_flip_open_held_durable_20261210.py"))
_held = _ilu.module_from_spec(_held_spec)
_held_spec.loader.exec_module(_held)


class FlipHeldDrainerRecordsBeforeSend(unittest.TestCase):
    def _held_open(self, record_ok):
        path = Path(tempfile.mkdtemp()) / "held.json"
        holder, calls, _terminals, _alerts = _held.make_holder(path)
        order = []
        holder.intents_by_id = {}
        def append_order_intent(intent):
            if not record_ok:
                raise OSError("audit unwritable")
            order.append(("record", intent.intent_id))
        holder.audit.append_order_intent = append_order_intent
        def send(intent, _reason):
            order.append(("send", intent.intent_id))
            calls.append(intent)
            return True, "SENT"
        holder.sender.send_if_allowed = send
        holder.ledger = SimpleNamespace(wallet_coin_position=lambda w, co: 0.0, _close_reserved=lambda: {},
                                        _close_settled_records=lambda: {"close-x": {"booked": 1.0}})
        held = _held.open_intent(notes="lifecycle=ENTRY;FLIP_OPEN_HELD;pre_flip_sign=-1;flip_close=close-x;")
        holder._held_entries = {held.intent_id: (held.fill, held, "FLIP_OPEN_HELD_TRUTH_UNREADABLE")}
        holder._retry_held_entries()
        return order, holder

    def test_resized_open_is_recorded_and_registered_before_send(self):
        order, holder = self._held_open(record_ok=True)
        sends = [i for i, step in enumerate(order) if step[0] == "send"]
        self.assertEqual(len(sends), 1, order)
        self.assertEqual(order[sends[0] - 1][0], "record", "the send must follow its own record: %r" % (order,))
        self.assertIn("flip-open-1", holder.intents_by_id)

    def test_unrecorded_resized_open_is_never_sent(self):
        order, _holder = self._held_open(record_ok=False)
        self.assertEqual([s for s in order if s[0] == "send"], [], "an unrecorded opening leg was sent")


class FlipHeldOpenCustodyKept(unittest.TestCase):
    """Blocker 2 (Dash PR #8): a held flip opening leg whose send history already holds a row (an earlier attempt, maybe
    ambiguous) is never terminal-dropped. It stays held and visible; it is never sent again from here."""

    def test_held_flip_open_with_send_history_keeps_custody(self):
        path = Path(tempfile.mkdtemp()) / "held.json"
        holder, calls, terminals, alerts = _held.make_holder(path)
        hist = Path(tempfile.mkdtemp()) / "history.csv"
        hist.write_text("intent_id\nflip-open-intent\n", encoding="utf-8")
        holder._send_attempts_path = hist
        held = _held.open_intent(notes="lifecycle=ENTRY;FLIP_OPEN_HELD;pre_flip_sign=-1;flip_close=close-x;")
        holder._held_entries = {held.intent_id: (held.fill, held, "FLIP_OPEN_HELD_TRUTH_UNREADABLE")}
        holder._retry_held_entries()
        self.assertEqual(calls, [], "a held flip open with send history was sent again")
        self.assertIn(held.intent_id, holder._held_entries, "a held flip open with send history lost its custody")


if __name__ == "__main__":
    unittest.main(verbosity=2)
