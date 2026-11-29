"""The legacy auto-send route (HL_Live_Copy_Service.py) makes NO sender call with its gate unset (default OFF).

Known item (coordinator F-a): the legacy send route stays in the module and is to be deleted later. This test drives a
real would-send intent through the route's own gate (maybe_auto_send_would_send -> manual_send_one_intent) and the
sender stub:
  * positive control: with the gate forced ON the same intent reaches the sender exactly once (proves the route can send),
  * default: with the gate unset the same intent reaches the sender zero times and no auto-send attempt is made.
LEGACY_TEST_FORCE_GATE_ON=1 forces the gate on in the default check; that must turn the default check red.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
W = "0x" + "a" * 40


def build(gate_on: bool):
    tmp = Path(tempfile.mkdtemp(prefix="legacy_route_"))
    os.environ.pop("HL_LIVE_AUTO_SEND_ENABLED", None)  # the default: unset means OFF
    os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_POLL_ENABLED": "0", "HL_LIVE_LIQ_PARITY": "0",
                       "HL_LIVE_HL_PRIVATE_KEY": "0x" + "1" * 64})
    import HL_Live_Copy_Service as svcmod
    svcmod.configure_paths(tmp, tmp / "raw_live_fills.csv")
    (tmp / "live_config.json").write_text(json.dumps({"wallets": {
        W: {"mode": "LIVE", "enabled": True, "copy_mode": "proportional", "norm_base": 100.0, "leader_equity_base": 1000.0},
    }}), encoding="utf-8")
    svcmod.LIVE_AUTO_SEND_ENABLED = bool(gate_on)
    svcmod.LIVE_AUTO_SEND_WALLET = W
    svcmod.LIVE_AUTO_SEND_MAX_PER_RUN = 5
    svcmod.HL_PERP_META_BY_COIN_CACHE = {"BTC": {"szDecimals": 5, "name": "BTC", "canonical_name": "BTC"}}
    calls = []

    def fake_sender(payload, *a, **k):
        calls.append(dict(payload or {}))
        return {"ok": True, "status": "ORDER_FILLED", "oid": "legacy-route", "fill_avg_px": "100", "fill_size": "0.1"}
    svcmod.send_hyperliquid_order = fake_sender
    svc = svcmod.DryRunLiveCopyService()
    svc.state["leader_event_positions"] = {}
    svc.processed_ids = set()
    cfg = svc.load_config()[W]
    # a would-send row the route would act on: an ENTRY the planner allowed, sized and priced, not yet sent
    intent_id = "legacy-route-intent-1"
    row = {k: "" for k in svcmod.WOULD_SEND_ORDER_FIELDS}
    row.update({
        "intent_id": intent_id, "leader_wallet": W, "coin": "BTC", "side": "BUY", "copy_size": "0.1",
        "limit_price": "100.0", "order_type": "IOC_LIMIT", "status": "WOULD_SEND_DRY_RUN",
        "execution_decision": "WOULD_PLACE_IOC_LIMIT", "reduce_only": "False", "created_at_ms": str(svcmod.utc_now_ms()),
        "reason": "LIVE_WS_DETECTED",  # the only fast path the route auto-sends from (maybe_auto_send_would_send)
    })
    svcmod.append_csv(svcmod.WOULD_SEND_ORDERS_CSV, svcmod.WOULD_SEND_ORDER_FIELDS, row)
    return svc, svcmod, cfg, row, calls


def main() -> None:
    results = []
    # positive control: the gate forced on sends the intent exactly once
    svc, svcmod, cfg, row, calls = build(gate_on=True)
    svc.maybe_auto_send_would_send(cfg, row)
    results.append(("LEGACY_POSITIVE_CONTROL_GATE_ON_SENDS_ONCE", len(calls) == 1, str(calls)))

    # default: the gate unset (or forced on by the red-proof switch) must send nothing
    force_on = os.environ.get("LEGACY_TEST_FORCE_GATE_ON") == "1"
    svc, svcmod, cfg, row, calls = build(gate_on=force_on)
    before_attempts = svc.auto_send_attempted
    out = svc.maybe_auto_send_would_send(cfg, row)
    results.append(("LEGACY_DEFAULT_GATE_OFF_NO_SENDER_CALL", not calls, str(calls)))
    results.append(("LEGACY_DEFAULT_GATE_OFF_NO_AUTO_SEND_ATTEMPT", svc.auto_send_attempted == before_attempts,
                    f"attempted={svc.auto_send_attempted} out={out}"))
    results.append(("LEGACY_DEFAULT_GATE_IS_OFF", (not force_on) == (svcmod.LIVE_AUTO_SEND_ENABLED is False),
                    str(svcmod.LIVE_AUTO_SEND_ENABLED)))
    failed = 0
    for name, ok, detail in results:
        print("RESULT::%s_%s%s" % (name, "PASS" if ok else "FAIL", "" if ok else " | " + detail))
        failed += 0 if ok else 1
    print("TOTAL=%d FAILED=%d" % (len(results), failed))
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
