"""A leader EXIT/REDUCE fill id is persisted only once its close send attempt is on record: a restart replays an exit
that never reached the exchange and never replays one that did. The DedupeStore is the real one on a real state dir;
only the exchange call, the audit files, the prewarm reads and (T3 only) the ledger lifecycle are stubbed.
Run (from _archive/hl_stage2): python -u test_core_exit_id_persistence.py
"""
import csv, json, os, tempfile, threading, unittest
from pathlib import Path
os.environ.update({"HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(), "HL_LIVE_ENV_FILE": "missing.env",
                   "HL_LIVE_SCOPE_SWEEP_THREAD": "0"})
import HL_Live_Copy_Service_Core as c


class CrashNow(BaseException):
    """The process dies here: not an Exception, so no handler inside the engine catches it."""


def make_core(state_dir, sent, wallet, sleeve, lifecycle=None, crash_at="", refusal="", refuse_lifecycles=(), rows=None):
    """A LiveCopyCore-shaped object with the REAL DedupeStore on state_dir: calling it again with the same dir is the
    restarted process. Only I/O boundaries (exchange, audit, prewarm) are stubbed."""
    cfg = c.ConfigManager()
    cfg.wallet_cfg = lambda _w: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 12.0}
    cfg.wallet_enabled = lambda _w: True
    cfg.wallet_mode = lambda _w: "ON"
    cfg.copy_mode = lambda _w: "fixed"
    cfg.fixed_notional = lambda _w: 12.0
    cfg.is_symbol_allowed = lambda _coin: (True, "")
    ledger = c.ManualLedger()
    row = ledger.sleeve(wallet, "BTC")
    row.update({"signed_size": sleeve, "direction": "LONG" if sleeve > 0 else "FLAT",
                "position_id": "p" if sleeve else "", "opened_by_intent_id": "i" if sleeve else ""})
    builder = c.IntentBuilder(cfg, ledger)

    class Builder:
        def build_all(self, fill): return builder.build_all(fill)
        def build(self, fill): return builder.build(fill)
        def blocked_locally(self, *_a): return ""

    class Audit:
        def append_order_intent(self, _intent): pass
        def append_reconciliation(self, *a, **k):
            if rows is not None:
                rows.append((a, k))
        def has_fill_row(self, _f): return True

    class Sender:
        def cancel_resting_entries_against(self, _f): return []
        def send_if_allowed(self, intent, _reason):
            if crash_at == "send":
                raise CrashNow()
            if crash_at == "send_after_call":  # the order call was made, then the reply plumbing raised
                intent.exchange_touched = True
                raise RuntimeError("exchange call made, then the reply raised")
            if crash_at == "kill_after_call":  # the order call was made, the process died before the confirm
                intent.exchange_touched = True
                record_send_attempt(intent.fill.leader_fill_id, intent.copy_side, intent.reduce_only_intended)
                raise CrashNow()
            if refusal and (not refuse_lifecycles or c.classify_send_lifecycle(intent) in refuse_lifecycles):
                return False, refusal  # refused before the exchange: no order was placed
            sent.append((intent.copy_side, intent.copy_size, intent.reduce_only_intended))
            return True, "SENT"

    core = c.LiveCopyCore.__new__(c.LiveCopyCore)
    core.intent_builder = Builder()
    core.intents_by_id = {}
    core.dedupe = c.DedupeStore({}, state_dir=Path(state_dir))
    core.audit = Audit()
    core.sender = Sender()
    core._intent_inserts = 0
    core._past_send_keys = set()
    core._guard_key = lambda _f: "guard"
    core._defer_unreadable_truth = lambda *_a: False
    core._append_send_terminal = lambda *_a: None
    core.cfg = type("Cfg", (), {"send_mode_now": lambda _s: "ON"})()
    core.ledger = ledger if lifecycle is None else type(
        "Lifecycle", (), {"classify_leader_side_for_wallet": lambda _s, *_a: (lifecycle, True)})()
    core._send_lock = threading.Lock()
    core._idem_lock = threading.Lock()
    core._idem_accepted = set()
    core._idem_duplicate_audited = set()
    core._attempted_orders = set()
    for _row in c.iter_csv_rows(c.SEND_ATTEMPTS_CSV):  # the durable record the startup seeding reads
        _afid = str(_row.get("leader_fill_id") or "").strip()
        if _afid:
            core._idem_accepted.add(_afid)
            core._attempted_orders.add((_afid, str(_row.get("side") or "").strip().upper(),
                                        str(_row.get("reduce_only_sent") or "").strip().lower() in {"true", "1"}))
    core._prewarm_with_parity = lambda *_a: None
    core._read_fills_of_withdrawn_limits = lambda *_a: None
    core._apply_fills_of_withdrawn_limits = lambda *_a: None
    return core


def flip_fill(fid, wallet):
    """The leader flips: one fill closes the 10 long and opens the opposite side (close intent, then entry)."""
    return c.LeaderFill(fid, wallet, "BTC", "SELL", 100.0, 16.0, c.utc_now_ms(), "TEST", 0,
                        {"startPosition": "10", "dir": "Close Long"})


def record_send_attempt(fid, side, reduce_only):
    """The send_attempts row the real sender writes before the physical call (T1a pending_send)."""
    path = Path(c.SEND_ATTEMPTS_CSV)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = not path.exists() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["leader_fill_id", "side", "reduce_only_sent"])
        if header:
            w.writeheader()
        w.writerow({"leader_fill_id": fid, "side": side, "reduce_only_sent": "True" if reduce_only else "False"})


def flip_cross_fill(fid, wallet):
    """The reviewer's flip-cross reproduction: one SELL closes a 2 long and opens the other way."""
    return c.LeaderFill(fid, wallet, "BTC", "SELL", 100.0, 16.0, c.utc_now_ms(), "TEST", 0,
                        {"startPosition": "2", "dir": "Close Long"})


def exit_fill(fid, wallet):
    """The leader's close of a 10-long position: 6 of it."""
    return c.LeaderFill(fid, wallet, "BTC", "SELL", 100.0, 6.0, c.utc_now_ms(), "TEST", 0,
                        {"startPosition": "10", "dir": "Close Long"})


RESOLVED_WIRE = {"ok": True, "sdk_coin": "ZWIRE", "sz_decimals": 2, "price_max_decimals": 4, "perp_dexs": [""],
                 "sdk_order_compatible": True, "min_order_value_usd": 1.0, "min_size": 0.0, "status": "OK"}


def exit_intent(wallet, sleeve):
    """A real EXIT intent for a `sleeve` long position, built by the real IntentBuilder."""
    cfg = c.ConfigManager()
    cfg.wallet_cfg = lambda _w: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 12.0}
    cfg.wallet_enabled = lambda _w: True
    cfg.wallet_mode = lambda _w: "ON"
    cfg.copy_mode = lambda _w: "fixed"
    cfg.fixed_notional = lambda _w: 12.0
    cfg.is_symbol_allowed = lambda _coin: (True, "")
    ledger = c.ManualLedger()
    row = ledger.sleeve(wallet, "BTC")
    row.update({"signed_size": sleeve, "direction": "LONG", "position_id": "p", "opened_by_intent_id": "i"})
    fill = c.LeaderFill("wire-exit", wallet, "BTC", "SELL", 100.0, 6.0, c.utc_now_ms(), "TEST", 0,
                        {"startPosition": "10", "dir": "Close Long"})
    return c.IntentBuilder(cfg, ledger).build(fill)


def real_gateway(exchange):
    """The real SenderGateway with only the exchange boundary and wire validation stubbed (the seam the core
    self-test uses), so _send_real runs for real."""
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter())
    gw._resolve_coin = lambda coin: dict(RESOLVED_WIRE)
    gw._get_exchange_client = lambda *a, **k: exchange
    gw._exchange_client_has_symbol = lambda *a, **k: True
    gw._validate_final_wire_order = lambda *a, **k: (True, {})
    gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
    return gw


def confirmed_ids(state_dir):
    """The ids on the confirm JSONL, i.e. what a restart would load as already handled."""
    path = Path(state_dir) / c.DEDUPE_IDS_JSONL_NAME
    if not path.exists():
        return []
    return [json.loads(line)["id"] for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class ExitIdPersistence(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="exitid_"))

    def test_confirmed_exit_is_not_replayed_after_restart(self):
        w, fid, sent = "0x" + "1" * 40, "exit-sent-1", []
        first = make_core(self.d, sent, w, 10.0)
        _ok, status, _intent = first._process_leader_fill_inner(exit_fill(fid, w), None, "")
        self.assertEqual(sent, [("SELL", 6.0, True)], f"the close is sent once: {status}")
        first.dedupe.flush_jsonl()  # the cycle-end state write lands before the process stops
        restarted = make_core(self.d, sent, w, 10.0)  # a fresh DedupeStore on the same files
        restarted._process_leader_fill_inner(exit_fill(fid, w), None, "")
        self.assertEqual(sent, [("SELL", 6.0, True)], "a confirmed exit is never replayed after a restart")
        self.assertIn(fid, confirmed_ids(self.d), "a sent close id is on the confirm JSONL")

    def test_accepted_but_unconfirmed_exit_is_replayed_after_restart(self):
        w, fid, sent = "0x" + "2" * 40, "exit-crashed-1", []
        first = make_core(self.d, sent, w, 10.0, crash_at="send")
        with self.assertRaises(CrashNow):
            first._process_leader_fill_inner(exit_fill(fid, w), None, "")
        first.dedupe.flush_jsonl()
        self.assertEqual(sent, [], "the crash landed before the send returned")
        self.assertNotIn(fid, confirmed_ids(self.d), "nothing is persisted before the send attempt is on record")
        restarted = make_core(self.d, sent, w, 10.0)
        restarted._process_leader_fill_inner(exit_fill(fid, w), None, "")
        self.assertEqual(len(sent), 1, "an exit that never reached the exchange is replayed, not lost")

    def test_confirmed_exit_on_a_flat_sleeve_sends_nothing(self):
        w, fid, sent = "0x" + "3" * 40, "exit-flat-1", []
        first = make_core(self.d, sent, w, 10.0, lifecycle="EXIT")
        first._process_leader_fill_inner(exit_fill(fid, w), None, "")
        first.dedupe.flush_jsonl()
        sent.clear()  # this close filled: the sleeve is flat when the engine restarts
        restarted = make_core(self.d, sent, w, 0.0, lifecycle="EXIT")
        restarted._process_leader_fill_inner(exit_fill(fid, w), None, "")
        self.assertEqual(sent, [], "a confirmed exit is not offered to the sender again, so a flat sleeve cannot flip")
        self.assertIn(fid, confirmed_ids(self.d), "the id was on the confirm JSONL before the restart")

    def test_exit_refused_before_exchange_is_replayed_after_restart(self):
        # A refusal from the sender's own gates (master real-orders off, sender key invalid) never reaches the
        # exchange, so the close is still owed: it must not be confirmed, and a restart must replay it.
        for refusal in ("SEND_BLOCKED_SENDER_KEY_NOT_VALID", "MASTER_REAL_ORDERS_OFF"):
            with self.subTest(refusal=refusal):
                d = Path(tempfile.mkdtemp(prefix="exitid_refused_"))
                w, fid, sent = "0x" + "4" * 40, "exit-refused-" + refusal, []
                first = make_core(d, sent, w, 10.0, refusal=refusal)
                first._process_leader_fill_inner(exit_fill(fid, w), None, "")
                self.assertEqual(sent, [], "a pre-exchange refusal places no order")
                first.dedupe.flush_jsonl()
                on_disk = confirmed_ids(d)
                restarted = make_core(d, sent, w, 10.0)
                restarted._process_leader_fill_inner(exit_fill(fid, w), None, "")
                self.assertEqual(len(sent), 1, "an exit refused before the exchange is replayed, not lost")
                self.assertNotIn(fid, on_disk, "a close that never reached the exchange is not confirmed")

    def test_exception_after_the_physical_call_confirms_the_exit(self):
        # the order may exist although the call raised: the close is owned, so it is never replayed
        w, fid, sent = "0x" + "5" * 40, "exit-touched-1", []
        first = make_core(self.d, sent, w, 10.0, crash_at="send_after_call")
        first._process_leader_fill_inner(exit_fill(fid, w), None, "")
        first.dedupe.flush_jsonl()
        restarted = make_core(self.d, sent, w, 10.0)
        restarted._process_leader_fill_inner(exit_fill(fid, w), None, "")
        self.assertEqual(sent, [], "no second close after an order call that raised")
        self.assertIn(fid, confirmed_ids(self.d), "a close whose order call was made is confirmed")

    def test_real_send_marks_the_intent_before_the_physical_call(self):
        intent = exit_intent("0x" + "6" * 40, 10.0)
        seen = []

        class Exchange:
            def order(self, coin, is_buy, size, px, tif, reduce_only=False):
                seen.append(bool(getattr(intent, "exchange_touched", False)))
                raise RuntimeError("reply plumbing failed after the order call")

        gw = real_gateway(Exchange())
        os.environ["HL_LIVE_HL_PRIVATE_KEY"] = "0x" + "1" * 64
        saved = c.HLAccount, c.HLExchange
        saved_mid, saved_mark = c.follower_mid, c.follower_position_mark
        c.HLAccount, c.HLExchange = object, object
        c.follower_mid = lambda _coin: 2.4  # the wire price source, stubbed: no network in a unit test
        c.follower_position_mark = lambda _coin: 2.4
        try:
            gw._send_real(intent)
        finally:
            c.HLAccount, c.HLExchange = saved
            c.follower_mid, c.follower_position_mark = saved_mid, saved_mark
            os.environ.pop("HL_LIVE_HL_PRIVATE_KEY", None)
        self.assertEqual(seen, [True], "the intent is marked before exchange.order is called")

    def test_pre_exchange_refusal_does_not_touch_the_intent(self):
        intent = exit_intent("0x" + "7" * 40, 10.0)
        intent.decision = "UNRESOLVED"  # refused by the sender's first gate: send_allowed is False

        class Exchange:
            def order(self, *a, **k):
                raise AssertionError("a refused intent must not reach the exchange")

        gw = real_gateway(Exchange())
        ok, status = gw.send_if_allowed(intent, "")
        self.assertEqual((ok, status), (False, "INTENT_NOT_SEND_ALLOWED"))
        self.assertFalse(getattr(intent, "exchange_touched", False), "a pre-call refusal stays untouched")

    def test_refused_close_on_a_flip_is_replayed_without_resending_the_open(self):
        # a flip fill is [close, replacement entry]: the refused close is still owed, the sent entry is not
        w, fid, sent = "0x" + "8" * 40, "flip-1", []
        first = make_core(self.d, sent, w, 10.0, refusal="SEND_BLOCKED_SENDER_KEY_NOT_VALID",
                          refuse_lifecycles=("EXIT", "REDUCE"))
        first._process_leader_fill_inner(flip_fill(fid, w), None, "")
        self.assertEqual([s[2] for s in sent], [False], f"only the replacement entry is sent: {sent}")
        first.dedupe.flush_jsonl()
        sent.clear()
        restarted = make_core(self.d, sent, w, 10.0)
        restarted._process_leader_fill_inner(flip_fill(fid, w), None, "")
        closes = [s for s in sent if s[2]]
        opens = [s for s in sent if not s[2]]
        self.assertEqual(len(closes), 1, f"the refused close is replayed exactly once: {sent}")
        self.assertEqual(opens, [], f"the sent entry is never re-sent: {sent}")

    def test_flip_replay_with_a_flipped_sleeve_never_resends_the_entry_or_sends_an_add(self):
        # reviewer reproduction: PASS1 sleeve +2 (close refused, entry sent and recorded), PASS2 sleeve -4
        w, fid, sent, rows = "0x" + "9" * 40, "flip-cross-1", [], []
        d = Path(tempfile.mkdtemp(prefix="flipcross_"))
        first = make_core(d, sent, w, 2.0, refusal="SEND_BLOCKED_SENDER_KEY_NOT_VALID",
                          refuse_lifecycles=("EXIT", "REDUCE"), rows=rows)
        first._process_leader_fill_inner(flip_cross_fill(fid, w), None, "")
        self.assertEqual(sent, [("SELL", 0.12, False)], "PASS1: the close is refused, only the entry is sent")
        first.dedupe.flush_jsonl()
        sent.clear()
        rows.clear()
        restarted = make_core(d, sent, w, -4.0, rows=rows)
        restarted._process_leader_fill_inner(flip_cross_fill(fid, w), None, "")
        self.assertEqual(sent, [], "PASS2: no second entry and no add for an order already on record")
        states = {k.get("terminal_state") for _a, k in rows}
        self.assertTrue(states & {"ORDER_ALREADY_ON_RECORD", "CLOSE_REPLAY_REFUSED_NOT_REDUCE_ONLY"},
                        f"the refused order is recorded: {rows}")
        self.assertIn(fid + "#sell#entry", confirmed_ids(d), "the entry order key is durable and role-based")

    def test_crash_after_the_call_before_the_settle_never_sends_again(self):
        # the pending_send row is written before the call, so a restart can tell the order may exist
        w, fid, sent = "0x" + "a" * 40, "exit-durable-1", []
        d = Path(tempfile.mkdtemp(prefix="exitdurable_"))
        first = make_core(d, sent, w, 10.0, crash_at="kill_after_call")
        with self.assertRaises(CrashNow):
            first._process_leader_fill_inner(exit_fill(fid, w), None, "")
        self.assertEqual(sent, [], "the process died at the call")
        self.assertNotIn(fid, confirmed_ids(d), "no dedupe confirm was written before the crash")
        restarted = make_core(d, sent, w, 10.0)  # seeds from send_attempts.csv, as the real startup does
        restarted._process_leader_fill_inner(exit_fill(fid, w), None, "")
        self.assertEqual(sent, [], "the durable send row owns the close: no second send")

    def test_a_flip_sends_its_replacement_entry_in_the_same_pass_as_the_close(self):
        # the close and its replacement entry belong to one first pass: neither may be refused as a replay
        w, fid, sent, rows = "0x" + "b" * 40, "flip-normal-1", [], []
        d = Path(tempfile.mkdtemp(prefix="flipnormal_"))
        core = make_core(d, sent, w, 10.0, rows=rows)
        core._process_leader_fill_inner(flip_fill(fid, w), None, "")
        self.assertEqual(sent, [("SELL", 10.0, True), ("SELL", 0.12, False)],
                         f"the close and its replacement entry are both sent: {sent}")
        self.assertEqual([k.get("terminal_state") for _a, k in rows], [], "nothing is refused on a first pass")

    def test_a_rebuilt_order_is_refused_when_the_close_is_already_on_record(self):
        # PASS1: the close is sent and recorded, its replacement entry is refused before the exchange
        # PASS2 with a flipped sleeve: the rebuild has no reduce-only order, so nothing may go out as an add
        w, fid, sent, rows = "0x" + "c" * 40, "flip-refuse-1", [], []
        d = Path(tempfile.mkdtemp(prefix="fliprefuse_"))
        first = make_core(d, sent, w, 2.0, refusal="SEND_BLOCKED_SENDER_KEY_NOT_VALID",
                          refuse_lifecycles=("ENTRY",), rows=rows)
        first._process_leader_fill_inner(flip_cross_fill(fid, w), None, "")
        self.assertEqual(sent, [("SELL", 2.0, True)], "PASS1 sends the close only")
        first.dedupe.flush_jsonl()
        self.assertIn(fid + "#sell#close", confirmed_ids(d), "the close order key is durable")
        sent.clear()
        rows.clear()
        restarted = make_core(d, sent, w, -4.0, rows=rows)
        restarted._process_leader_fill_inner(flip_cross_fill(fid, w), None, "")
        self.assertEqual(sent, [], "a rebuilt non-reduce-only order is never sent once the close is on record")
        self.assertIn("CLOSE_REPLAY_REFUSED_NOT_REDUCE_ONLY", {k.get("terminal_state") for _a, k in rows})


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ExitIdPersistence)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"TOTAL={result.testsRun} FAILED={len(result.failures)+len(result.errors)}")
    raise SystemExit(not result.wasSuccessful())
