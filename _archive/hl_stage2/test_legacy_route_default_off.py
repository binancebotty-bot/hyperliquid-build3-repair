"""The legacy intake (HL_Live_Copy_Service.py) makes NO sender call in default config: auto-send gate unset (OFF).

Known item (coordinator F-a): the legacy send route itself is still in the module and is to be deleted later. This test
pins the default: with HL_LIVE_AUTO_SEND_ENABLED unset, fills of both directions reach no sender and no auto-send attempt.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
W = "0x" + "a" * 40


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="legacy_default_off_"))
    os.environ.pop("HL_LIVE_AUTO_SEND_ENABLED", None)  # the default: unset means OFF
    os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_POLL_ENABLED": "0", "HL_LIVE_LIQ_PARITY": "0"})
    import HL_Live_Copy_Service as svcmod

    (tmp / "live_config.json").write_text(json.dumps({"wallets": {
        W: {"mode": "LIVE", "enabled": True, "copy_mode": "proportional", "norm_base": 100.0, "leader_equity_base": 1000.0},
    }}), encoding="utf-8")
    svcmod.configure_paths(tmp, tmp / "raw_live_fills.csv")
    calls = []

    def fake_sender(payload, *a, **k):
        calls.append(dict(payload or {}))
        return {"ok": True, "status": "ORDER_FILLED", "oid": "legacy-default"}

    svcmod.send_hyperliquid_order = fake_sender
    svcmod.HL_PERP_META_BY_COIN_CACHE = {"BTC": {"szDecimals": 5, "name": "BTC", "canonical_name": "BTC"}}
    svc = svcmod.DryRunLiveCopyService()
    svc.state["leader_event_positions"] = {}
    svc.processed_ids = set()
    configs = svc.load_config()

    def fill(fid, side, size, ts):
        d = size if side == "BUY" else -size
        return svcmod.LeaderFill(
            fill_id=fid, wallet=W.lower(), coin="BTC", side=side, price=100.0, size=abs(size), signed_size_delta=d,
            timestamp_ms=ts, timestamp_iso="2026-01-01T00:00:00Z", source="live_ws", recording_method="test", raw={})

    results = []
    for side, size, ts in (("BUY", 10.0, 1000), ("SELL", 10.0, 2000)):
        f = fill(f"legacy-{side}-{ts}", side, size, ts)
        try:
            svc.process_ws_fill(f)
        except Exception as exc:  # a fill the default route cannot handle is a failure to report, not a pass
            results.append((f"LEGACY_{side}_PROCESSED", False, repr(exc)))
    results.append(("DEFAULT_OFF_NO_SENDER_CALL", not calls, str(calls)))
    results.append(("DEFAULT_OFF_NO_AUTO_SEND_ATTEMPT", svc.auto_send_attempted == 0, str(svc.auto_send_attempted)))
    results.append(("DEFAULT_GATE_IS_OFF", svcmod.LIVE_AUTO_SEND_ENABLED is False, str(svcmod.LIVE_AUTO_SEND_ENABLED)))
    failed = 0
    for name, ok, detail in results:
        print("RESULT::%s_%s%s" % (name, "PASS" if ok else "FAIL", "" if ok else " | " + detail))
        failed += 0 if ok else 1
    print("TOTAL=%d FAILED=%d" % (len(results), failed))
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
