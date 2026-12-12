"""R16 actual-path offline measurement witness; NOT live latency certification.

Run in a fresh, independently verified network-disabled disposable sandbox,
read-only checkout, writable temporary root, no real credentials:
R16_OFFLINE_SANDBOX=1 python -I -B -u test_rt_r16_latency.py
The acknowledgement variable is not proof of external confinement.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
LEADERS = ("0x" + "a" * 40, "0x" + "b" * 40)


class IsolationFailure(BaseException):
    pass


def _run(root):
    violations = []

    def deny(event, detail):
        violations.append((event, str(detail)))
        raise IsolationFailure(event, detail)

    def guard(event, args):
        if event.startswith("socket.") or event in {
            "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn",
            "os.fork", "os.forkpty", "os.startfile",
        }:
            deny(event, "external operation")

    def no_thread(thread):
        deny("thread.start", thread.name)

    assert "HL_Live_Copy_Service_Core" not in sys.modules
    sys.addaudithook(guard)
    for name in list(os.environ):
        if name.startswith("HL_"):
            del os.environ[name]
    os.environ.update({
        "HL_LIVE_AUDIT_DIR": str(root / "audit"),
        "HL_LIVE_CONFIG_FILE": str(root / "config.json"),
        "HL_LIVE_SOURCE_FILLS": str(root / "source.csv"),
        "HL_LIVE_ENV_FILE": str(root / "absent.env"),
        "HL_LEADER_NETWORK": "testnet",
        "HL_FOLLOWER_NETWORK": "testnet",
        "HL_LIVE_HL_PRIVATE_KEY": "offline-fixture-not-a-key",
        "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
    })
    sys.path.insert(0, str(HERE))
    try:
        with patch.object(threading.Thread, "start", no_thread):
            with patch.object(socket, "has_ipv6", False):
                import HL_Live_Copy_Service_Core as c
            _witness(c, root)
    finally:
        print("R16_ISOLATION_VIOLATIONS", violations, flush=True)
        assert not violations, ("SETUP/isolation", violations)


def _witness(c, root):
    c.BASE_DIR = root
    c.ENGINE_OUTPUT_DIR = root / "output"
    c.MANUAL_WALLETS_FILE = root / "manual_wallets.txt"
    c.WALLET_GATE_FILE = root / "wallet_gate.json"
    c.UI_STATE_FILE = root / "ui_state.json"
    c._NETWORK_AUDIT_DIR = root / "audit"
    for name, value in vars(c).items():
        if isinstance(value, Path) and name not in {"SCRIPT_FILE", "DEFAULT_ENV_FILE"}:
            assert value.resolve() == root or root in value.resolve().parents, (name, value)
    assert c.LEADER_NETWORK == c.FOLLOWER_NETWORK == "testnet"
    c.ensure_dirs()
    c.atomic_write_json(c.LIVE_CONFIG_FILE, {
        "auto_send_enabled": True,
        "global_controls": {"send_mode": "ON", "liq_parity": False,
                            "max_order_notional_usd": 0},
        "wallets": {w: {"enabled": True, "mode": "ON", "sender_alias": "r16-" + str(n)}
                    for n, w in enumerate(LEADERS)},
    })
    c.atomic_write_json(c.ASSET_UNIVERSE_SNAPSHOT_FILE, {"symbols": {
        "BTC": {"canonical_coin": "BTC", "sdk_coin": "BTC",
                "szDecimals": 4, "price_max_decimals": 5, "tradable_by_sender": True},
    }})
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {}})
    cfg = c.ConfigManager()
    ledger = c.ManualLedger()
    audit = c.AuditLogWriter()
    gw = c.SenderGateway(cfg, audit, ledger)
    assert cfg.master_switch_now() and cfg.send_mode_now() == "ON"
    gw._cached_book_sides = lambda coin: (1, 1)
    ws = c.WSManager(list(LEADERS), c.LeaderFillIngestor())
    # Do not start WS or Core workers. Invoke the actual received-message
    # callback; it stamps receipt and parses native fill identity itself.
    # Inject a clock at its source, not handcrafted sender timing dictionaries.
    clock = [c.utc_now_ms()]
    def now():
        return clock[0]

    cases = [
        # wallet, dispatch wait, SDK reply wait, post-reply journal wait, classification
        (LEADERS[0], 800, 1100, 1600, True),
        (LEADERS[1], 1800, 300, 1400, False),
        (LEADERS[0], 1500, 500, 1500, True),
    ]
    witness = {}
    failures = []
    active = {}
    original_append = gw._append_real_attempt
    recovery_kicks = []

    def suppress_recovery_kick():
        # ENTRY-only witness: no close reservations may need recovery.
        # Suppress only the unrelated background scheduler, not the
        # settlement wrapper, sender, SDK call or journal. Thread guard
        # remains fail-closed for every actual thread start.
        with ledger._lock:
            if ledger._close_reserved():
                raise IsolationFailure("SETUP: unexpected close reservations")
        if "index" not in active or "wire" in active:
            raise IsolationFailure("SETUP: recovery kick outside pre-wire sample")
        recovery_kicks.append(active["index"])

    def check(ok, label, evidence):
        print("PASS" if ok else "FAIL", label, repr(evidence), flush=True)
        if not ok:
            failures.append(label)

    class Account:
        @staticmethod
        def from_key(key):
            assert key == "offline-fixture-not-a-key"
            return object()

    class Exchange:
        def __init__(self, account, **kwargs):
            self.info = self.session = None

        def order(self, coin, is_buy, size, price, order_type, reduce_only=False, cloid=None):
            assert coin == "BTC" and is_buy and size == 1 and not reduce_only
            assert "wire" not in active, "SETUP: duplicate wire"
            pending = [r for r in c.read_csv_rows(c.SEND_ATTEMPTS_CSV)
                       if r.get("cloid") == str(cloid) and r.get("status") == "pending_send"]
            assert len(pending) == 1, ("SETUP/pre-wire durable attempt", pending)
            active["pending"] = pending[0]
            active["wire"] = now()
            clock[0] += active["sdk_delay"]
            active["reply"] = now()
            active["oid"] = 1000 + active["index"]
            return {"status": "ok", "response": {"data": {"statuses": [
                {"filled": {"oid": active["oid"], "totalSz": str(size), "avgPx": str(price)}}]}}}

    def delayed_append(intent, status, result):
        # Delay the actual physical journal path after SDK response.
        # Do not insert or rewrite any timing fields or classification.
        if result.get("exchange_called") and status == "ORDER_FILLED":
            assert "reply" in active and "journal" not in active
            clock[0] += active["journal_delay"]
            active["journal"] = now()
        return original_append(intent, status, result)

    def mid_snapshot(coin):
        assert coin == "BTC"
        return 100.0, (now(), now() + 5000)

    with patch.object(c, "utc_now_ms", now), patch.object(c, "HLAccount", Account), \
         patch.object(c, "HLExchange", Exchange), patch.object(c, "_SDKCloid", None), \
         patch.object(c, "follower_mid_snapshot", mid_snapshot), \
         patch.object(c, "follower_mid", lambda coin: mid_snapshot(coin)[0]), \
         patch.object(gw, "_kick_close_reservation_recovery", suppress_recovery_kick), \
         patch.object(gw, "_append_real_attempt", delayed_append):
        for index, (wallet, wait, sdk_delay, journal_delay, expected) in enumerate(cases):
            clock[0] += 10000
            detection = now()
            event = detection - 9000
            active.clear()
            active.update(index=index, sdk_delay=sdk_delay, journal_delay=journal_delay)
            ws._on_message(json.dumps({"channel": "userFills", "data": {
                "user": wallet, "fills": [{"coin": "BTC", "side": "B",
                    "px": "100", "sz": "1", "time": event, "tid": index + 1,
                    "startPosition": "0", "dir": "Open Long"}]}}))
            fills = ws.drain()
            assert len(fills) == 1, ("SETUP/WS observation", fills)
            f = fills[0]
            assert f.leader_wallet == wallet and f.timestamp_ms == event
            assert f.ws_received_ms == detection, ("SETUP/receipt", f)
            clock[0] += wait
            # Fixed eligible intent: no claim about builder/admission timing.
            iid = c.stable_hash(["r16", f.leader_fill_id])
            intent = c.Intent(iid, f, "BUY", 1.0, 100.0, "ON", "fixed",
                              "ENTRY_ALLOWED", "ENTRY", ledger.sleeve_id(wallet, "BTC"),
                              ledger.position_id(wallet, "BTC", "LONG", iid),
                              "FLAT", 0.0, 0.0, False, False, now(), "lifecycle=ENTRY")
            audit.append_order_intent(intent)
            ok, status = gw.send_if_allowed(intent)
            assert ok and status == "ORDER_FILLED", ("SETUP/real send", status, active)
            assert recovery_kicks == list(range(index + 1)), (
                "SETUP: expected one wrapper recovery kick per sample", recovery_kicks)
            print("R16_RECOVERY_KICK_SUPPRESSED", index, flush=True)
            assert active["wire"] == detection + wait
            assert active["reply"] == active["wire"] + sdk_delay
            assert active["journal"] == active["reply"] + journal_delay
            pending = active["pending"]
            rows = [r for r in c.read_csv_rows(c.SEND_ATTEMPTS_CSV)
                    if r.get("leader_wallet") == wallet and r.get("intent_id") == iid
                    and r.get("leader_fill_id") == f.leader_fill_id
                    and r.get("status") == "ORDER_FILLED"]
            assert len(rows) == 1, ("SETUP/terminal row", rows)
            row = rows[0]
            assert row["exchange_order_id"] == str(active["oid"])
            assert row["attempt_id"] == pending["attempt_id"] and row["cloid"] == pending["cloid"]
            print("R16_SETUP_OK", wallet, iid, active, row, flush=True)

            # Read the actual durable endpoints. The engine's event-to-journal
            # classifier is not a substitute for detection-to-SDK-reply.
            def stamp(key):
                raw = row.get(key)
                try:
                    value = int(raw)
                except (ValueError, TypeError):
                    return None
                return value if value > 0 else None
            d = stamp("ws_received_ms")
            w = stamp("exchange_call_started_ms")
            r = stamp("exchange_call_finished_ms")
            j = stamp("send_attempt_written_ms")
            check(d == detection, "durable detection " + iid, (d, detection))
            check(w == active["wire"], "durable wire start " + iid, (w, active["wire"]))
            check(j == active["journal"], "durable journal time " + iid, (j, active["journal"]))
            check(r == active["reply"], "durable immediate SDK reply " + iid, (r, active["reply"]))
            if d is None or r is None or r < d:
                classification = "UNMEASURED"
                measured = None
            else:
                measured = r - d
                classification = "WITHIN_2S" if measured <= 2000 else "OVER_2S"
            witness[iid] = (wallet, measured, classification)
            check(measured == wait + sdk_delay, "actual detection-to-reply " + iid, witness[iid])
            check(classification == ("WITHIN_2S" if expected else "OVER_2S"),
                  "inclusive 2s boundary / long tail " + iid, witness[iid])
        # All per-leader samples are independent. Never discard a tail or
        # convert missing data to zero. Expected slow sample is intentional
        # controlled offline input, not an observed live SLA failure.
        assert len(witness) == 3 and {v[0] for v in witness.values()} == set(LEADERS)
    print("R16_MEASUREMENT_FAILURES", failures, flush=True)
    assert not failures, failures


def test_R16_detection_to_exchange_reply_per_leader():
    assert os.getenv("R16_OFFLINE_SANDBOX") == "1", "SETUP: verified external sandbox required"
    assert sys.dont_write_bytecode, "SETUP: run fresh with python -I -B"
    _run(Path(tempfile.mkdtemp(prefix="r16_offline_")).resolve())


if __name__ == "__main__":
    test_R16_detection_to_exchange_reply_per_leader()
