"""Stale WS snapshot copy is deferred to the leader poll (any-age replay). The poll can only re-read it while the saved
cursor stays at or before the fill time, so the cursor must not pass a stale-deferred fill until it is handled.
Red on the pin: the cursor moved past (fills were then never decided). Run: python test_stale_snapshot_cursor_floor.py"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.update({"HL_LIVE_ENV_FILE": "/nonexistent", "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_HL_PRIVATE_KEY": "0x" + "1" * 64,
                   "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
                   "HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(prefix="stale_cursor_")})
import HL_Live_Copy_Service_Core as core  # noqa: E402

core.STALE_RELEASE_EVAL_SEC = 0.0  # tests evaluate every call

W = "0x" + "7f" * 20
T_FILL = 1_000_000


def _reset_persisted():
    with core.RUNTIME_STATE_LOCK:
        st = core.load_json(core.CORE_RUNTIME_STATE_FILE, {}) or {}
        st.pop("stale_cursor_floors", None)
        core.atomic_write_json(core.CORE_RUNTIME_STATE_FILE, st)


def _engine(reset=True):
    if reset:
        _reset_persisted()
    e = SimpleNamespace(_deferred_lock=threading.RLock(), _queued_lock=threading.RLock(), _idem_lock=threading.Lock(),
                        _pending_ts={}, _deferred={}, _idem_accepted=set(), dedupe=SimpleNamespace(processed=set()),
                        durable=set())
    e.rows = []
    e.audit = SimpleNamespace(has_durable_fill_row=lambda i, strict=False, _e=e: str(i) in _e.durable, merge_link_heads=lambda i, w: set(),
                              append_reconciliation=lambda *a, _e=e, **k: _e.rows.append((a, k)))
    e._guard_key = lambda f: "%s:%s" % (f.leader_wallet, f.leader_fill_id)
    for n in ("leader_cursor_next", "_hold_cursor_for_stale", "_process_leader_fill_stale_hold", "_load_stale_floors", "_persist_stale_floors", "_alert_stale_holds"):
        if hasattr(core.LiveCopyCore, n):
            setattr(e, n, getattr(core.LiveCopyCore, n).__get__(e))
    return e


def _fill(fid):
    return SimpleNamespace(leader_wallet=W, leader_fill_id=fid, timestamp_ms=T_FILL)


def test_merged_head_floor_is_its_earliest_sibling_not_the_head_time():
    e = _engine()
    head = SimpleNamespace(leader_wallet=W, leader_fill_id="head-3", timestamp_ms=T_FILL + 600_000,
                           enable_members=({"timestamp_ms": T_FILL}, {"timestamp_ms": T_FILL + 300_000}, {"timestamp_ms": T_FILL + 600_000}))
    _hold(e, head)
    assert core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 9_000_000) == T_FILL, "siblings older than the head time would be skipped"


def test_floor_is_released_only_when_every_sibling_has_a_durable_row():
    e = _engine()
    head = SimpleNamespace(leader_wallet=W, leader_fill_id="h6", timestamp_ms=T_FILL + 600_000, raw={"merged_fill_ids": ["s6a", "s6b"]},
                           enable_members=({"leader_fill_id": "h6", "timestamp_ms": T_FILL}, {"leader_fill_id": "s6a", "timestamp_ms": T_FILL + 1},
                                           {"leader_fill_id": "s6b", "timestamp_ms": T_FILL + 600_000}))
    _hold(e, head)
    e.durable.add("h6"); e.dedupe.processed.update({"h6", "s6a", "s6b"}); e._idem_accepted.update({e._guard_key(head)})
    assert core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 9_000_000) == T_FILL, "head admitted/processed but siblings undecided: floor must hold"
    e.durable.update({"s6a"})
    assert core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 9_000_000) == T_FILL, "one sibling still undecided"
    e.durable.update({"s6b"})
    assert core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 9_000_000) == T_FILL + 9_000_000


def test_persisted_cursor_is_rewound_durably_before_a_restart():
    import json
    state = Path(tempfile.mkdtemp(prefix="stale_state_")) / "core_state.json"
    state.write_text(json.dumps({"last_leader_poll_cursor_ms": {W: T_FILL + 9_000_000, "0x" + "11" * 20: 77}}))
    old = core.CORE_RUNTIME_STATE_FILE
    core.CORE_RUNTIME_STATE_FILE = state
    try:
        e = _engine()
        head = SimpleNamespace(leader_wallet=W, leader_fill_id="head-4", timestamp_ms=T_FILL + 600_000,
                               enable_members=({"timestamp_ms": T_FILL}, {"timestamp_ms": T_FILL + 600_000}))
        _hold(e, head)
        saved = json.loads(state.read_text())["last_leader_poll_cursor_ms"]  # a fresh process reads exactly this
        assert saved[W] == T_FILL, "persisted cursor still beyond the undecided stale batch: %r" % saved
        assert saved["0x" + "11" * 20] == 77, "another leader's cursor must be untouched"
        _hold(e, _fill("head-5"))  # a later stale fill at/after the floor must not move the cursor again
        assert json.loads(state.read_text())["last_leader_poll_cursor_ms"][W] == T_FILL
    finally:
        core.CORE_RUNTIME_STATE_FILE = old


def test_a_stale_deferral_row_is_not_terminal_evidence():
    import csv
    d = Path(tempfile.mkdtemp(prefix="stale_aud_"))
    saved = (core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV)
    core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = d / "reconciliation.csv", d / "send_attempts.csv"
    core._DURABLE_FILL_CACHE.clear()
    try:
        a = core.AuditLogWriter()
        a.append_reconciliation("REPLAY_DEFERRED", core.STALE_WS_SNAPSHOT_DEFERRED, leader_wallet=W, leader_fill_id="d1",
                                terminal_state=core.STALE_WS_SNAPSHOT_DEFERRED, action="DEFERRED_TO_CURSOR_POLL")
        a.append_reconciliation("STALE_SNAPSHOT_REPLAY_SKIPPED", core.STALE_WS_SNAPSHOT_DEFERRED, leader_wallet=W, leader_fill_id="d2",
                                terminal_state=core.STALE_WS_SNAPSHOT_DEFERRED)
        assert not a.has_durable_fill_row("d1") and not a.has_durable_fill_row("d2"), "a deferral diagnostic cleared the hold"
        a.append_reconciliation("SEND_TERMINAL", "CATCHUP_NET_ZERO", leader_wallet=W, leader_fill_id="d1", terminal_state="CATCHUP_NET_ZERO")
        assert a.has_durable_fill_row("d1"), "a real terminal row must count"
        core._DURABLE_FILL_CACHE.clear()  # and again from disk, as a fresh process sees it
        assert a.has_durable_fill_row("d1") and not a.has_durable_fill_row("d2")
    finally:
        core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = saved
        core._DURABLE_FILL_CACHE.clear()


def test_failed_rewind_is_retried_not_memoized():
    e = _engine()
    old = core.CORE_RUNTIME_STATE_FILE
    bad = Path(tempfile.mkdtemp(prefix="stale_bad_")) / "state.json"
    bad.write_text("{not json")  # unreadable state: the write cannot be verified
    core.CORE_RUNTIME_STATE_FILE = bad
    try:
        try:
            _hold(e, _fill("r1"))
        except Exception:
            pass
        good = Path(tempfile.mkdtemp(prefix="stale_good_")) / "state.json"
        import json
        good.write_text(json.dumps({"last_leader_poll_cursor_ms": {W: T_FILL + 5_000_000}}))
        core.CORE_RUNTIME_STATE_FILE = good
        _hold(e, _fill("r2"))  # same wallet, same time: must retry because the first write never succeeded
        assert json.loads(good.read_text())["last_leader_poll_cursor_ms"][W] == T_FILL, "memoized a rewind that never happened"
    finally:
        core.CORE_RUNTIME_STATE_FILE = old


def test_merged_link_rows_are_not_terminal_proof_until_the_head_is_terminal():
    d = Path(tempfile.mkdtemp(prefix="stale_mrg_"))
    saved = (core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV)
    core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = d / "reconciliation.csv", d / "send_attempts.csv"
    core._DURABLE_FILL_CACHE.clear()
    try:
        a = core.AuditLogWriter()
        a.append_reconciliation("FILL_MERGED", "LEADER_FILL_MERGED_INTO_ORDER", leader_wallet=W, leader_fill_id="m1", action="COPIED_WITH_MERGED_ORDER")
        a.append_reconciliation("MERGED_FILL", "MERGED_INTO_HEAD_COPY", leader_wallet=W, leader_fill_id="m2", terminal_state="MERGED_INTO_HEAD_COPY")
        assert not a.has_durable_fill_row("m1", strict=True) and not a.has_durable_fill_row("m2", strict=True), "a merge link counted as terminal"
        assert a.has_durable_fill_row("m1"), "the non-strict meaning must be unchanged"
        a.append_reconciliation("SEND_TERMINAL", "CATCHUP_NET_ZERO", leader_wallet=W, leader_fill_id="head9", terminal_state="CATCHUP_NET_ZERO")
        assert a.has_durable_fill_row("head9", strict=True)
    finally:
        core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = saved
        core._DURABLE_FILL_CACHE.clear()


def test_siblings_release_only_with_a_terminal_head():
    e = _engine()
    e.audit = SimpleNamespace(has_durable_fill_row=lambda i, strict=False, _e=e: (str(i) in _e.durable) if not strict else (str(i) in _e.strict),
                           merge_link_heads=lambda i, w: {"h8"} if str(i) == "s8" else set())
    e.strict = set()
    head = SimpleNamespace(leader_wallet=W, leader_fill_id="h8", timestamp_ms=T_FILL + 600_000, raw={"merged_fill_ids": ["s8"]},
                           enable_members=({"leader_fill_id": "h8", "timestamp_ms": T_FILL}, {"leader_fill_id": "s8", "timestamp_ms": T_FILL + 600_000}))
    _hold(e, head)
    e.durable.update({"h8", "s8"})  # link rows only
    assert core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 9_000_000) == T_FILL, "link rows must not release"
    e.strict.add("s8")
    assert core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 9_000_000) == T_FILL, "sibling terminal but head not: hold"
    e.strict.add("h8")
    assert core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 9_000_000) == T_FILL + 9_000_000


def test_a_later_distinct_stale_batch_is_rewound_after_the_cursor_advanced():
    import json
    state = Path(tempfile.mkdtemp(prefix="stale_adv_")) / "s.json"
    state.write_text(json.dumps({"last_leader_poll_cursor_ms": {W: T_FILL + 9_000_000}}))
    old = core.CORE_RUNTIME_STATE_FILE
    core.CORE_RUNTIME_STATE_FILE = state
    try:
        e = _engine()
        _hold(e, SimpleNamespace(leader_wallet=W, leader_fill_id="b1", timestamp_ms=T_FILL))
        state.write_text(json.dumps({"last_leader_poll_cursor_ms": {W: T_FILL + 9_000_000}}))  # cursor moved on after b1 was handled
        _hold(e, SimpleNamespace(leader_wallet=W, leader_fill_id="b2", timestamp_ms=T_FILL + 2_000_000))
        assert json.loads(state.read_text())["last_leader_poll_cursor_ms"][W] <= T_FILL + 2_000_000, "later stale batch skipped its rewind"
    finally:
        core.CORE_RUNTIME_STATE_FILE = old


def test_a_malformed_saved_cursor_is_not_verified():
    import json
    state = Path(tempfile.mkdtemp(prefix="stale_mal_")) / "s.json"
    state.write_text(json.dumps({"last_leader_poll_cursor_ms": {W: "garbage"}}))
    assert core.rewind_leader_poll_cursor(state, W, T_FILL) is False, "a malformed cursor was treated as verified zero"


def test_a_link_to_a_different_head_does_not_release_this_head():
    d = Path(tempfile.mkdtemp(prefix="stale_lnk_"))
    saved = (core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV)
    core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = d / "reconciliation.csv", d / "send_attempts.csv"
    core._DURABLE_FILL_CACHE.clear()
    try:
        a = core.AuditLogWriter()
        a.append_reconciliation("FILL_MERGED", "LEADER_FILL_MERGED_INTO_ORDER", leader_wallet=W, leader_fill_id="s8",
                                notes="merged with leader fill h9 into one copy order (intent i9)")
        a.append_reconciliation("MERGED_FILL", "MERGED_INTO_HEAD_COPY", leader_wallet=W, leader_fill_id="s7", terminal_state="MERGED_INTO_HEAD_COPY",
                                notes="merged_into=h8; head_outcome=DEDUPED; carried by the head fill's one copy order")
        assert a.merge_link_heads("s8", W) == {"h9"}, a.merge_link_heads("s8", W)
        assert a.merge_link_heads("s7", W) == {"h8"}
        assert a.merge_link_heads("s7", "0x" + "22" * 20) == set(), "another wallet's link must not count"
        e = _engine()
        e.audit = a
        head = SimpleNamespace(leader_wallet=W, leader_fill_id="h8", timestamp_ms=T_FILL + 600_000, raw={"merged_fill_ids": ["s8"]},
                               enable_members=({"leader_fill_id": "h8", "timestamp_ms": T_FILL}, {"leader_fill_id": "s8", "timestamp_ms": T_FILL + 1}))
        _hold(e, head)
        a.append_reconciliation("SEND_TERMINAL", "CATCHUP_NET_ZERO", leader_wallet=W, leader_fill_id="h8", terminal_state="CATCHUP_NET_ZERO")
        assert core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 9_000_000) == T_FILL, "s8 is linked to h9, not h8: must hold"
        a.append_reconciliation("FILL_MERGED", "LEADER_FILL_MERGED_INTO_ORDER", leader_wallet=W, leader_fill_id="s8",
                                notes="merged with leader fill h8 into one copy order (intent i8)")
        assert core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 9_000_000) == T_FILL + 9_000_000, "exact link to the terminal head releases"
    finally:
        core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = saved
        core._DURABLE_FILL_CACHE.clear()


def test_only_a_canonical_finite_nonnegative_integer_cursor_is_verified():
    import json
    for bad in ("garbage", True, None, float("nan"), float("inf"), 1.5, -5, "--1", "-1", "1e9", [], {}):
        state = Path(tempfile.mkdtemp(prefix="stale_cur_")) / "s.json"
        state.write_text(json.dumps({"last_leader_poll_cursor_ms": {W: bad}}, allow_nan=True))
        assert core.rewind_leader_poll_cursor(state, W, T_FILL) is False, "accepted a non-canonical cursor %r" % (bad,)
    state = Path(tempfile.mkdtemp(prefix="stale_cur_")) / "s.json"
    for good, expect in ((T_FILL - 1, True), (str(T_FILL), True), (float(T_FILL), True)):
        state.write_text(json.dumps({"last_leader_poll_cursor_ms": {W: good}}))
        assert core.rewind_leader_poll_cursor(state, W, T_FILL) is expect, good


def test_an_actual_manual_review_hold_row_does_not_release_its_own_floor():
    d = Path(tempfile.mkdtemp(prefix="stale_mr_"))
    saved = (core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV)
    core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = d / "reconciliation.csv", d / "send_attempts.csv"
    core._DURABLE_FILL_CACHE.clear()
    try:
        a = core.AuditLogWriter()  # the exact shape _hold_add_for_pending_close writes
        a.append_reconciliation("ADD_HOLD_PENDING_CLOSE", "MANUAL_REVIEW", leader_wallet=W, leader_fill_id="add1", terminal_state="MANUAL_REVIEW",
                                action="CRITICAL_PENDING_CLOSE_EXCEEDED_ADD_HOLD_MAX", notes="held pending close")
        e = _engine()
        e.audit = a
        _hold(e, SimpleNamespace(leader_wallet=W, leader_fill_id="add1", timestamp_ms=T_FILL, raw={}, enable_members=()))
        assert core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 9_000_000) == T_FILL, "the ADD hold row released its own floor"
    finally:
        core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = saved
        core._DURABLE_FILL_CACHE.clear()


def test_send_attempt_rows_prove_a_decision_only_for_accepted_or_named_outcomes():
    d = Path(tempfile.mkdtemp(prefix="stale_send_"))
    saved = (core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV)
    core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = d / "reconciliation.csv", d / "send_attempts.csv"
    core._DURABLE_FILL_CACHE.clear()
    try:
        a = core.AuditLogWriter()
        for fid, st in (("sa_ok", "OK"), ("sa_fill", "ORDER_FILLED"), ("sa_rest", "ORDER_RESTING")):
            a.append_send_attempt({"leader_fill_id": fid, "leader_wallet": W, "status": st})
            assert a.has_durable_fill_row(fid, strict=True), "an accepted send did not count: " + st
        for fid, st, ts in (("sa_key", "SENDER_KEY_NOT_VALID_ON_FOLLOWER_NETWORK", ""), ("sa_rej", "ORDER_REJECTED", "MANUAL_REVIEW_FIX_SENDER_KEY_SENDING_STOPPED"),
                            ("sa_rej2", "ORDER_REJECTED", ""), ("sa_pend", "PENDING_SEND", ""), ("sa_unl", "SOME_NEW_SEND_STATE", "")):
            row = {"leader_fill_id": fid, "leader_wallet": W, "status": st}
            if ts:
                row["terminal_state"] = ts
            a.append_send_attempt(row)
            assert not a.has_durable_fill_row(fid, strict=True), "a non-decision send row counted: %s/%s" % (st, ts)
    finally:
        core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = saved
        core._DURABLE_FILL_CACHE.clear()


def test_hold_only_rows_are_not_terminal_evidence_and_do_not_release_a_floor():
    d = Path(tempfile.mkdtemp(prefix="stale_hold_"))
    saved = (core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV)
    core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = d / "reconciliation.csv", d / "send_attempts.csv"
    core._DURABLE_FILL_CACHE.clear()
    try:
        a = core.AuditLogWriter()
        holds = ("WALLET_ADMISSION_HELD", "HELD_FLIP_OPEN_WAITING", "HELD_FLIP_OPEN_NOT_DURABLE", "STANDING_CLOSE_HELD_BELOW_MIN",
                 "PENDING_CLOSE_DEFERRED", "EXIT_RECOVERY_PENDING", "FILL_PENDING_STUCK", "EXIT_RECOVERY_PENDING_SDK_RETRY",
                 "STANDING_CLOSE_WITHDRAW_PENDING", "ENGINE_CLOSE_RETRY_REQUIRED",
                 "MANUAL_REVIEW", "SEND_OUTCOME_REVIEW_REQUIRED", "ORDER_UNKNOWN", "SEND_OUTCOME_UNKNOWN", "ADD_BLOCKED_CLOSE_FAULT",
                 "CRITICAL_CLOSE_FAILURE", "MISSED_ENTRY_MANUAL_REVIEW",
                 "SOME_STATE_NOBODY_LISTED", "HELD_ENTRY_ALREADY_SENT", "BLOCKED_DUPLICATE_DEDUPE_STORE", "BLOCKED_DUPLICATE_PRE_SEND", "24H_NOTIONAL_UNREADABLE", "EXIT_RECOVERY_ACTIVE", "OPEN_UNTIL_FLAT", "BLOCKED_PROCESS_EXCEPTION", "OWED_UNTIL_FLAT")
        for i, st in enumerate(holds):
            a.append_reconciliation("HOLD", st, leader_wallet=W, leader_fill_id="x%d" % i, terminal_state=st)
            assert not a.has_durable_fill_row("x%d" % i, strict=True), "hold-only state counted as terminal: " + st
        for i, st in enumerate(("CLOSE_RETRY_SENT", "CLOSE_RETRY_CONSUMED", "CATCHUP_NET_ZERO", "PRE_CUTOVER_NOT_SENT",
                                "SEND_NOT_ATTEMPTED_NO_MANUAL_POSITION", "SEND_NOT_ATTEMPTED_SYMBOL_UNRESOLVED", "ILLIQUID_SKIP")):
            a.append_reconciliation("SEND_TERMINAL", st, leader_wallet=W, leader_fill_id="t%d" % i, terminal_state=st)
            assert a.has_durable_fill_row("t%d" % i, strict=True), "real terminal state not accepted: " + st
        e = _engine()
        e.audit = a
        head = SimpleNamespace(leader_wallet=W, leader_fill_id="x0", timestamp_ms=T_FILL, raw={}, enable_members=())
        _hold(e, head)
        assert core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 9_000_000) == T_FILL, "a hold-only row released the floor"
    finally:
        core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = saved
        core._DURABLE_FILL_CACHE.clear()


def test_a_partial_trailing_row_and_a_replaced_file_are_not_credited():
    d = Path(tempfile.mkdtemp(prefix="stale_part_"))
    saved = (core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV)
    core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = d / "reconciliation.csv", d / "send_attempts.csv"
    core._DURABLE_FILL_CACHE.clear()
    try:
        a = core.AuditLogWriter()
        a.append_reconciliation("SEND_TERMINAL", "CATCHUP_NET_ZERO", leader_wallet=W, leader_fill_id="ok1", terminal_state="CATCHUP_NET_ZERO")
        assert a.has_durable_fill_row("ok1", strict=True)
        with open(core.RECONCILIATION_CSV, "ab") as fh:  # a crash mid-append: a partial row, no newline
            fh.write(b"2026-12-12T00:00:00Z,1,SEND_TERMINAL,CATCHUP_NET_ZERO," + W.encode() + b",part1")
        assert not a.has_durable_fill_row("part1", strict=True), "a partial trailing row was credited"
        import os, time
        os.remove(core.RECONCILIATION_CSV)  # replaced file: old cached rows must not survive
        time.sleep(0.02)
        a.append_reconciliation("SEND_TERMINAL", "CATCHUP_NET_ZERO", leader_wallet=W, leader_fill_id="new1", terminal_state="CATCHUP_NET_ZERO")
        assert a.has_durable_fill_row("new1", strict=True) and not a.has_durable_fill_row("ok1", strict=True), "stale cached rows survived a file replacement"
    finally:
        core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = saved
        core._DURABLE_FILL_CACHE.clear()


def test_floor_survives_a_restart_and_is_cleared_when_released():
    e1 = _engine()
    _hold(e1, _fill("rs1"))
    e2 = _engine(reset=False)  # a NEW process on the same saved state: nothing in memory
    assert core.LiveCopyCore.leader_cursor_next(e2, W, T_FILL + 9_000_000) == T_FILL, "restart lost the stale floor: the cursor ran past the held fill"
    e2.durable.add("rs1")
    assert core.LiveCopyCore.leader_cursor_next(e2, W, T_FILL + 9_000_000) == T_FILL + 9_000_000, "decided fill did not release the floor"
    e3 = _engine(reset=False)
    assert core.LiveCopyCore.leader_cursor_next(e3, W, T_FILL + 9_000_000) == T_FILL + 9_000_000, "a released floor came back after another restart"


def test_unresolved_hold_raises_one_named_alert_row_and_it_is_not_proof():
    saved = core.STALE_HOLD_ALERT_SEC
    core.STALE_HOLD_ALERT_SEC = 0.0
    try:
        e = _engine()
        _hold(e, _fill("al1"))
        core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 9_000_000)
        core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 9_000_000)
        al = [k for (a, k) in e.rows if "STALE_WS_SNAPSHOT_HOLD_UNRESOLVED_ALERT" in (a + tuple(map(str, k.values())))]
        assert len(al) == 1, "expected exactly one alert row for the unresolved hold, got %d" % len(al)
        assert al[0].get("leader_fill_id") == "al1" and str(al[0].get("severity")).upper() == "CRITICAL", al[0]
        e2 = _engine(reset=False)  # restart: already alerted holds do not re-alert every start forever, but stay held
        assert core.LiveCopyCore.leader_cursor_next(e2, W, T_FILL + 9_000_000) == T_FILL
    finally:
        core.STALE_HOLD_ALERT_SEC = saved


class _ObservedLock:
    """RLock stand-in that records when a second thread is blocked on it (observed barrier state, no sleeps)."""
    def __init__(self):
        self._l = threading.RLock()
        self.waiting = threading.Event()

    def acquire(self, blocking=True, timeout=-1):
        if self._l.acquire(False):
            return True
        self.waiting.set()
        return self._l.acquire(blocking, timeout) if blocking else False

    def release(self):
        self._l.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *a):
        self.release()


def test_two_writers_cannot_lose_a_published_floor_to_a_stale_snapshot():
    e = _engine()
    _hold(e, _fill("tw1"))  # floor X is published and saved
    lock = _ObservedLock()
    real, core.RUNTIME_STATE_LOCK = core.RUNTIME_STATE_LOCK, lock
    try:
        lock.acquire()  # the state write lock is busy
        done = threading.Event()
        t = threading.Thread(target=lambda: (core.LiveCopyCore._persist_stale_floors(e), done.set()))
        t.start()
        assert lock.waiting.wait(5), "writer never reached the write-lock barrier"  # observed: the older writer is parked at the lock
        with e._queued_lock:  # floor Y is published meanwhile
            e._stale_floor["%s:tw2" % W] = (W.lower(), T_FILL + 5, ("tw2",), "tw2")
            e.__dict__.setdefault("_stale_meta", {})["%s:tw2" % W] = [1, False]
        lock.release()
        assert done.wait(5), "older writer never finished"
        t.join(5)
    finally:
        core.RUNTIME_STATE_LOCK = real
    saved = (core.load_json(core.CORE_RUNTIME_STATE_FILE, {}) or {}).get("stale_cursor_floors") or []
    assert {r[0] for r in saved} == {"%s:tw1" % W, "%s:tw2" % W}, "the older writer saved a snapshot taken before it held the write lock and dropped Y: %s" % [r[0][-6:] for r in saved]


def test_concurrent_first_load_is_one_barrier_and_never_exposes_an_empty_map():
    e = _engine()
    _hold(e, _fill("ld1"))
    e2 = _engine(reset=False)
    lock = _ObservedLock()
    real_lock, real_load = core.RUNTIME_STATE_LOCK, core.load_json_strict
    in_restore, go = threading.Event(), threading.Event()
    def slow(path, default=None):
        in_restore.set()
        assert go.wait(5)
        return real_load(path, default)
    core.RUNTIME_STATE_LOCK, core.load_json_strict = lock, slow
    seen = {}
    try:
        t1 = threading.Thread(target=lambda: core.LiveCopyCore._load_stale_floors(e2))
        t1.start()
        assert in_restore.wait(5), "first loader never entered the restore"
        def second():
            core.LiveCopyCore._load_stale_floors(e2)
            seen["floors_when_second_returned"] = len(e2.__dict__.get("_stale_floor") or {})
        t2 = threading.Thread(target=second)
        t2.start()
        assert lock.waiting.wait(5), "second caller was not blocked behind the restore"  # observed barrier
        go.set()
        t1.join(5); t2.join(5)
    finally:
        core.RUNTIME_STATE_LOCK, core.load_json_strict = real_lock, real_load
    assert seen.get("floors_when_second_returned") == 1, "the second caller returned before the saved floor was installed: %s" % seen


def test_unreadable_saved_state_is_not_an_empty_restore_and_is_never_overwritten():
    e = _engine()
    _hold(e, _fill("ur1"))  # X saved
    path = core.CORE_RUNTIME_STATE_FILE
    good = path.read_text(encoding="utf-8")
    e2 = _engine(reset=False)
    path.write_text("{ not json", encoding="utf-8")  # the state file is unreadable at restart
    try:
        core.LiveCopyCore._load_stale_floors(e2)
        assert not e2.__dict__.get("_stale_loaded"), "an unreadable state was accepted as a successful empty restore"
        _hold(e2, _fill("ur2"))  # Y registered while custody is unverified
        assert path.read_text(encoding="utf-8") == "{ not json", "a write replaced the unreadable state (last known custody destroyed)"
    finally:
        path.write_text(good, encoding="utf-8")  # the state becomes readable again
    core.LiveCopyCore._load_stale_floors(e2)
    core.LiveCopyCore._persist_stale_floors(e2)
    saved = {r[0] for r in (core.load_json(path, {}) or {}).get("stale_cursor_floors") or []}
    assert saved == {"%s:ur1" % W, "%s:ur2" % W}, "after recovery the saved custody lost X or Y: %s" % sorted(x[-6:] for x in saved)
    assert core.LiveCopyCore.leader_cursor_next(e2, W, T_FILL + 9_000_000) == T_FILL


def test_an_alert_claimed_but_not_yet_written_is_never_saved_as_alerted():
    saved = core.STALE_HOLD_ALERT_SEC
    core.STALE_HOLD_ALERT_SEC = 0.0
    try:
        e = _engine()
        _hold(e, _fill("ac1"))
        seen = {}
        def append(*a, _e=e, **k):  # at the moment the row is being written, another writer persists the floors
            core.LiveCopyCore._persist_stale_floors(_e)
            seen["saved"] = [r[6] for r in (core.load_json(core.CORE_RUNTIME_STATE_FILE, {}) or {}).get("stale_cursor_floors") or []]
            raise RuntimeError("crash before the row is durable")
        e.audit.append_reconciliation = append
        core.LiveCopyCore._alert_stale_holds(e)
        assert seen.get("saved") == [False], "a claimed-but-unwritten alert was saved as done: a crash here would lose the alert forever: %s" % seen
        e2 = _engine(reset=False)  # restart after the failed write: the alert is still owed
        e2.audit.append_reconciliation = lambda *a, **k: e2.rows.append((a, k))
        core.LiveCopyCore._load_stale_floors(e2)
        core.LiveCopyCore._alert_stale_holds(e2)
        assert len(e2.rows) == 1, "the owed alert was not raised after the restart"
    finally:
        core.STALE_HOLD_ALERT_SEC = saved


def _replace_hold(e, key, ts_first):
    """Release the floor under `key` and register a NEW generation of the same hold (same key, new first_seen)."""
    with e._queued_lock:
        fl = e.__dict__["_stale_floor"].pop(key)
        e.__dict__["_stale_meta"].pop(key, None)
        e.__dict__["_stale_alert_claimed"].pop(key, None) if isinstance(e.__dict__.get("_stale_alert_claimed"), dict) else e.__dict__.get("_stale_alert_claimed", set()).discard(key)
        e.__dict__["_stale_floor"][key] = fl
        e.__dict__["_stale_meta"][key] = [ts_first, False]
        e.__dict__["_stale_mut_seq"] = e.__dict__.get("_stale_mut_seq", 0) + 1  # what the real registrar does for every mutation
        e.__dict__.setdefault("_stale_mut", {})[key] = e.__dict__["_stale_mut_seq"]


def test_an_old_alert_completion_never_acknowledges_a_replacement_generation():
    saved = core.STALE_HOLD_ALERT_SEC
    core.STALE_HOLD_ALERT_SEC = 0.0
    try:
        e = _engine()
        _hold(e, _fill("g1"))
        key = next(iter(e.__dict__["_stale_floor"]))
        def append(*a, _e=e, **k):  # the hold is replaced by a new generation while this append is outstanding
            _replace_hold(_e, key, core.utc_now_ms() + 12345)
        e.audit.append_reconciliation = append
        core.LiveCopyCore._alert_stale_holds(e)
        assert e.__dict__["_stale_meta"][key][1] is False, "the old completion acknowledged the replacement generation (its alert would be suppressed after a restart)"
    finally:
        core.STALE_HOLD_ALERT_SEC = saved


def test_a_completed_alert_claim_never_blocks_a_later_generation_of_the_same_hold():
    saved = core.STALE_HOLD_ALERT_SEC
    core.STALE_HOLD_ALERT_SEC = 0.0
    try:
        e = _engine()
        _hold(e, _fill("g2"))
        key = next(iter(e.__dict__["_stale_floor"]))
        rows = []
        e.audit.append_reconciliation = lambda *a, **k: rows.append(a)
        core.LiveCopyCore._alert_stale_holds(e)
        assert len(rows) == 1
        with e._queued_lock:  # released, then the same native head holds again as a new generation
            fl = e.__dict__["_stale_floor"].pop(key); e.__dict__["_stale_meta"].pop(key, None)
            e.__dict__.get('_stale_alert_claimed', {}).pop(key, None)  # what the release path does
            e.__dict__["_stale_floor"][key] = fl; e.__dict__["_stale_meta"][key] = [core.utc_now_ms() - 10, False]
        core.LiveCopyCore._alert_stale_holds(e)
        assert len(rows) == 2, "a completed claim of the old generation blocked the new generation's alert"
    finally:
        core.STALE_HOLD_ALERT_SEC = saved


def _head_with(fid, merged):
    return SimpleNamespace(leader_wallet=W, leader_fill_id=fid, timestamp_ms=T_FILL, raw={"merged_fill_ids": list(merged)})


def test_a_membership_change_by_real_registration_is_a_new_alert_not_acknowledged_by_the_old_one():
    saved = core.STALE_HOLD_ALERT_SEC
    core.STALE_HOLD_ALERT_SEC = 0.0
    try:
        e = _engine()
        _hold(e, _head_with("hm1", []))  # head-only hold H
        key = next(iter(e.__dict__["_stale_floor"]))
        rows = []
        def append(*a, _e=e, **k):
            rows.append(a)
            if len(rows) == 1:
                _hold(_e, _head_with("hm1", ["hm1b"]))  # the REAL registration path: same head, H+B replaces H while the H-only alert is outstanding
        e.audit.append_reconciliation = append
        core.LiveCopyCore._alert_stale_holds(e)
        assert e.__dict__["_stale_meta"][key][1] is False, "the H-only alert acknowledged the H+B hold it never described"
        core.LiveCopyCore._alert_stale_holds(e)
        assert len(rows) == 2, "the changed hold H+B never got its own alert"
        assert e.__dict__["_stale_meta"][key][1] is True
    finally:
        core.STALE_HOLD_ALERT_SEC = saved


def test_an_already_alerted_head_that_gains_members_alerts_again():
    saved = core.STALE_HOLD_ALERT_SEC
    core.STALE_HOLD_ALERT_SEC = 0.0
    try:
        e = _engine()
        _hold(e, _head_with("hm2", []))
        rows = []
        e.audit.append_reconciliation = lambda *a, **k: rows.append(a)
        core.LiveCopyCore._alert_stale_holds(e)
        _hold(e, _head_with("hm2", ["hm2b"]))
        core.LiveCopyCore._alert_stale_holds(e)
        assert len(rows) == 2, "a hold that gained members after its alert was never alerted as the new hold"
    finally:
        core.STALE_HOLD_ALERT_SEC = saved


def test_no_shared_state_writer_replaces_an_unreadable_custody_file():
    e = _engine()
    _hold(e, _fill("sw1"))
    path = core.CORE_RUNTIME_STATE_FILE
    good = path.read_text(encoding="utf-8")
    path.write_text("{ not json", encoding="utf-8")
    try:
        try:  # an actual successful NO-FILL poll cursor commit
            core.persist_leader_poll_cursors(path, {W.lower(): T_FILL + 9_000_000}, [W], "POLL_OK", T_FILL + 9_000_000)
        except Exception:
            pass
        assert path.read_text(encoding="utf-8") == "{ not json", "persist_leader_poll_cursors replaced the unreadable custody file with an advanced cursor"
        e2 = _engine(reset=False)
        e2.dedupe = SimpleNamespace(export=lambda: {"x": 1})
        try:
            core.ServiceStateWriter._write_core_state(SimpleNamespace(), {}, SimpleNamespace(export=lambda: {}, flush_jsonl=lambda: True), {})
        except Exception:
            pass
        assert path.read_text(encoding="utf-8") == "{ not json", "_write_core_state rebuilt the unreadable custody file"
    finally:
        path.write_text(good, encoding="utf-8")
    e3 = _engine(reset=False)
    assert core.LiveCopyCore.leader_cursor_next(e3, W, T_FILL + 9_000_000) == T_FILL, "exact custody restored: the capped resume did not hold"


def test_parseable_invalid_custody_blocks_every_writer_and_a_valid_one_is_written():
    e = _engine()
    _hold(e, _fill("pi1"))
    path = core.CORE_RUNTIME_STATE_FILE
    st = core.load_json(path, {})
    good = path.read_text(encoding="utf-8")
    dedupe = SimpleNamespace(export=lambda: {"processed_ids": []}, flush_jsonl=lambda: True)
    def attempt(text):
        path.write_text(text, encoding="utf-8")
        for fn in (lambda: core.persist_leader_poll_cursors(path, {W.lower(): T_FILL + 9_000_000}, [W], "POLL_OK", T_FILL + 9_000_000),
                   lambda: core.ServiceStateWriter._write_core_state(SimpleNamespace(), {}, dedupe, {}),
                   lambda: core.LiveCopyCore._persist_stale_floors(_engine(reset=False))):
            try:
                fn()
            except Exception as ex:
                assert "SETTINGS_UNREADABLE" in str(ex) or "custody" in str(ex).lower() or "malformed" in str(ex).lower() or "floor" in str(ex).lower(), "unrelated failure: %r" % ex
        return path.read_text(encoding="utf-8")
    for bad in ({"a": 1}, None, [["k", W.lower(), T_FILL, ["h"], "h", T_FILL, False], ["k", W.lower(), T_FILL, ["h"], "h", T_FILL, False]]):
        bad_text = json.dumps(dict(st, stale_cursor_floors=bad))
        assert attempt(bad_text) == bad_text, "a writer replaced parseable-but-invalid custody: %r" % (bad,)
    legacy = json.dumps({k: v for k, v in st.items() if k != "stale_cursor_floors"})  # a valid legacy object: the absent field is empty, writers proceed
    out = attempt(legacy)
    assert "last_leader_poll_cursor_ms" in json.loads(out), "a valid legacy object was not written (positive control)"
    path.write_text(good, encoding="utf-8")


def test_a_malformed_saved_floor_entry_is_unverified_custody_not_an_empty_floor():
    e = _engine()
    _hold(e, _fill("mf1"))
    path = core.CORE_RUNTIME_STATE_FILE
    st = core.load_json(path, {})
    good = path.read_text(encoding="utf-8")
    for bad in ({"not": "a list"}, [["k", W.lower(), T_FILL, [], "h", T_FILL, False]], [["k", W.lower(), T_FILL, ["h"], "h", T_FILL, "yes"]],
                [["k", W.upper() + "X", T_FILL, ["h"], "h", T_FILL, False]], [["k", W.lower(), 0, ["h"], "h", T_FILL, False]], ["junk"], None,
                [["k", W.lower(), T_FILL, ["h"], "h", T_FILL, False], ["k", W.lower(), T_FILL, ["h"], "h", T_FILL, False]]):
        st["stale_cursor_floors"] = bad
        path.write_text(json.dumps(st), encoding="utf-8")
        e2 = _engine(reset=False)
        core.LiveCopyCore._load_stale_floors(e2)
        assert not e2.__dict__.get("_stale_loaded"), "partially invalid custody was published as loaded: %r" % (bad,)
    path.write_text(good, encoding="utf-8")


def test_h_to_hb_to_h_through_the_real_registrar_is_a_new_alert_each_time():
    saved = core.STALE_HOLD_ALERT_SEC
    core.STALE_HOLD_ALERT_SEC = 0.0
    try:
        e = _engine()
        _hold(e, _head_with("hx1", []))
        rows = []
        e.audit.append_reconciliation = lambda *a, **k: rows.append(a)
        core.LiveCopyCore._alert_stale_holds(e)
        assert len(rows) == 1
        _hold(e, _head_with("hx1", ["hx1b"]))
        _hold(e, _head_with("hx1", []))  # the membership returns to H before any evaluation
        core.LiveCopyCore._alert_stale_holds(e)
        assert len(rows) == 2, "the recreated H aliased the old alerted H claim and was skipped"
    finally:
        core.STALE_HOLD_ALERT_SEC = saved


def test_an_in_flight_h_completion_never_acknowledges_a_recreated_h():
    saved = core.STALE_HOLD_ALERT_SEC
    core.STALE_HOLD_ALERT_SEC = 0.0
    try:
        e = _engine()
        _hold(e, _head_with("hx2", []))
        key = next(iter(e.__dict__["_stale_floor"]))
        rows = []
        def append(*a, _e=e, **k):
            rows.append(a)
            if len(rows) == 1:
                _hold(_e, _head_with("hx2", ["hx2b"]))
                _hold(_e, _head_with("hx2", []))  # H -> H+B -> H while the first H alert is outstanding
        e.audit.append_reconciliation = append
        core.LiveCopyCore._alert_stale_holds(e)
        assert e.__dict__["_stale_meta"][key][1] is False, "the old H completion acknowledged the recreated H"
    finally:
        core.STALE_HOLD_ALERT_SEC = saved


def test_stale_rows_never_suppress_a_later_named_terminal_in_the_same_process():
    d = Path(tempfile.mkdtemp(prefix="stale_rowed_"))
    saved = (core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV)
    core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = d / "reconciliation.csv", d / "send_attempts.csv"
    core._DURABLE_FILL_CACHE.clear()
    try:
        a = core.AuditLogWriter()
        for fid, st in (("rw1", "STALE_WS_SNAPSHOT_DEFERRED_TO_CURSOR"), ("rw2", "STALE_WS_SNAPSHOT_HOLD_UNRESOLVED_ALERT")):
            a.append_reconciliation("ALERT", st, leader_wallet=W, leader_fill_id=fid, terminal_state=st, severity="CRITICAL", engine_can_send=False, notes="x")
            assert not a.has_fill_row(fid), "a stale non-terminal row entered has_fill_row and would suppress the real terminal on replay: " + st
        a.append_reconciliation("SEND_TERMINAL", "ILLIQUID_SKIP", leader_wallet=W, leader_fill_id="rw3", terminal_state="ILLIQUID_SKIP", engine_can_send=False, notes="x")
        assert a.has_fill_row("rw3"), "a real terminal must still count"
    finally:
        core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = saved
        core._DURABLE_FILL_CACHE.clear()


def test_alert_row_state_is_never_durable_proof_in_the_real_audit_writer():
    d = Path(tempfile.mkdtemp(prefix="stale_alert_"))
    saved = (core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV)
    core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = d / "reconciliation.csv", d / "send_attempts.csv"
    core._DURABLE_FILL_CACHE.clear()
    try:
        a = core.AuditLogWriter()
        st = "STALE_WS_SNAPSHOT_HOLD_UNRESOLVED_ALERT"
        a.append_reconciliation("ALERT", st, leader_wallet=W, leader_fill_id="alr1", terminal_state=st, severity="CRITICAL", engine_can_send=False, notes="x")
        assert not a.has_durable_fill_row("alr1"), "the alert row counted as a durable decision (non-strict path)"
        assert not a.has_durable_fill_row("alr1", strict=True), "the alert row counted as strict proof"
    finally:
        core.RECONCILIATION_CSV, core.SEND_ATTEMPTS_CSV = saved
        core._DURABLE_FILL_CACHE.clear()


def _hold(e, f):
    core.LiveCopyCore._hold_cursor_for_stale(e, f)


def test_cursor_stays_at_stale_deferred_fill_until_handled():
    e, f = _engine(), _fill("head-1")
    _hold(e, f)
    assert core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 3_600_000) == T_FILL, "cursor passed an undecided stale fill"
    e.durable.add("head-1")  # the poll re-read it and wrote its decision row
    assert core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 3_600_000) == T_FILL + 3_600_000, "floor must release once handled"


def test_floor_is_per_wallet_and_released_by_dedupe_processed():
    e, f = _engine(), _fill("head-2")
    _hold(e, f)
    other = "0x" + "11" * 20
    assert core.LiveCopyCore.leader_cursor_next(e, other, 5_000_000) == 5_000_000, "another leader's cursor must not be held"
    e.durable.add("head-2")
    assert core.LiveCopyCore.leader_cursor_next(e, W, 5_000_000) == 5_000_000


if __name__ == "__main__":
    failed = 0
    names = [n for n in list(globals()) if n.startswith("test_")]
    for name in names:
        try:
            globals()[name]()
            print("PASS", name)
        except Exception as exc:  # a missing helper is a red, not a crash
            failed += 1
            print("FAIL", name, type(exc).__name__, exc)
    print("TOTAL=%d FAILED=%d" % (len(names), failed))
    sys.exit(1 if failed else 0)
