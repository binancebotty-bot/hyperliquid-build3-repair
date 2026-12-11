"""Pinned cutover regressions. Real audit/storage, fresh processes, no network/send."""
import contextlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

W = "0x" + "a" * 40
W2 = "0x" + "b" * 40
T = 1_800_000_000_000
OIDS = {"A": "555301", "B": "555302", "C": "555303", "C-missing": "555303", "D": "555304", "X-first": "555305", "X-last": "555305"}


def phase(directory, case, stage):
    audit_dir = Path(directory).resolve()
    fault = stage.removeprefix("first-") if stage.startswith("first-") else ""
    if fault:
        stage = "first"
    os.environ.update({
        "HL_LIVE_AUDIT_DIR": str(audit_dir), "HL_LIVE_ENV_FILE": str(audit_dir / "missing.env"),
        "HL_LIVE_CONFIG_FILE": str(audit_dir / "missing.json"), "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
        "HL_LIVE_DISABLE_NETWORK_REFRESH": "1", "HL_LIVE_PREWARM_SYMBOL_META": "0",
        "HL_LIVE_PREWARM_SDK_CLIENT": "0", "HL_LIVE_HOT_SEND_WORKERS": "1",
    })
    with contextlib.ExitStack() as stack:
        network = [stack.enter_context(mock.patch(name, side_effect=AssertionError(f"forbidden {name}")))
                   for name in ("socket.socket.connect", "socket.socket.connect_ex", "socket.socket.sendto",
                                "socket.getaddrinfo", "socket.create_connection")]
        import HL_Live_Copy_Service_Core as c
        stack.enter_context(mock.patch.object(c.threading.Thread, "start"))
        stack.enter_context(mock.patch.object(c, "utc_now_ms", return_value=T + 1000))
        send = stack.enter_context(mock.patch.object(c.SenderGateway, "_send_real",
                                                     side_effect=AssertionError("forbidden exchange send")))
        stack.enter_context(mock.patch.object(c.ExchangeReconciler, "fetch_snapshot",
                                              return_value=({}, "SNAPSHOT_SKIPPED")))
        for path in (c.AUDIT_DIR, c.COPY_POLL_STATE_FILE, c.CORE_RUNTIME_STATE_FILE, c.MANUAL_LIVE_POSITIONS_FILE,
                     c.ORDER_INTENTS_CSV, c.SEND_ATTEMPTS_CSV, c.LIVE_FILLS_CSV, c.SERVICE_STATE_FILE):
            assert Path(path).resolve().is_relative_to(audit_dir), path
        assert Path(c.AUDIT_DIR).resolve() == audit_dir

        writer = c.AuditLogWriter()
        oid = OIDS[case]
        fid, iid, lid = f"F-{case}", f"I-{case}", f"L-{case}"
        sleeve = W + "::ETH"

        def add_intent(i, l, w):
            fill = c.LeaderFill(leader_fill_id=l, leader_wallet=w, coin="ETH", side="BUY", price=1000.0,
                                 size=.01, timestamp_ms=T, source="POLL", ws_received_ms=0,
                                 raw={"dir": "Open Long", "startPosition": "0"})
            writer.append_order_intent(c.Intent(
                intent_id=i, fill=fill, copy_side="BUY", copy_size=.01, copy_notional=10., wallet_mode="ON",
                copy_mode="fixed", decision="SEND_ALLOWED", reason="fixture", sleeve_id=w + "::ETH", position_id="p",
                position_direction_before="", wallet_position_before=0., coin_net_before=0.,
                reduce_only_intended=False, reduce_only_sent_planned=False, created_at_ms=T))

        def add_send(i, l, w, suffix, order=oid):
            writer.append_send_attempt(dict(created_at_ms=T, attempt_id=f"{i}-{suffix}", intent_id=i,
                leader_fill_id=l, leader_wallet=w, coin="ETH", side="BUY", copy_size=".01", sleeve_id=w + "::ETH",
                position_id="p", status="ORDER_RESTING", terminal_state="ACCEPTED", exchange_order_id=order))

        if stage == "first":
            assert not c.CORE_RUNTIME_STATE_FILE.exists()
            add_intent(iid, lid, W)
            if case.startswith("X"):
                add_send(iid, lid, W, 1)
            if case == "B":
                add_send(iid, lid, W, 1)
                add_send(iid, lid, W, 2, oid + ".0")
            if case.startswith("C"):
                add_send(iid, lid, W, 1)
                add_send(iid + "2", lid + "2", W2, 2)
                if case == "C":
                    add_intent(iid + "2", lid + "2", W2)
        else:
            assert c.COPY_POLL_STATE_FILE.exists() and c.CORE_RUNTIME_STATE_FILE.exists()
        if case == "D" and stage == "late":
            add_send(iid, lid, W, 1)

        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        assert iid in core.intents_by_id
        if case == "C-missing":
            assert iid + "2" not in core.intents_by_id
            assert not any(row.get("intent_id") == iid + "2" for row in c.read_csv_rows(c.ORDER_INTENTS_CSV))
        if case == "A" and stage == "first":
            assert not c.read_csv_rows(c.SEND_ATTEMPTS_CSV)
            add_send(iid, lid, W, 1)  # after this Core read its startup evidence
        rows = c.read_csv_rows(c.SEND_ATTEMPTS_CSV)
        if case == "B" or case.startswith("C"):
            expected = {iid, iid + "2"} if case.startswith("C") else {iid}
            assert len(rows) == 2 and len({row["attempt_id"] for row in rows}) == 2, rows
            assert {row["intent_id"] for row in rows} == expected, rows
            assert {c.CopyFillMatcher._normalize_oid(row["exchange_order_id"]) for row in rows} == {oid}, rows
            assert {(row["intent_id"], row["leader_fill_id"], row["leader_wallet"], row["sleeve_id"]) for row in rows} == (
                {(iid, lid, W, sleeve), (iid + "2", lid + "2", W2, W2 + "::ETH")} if case.startswith("C")
                else {(iid, lid, W, sleeve)}), rows
        if case == "D" and stage in {"first", "empty"}:
            assert not rows

        raw = dict(copy_fill_id=fid, coin="ETH", side="BUY", price="1000", size=".01", time=T + 50,
                   timestamp_ms=T + 50, hash=fid, oid=oid)
        offered = stage in {"first", "replay"}
        if case.startswith("X"):
            other = dict(raw, oid="888888")
            inputs = [raw, other] if case == "X-first" else [other, raw]
        else:
            inputs = [raw]

        class Poll:
            returned = None

            def poll_copy_account_fills(self, _wallet, start_ms, end_ms, **_kwargs):
                self.returned = [dict(row) for row in inputs] if offered and start_ms <= raw["timestamp_ms"] <= end_ms else []
                return self.returned, "COPY_ACCOUNT_POLLED"

        core.copy_ingestor = Poll()
        if stage in {"empty", "late"} and not case.startswith("X"):
            assert [f for f in c.load_json(c.COPY_POLL_STATE_FILE, {}).get("pending_copy_fills", [])
                    if f.get("copy_fill_id") == fid] == [raw]
            assert fid not in core.dedupe.processed_copy and fid not in core.matcher.matched_copy_fill_ids
        if fault:
            cursor = c.copy_cursor_ms()
            real_write, real_flush = c.atomic_write_json, core.dedupe.flush_jsonl
            triggered = []
            def flaky_write(path, payload):
                if ((fault == "custody" and path == c.COPY_POLL_STATE_FILE and payload.get("cutover_baseline_incomplete"))
                        or (fault == "runtime" and path == c.CORE_RUNTIME_STATE_FILE)):
                    if not triggered:
                        triggered.append(True)
                        raise OSError("injected checkpoint failure")
                return real_write(path, payload)
            def flaky_flush():
                if fault == "flush" and not triggered:
                    triggered.append(True)
                    return False
                return real_flush()
            with mock.patch.object(c, "atomic_write_json", side_effect=flaky_write), \
                    mock.patch.object(core.dedupe, "flush_jsonl", side_effect=flaky_flush):
                try:
                    core.copy_poll_once(c.CycleSummary(), hot=True)
                except OSError:
                    assert fault != "flush"
            assert triggered and c.copy_cursor_ms() == cursor
            assert not c.load_json(c.CORE_RUNTIME_STATE_FILE, {}).get("copy_account_baseline_set")
            if fault == "custody":
                assert not core.dedupe.copy_account_baseline_set
            prior_returned = core.copy_ingestor.returned
            offered = False  # same-process retry must use custody, not a forced exchange replay
            core.copy_poll_once(c.CycleSummary(), hot=True)
            assert core.copy_ingestor.returned == []
            core.copy_ingestor.returned = prior_returned
            offered = True
        else:
            core.copy_poll_once(c.CycleSummary(), hot=(stage in {"first", "late"}))
        assert core.copy_ingestor.returned == (inputs if offered else []), "fixture response did not exercise range"
        live = [r for r in c.read_csv_rows(c.LIVE_FILLS_CSV) if r["copy_fill_id"] == fid]
        disk = c.load_json(c.MANUAL_LIVE_POSITIONS_FILE, {}).get("by_wallet", {})
        pending = [f for f in c.load_json(c.COPY_POLL_STATE_FILE, {}).get("pending_copy_fills", [])
                   if f.get("copy_fill_id") == fid]
        booked = case in {"A", "B"} or (case == "D" and stage in {"late", "empty-after", "replay"})
        for wallet in (W, W2):
            s = disk.get(wallet, {}).get("ETH", {})
            owned = wallet == W and booked
            assert float(s.get("signed_size", 0)) == (.01 if owned else 0), (case, stage, wallet, s)
            assert s.get("applied_copy_fill_ids", []) == ([fid] if owned else []), s
        if booked:
            assert len(live) == 1, live
            row = live[0]
            assert tuple(row[k] for k in ("copy_fill_id", "intent_id", "leader_fill_id", "leader_wallet",
                                          "coin", "side", "sleeve_id", "exchange_order_id")) == (
                fid, iid, lid, W, "ETH", "BUY", sleeve, oid), row
            assert float(row["fill_size"]) == .01 and not pending, (row, pending)
        else:
            if case.startswith("X"):
                assert not live and pending == [dict(inputs[0], _cutover_evidence_conflict=True)], (live, pending)
            else:
                assert not live and pending == [raw], (live, pending)
            assert fid not in core.dedupe.processed_copy and fid not in core.matcher.matched_copy_fill_ids
            assert not (c.AUDIT_DIR / "copy_fill_claims" / (c._safe_marker_name(fid) + ".done")).exists()
        assert not any(m.called for m in [*network, send]), "offline guard encountered a network/send attempt"


class CutoverSendOwnership(unittest.TestCase):
    def run_case(self, case, stages):
        with tempfile.TemporaryDirectory() as d:
            for stage in stages:
                result = subprocess.run([sys.executable, __file__, "--phase", d, case, stage],
                                        capture_output=True, text=True, timeout=40)
                self.assertEqual(0, result.returncode, f"{case}/{stage}\n{result.stdout}\n{result.stderr}")

    def test_a_post_start_send_exact_booking_and_replay(self):
        self.run_case("A", ("first", "replay"))

    def test_b_same_owner_duplicate_records_are_not_ambiguous(self):
        self.run_case("B", ("first", "replay"))

    def test_c_two_owners_never_book_even_when_one_intent_is_missing(self):
        for case in ("C", "C-missing"):
            with self.subTest(case=case):
                self.run_case(case, ("first", "empty"))

    def test_e_checkpoint_failures_retry_without_exchange_replay(self):
        for kind in ("custody", "flush", "runtime"):
            with self.subTest(kind=kind):
                self.run_case("D", ("first-" + kind, "empty", "late", "replay"))

    def test_f_first_full_poll_conflicting_positive_oids_never_book_in_either_order(self):
        for case in ("X-first", "X-last"):
            with self.subTest(case=case):
                self.run_case(case, ("first", "empty", "replay"))

    def test_d_missing_evidence_is_durable_until_late_send_then_books_once(self):
        self.run_case("D", ("first", "empty", "late", "empty-after", "replay"))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--phase"]:
        phase(*sys.argv[2:])
    else:
        unittest.main()
