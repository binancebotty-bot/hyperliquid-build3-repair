"""Pre-start history is silent in the batch path too: an old buy and a later old sell (flat by the end of the batch)
write no missed-entry, intent or reconciliation row. Run directly: python test_pre_start_batch_silent.py"""
import os, sys, json, tempfile, pathlib, subprocess


def _run() -> int:
    audit = pathlib.Path(tempfile.mkdtemp(prefix="pre_start_batch_"))
    os.environ["HL_LIVE_AUDIT_DIR"] = str(audit)
    # 10 Dec: this test owns every data path. The raw fills and config must not be shared with the repo tree or with
    # another test (test_pre_start_silent and test_post_start_close_not_silent both used hl_copy_output otherwise).
    os.environ["HL_LIVE_SOURCE_FILLS"] = str(audit / "raw_live_fills.csv")
    os.environ["HL_LIVE_CONFIG_FILE"] = str(audit / "live_config.json")
    os.environ["HL_LIVE_MOCK_SEND"] = "1"
    os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
    os.environ.setdefault("HL_LEADER_NETWORK", "mainnet")
    here = pathlib.Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    import _test_isolation  # noqa: F401  (no network; data paths already set above)
    import HL_Live_Copy_Service_Core as m
    wallet = "0x6e88dc3708afc2b0032eeff625df78dcde1e741a"
    now_ms = m.utc_now_ms()
    cfg = {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"},
           "wallets": {wallet: {"enabled": True, "mode": "LIVE", "copy_mode": "proportional", "fixed_notional": 10.0,
                                "max_diff_pct": 0.1, "norm_base": 100.0, "leader_equity_base": 1000.0, "daily_loss_limit": 0.0}}}
    m.atomic_write_json(m.LIVE_CONFIG_FILE, cfg)
    m.atomic_write_json(m.CORE_RUNTIME_STATE_FILE, {"live_start_ms": now_ms})
    m.atomic_write_json(m.SERVICE_STATE_FILE, {})
    m._DAY_NOTIONAL_CACHE.update(ms=now_ms, vals={"BTC": 1e9})
    m.ensure_csv_header(m.SEND_ATTEMPTS_CSV, m.SEND_ATTEMPT_FIELDS)
    m.ensure_csv_header(m.LIVE_FILLS_CSV, m.LIVE_FILL_FIELDS)
    m._write_csv(m.RAW_LEADER_FILLS_CSV, [
        {"fill_id": "old-batch-buy-1", "wallet": wallet, "coin": "BTC", "side": "BUY", "price": "81000",
         "size": "0.27", "timestamp_ms": str(now_ms - 259_200_000), "recording_method": "WS_CAPTURED"},
        {"fill_id": "old-batch-sell-1", "wallet": wallet, "coin": "BTC", "side": "SELL", "price": "81500",
         "size": "0.27", "timestamp_ms": str(now_ms - 259_100_000), "recording_method": "WS_CAPTURED"}])

    def leader_rows(path):
        return sum(1 for r in m.read_csv_rows(path) if r.get("leader_fill_id") or r.get("intent_id")) if path.exists() else 0

    before = {"recon": leader_rows(m.RECONCILIATION_CSV), "intents": leader_rows(m.ORDER_INTENTS_CSV), "sends": leader_rows(m.SEND_ATTEMPTS_CSV)}
    # force the late-close check to flag both fills, as the live poll does for days-old history
    m.already_closed_late_entries = lambda fills, now_ms_: {f.leader_fill_id: "leader position back to flat later in this batch" for f in fills}
    core = m.LiveCopyCore(source_csv=m.RAW_LEADER_FILLS_CSV)
    core.run_cycle(use_source_csv=True, poll_live=False, reconcile_exchange=False)
    after = {"recon": leader_rows(m.RECONCILIATION_CSV), "intents": leader_rows(m.ORDER_INTENTS_CSV), "sends": leader_rows(m.SEND_ATTEMPTS_CSV)}
    added = {k: after[k] - before[k] for k in before}
    ok = all(v == 0 for v in added.values())
    print(("PASS" if ok else "FAIL") + ": pre-start batch writes no rows :: added=" + json.dumps(added))
    return 0 if ok else 1


def test_pre_start_batch_writes_no_rows():
    result = subprocess.run([sys.executable, __file__], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr


if __name__ == "__main__":
    sys.exit(_run())
