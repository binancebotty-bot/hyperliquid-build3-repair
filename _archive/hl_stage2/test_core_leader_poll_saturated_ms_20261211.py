"""Offline leader REST pagination regression. Fake inclusive timestamp-only API."""
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

W = "0x" + "a" * 40
NOW = 1_800_000_000_000
BEFORE = NOW - 10_000
BOUNDARY = NOW - 1000
CAP = 2000


class InclusiveAPI:
    def __init__(self, count, *, fail_page=None):
        self.rows = [dict(tid=i, time=BOUNDARY, coin="BTC", side="B",
                          px="100000", sz=".002", startPosition="1")
                     for i in range(1, count + 1)]
        self.fail_page = fail_page
        self.starts = []
        self.sizes = []

    def post(self, _url, *, json, timeout):
        assert json == {"type": "userFillsByTime", "user": W, "startTime": json["startTime"],
                        "endTime": NOW, "aggregateByTime": False}, json
        self.starts.append(json["startTime"])
        if len(self.starts) == self.fail_page:
            raise TimeoutError("injected second-page transport error")
        data = [dict(row) for row in self.rows if json["startTime"] <= row["time"] <= NOW][:CAP]
        self.sizes.append(len(data))
        return SimpleNamespace(json=lambda: data)


def main():
    with tempfile.TemporaryDirectory(prefix="lane10-poll-") as directory:
        root = Path(directory)
        os.environ.update(HL_LIVE_AUDIT_DIR=directory, HL_LIVE_CONFIG_FILE=str(root / "cfg.json"),
                          HL_LIVE_ENV_FILE=str(root / "missing.env"), HL_LIVE_PREWARM_SYMBOL_META="0",
                          HL_LIVE_PREWARM_SDK_CLIENT="0", HL_LIVE_SCOPE_SWEEP_THREAD="0",
                          HL_LIVE_DISABLE_NETWORK_REFRESH="1", HL_LIVE_HOT_SEND_WORKERS="1")
        import HL_Live_Copy_Service_Core as core
        assert core.AUDIT_DIR.resolve() == root
        core.atomic_write_json(core.LIVE_CONFIG_FILE, {
            "auto_send_enabled": False,
            "wallets": {W: {"enabled": True, "enabled_at_ms": 1, "mode": "ON",
                            "sender_alias": "fixture", "copy_mode": "fixed", "fixed_notional": 1000}},
        })
        core.atomic_write_json(core.CORE_RUNTIME_STATE_FILE, {"last_leader_poll_cursor_ms": {W: BEFORE}})
        dense = InclusiveAPI(CAP + 1)
        fault = InclusiveAPI(CAP + 1, fail_page=2)
        cycle_api = InclusiveAPI(CAP + 1)
        short = InclusiveAPI(3)

        class EnumeratingAPI(InclusiveAPI):
            # Scripted proof that different identity pages at the same start are not rejected.
            def post(self, url, *, json, timeout):
                offset = len(self.starts) * CAP
                reply = super().post(url, json=json, timeout=timeout)
                return SimpleNamespace(json=lambda: self.rows[offset:offset + CAP])

        progressing = EnumeratingAPI(2 * CAP + 1)
        with patch.object(core, "utc_now_ms", return_value=NOW), \
             patch.object(core, "POLL_MAX_PAGES_PER_WALLET", 3), \
             patch.object(core.ExchangeReconciler, "fetch_snapshot", return_value=({}, "SNAPSHOT_SKIPPED")), \
             patch.object(core.SenderGateway, "_send_real", side_effect=AssertionError("no send")) as send:
            with patch.object(core, "requests", dense):
                rows, status = core.LeaderFillIngestor().poll_hyperliquid_fills(W, BEFORE, NOW)
            expected = {f"hl-execution:{W}:{i}" for i in range(1, CAP + 2)}
            seen = {row.leader_fill_id for row in rows}
            missing = expected - seen
            saturated_ok = status != "POLL_OK" or not missing
            print(f"{'PASS' if saturated_ok else 'FAIL'} saturated: status={status}, requests={dense.starts}, "
                  f"page_sizes={dense.sizes}, unique={len(seen)}, missing={sorted(missing)}", flush=True)
            with patch.object(core, "requests", progressing):
                advanced, progressed_status = core.LeaderFillIngestor().poll_hyperliquid_fills(W, BEFORE, NOW)
            progresses = (progressed_status == "POLL_OK" and len({f.leader_fill_id for f in advanced}) == 2 * CAP + 1
                          and progressing.starts == [BEFORE, BOUNDARY, BOUNDARY])
            print(f"{'PASS' if progresses else 'FAIL'} distinct same-ms progress: {progressed_status}, {len(advanced)}, {progressing.starts}")
            with patch.object(core, "requests", short):
                short_rows, short_status = core.LeaderFillIngestor().poll_hyperliquid_fills(W, BEFORE, NOW)
            short_ok = short_status == "POLL_OK" and len(short_rows) == 3 and len(short.starts) == 1
            print(f"{'PASS' if short_ok else 'FAIL'} genuine short page: {short_status}, {len(short_rows)}")

            with patch.object(core, "requests", cycle_api):
                stalled = core.LiveCopyCore(source_csv=root / "missing.csv")
                offered = []

                def record_only(fill, summary, block):
                    offered.append(fill.leader_fill_id)
                    # Stand in for the terminal sink, using the real cycle's guard check on replay.
                    with stalled._idem_lock:
                        stalled._idem_accepted.add(stalled._guard_key(fill))
                    return False, "FIXTURE_NO_SEND", None

                with patch.object(stalled, "_plan_batch", side_effect=lambda fills: fills), \
                     patch.object(stalled, "_process_leader_fill", side_effect=record_only):
                    first = stalled.run_cycle(use_source_csv=False, poll_live=True)
                    core._drain_status_write_workers()
                    first_cursor = core.read_leader_poll_cursors(core.load_json(core.CORE_RUNTIME_STATE_FILE, {})).get(W)
                    stalled._last_leader_poll_ms = 0
                    replay = stalled.run_cycle(use_source_csv=False, poll_live=True)
                    core._drain_status_write_workers()
            replay_cursor = core.read_leader_poll_cursors(core.load_json(core.CORE_RUNTIME_STATE_FILE, {})).get(W)
            cycle_ok = (first.poll_loop_status == replay.poll_loop_status == "POLL_BOUNDARY_INCOMPLETE"
                        and first_cursor == replay_cursor == BEFORE and set(offered) == seen and len(offered) == CAP
                        and replay.leader_fills_deduped == CAP)
            print(f"{'PASS' if cycle_ok else 'FAIL'} actual cycle: {first.poll_loop_status}/{replay.poll_loop_status}, "
                  f"cursor={first_cursor}/{replay_cursor}, offers={len(offered)}, replay_dedup={replay.leader_fills_deduped}")
            core.atomic_write_json(core.CORE_RUNTIME_STATE_FILE, {"last_leader_poll_cursor_ms": {W: BEFORE}})
            with patch.object(core, "requests", fault):
                via_cycle = core.LiveCopyCore(source_csv=root / "missing.csv")
                assert isinstance(via_cycle.ingestor, core.LeaderFillIngestor)
                # This control is about poll failure + cursor only, not replay/booking.
                # Exclude dispatch independently while retaining actual REST/cursor paths.
                with patch.object(via_cycle, "_already_handled", return_value=True):
                    summary = via_cycle.run_cycle(use_source_csv=False, poll_live=True)
                    core._drain_status_write_workers()
            saved = core.read_leader_poll_cursors(core.load_json(core.CORE_RUNTIME_STATE_FILE, {})).get(W)
            error_ok = (fault.sizes == [CAP] and len(fault.starts) == 2 and
                        summary.poll_loop_status == "POLL_NETWORK_ERROR" and saved == BEFORE)
            assert send.call_count == 0
            print(f"{'PASS' if error_ok else 'FAIL'} page2 error: status={summary.poll_loop_status}, "
                  f"requests={fault.starts}, page_sizes={fault.sizes}, persisted={saved}, old={BEFORE}", flush=True)
        return int(not (saturated_ok and error_ok and progresses and short_ok and cycle_ok))


if __name__ == "__main__":
    raise SystemExit(main())
