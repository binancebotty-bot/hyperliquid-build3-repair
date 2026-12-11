# Astra P1(b): leader quantity from before a wallet's enable time must never share a copy with quantity after it,
# in the stale-collapse path AND in the ordinary _plan_batch merge path.
# Boundary: a fill with ts == enable is eligible (post-enable); ts == enable - 1 is pre-enable (DedupeStore.pre_enable
# is `ts < enable`). Control: post-enable-only quantity still merges. Every positive case asserts a non-empty output
# and summed quantities, so an empty result cannot pass vacuously.
#
# Enable-time note: enable times are set per cycle (set_enable_times, from run_cycle) and may change between cycles.
# The boundary is read per fill when each collapse or batch is built. Within one call, a pre-enable fill and a
# post-enable fill are never in the same group, so they never merge. Which side a fill falls on is decided by the
# enable time in force at that moment, so a change between cycles can move the boundary for later batches.
# Runs under python 3.11:  py -3.11 -m unittest test_core_astra_p1b_enable_boundary -v
import inspect, os, tempfile, unittest
from pathlib import Path
os.environ.update({"HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(), "HL_LIVE_ENV_FILE": "missing.env", "HL_LIVE_SCOPE_SWEEP_THREAD": "0"})
import HL_Live_Copy_Service_Core as c

W = "0x" + "a" * 40
ENABLE_MS = 2000


def leader_fill(i, ts, start, size=1.0):
    return c.LeaderFill(leader_fill_id=f"astra-p1b-{i}", leader_wallet=W, coin="ETH", side="BUY", price=1000.0, size=size,
                        timestamp_ms=ts, source="POLL", ws_received_ms=0,
                        raw={"dir": "Open Long", "startPosition": str(start)})


def dedupe_with_enable(state_dir: Path):
    d = c.DedupeStore({}, state_dir=state_dir)
    d.set_enable_times({W: ENABLE_MS})
    return d


def collapse(fills, pre_enable):
    """Pass the enable boundary when the function accepts it. Without it (the base code) there is no boundary at all."""
    if "pre_enable" in inspect.signature(c.collapse_stale_runs).parameters:
        return c.collapse_stale_runs(fills, 10_000_000, None, pre_enable=pre_enable)[0]
    return c.collapse_stale_runs(fills, 10_000_000, None)[0]


class _Cfg:
    def max_order_notional(self): return 0.0  # no room cap: the merge decision is the only thing under test
    def marketable_bps(self): return 0.0
    def copy_mode(self, _w): return "fixed"


class _Ledger:
    def classify_leader_side_for_wallet(self, *_a): return ("OPEN", "")


class AstraP1bEnableBoundary(unittest.TestCase):
    def setUp(self):
        self.dedupe = dedupe_with_enable(Path(tempfile.mkdtemp()))

    def _plan(self, batch):
        stub = type("Stub", (), {})()
        stub.dedupe, stub.cfg, stub.ledger = self.dedupe, _Cfg(), _Ledger()
        stub.intent_builder = None
        stub._already_handled = lambda _f: False
        stub._distinct_execution_fills = c.LiveCopyCore._distinct_execution_fills
        return c.LiveCopyCore._plan_batch(stub, batch)

    def test_batch_enable_cutoff_cannot_change_between_constituent_reads(self):
        self.dedupe.set_enable_times({W: 1000})
        normal = self.dedupe.pre_enable
        ticks = []
        def switch_after_read(wallet, ts):
            value = normal(wallet, ts)
            if not ticks:
                self.dedupe.set_enable_times({W: 2000})
            ticks.append(ts)
            return value
        self.dedupe.pre_enable = switch_after_read
        a, b = leader_fill(0, 1999, 0), leader_fill(1, 2000, 1)
        planned = self._plan([a, b])
        # Old planner can create a mixed aggregate while reading two different cutoffs.
        self.assertFalse(ticks and len(planned) == 1)
        self.assertEqual(sum(f.size for f in planned), 2.0)

    def test_changed_cutoff_decomposes_worker_and_stale_aggregates_before_admission(self):
        from test_core_crash_recovery_real_dedupe import make_core
        self.dedupe.set_enable_times({W: 1000})
        a, b = leader_fill(0, 1999, 0), leader_fill(1, 2000, 1)
        planned = self._plan([a, b])
        stale, _zero = c.collapse_stale_runs([a, b], 10_000_000, None, self.dedupe.pre_enable)
        self.assertEqual([f.size for f in planned], [2.0])
        self.assertEqual([f.size for f in stale], [2.0])
        self.dedupe.set_enable_times({W: 2000})
        for fill in (planned[0], stale[0]):
            with self.subTest(source=fill.source), tempfile.TemporaryDirectory() as d:
                core = make_core(Path(d), [])
                core.dedupe = self.dedupe
                observed = []
                def consume(member, *_args):
                    observed.append((member.leader_fill_id, member.size, core.dedupe.pre_enable(W, member.timestamp_ms)))
                    return False, "TEST_MEMBER", None
                core._process_leader_fill = consume
                core.cfg.wallet_admission = lambda _w: self.fail("mixed aggregate reached admission")
                core._process_leader_fill_inner(fill)
                self.assertEqual(observed, [(a.leader_fill_id, 1.0, True), (b.leader_fill_id, 1.0, False)])

    def test_wallet_admission_refresh_never_sends_mixed_quantity(self):
        from test_core_crash_recovery_real_dedupe import make_core
        stale = lambda batch: c.collapse_stale_runs(batch, 10_000_000, None, self.dedupe.pre_enable)[0]
        for source, maker in (("worker", self._plan), ("stale", stale)):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as d:
                self.dedupe.set_enable_times({W: 1000})
                a, b = leader_fill(0, 1999, 0), leader_fill(1, 2000, 1)
                planned = maker([a, b])
                self.assertEqual([f.size for f in planned], [2.0])
                sends, cancels = [], []
                core = make_core(Path(d), [])
                core.dedupe.set_enable_times({W: 1000})
                del core._guard_key
                core._process_leader_fill = lambda *args: c.LiveCopyCore._process_leader_fill_inner(core, *args)
                def admission(_wallet):
                    core.dedupe.set_enable_times({W: 2000})
                    return ""
                core.cfg.wallet_admission = admission
                core.sender.cancel_resting_entries_against = lambda item: cancels.append(item.leader_fill_id) or []
                core.sender.send_if_allowed = lambda intent, _reason: (
                    sends.append((intent.fill.leader_fill_id, intent.fill.size)) or (False, "BLOCKED_TEST"))
                core._process_leader_fill_inner(planned[0])
                core._process_leader_fill_inner(planned[0])  # repeating the original aggregate cannot repeat effects
                self.assertEqual(sends, [(b.leader_fill_id, 1.0)])
                self.assertEqual(cancels, [b.leader_fill_id])
                self.assertIn(a.leader_fill_id, core.dedupe.processed)

    # --- stale collapse ---------------------------------------------------------------------------------------------
    def test_stale_collapse_nine_pre_enable_plus_one_post_enable(self):
        fills = [leader_fill(i, 1000 + 100 * i, i) for i in range(9)] + [leader_fill(9, 2500, 9)]
        out = collapse(fills, self.dedupe.pre_enable)
        self.assertTrue(out, "collapse returned nothing")
        post = [f for f in out if int(f.timestamp_ms) >= ENABLE_MS]
        self.assertEqual(sum(abs(f.size) for f in post), 1.0, f"post-enable quantity must be exactly 1: {[(f.size, f.timestamp_ms) for f in out]}")
        self.assertEqual(sum(abs(f.size) for f in out), 10.0, "no quantity may be lost or invented")

    def test_stale_collapse_exact_boundary(self):
        # ts == enable - 1 is pre-enable, ts == enable is eligible: they must stay separate
        fills = [leader_fill(0, ENABLE_MS - 1, 0), leader_fill(1, ENABLE_MS, 1)]
        out = collapse(fills, self.dedupe.pre_enable)
        self.assertTrue(out, "collapse returned nothing")
        at_boundary = [f for f in out if int(f.timestamp_ms) == ENABLE_MS]
        self.assertEqual(sum(abs(f.size) for f in at_boundary), 1.0, f"ts == enable must be eligible alone: {[(f.size, f.timestamp_ms) for f in out]}")
        self.assertEqual(sum(abs(f.size) for f in out), 2.0)

    # --- ordinary merge (_plan_batch) -------------------------------------------------------------------------------
    def test_plan_batch_nine_pre_enable_plus_one_post_enable(self):
        batch = [leader_fill(i, 1000 + 100 * i, i) for i in range(9)] + [leader_fill(9, 2500, 9)]
        planned = self._plan(batch)
        self.assertTrue(planned, "_plan_batch returned nothing")
        post = [f for f in planned if int(f.timestamp_ms) >= ENABLE_MS]
        self.assertEqual(sum(abs(f.size) for f in post), 1.0, f"post-enable quantity must be exactly 1: {[(f.size, f.timestamp_ms) for f in planned]}")
        self.assertEqual(sum(abs(f.size) for f in planned), 10.0)

    def test_plan_batch_exact_boundary(self):
        # ts == enable - 1 (pre-enable) and ts == enable (eligible) must not merge into one copy
        planned = self._plan([leader_fill(0, ENABLE_MS - 1, 0), leader_fill(1, ENABLE_MS, 1)])
        self.assertTrue(planned, "_plan_batch returned nothing")
        at_boundary = [f for f in planned if int(f.timestamp_ms) == ENABLE_MS]
        self.assertEqual(sum(abs(f.size) for f in at_boundary), 1.0, f"ts == enable must be eligible alone: {[(f.size, f.timestamp_ms) for f in planned]}")
        self.assertEqual(sum(abs(f.size) for f in planned), 2.0)

    # --- sibling conservation: every input fill is in exactly one output group, by identity -------------------------
    def test_plan_batch_conserves_every_input_fill_by_identity(self):
        batch = [leader_fill(i, 1000 + 100 * i, i) for i in range(9)] + [leader_fill(9, 2500, 9)] \
            + [leader_fill(10, 2600, 10), leader_fill(11, 2700, 11)]
        planned = self._plan(batch)
        seen = []
        for f in planned:
            seen.append(f.leader_fill_id)
            seen.extend(str(x) for x in (f.raw or {}).get("merged_fill_ids", []))
        self.assertEqual(sorted(seen), sorted(f.leader_fill_id for f in batch), "each input fill must appear exactly once in the output")

    def test_stale_collapse_conserves_every_input_fill_by_identity(self):
        fills = [leader_fill(i, 1000 + 100 * i, i) for i in range(9)] + [leader_fill(9, 2500, 9)]
        out = collapse(fills, self.dedupe.pre_enable)
        seen = []
        for f in out:
            seen.append(f.leader_fill_id)
            seen.extend(str(x) for x in (f.raw or {}).get("merged_fill_ids", []))
        self.assertEqual(sorted(seen), sorted(f.leader_fill_id for f in fills), "each input fill must appear exactly once in the output")

    # --- control ----------------------------------------------------------------------------------------------------
    def test_control_post_enable_only_quantity_still_merges(self):
        # three consecutive post-enable units with no pre-enable history still merge into one copy, in both paths
        planned = self._plan([leader_fill(i, 2100 + 100 * i, i) for i in range(3)])
        self.assertEqual(len(planned), 1, "post-enable-only consecutive fills should merge into one copy")
        self.assertAlmostEqual(planned[0].size, 3.0)
        out = collapse([leader_fill(i, 2100 + 100 * i, i) for i in range(3)], self.dedupe.pre_enable)
        self.assertEqual(len(out), 1, "control: post-enable-only stale run should collapse to one net fill")
        self.assertAlmostEqual(out[0].size, 3.0)


if __name__ == "__main__":
    unittest.main()
