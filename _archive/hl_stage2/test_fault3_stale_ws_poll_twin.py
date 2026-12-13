"""Fault 3: a stale WS snapshot copy and its exact POLL twin: the POLL copy is the one that is processed, and a stale WS-only member never rides inside a POLL-headed merged run."""
import os, sys, tempfile
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("R16_OFFLINE_SANDBOX", "1")
_d = tempfile.mkdtemp(prefix="fault3_")
os.environ["HL_LIVE_COPY_AUDIT_DIR"] = _d
sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Live_Copy_Service_Core as core

W = "0x" + "ab" * 20
T = 1_700_000_000_000


def mk(tid, source, ts, size=1.0, px=100.0):
    raw = {"tid": tid, "dir": "Open Long"}
    return core.LeaderFill(leader_fill_id=core.LeaderFillIngestor.execution_key(W, raw), leader_wallet=W, coin="BTC", side="BUY",
                           price=px, size=size, timestamp_ms=ts, source=source, raw=raw)


def distinct(fills):
    return core.LiveCopyCore._distinct_execution_fills(fills)


def engine():
    e = SimpleNamespace()
    e._distinct_execution_fills = core.LiveCopyCore._distinct_execution_fills
    e._already_handled = lambda f: False
    e.cfg = SimpleNamespace(max_order_notional=lambda: 0.0, marketable_bps=lambda: 0.0, copy_mode=lambda w: "proportional")
    e.dedupe = SimpleNamespace(snapshot_pre_enable=lambda: (lambda w, t: False))
    e.intent_builder = SimpleNamespace(_copy_notional=lambda w, f: 0.0)
    e.ledger = SimpleNamespace(classify_leader_side_for_wallet=lambda w, c, s: ("ENTRY", None))
    return e


def plan(fills):
    return core.LiveCopyCore._plan_batch(engine(), fills)


def ids(f):
    return [f.leader_fill_id] + list((f.raw or {}).get("merged_fill_ids") or [])


def test_stale_snapshot_copy_yields_to_its_exact_poll_twin():
    a_ws, a_poll = mk(1, "WS_SNAPSHOT", T), mk(1, "POLL", T)
    assert core.stale_snapshot_replay_reason(a_ws) and not core.stale_snapshot_replay_reason(a_poll)
    out = distinct([a_ws, a_poll])
    assert len(out) == 1 and out[0].source == "POLL", "the stale WS copy won over its exact POLL twin: %s" % [f.source for f in out]


def test_a_conflicting_twin_never_promotes():
    out = distinct([mk(2, "WS_SNAPSHOT", T, size=1.0), mk(2, "POLL", T, size=2.0)])
    assert len(out) == 1 and out[0].source == "WS_SNAPSHOT", "a POLL copy that differs from the WS copy was promoted"


def test_a_non_stale_first_copy_keeps_first_wins():
    out = distinct([mk(3, "WS_CAPTURED", T), mk(3, "POLL", T)])
    assert len(out) == 1 and out[0].source == "WS_CAPTURED"


def test_promoted_a_and_healthy_h_merge_but_stale_only_b_never_joins_them():
    a, h = mk(10, "POLL", T), mk(11, "POLL", T + 1)
    b = mk(12, "WS_SNAPSHOT", T + 2)
    assert core.stale_snapshot_replay_reason(b) and not core.stale_snapshot_replay_reason(h)
    out = plan([a, h, b])
    runs = [ids(f) for f in out]
    assert [a.leader_fill_id, h.leader_fill_id] in [sorted(r, key=[a.leader_fill_id, h.leader_fill_id].index) for r in runs if len(r) == 2], "A+H no longer merge: %s" % runs
    assert all(b.leader_fill_id not in r or r == [b.leader_fill_id] for r in runs), "stale-only B rode inside a merged POLL-headed run: %s" % runs


def test_stale_only_b_before_a_and_after_h_is_isolated_in_every_order():
    for order in ((12, 10, 11), (10, 12, 11), (10, 11, 12)):
        base = {10: mk(10, "POLL", T + 1), 11: mk(11, "POLL", T + 3), 12: mk(12, "WS_SNAPSHOT", T + (0 if order[0] == 12 else 2 if order[1] == 12 else 4))}
        out = plan([base[i] for i in order])
        bid = base[12].leader_fill_id
        assert all(bid not in ids(f) or ids(f) == [bid] for f in out), "B merged with healthy fills in order %s: %s" % (order, [ids(f) for f in out])


if __name__ == "__main__":
    bad = 0
    for n, f in sorted(globals().items()):
        if n.startswith("test_") and callable(f):
            try:
                f(); print("PASS", n)
            except Exception as ex:
                bad += 1; print("FAIL", n, type(ex).__name__, str(ex)[:300])
    print("TOTAL=%d FAILED=%d" % (sum(1 for n in globals() if n.startswith("test_")), bad))
    sys.exit(1 if bad else 0)
