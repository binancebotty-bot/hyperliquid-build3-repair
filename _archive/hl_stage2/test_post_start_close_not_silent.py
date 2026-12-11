"""A post-start buy followed by a post-start sell of the same size each write an order intent: the silent rule
only covers fills before the live start, so a close of a position opened after start is never skipped.
Run directly: python test_post_start_close_not_silent.py"""
import os, sys, tempfile, pathlib, subprocess


def _run() -> int:
    audit = pathlib.Path(tempfile.mkdtemp(prefix="post_start_close_"))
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
    import sys as _iso_sys, os as _iso_os
    _iso_sys.path.insert(0, _iso_os.path.dirname(_iso_os.path.abspath(__file__)))
    import _test_isolation  # noqa: F401  (test data and network isolation)
    import HL_Live_Copy_Service_Core as m
    wallet = "0x6e88dc3708afc2b0032eeff625df78dcde1e741a"
    now_ms = m.utc_now_ms()
    cfg = {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"},
           "wallets": {wallet: {"enabled": True, "sender_alias": "alias-post-start", "mode": "LIVE", "copy_mode": "proportional", "fixed_notional": 10.0,
                                "max_diff_pct": 0.1, "norm_base": 100.0, "leader_equity_base": 1000.0, "daily_loss_limit": 0.0}}}
    m.atomic_write_json(m.LIVE_CONFIG_FILE, cfg)
    m.atomic_write_json(m.CORE_RUNTIME_STATE_FILE, {"live_start_ms": now_ms - 60_000})
    m.atomic_write_json(m.SERVICE_STATE_FILE, {})
    m._DAY_NOTIONAL_CACHE.update(ms=now_ms, vals={"ETH": 1e9})
    m.ensure_csv_header(m.SEND_ATTEMPTS_CSV, m.SEND_ATTEMPT_FIELDS)
    m.ensure_csv_header(m.LIVE_FILLS_CSV, m.LIVE_FILL_FIELDS)
    m._write_csv(m.RAW_LEADER_FILLS_CSV, [
        {"fill_id": "post-open-eth-1", "wallet": wallet, "coin": "ETH", "side": "BUY", "price": "1000",
         "size": "1", "timestamp_ms": str(now_ms - 30_000), "recording_method": "WS_CAPTURED"},
        {"fill_id": "post-close-eth-1", "wallet": wallet, "coin": "ETH", "side": "SELL", "price": "1010",
         "size": "1", "timestamp_ms": str(now_ms - 10_000), "recording_method": "WS_CAPTURED"}])
    before = len(m.read_csv_rows(m.ORDER_INTENTS_CSV)) if m.ORDER_INTENTS_CSV.exists() else 0
    core = m.LiveCopyCore(source_csv=m.RAW_LEADER_FILLS_CSV)
    core.run_cycle(use_source_csv=True, poll_live=False, reconcile_exchange=False)
    added = len(m.read_csv_rows(m.ORDER_INTENTS_CSV)) - before
    ok = added == 2
    print(("PASS" if ok else "FAIL") + ": post-start open and close each write an intent :: intents_added=" + str(added))
    return 0 if ok else 1


def test_post_start_close_is_not_silent():
    result = subprocess.run([sys.executable, __file__], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr


if __name__ == "__main__":
    sys.exit(_run())
