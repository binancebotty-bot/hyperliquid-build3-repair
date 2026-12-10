"""Host-only isolated testnet replay runner; never run from a live checkout.

Requires a disposable source checkout, an offline host/network isolation (including
non-Python children), and a Python interpreter with pytest and repo dependencies.
The audit hook additionally denies and records Python socket attempts.
Run from repository root; see --help. No production launch.
"""
import argparse
import ast
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / "_archive" / "hl_stage2"
GAPS = "test_matrix_gaps_20261210.py"
BENCH = "test_hotpath_replay_bench.py"
# All distinct explicit file names cited in the original 3b0dd7ec table,
# including references in partial/gap rows; do not silently call this 70.
NAMED = [
    "test_core_c01_close_no_mid.py",
    "test_core_run5_close_safety.py",
    "test_c2_close_before_entry_20261208.py",
    "test_core_no_headroom_dependency.py",
    "test_core_owed_close_queue.py",
    "test_close_through_book_escalate_red.py",
    "test_owed_flat_sweep_red.py",
    "test_core_send_off_exit_owed_restart.py",
    "test_close_boss_rulings.py",
    "test_close_held_no_ownership.py",
    "test_replay_close_sleeve_cap.py",
    "test_close_sleeve_cap_red.py",
    "test_close_inflight_four_closes.py",
    "test_c14_flat_flip_trim_20261208.py",
    "test_flip_settle_record_20261210.py",
    "test_close_tolerance_20261208.py",
    "test_core_dust_rules.py",
    "test_dust_close_carry_red.py",
    "test_d1_closes_only_degraded_20261208.py",
    "test_close_missing_follower_mid.py",
    "test_critical_close_alert_red.py",
    "test_monitor_alert_proof.py",
    "test_flip_durable_settle_20261210.py",
    "test_flip_open_held_durable_20261210.py",
    "test_close_audit_requeue_20261210.py",
    "test_audit_outage_one_row_20261210.py",
    "test_audit_lock_exhausted_20261210.py",
    "test_core_per_leader_ledger.py",
    "test_leader_ownership_invariant.py",
    "test_ownership_sleeve_rows.py",
    "test_ownership_rows_20261208.py",
    "test_ownership_alarm_instant.py",
    "test_known_external_position.py",
    "test_owned_sleeve_survival_b4i11_20261208.py",
    "test_recovery_record_identity_20261210.py",
    "test_core_run3_fixes.py",
    "test_core_missed_entry_rule.py",
    "test_liq_parity_class.py",
    "test_liq_equity_projection.py",
    "test_core_liq_parity.py",
    "test_inv_liquidity_gate_20261209.py",
    "test_core_liquidity_gate.py",
    "test_xyz_entry_fail_closed.py",
    "test_xyz_gate_and_fetch.py",
    "test_xyz_liquidity_dex_aware_red.py",
    "test_core_dex_scope_and_ui_truth.py",
    "test_core_ws_pool_and_slots.py",
    "test_core_no_silent_fill.py",
    "test_core_outage_defer.py",
    "test_core_missed_fills_any_age.py",
    "test_seed_b_any_age_replay.py",
    "test_core_missed_fill_10d_no_cursor_20261208.py",
    "test_core_outage_replay.py",
    "test_soak_f1_f2.py",
    "test_core_stale_snapshot_replay.py",
    "test_pre_start_silent.py",
    "test_pre_start_batch_silent.py",
    "test_pre_enable_uses_enabled_at.py",
    "test_core_flip_real_dedupe.py",
    "test_core_crash_recovery_real_dedupe.py",
    "test_core_run4_fixes.py",
    "test_core_r1_cursor.py",
    "test_core_copy_cursor_recovery.py",
    "test_single_exchange_order_callsite.py",
    "test_send_switch_rows_20261208.py",
    "test_core_send_mode_fails_closed.py",
    "test_send_mode_resolver_parity.py",
    "test_close_unproven_start_send_off.py",
    "test_c18_429_no_pause.py",
    "test_core_slot_reservation_pacing.py",
    "test_core_send_lock_isolation.py",
    "test_core_order_pacing_owed_contract.py",
    "test_core_standing_close_guard.py",
    "test_core_live_fill_latency.py",
    "test_hotpath_replay_bench.py",
    "test_core_network_and_global_controls.py",
    "test_screen_run4.py"
]

GUARD = """import json, os, sys
with open(os.environ["MATRIX_NETWORK_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps({"pid": os.getpid(), "event": "guard_installed"}) + "\\n")
def guard(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname",
                 "socket.gethostbyaddr", "socket.getnameinfo", "socket.sendto", "socket.sendmsg"}:
        with open(os.environ["MATRIX_NETWORK_LOG"], "a", encoding="utf-8") as f:
            f.write(json.dumps({"pid": os.getpid(), "event": event}) + "\\n")
        raise RuntimeError("matrix offline: forbidden socket event " + event)
sys.addaudithook(guard)
"""

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--suite", required=True, choices=("gaps", "bench", "named", "archive"))
    p.add_argument("--expect-sha", required=True)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--timeout", default=900, type=int)
    p.add_argument("--bench-workers", type=int, choices=range(1, 65), metavar="1..64",
                   help="explicit worker configuration for the bench suite only")
    args = p.parse_args()
    if args.bench_workers is not None and args.suite != "bench":
        p.error("--bench-workers requires --suite bench")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if head != args.expect_sha:
        p.error("wrong checkout: " + head)
    if subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"],
                               cwd=ROOT, text=True).strip():
        p.error("tracked checkout is dirty")
    out = args.out.resolve()
    if out == ROOT or ROOT in out.parents:
        p.error("--out must be outside the disposable repository")
    out.mkdir(parents=True, exist_ok=False)
    suites = {"gaps": [GAPS], "bench": [BENCH], "named": NAMED,
              "archive": sorted(f.name for f in STAGE.glob("test_*.py"))}
    files = suites[args.suite]
    print(json.dumps({"sha": head, "suite": args.suite, "files": files,
                      "python": sys.executable, "count": len(files)}), flush=True)
    if not files:
        p.error("empty suite")
    results = []
    for name in files:
        path = STAGE / name
        log = out / (name + ".log")
        net = out / (name + ".network.jsonl")
        net.touch()
        if not path.is_file():
            results.append({"file": name, "status": "MISSING"})
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        except (SyntaxError, UnicodeError) as exc:
            log.write_text(str(exc), encoding="utf-8")
            results.append({"file": name, "status": "INVALID_SOURCE", "log": str(log)})
            continue
        has_main = any(isinstance(n, ast.If) and "__main__" in ast.unparse(n.test)
                       for n in tree.body)
        if name == GAPS:
            cmd = [sys.executable, "-m", "unittest", "-v", path.stem]
        elif name == BENCH or has_main:
            cmd = [sys.executable, "-u", name]
        else:
            cmd = [sys.executable, "-m", "pytest", "-vv", name]
        with tempfile.TemporaryDirectory(prefix="matrix-test-") as scratch:
            tmp = Path(scratch)
            (tmp / "sitecustomize.py").write_text(GUARD, encoding="utf-8")
            # Carry no credentials, production config or Python startup hooks from host.
            safe = {"PATH", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC",
                    "PATHEXT", "LANG", "LC_ALL", "TZ"}
            env = {k: v for k, v in os.environ.items() if k.upper() in safe}
            env.update(HOME=str(tmp), USERPROFILE=str(tmp), TMP=str(tmp),
                       TEMP=str(tmp), TMPDIR=str(tmp), PYTHONPATH=str(tmp),
                       PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
                       MATRIX_NETWORK_LOG=str(net),
                       HL_FOLLOWER_NETWORK="testnet", HL_LEADER_NETWORK="testnet",
                       HL_LIVE_ENV_FILE=str(tmp / "absent.env"),
                       HL_LIVE_CONFIG_FILE=str(tmp / "config.json"),
                       HL_LIVE_AUDIT_DIR=str(tmp / "audit"),
                       HL_LIVE_SOURCE_FILLS=str(tmp / "source.csv"),
                       HL_LIVE_WS_ENABLED="0", HL_LIVE_SCOPE_SWEEP_THREAD="0",
                       HL_LIVE_PREWARM_SYMBOL_META="0", HL_LIVE_PREWARM_SDK_CLIENT="0",
                       HL_BENCH_STRICT="1", HL_BENCH_TIME_SCALE="1",
                       HL_BENCH_FILLS="300")
            if name == BENCH and args.bench_workers is not None:
                env["HL_BENCH_HOT_SEND_WORKERS"] = str(args.bench_workers)
            print(json.dumps({"file": name, "cwd": str(STAGE), "argv": cmd,
                              "bench_workers": env.get("HL_BENCH_HOT_SEND_WORKERS", "default") if name == BENCH else None,
                              "log": str(log), "network_log": str(net)}), flush=True)
            with log.open("w", encoding="utf-8") as fh:
                try:
                    result = subprocess.run(cmd, cwd=STAGE, env=env, stdout=fh,
                                            stderr=subprocess.STDOUT, timeout=args.timeout)
                    rc = result.returncode
                except subprocess.TimeoutExpired:
                    rc = 124
            output = log.read_text(encoding="utf-8", errors="replace")
            bad_marker = bool(re.search(r"(?m)^RESULT::[^\n]*_FAIL\b|^FAIL(?:\s|:)|\bFAILED=[1-9][0-9]*\b", output))
            events = [json.loads(line) for line in net.read_text(encoding="utf-8").splitlines()]
            installed = sum(e["event"] == "guard_installed" for e in events)
            attempts = sum(e["event"] != "guard_installed" for e in events)
            named_result = bool(re.search(r"(?m)^RESULT::[^\n]*_PASS\b|^PASS(?:\s|:)|^test_[^\n]*\.\.\. ok$|::test_[^\n]*PASSED", output))
            status = ("FAIL" if rc != 0 or bad_marker or attempts else
                      "UNVERIFIED_GUARD" if not installed else
                      "UNVERIFIED_NO_NAMED_RESULT" if not named_result else "PASS")
            entry = {"file": name, "argv": cmd, "exit": rc, "status": status,
                     "network_attempts": attempts, "guard_processes": installed,
                     "named_result": named_result, "failure_marker": bad_marker,
                     "log": str(log), "network_log": str(net)}
            results.append(entry)
            print(json.dumps(entry), flush=True)
    summary = {"sha": head, "suite": args.suite, "results": results,
               "pass": sum(r["status"] == "PASS" for r in results),
               "nonpass": sum(r["status"] != "PASS" for r in results)}
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}), flush=True)
    return int(summary["nonpass"] != 0)

if __name__ == "__main__":
    raise SystemExit(main())
