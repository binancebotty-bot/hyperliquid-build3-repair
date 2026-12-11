# Astra P1(b): leader quantity from before a wallet's enable time must never share a copy with quantity after it,
# in the stale-collapse path and in the _plan_batch merge path. Control: post-enable-only quantity still merges.
# Runs under python 3.11:  py -3.11 -m unittest test_core_astra_p1b_enable_boundary -v
import inspect, os, tempfile, unittest
from pathlib import Path
os.environ.update({"HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(), "HL_LIVE_ENV_FILE": "missing.env", "HL_LIVE_SCOPE_SWEEP_THREAD": "0"})
import HL_Live_Copy_Service_Core as c

W = "0x" + "a" * 40
ENABLE_MS = 2000


def leader_fill(i, ts, start):
    return c.LeaderFill(leader_fill_id=f"astra-p1b-{i}", leader_wallet=W, coin="ETH", side="BUY", price=1000.0, size=1.0,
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

    def test_stale_collapse_does_not_merge_pre_enable_into_post_enable(self):
        # 9 units before enable, 1 unit after: must not become one post-enable fill of 10
        fills = [leader_fill(i, 1000 + 100 * i, i) for i in range(9)] + [leader_fill(9, 2500, 9)]
        out = collapse(fills, self.dedupe.pre_enable)
        post = [f for f in out if int(f.timestamp_ms) >= ENABLE_MS]
        self.assertTrue(all(abs(f.size) <= 1.0 + 1e-9 for f in post),
                        f"post-enable fill carries pre-enable quantity: {[(f.size, f.timestamp_ms) for f in out]}")

    def test_plan_batch_does_not_merge_across_enable_boundary(self):
        batch = [leader_fill(i, 1000 + 100 * i, i) for i in range(9)] + [leader_fill(9, 2500, 9)]
        stub = type("Stub", (), {})()
        stub.dedupe, stub.cfg, stub.ledger = self.dedupe, _Cfg(), _Ledger()
        stub.intent_builder = None
        stub._already_handled = lambda _f: False
        planned = c.LiveCopyCore._plan_batch(stub, batch)
        post = [f for f in planned if int(f.timestamp_ms) >= ENABLE_MS]
        self.assertTrue(all(abs(f.size) <= 1.0 + 1e-9 for f in post),
                        f"_plan_batch merged pre-enable quantity into a post-enable fill: {[(f.size, f.timestamp_ms) for f in planned]}")

    def test_control_post_enable_only_quantity_still_merges(self):
        # control: three consecutive post-enable units with no pre-enable history still merge into one copy
        stub = type("Stub", (), {})()
        stub.dedupe, stub.cfg, stub.ledger = self.dedupe, _Cfg(), _Ledger()
        stub.intent_builder = None
        stub._already_handled = lambda _f: False
        batch = [leader_fill(i, 2100 + 100 * i, i) for i in range(3)]
        planned = c.LiveCopyCore._plan_batch(stub, batch)
        self.assertEqual(len(planned), 1, "post-enable-only consecutive fills should merge into one copy")
        self.assertAlmostEqual(planned[0].size, 3.0)
        out = collapse([leader_fill(i, 2100 + 100 * i, i) for i in range(3)], self.dedupe.pre_enable)
        self.assertEqual(len(out), 1, "control: post-enable-only stale run should collapse to one net fill")
        self.assertAlmostEqual(out[0].size, 3.0)


if __name__ == "__main__":
    unittest.main()
