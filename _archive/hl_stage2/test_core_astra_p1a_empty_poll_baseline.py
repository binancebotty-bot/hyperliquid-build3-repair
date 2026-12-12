# Astra P1(a): a successful EMPTY follower poll must complete the copy-account baseline, so the first real own
# fill after it is booked, not swallowed as a historical baseline fill. Also: a page-capped PARTIAL read taken before
# any baseline must not complete it, and a restart after a HOT-poll baseline must keep it (exactly-once).
# Runs under python 3.11:   py -3.11 -m unittest test_core_astra_p1a_empty_poll_baseline -v
import os, tempfile, unittest
from pathlib import Path
from unittest import mock
os.environ.update({"HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(), "HL_LIVE_ENV_FILE": "missing.env", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
                   "HL_LIVE_DISABLE_NETWORK_REFRESH": "1", "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0"})
import HL_Live_Copy_Service_Core as c

W = "0x" + "a" * 40


class EmptyPoll:
    def poll_copy_account_fills(self, user_wallet, start_ms, end_ms=None, **_k):
        return [], "COPY_ACCOUNT_POLLED"


class PartialPoll:
    def poll_copy_account_fills(self, user_wallet, start_ms, end_ms=None, **_k):
        return ([{"copy_fill_id": "astra-p1a-page-1", "coin": "ETH", "side": "BUY", "price": "1000", "size": "0.01",
                  "timestamp_ms": c.utc_now_ms() - 1000}], "COPY_ACCOUNT_POLL_PARTIAL")


class OwnFillPoll:
    def poll_copy_account_fills(self, user_wallet, start_ms, end_ms=None, **_k):
        return ([{"copy_fill_id": "astra-p1a-own-1", "coin": "ETH", "side": "BUY", "price": "1000", "size": "0.01",
                  "timestamp_ms": c.utc_now_ms()}], "COPY_ACCOUNT_POLLED")


def _fresh_state():
    for path in (c.COPY_POLL_STATE_FILE, c.CORE_RUNTIME_STATE_FILE, c.SERVICE_STATE_FILE):
        try:
            path.unlink(missing_ok=True)
        except Exception:
            pass


class AstraP1aEmptyPollBaseline(unittest.TestCase):
    def setUp(self):
        _fresh_state()

    def test_empty_poll_completes_baseline_and_first_own_fill_is_booked(self):
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = EmptyPoll()
        core.run_cycle(use_source_csv=False, poll_live=False, poll_copy=True, reconcile_exchange=False)
        self.assertTrue(core.dedupe.copy_account_baseline_set, "an empty successful poll must complete the copy baseline")
        core.copy_ingestor = OwnFillPoll()
        summary = core.run_cycle(use_source_csv=False, poll_live=False, poll_copy=True, reconcile_exchange=False)
        self.assertNotEqual(summary.copy_account_status, "COPY_ACCOUNT_BASELINED")
        self.assertEqual(summary.copy_fills_baselined, 0, "first own fill after an empty baseline was baselined away")

    def test_page_capped_partial_read_before_baseline_keeps_baseline_incomplete(self):
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = PartialPoll()
        cursor_before = c.copy_cursor_ms()
        summary = core.run_cycle(use_source_csv=False, poll_live=False, poll_copy=True, reconcile_exchange=False)
        self.assertFalse(core.dedupe.copy_account_baseline_set, "a page-capped read must not complete the baseline")
        self.assertNotEqual(summary.copy_account_status, "COPY_ACCOUNT_BASELINED")
        self.assertEqual(c.copy_cursor_ms(), cursor_before, "a held read must not move the copy cursor")

    def test_restart_after_hot_baseline_keeps_it_and_first_own_fill_counts_once(self):
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = EmptyPoll()
        core.copy_poll_once(c.CycleSummary(), hot=True)  # hot poll: the gap the review named (no dedupe checkpoint)
        self.assertTrue(core.dedupe.copy_account_baseline_set)
        restarted = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)  # process restart: state comes from disk
        self.assertTrue(restarted.dedupe.copy_account_baseline_set, "a hot-poll baseline must survive a restart")
        restarted.copy_ingestor = OwnFillPoll()
        summary = c.CycleSummary()
        restarted.copy_poll_once(summary, hot=False)
        self.assertNotEqual(summary.copy_account_status, "COPY_ACCOUNT_BASELINED")
        self.assertEqual(summary.copy_fills_baselined, 0)


class _OwnFillAfterRestart:
    """Exchange copy fill for the order this engine placed: same coin, side, size, and a time just after the intent."""
    def __init__(self, fill_id, ts, oid=""):
        self.fill_id, self.ts, self.oid = fill_id, ts, oid

    def poll_copy_account_fills(self, user_wallet, start_ms, end_ms=None, **_k):
        return ([{"copy_fill_id": self.fill_id, "coin": "ETH", "side": "BUY", "price": "1000", "size": "0.01",
                  "time": self.ts, "timestamp_ms": self.ts, "hash": self.fill_id, "oid": self.oid}], "COPY_ACCOUNT_POLLED")


def _persist_own_attempt(intent, oid):
    """Persist fake-exchange ownership evidence through the real audit writers."""
    writer = c.AuditLogWriter()
    writer.append_order_intent(intent)
    writer.append_send_attempt({
        "created_at_ms": c.utc_now_ms(),
        "attempt_id": "astra-p1a-attempt-" + oid,
        "intent_id": intent.intent_id,
        "leader_fill_id": intent.fill.leader_fill_id,
        "leader_wallet": intent.fill.leader_wallet,
        "coin": intent.fill.coin,
        "side": intent.copy_side,
        "copy_size": str(intent.copy_size),
        "copy_notional": str(intent.copy_notional),
        "limit_price": str(intent.fill.price),
        "leader_fill_timestamp_ms": intent.fill.timestamp_ms,
        "sleeve_id": intent.sleeve_id,
        "position_id": intent.position_id,
        "status": "SENT_ACCEPTED",
        "exchange_order_id": oid,
        "terminal_state": "ACCEPTED",
    })


def _live_fill_rows_for(copy_fill_id):
    """Exact match on the copy fill id column (not a substring of the whole row)."""
    return [r for r in c.read_csv_rows(c.LIVE_FILLS_CSV) if r.get("copy_fill_id") == copy_fill_id]


def _sleeve(wallet, coin):
    """The persisted sleeve for (wallet, coin), read from manual_live_positions.json on disk (not from memory)."""
    raw = c.load_json(c.MANUAL_LIVE_POSITIONS_FILE, {})
    return ((raw.get("by_wallet") or {}).get(wallet) or {}).get(coin) or {}


class AstraP1aRestartMatcher(unittest.TestCase):
    """Offline matcher case: persisted send evidence and a matching OID establish ownership.
    Retain the original injected-intent boundary and restart/replay sequence."""
    def setUp(self):
        _fresh_state()

    def test_first_own_fill_after_restart_is_matched_and_booked_exactly_once(self):
        now = c.utc_now_ms()
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = EmptyPoll()
        core.copy_poll_once(c.CycleSummary(), hot=False)  # baseline on the empty poll, persisted
        self.assertTrue(core.dedupe.copy_account_baseline_set)

        leader = c.LeaderFill(leader_fill_id="astra-p1a-leader-1", leader_wallet=W, coin="ETH", side="BUY", price=1000.0,
                              size=0.01, timestamp_ms=now, source="POLL", ws_received_ms=0, raw={"dir": "Open Long", "startPosition": "0"})
        intent = c.Intent(intent_id="astra-p1a-intent-1", fill=leader, copy_side="BUY", copy_size=0.01, copy_notional=10.0,
                          wallet_mode="ON", copy_mode="fixed", decision="SEND_ALLOWED", reason="test", sleeve_id=W + "::ETH", position_id="p",
                          position_direction_before="", wallet_position_before=0.0, coin_net_before=0.0,
                          reduce_only_intended=False, reduce_only_sent_planned=False, created_at_ms=now)

        oid = "555101"
        _persist_own_attempt(intent, oid)
        restarted = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)  # restart: state from disk
        restarted.intents_by_id = {intent.intent_id: intent}
        restarted.copy_ingestor = _OwnFillAfterRestart("astra-p1a-own-restart-1", now + 50, oid=oid)
        restarted.copy_poll_once(c.CycleSummary(), hot=False)
        self.assertIn("astra-p1a-own-restart-1", restarted.matcher.matched_copy_fill_ids, "first own fill after restart must match")
        rows = _live_fill_rows_for("astra-p1a-own-restart-1")
        self.assertEqual(len(rows), 1, "booked exactly once after the first restart")
        row = rows[0]  # attributable: the row names the intent and the leader fill it came from, with the copied quantity
        self.assertEqual(row["intent_id"], "astra-p1a-intent-1")
        self.assertEqual(row["leader_fill_id"], "astra-p1a-leader-1")
        self.assertEqual(row["leader_wallet"], W)
        self.assertEqual(row["side"], "BUY")
        self.assertEqual(row["exchange_order_id"], oid)
        self.assertAlmostEqual(float(row["fill_size"]), 0.01, places=9, msg="booked quantity must equal the copy fill quantity")

        again = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)  # second restart replays the same exchange fill
        again.intents_by_id = {intent.intent_id: intent}
        again.copy_ingestor = _OwnFillAfterRestart("astra-p1a-own-restart-1", now + 50, oid=oid)
        again.copy_poll_once(c.CycleSummary(), hot=False)
        self.assertEqual(len(_live_fill_rows_for("astra-p1a-own-restart-1")), 1, "replay after a second restart must not book it again")


class AstraP1aBoundedBaselineIds(unittest.TestCase):
    """(2) Baseline IDs persist across restart beyond the in-state tail bound, and a fill past the bound is not baselined away."""
    def setUp(self):
        _fresh_state()

    def test_baseline_ids_past_the_tail_bound_survive_restart_and_are_not_rebooked(self):
        n = c.DEDUPE_TAIL_LIMIT + 1
        base_ts = c.utc_now_ms() - 10_000_000
        baseline_fills = [{"copy_fill_id": f"astra-p1a-hist-{i}", "coin": "ETH", "side": "BUY", "price": "1000", "size": "0.01",
                           "timestamp_ms": base_ts + i, "hash": f"astra-p1a-hist-{i}"} for i in range(n)]

        class Baseline:
            def poll_copy_account_fills(self, user_wallet, start_ms, end_ms=None, **_k):
                return list(baseline_fills), "COPY_ACCOUNT_POLLED"

        class Replay:  # the oldest baselined fill is re-read after restart
            def poll_copy_account_fills(self, user_wallet, start_ms, end_ms=None, **_k):
                return [baseline_fills[0]], "COPY_ACCOUNT_POLLED"

        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = Baseline()
        core.copy_poll_once(c.CycleSummary(), hot=False)
        self.assertTrue(core.dedupe.copy_account_baseline_set)
        self.assertEqual(core.dedupe.copy_account_baseline_fill_count, n)
        tail = core.dedupe.export()["processed_copy_fill_ids"]
        self.assertLessEqual(len(tail), c.DEDUPE_TAIL_LIMIT, "the in-state tail is bounded")
        self.assertNotIn("astra-p1a-hist-0", tail, "the oldest baseline id is past the in-state tail bound")

        restarted = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)  # restart: must still know the id past the bound
        restarted.copy_ingestor = Replay()
        summary = c.CycleSummary()
        restarted.copy_poll_once(summary, hot=False)
        self.assertEqual(summary.copy_fills_deduped, 1, "a baseline id past the bound must be recognised after restart")
        self.assertEqual(summary.copy_fills_unmatched, 0, "and must not be booked as a new fill")
        self.assertEqual(summary.copy_fills_baselined, 0)


class AstraP1aPositiveOwnership(unittest.TestCase):
    """RED first. A copy fill is attributed to an intent only with POSITIVE evidence: its OID equals an exchange_order_id
    in a persisted send-attempt row for that intent. A foreign fill, or an ambiguous fill (same coin, side and time but no
    OID or no send evidence), must not be booked. The control, with matching evidence, must still book exactly once.
    Real startup: the intent and send row are written through the real writers, then a fresh Core runs its first baseline."""

    def setUp(self):
        _fresh_state()

    def _case(self, tag, copy_oid, with_send_evidence):
        now = c.utc_now_ms()
        leader_fill_id = f"astra-p1a-leader-{tag}"
        intent_id = f"astra-p1a-intent-{tag}"
        sleeve_key = W + "::ETH"
        leader = c.LeaderFill(leader_fill_id=leader_fill_id, leader_wallet=W, coin="ETH", side="BUY", price=1000.0, size=0.01,
                              timestamp_ms=now, source="POLL", ws_received_ms=0, raw={"dir": "Open Long", "startPosition": "0"})
        intent = c.Intent(intent_id=intent_id, fill=leader, copy_side="BUY", copy_size=0.01, copy_notional=10.0, wallet_mode="ON",
                          copy_mode="fixed", decision="SEND_ALLOWED", reason="test", sleeve_id=sleeve_key, position_id="p",
                          position_direction_before="", wallet_position_before=0.0, coin_net_before=0.0,
                          reduce_only_intended=False, reduce_only_sent_planned=False, created_at_ms=now)
        writer = c.AuditLogWriter()
        writer.append_order_intent(intent)
        # one exchange order id per case, so the shared audit directory never maps one OID to two intents
        order_oid = {"foreign": "555201", "noid": "555202", "nosend": "555203", "own": "555204"}[tag]
        if with_send_evidence:
            writer.append_send_attempt({"created_at_ms": now, "attempt_id": f"attempt-{tag}", "intent_id": intent_id,
                                        "leader_fill_id": leader_fill_id, "leader_wallet": W, "coin": "ETH", "side": "BUY",
                                        "copy_size": "0.01", "sleeve_id": sleeve_key, "status": "SENT_ACCEPTED",
                                        "exchange_order_id": order_oid, "terminal_state": "ACCEPTED"})
        sleeve_before = float(_sleeve(W, "ETH").get("signed_size", 0.0))
        copy_fill_id = f"astra-p1a-copy-{tag}"
        fill = {"copy_fill_id": copy_fill_id, "coin": "ETH", "side": "BUY", "price": "1000", "size": "0.01",
                "time": now + 50, "timestamp_ms": now + 50, "hash": copy_fill_id, "oid": copy_oid}

        class OnePoll:
            def poll_copy_account_fills(self, user_wallet, start_ms, end_ms=None, **_k):
                return [dict(fill)], "COPY_ACCOUNT_POLLED"

        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)  # real startup: intents and send rows come from disk
        core.copy_ingestor = OnePoll()
        core.copy_poll_once(c.CycleSummary(), hot=False)  # the first complete poll is the baseline poll
        sleeve_delta = float(_sleeve(W, "ETH").get("signed_size", 0.0)) - sleeve_before
        return _live_fill_rows_for(copy_fill_id), sleeve_delta

    def test_foreign_fill_with_same_coin_side_time_is_not_booked(self):
        rows, delta = self._case("foreign", copy_oid="700001", with_send_evidence=True)  # a different order: no evidence
        self.assertEqual(len(rows), 0, "a foreign fill must not be attributed to our intent")
        self.assertAlmostEqual(delta, 0.0, places=9)

    def test_ambiguous_fill_without_oid_is_not_booked(self):
        rows, delta = self._case("noid", copy_oid="", with_send_evidence=True)  # same coin, side and time, no OID
        self.assertEqual(len(rows), 0, "a fill with no OID must not be attributed on coin, side and time alone")
        self.assertAlmostEqual(delta, 0.0, places=9)

    def test_ambiguous_fill_without_send_evidence_is_not_booked(self):
        rows, delta = self._case("nosend", copy_oid="", with_send_evidence=False)  # no send row exists
        self.assertEqual(len(rows), 0, "without send evidence nothing may be attributed")
        self.assertAlmostEqual(delta, 0.0, places=9)

    def test_control_matching_oid_with_send_evidence_is_booked_once(self):
        rows, delta = self._case("own", copy_oid="555204", with_send_evidence=True)
        self.assertEqual(len(rows), 1, "control: the matching OID with send evidence must be booked exactly once")
        self.assertAlmostEqual(delta, 0.01, places=9)


class AstraP1aFailedWriteRetryRestart(unittest.TestCase):
    """Failed baseline checkpoint write, then a successful retry, then a restart: the first own fill is booked once."""
    def setUp(self):
        _fresh_state()

    def test_failed_write_retry_restart_books_first_own_fill_once(self):
        real_write = c.atomic_write_json
        injected = {"left": 1, "armed": False}  # armed only around the baseline poll, not during construction

        def flaky_write(path, payload, *a, **k):
            if injected["armed"] and injected["left"] and Path(path) == Path(c.CORE_RUNTIME_STATE_FILE):
                injected["left"] -= 1
                raise OSError("injected write failure on the core runtime checkpoint")
            return real_write(path, payload, *a, **k)

        now = c.utc_now_ms()
        leader = c.LeaderFill(leader_fill_id="astra-p1a-leader-retry", leader_wallet=W, coin="ETH", side="BUY", price=1000.0,
                              size=0.01, timestamp_ms=now, source="POLL", ws_received_ms=0, raw={"dir": "Open Long", "startPosition": "0"})
        intent = c.Intent(intent_id="astra-p1a-intent-retry", fill=leader, copy_side="BUY", copy_size=0.01, copy_notional=10.0,
                          wallet_mode="ON", copy_mode="fixed", decision="SEND_ALLOWED", reason="test", sleeve_id=W + "::ETH", position_id="p",
                          position_direction_before="", wallet_position_before=0.0, coin_net_before=0.0,
                          reduce_only_intended=False, reduce_only_sent_planned=False, created_at_ms=now)

        with mock.patch.object(c, "atomic_write_json", side_effect=flaky_write):
            core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
            core.copy_ingestor = EmptyPoll()
            injected["armed"] = True
            try:
                core.copy_poll_once(c.CycleSummary(), hot=False)  # baseline completes in memory; its checkpoint write fails
            except OSError:
                pass
            finally:
                injected["armed"] = False
            self.assertEqual(injected["left"], 0, "the injected failure must have happened")

            core.copy_poll_once(c.CycleSummary(), hot=False)  # retry: the checkpoint is written this time
            persisted = c.load_json(c.CORE_RUNTIME_STATE_FILE, {})
            self.assertTrue(persisted.get("copy_account_baseline_set"), "after the retry the baseline must be durable on disk")

            oid = "555102"
            _persist_own_attempt(intent, oid)
            core.intents_by_id = {intent.intent_id: intent}  # the first own fill arrives after the retry
            core.copy_ingestor = _OwnFillAfterRestart("astra-p1a-own-retry-1", now + 50, oid=oid)
            core.copy_poll_once(c.CycleSummary(), hot=False)

            restarted = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)  # restart after the retry
            restarted.intents_by_id = {intent.intent_id: intent}
            restarted.copy_ingestor = _OwnFillAfterRestart("astra-p1a-own-retry-1", now + 50, oid=oid)
            restarted.copy_poll_once(c.CycleSummary(), hot=False)

        self.assertEqual(len(_live_fill_rows_for("astra-p1a-own-retry-1")), 1, "the first own fill is booked exactly once across failed write, retry and restart")
        self.assertEqual(_live_fill_rows_for("astra-p1a-own-retry-1")[0]["exchange_order_id"], oid)
        self.assertEqual(_live_fill_rows_for("astra-p1a-own-retry-1")[0]["intent_id"], intent.intent_id)


class AstraP1aCrashWindowRed(unittest.TestCase):
    """RED (expected to fail on 3f1f3129). Crash window: the baseline checkpoint write fails, the process dies with no retry
    and no flush, and the restarted Core must still book the first own fill exactly once. The engine does not reload
    intents from ORDER_INTENTS_CSV on start (intents_by_id is filled only in-process), so the intent is supplied to the
    restarted Core here; that gap is the reason this test is red."""
    def setUp(self):
        # The crash witness requires a genuinely empty ledger and fresh audit/claim history.
        # Keep the same scratch scope for the initial Core and both simulated restarts.
        audit_root = c.AUDIT_DIR
        scratch = Path(self.enterContext(tempfile.TemporaryDirectory()))
        audit_paths = {name: scratch / value.relative_to(audit_root)
                       for name, value in vars(c).items()
                       if isinstance(value, Path) and value.is_relative_to(audit_root)}
        self.enterContext(mock.patch.multiple(c, **audit_paths))

    def test_crash_before_checkpoint_does_not_swallow_first_own_fill(self):
        real_write = c.atomic_write_json
        armed = {"on": False, "fired": 0}

        def failing_write(path, payload, *a, **k):
            if armed["on"] and Path(path) == Path(c.CORE_RUNTIME_STATE_FILE):
                armed["fired"] += 1
                raise OSError("injected crash-window failure on the core runtime checkpoint")
            return real_write(path, payload, *a, **k)

        now = c.utc_now_ms()
        leader = c.LeaderFill(leader_fill_id="astra-p1a-leader-crash", leader_wallet=W, coin="ETH", side="BUY", price=1000.0,
                              size=0.01, timestamp_ms=now, source="POLL", ws_received_ms=0, raw={"dir": "Open Long", "startPosition": "0"})
        intent = c.Intent(intent_id="astra-p1a-intent-crash", fill=leader, copy_side="BUY", copy_size=0.01, copy_notional=10.0,
                          wallet_mode="ON", copy_mode="fixed", decision="SEND_ALLOWED", reason="test", sleeve_id=W + "::ETH", position_id="p",
                          position_direction_before="", wallet_position_before=0.0, coin_net_before=0.0,
                          reduce_only_intended=False, reduce_only_sent_planned=False, created_at_ms=now)
        cursor_before = c.copy_cursor_ms()
        c.AuditLogWriter().append_order_intent(intent)  # persisted through the real writer before the crash

        c.AuditLogWriter().append_send_attempt({"created_at_ms": now, "attempt_id": "attempt-crash", "intent_id": "astra-p1a-intent-crash",
                                                "leader_fill_id": "astra-p1a-leader-crash", "leader_wallet": W, "coin": "ETH",
                                                "side": "BUY", "copy_size": "0.01", "sleeve_id": W + "::ETH",
                                                "status": "SENT_ACCEPTED", "exchange_order_id": "555002", "terminal_state": "ACCEPTED"})

        with mock.patch.object(c, "atomic_write_json", side_effect=failing_write):
            core1 = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
            core1.copy_ingestor = EmptyPoll()
            armed["on"] = True
            try:
                core1.copy_poll_once(c.CycleSummary(), hot=False)
            except OSError:
                pass
            finally:
                armed["on"] = False
            del core1  # the process dies here: no retry, no flush

            self.assertEqual(armed["fired"], 1, "the checkpoint failure must have happened")
            self.assertFalse(bool(c.load_json(c.CORE_RUNTIME_STATE_FILE, {}).get("copy_account_baseline_set")),
                             "the disk baseline must be absent after the failed checkpoint")
            self.assertEqual(c.copy_cursor_ms(), cursor_before, "the copy cursor must be unchanged after the failed checkpoint")

            core2 = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)  # restart from disk
            self.assertIn(intent.intent_id, core2.intents_by_id, "the restarted Core must reload the persisted intent from disk")
            core2.copy_ingestor = _OwnFillAfterRestart("astra-p1a-own-crash-1", now + 50, oid="555002")
            sleeve_before = _sleeve(W, "ETH")
            self.assertEqual(float(sleeve_before.get("signed_size", 0.0)), 0.0, "the persisted sleeve is empty before the first own fill")
            summary = c.CycleSummary()
            core2.copy_poll_once(summary, hot=False)

        rows = _live_fill_rows_for("astra-p1a-own-crash-1")
        self.assertEqual(len(rows), 1, f"the first own fill must be booked once, not swallowed as history: status={summary.copy_account_status}")
        row = rows[0]
        self.assertEqual(row["copy_fill_id"], "astra-p1a-own-crash-1")
        self.assertEqual(row["intent_id"], "astra-p1a-intent-crash")
        self.assertEqual(row["leader_fill_id"], "astra-p1a-leader-crash")
        self.assertEqual(row["leader_wallet"], W)
        self.assertEqual(row["side"], "BUY")
        self.assertAlmostEqual(float(row["fill_size"]), 0.01, places=9)
        self.assertEqual(row["sleeve_id"], W + "::ETH")
        sleeve_after_first = _sleeve(W, "ETH")
        self.assertAlmostEqual(float(sleeve_after_first.get("signed_size", 0.0)), 0.01, places=9,
                               msg="the persisted sleeve after the first booking must hold the copied quantity")
        self.assertEqual(sleeve_after_first.get("applied_copy_fill_ids"), ["astra-p1a-own-crash-1"])

        # second restart replays the same exchange fill: the persisted sleeve and the row must not change
        core3 = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core3.copy_ingestor = _OwnFillAfterRestart("astra-p1a-own-crash-1", now + 50, oid="555002")
        core3.copy_poll_once(c.CycleSummary(), hot=False)
        sleeve_after_replay = _sleeve(W, "ETH")
        self.assertAlmostEqual(float(sleeve_after_replay.get("signed_size", 0.0)), 0.01, places=9,
                               msg="replay after a second restart must not change the persisted sleeve")
        self.assertEqual(sleeve_after_replay.get("applied_copy_fill_ids"), ["astra-p1a-own-crash-1"])
        self.assertEqual(len(_live_fill_rows_for("astra-p1a-own-crash-1")), 1, "replay after a second restart must not add a row")


if __name__ == "__main__":
    unittest.main()
