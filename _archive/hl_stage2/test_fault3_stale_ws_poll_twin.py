"""Fault 3: a stale WS snapshot copy whose EXACT POLL twin was observed is processed from the POLL twin AFTER the stale-run collapse and late-close
decisions (their inputs are unchanged); the shared selector is untouched (first wins); stale members never merge into any run."""
import os, sys, tempfile
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("R16_OFFLINE_SANDBOX", "1")
os.environ["HL_LIVE_COPY_AUDIT_DIR"] = tempfile.mkdtemp(prefix="fault3_")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Live_Copy_Service_Core as core

W = "0x" + "ab" * 20
CUT = core.PROCESS_STARTED_AT_MS - core.STALE_REPLAY_GRACE_MS  # a stale test is: exchange or raw created_at time strictly before this
OLD, NEW = CUT - 5_000, CUT + 5_000


def mk(tid, source, ts, size=1.0, px=100.0, dirn="Open Long", created=None, extra=None):
    raw = {"tid": tid, "dir": dirn, "oid": 900 + tid, "startPosition": "0.0"}
    raw.update(extra or {})
    if created is not None:
        raw["created_at_ms"] = created
    return core.LeaderFill(leader_fill_id=core.LeaderFillIngestor.execution_key(W, raw), leader_wallet=W, coin="BTC", side="BUY",
                           price=px, size=size, timestamp_ms=ts, source=source, raw=raw)


def stale(f):
    return bool(core.stale_snapshot_replay_reason(f))


def promote(kept, observed):
    return core.LiveCopyCore._promote_exact_poll_twins(kept, observed)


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


def test_the_shared_selector_is_untouched_and_first_wins():
    a_ws, a_poll = mk(1, "WS_SNAPSHOT", OLD), mk(1, "POLL", OLD)
    assert stale(a_ws) and not stale(a_poll)  # fixture: the POLL copy is judged by its source, not its age
    out = core.LiveCopyCore._distinct_execution_fills([a_ws, a_poll])
    assert len(out) == 1 and out[0].source == "WS_SNAPSHOT"


def test_exact_poll_twin_replaces_the_stale_ws_copy_after_selection():
    a_ws, a_poll = mk(2, "WS_SNAPSHOT", OLD), mk(2, "POLL", OLD)
    kept = core.LiveCopyCore._distinct_execution_fills([a_ws, a_poll])
    out = promote(kept, [a_ws, a_poll])
    assert [f.source for f in out] == ["POLL"] and out[0].leader_fill_id == a_ws.leader_fill_id


def test_nothing_else_may_promote():
    base = mk(3, "WS_SNAPSHOT", OLD)
    cases = {
        "WS_CAPTURED rival is not POLL": [base, mk(3, "WS_CAPTURED", OLD)],
        "size differs": [base, mk(3, "POLL", OLD, size=2.0)],
        "price differs": [base, mk(3, "POLL", OLD, px=101.0)],
        "action differs (BUY can be Close Short)": [base, mk(3, "POLL", OLD, dirn="Close Short")],
        "oid differs": [base, mk(3, "POLL", OLD, extra={"oid": 1})],
        "startPosition differs": [base, mk(3, "POLL", OLD, extra={"startPosition": "5.0"})],
        "an earlier conflicting rival": [mk(3, "WS_SNAPSHOT", OLD, size=9.0), base, mk(3, "POLL", OLD)],
        "two POLL rivals that disagree": [base, mk(3, "POLL", OLD), mk(3, "POLL", OLD, size=3.0)],
        "the dir field missing on the twin": [base, core.LeaderFill(leader_fill_id=base.leader_fill_id, leader_wallet=W, coin="BTC", side="BUY", price=100.0, size=1.0,
                                                                    timestamp_ms=OLD, source="POLL", raw={"tid": 3})],
    }
    for name, obs in cases.items():
        kept = core.LiveCopyCore._distinct_execution_fills(obs)
        out = promote(kept, obs)
        assert [f.source for f in out] == [kept[0].source], "promoted although: %s -> %s" % (name, [f.source for f in out])


def test_a_stale_member_never_merges_and_healthy_members_still_do():
    a, h = mk(10, "POLL", NEW), mk(11, "POLL", NEW + 1)
    b = mk(12, "WS_SNAPSHOT", OLD + 2)
    assert stale(b) and not stale(a) and not stale(h)
    for order in ((a, h, b), (b, a, h), (a, b, h)):
        out = plan(list(order))
        runs = [ids(f) for f in out]
        flat = sorted(i for r in runs for i in r)
        assert flat == sorted([a.leader_fill_id, h.leader_fill_id, b.leader_fill_id]), "an id disappeared or doubled: %s" % runs
        assert [b.leader_fill_id] in runs, "B is not standalone: %s" % runs
        if order == (a, h, b):
            assert sorted([a.leader_fill_id, h.leader_fill_id]) in [sorted(r) for r in runs], "A+H no longer merge: %s" % runs
        assert stale(next(f for f in out if f.leader_fill_id == b.leader_fill_id)), "B lost its stale status"


def test_two_stale_members_by_different_clocks_are_never_merged():
    a = mk(20, "WS_SNAPSHOT", CUT - 1)  # stale by the exchange timestamp only
    b = mk(21, "WS_SNAPSHOT", CUT + 1, created=CUT - 1)  # fresh exchange time, stale by raw created_at_ms
    assert stale(a) and stale(b)
    out = plan([a, b])
    assert sorted(ids(f)[0] for f in out) == sorted([a.leader_fill_id, b.leader_fill_id]) and all(len(ids(f)) == 1 for f in out), "stale members merged: %s" % [ids(f) for f in out]
    assert all(stale(f) for f in out), "a merged aggregate lost its stale disposition"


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
