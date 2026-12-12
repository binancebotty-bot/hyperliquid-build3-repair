"""R9: per-leader perp coverage and named skips (Boss checklist L13).

Offline sender-boundary witness, not a full ingestion/builder/risk test.
Run ONLY in a fresh, independently network-disabled disposable environment
with read-only checkout, writable temporary storage and no real credentials:
    R9_OFFLINE_SANDBOX=1 python -I -B -u test_rt_r9_perp_coverage.py
R9_OFFLINE_SANDBOX is an operator acknowledgement, not isolation proof.
"""
from __future__ import annotations

import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
LEADERS = ("0x" + "a" * 40, "0x" + "b" * 40)
MISSING = "R9MISSING:COIN"
SPOT = "#41"


class IsolationFailure(BaseException):
    pass


def _run(root):
    violations = []
    active = True

    def deny(event, detail):
        violations.append((event, str(detail)))
        raise IsolationFailure(event, detail)

    def guard(event, args):
        if active and (event.startswith("socket.") or event in {
            "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn",
            "os.fork", "os.forkpty", "os.startfile",
        }):
            deny(event, "unexpected external operation")

    def no_thread(thread):
        deny("thread.start", thread.name)

    assert "HL_Live_Copy_Service_Core" not in sys.modules, "SETUP: fresh process required"
    sys.addaudithook(guard)
    for key in list(os.environ):
        if key.startswith("HL_"):
            del os.environ[key]
    os.environ.update({
        "HL_LIVE_AUDIT_DIR": str(root / "audit"),
        "HL_LIVE_CONFIG_FILE": str(root / "config.json"),
        "HL_LIVE_SOURCE_FILLS": str(root / "raw.csv"),
        "HL_LIVE_ENV_FILE": str(root / "absent.env"),
        "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
        "HL_LIVE_HL_PRIVATE_KEY": "offline-fixture-not-a-key",
        "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
    })
    sys.path.insert(0, str(HERE))
    try:
        with patch.object(threading.Thread, "start", no_thread):
            # Same narrowly scoped import capability seam as the P05 witness.
            # No socket audit event is allowed during or after the import.
            with patch.object(socket, "has_ipv6", False):
                import HL_Live_Copy_Service_Core as c
            _witness(c, root)
    finally:
        active = False
        print("R9_ISOLATION_VIOLATIONS", violations, flush=True)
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
        "wallets": {w: {"enabled": True, "mode": "ON", "sender_alias": "r9-" + str(n)}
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
    assert all(cfg.wallet_enabled(w) and cfg.wallet_mode(w) == "ON" for w in LEADERS)
    gw._cached_book_sides = lambda coin: (1, 1)
    # This is market availability INPUT, not a precomputed skip outcome.
    c._LEARNED_DEXES.clear()
    c._FOLLOWER_DEX_DROPPED.clear()
    c._FOLLOWER_DEX_NAMES.update(names={"r9present"}, ms=c.utc_now_ms())
    gw._meta_fetched = gw._core_meta_fetched = True
    assert gw._resolve_coin("BTC")["ok"], "SETUP: known perp metadata"
    assert SPOT not in gw._meta_cache, "SETUP: spot-only index fixture"

    calls = []
    failures = []
    recovery_kicks = []
    dispatch_context = []

    def suppress_recovery_kick():
        # Only the unrelated background scheduler is suppressed.
        # An ENTRY-only witness must have no close reservations.
        with ledger._lock:
            if ledger._close_reserved():
                raise IsolationFailure("SETUP: unexpected close reservations")
        if len(dispatch_context) != 1:
            raise IsolationFailure("SETUP: recovery kick outside dispatch")
        identity, wire_count = dispatch_context[0]
        if len(calls) != wire_count or identity in recovery_kicks:
            raise IsolationFailure("SETUP: recovery kick not unique/pre-wire")
        recovery_kicks.append(identity)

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
            pending = [r for r in c.read_csv_rows(c.SEND_ATTEMPTS_CSV)
                       if r.get("cloid") == str(cloid) and r.get("status") == "pending_send"]
            assert len(pending) == 1, ("SETUP/pre-wire journal", pending)
            oid = 1000 + len(calls)
            calls.append((oid, coin, is_buy, size, price, reduce_only, pending[0]))
            return {"status": "ok", "response": {"data": {"statuses": [
                {"filled": {"oid": oid, "totalSz": str(size), "avgPx": str(price)}}]}}}

    def mid_snapshot(coin):
        now = c.utc_now_ms()
        assert coin == "BTC", ("SETUP: unexpected follower price request", coin)
        return 100.0, (now, now + 5000)

    def parse_pair(coin, tid):
        fills = [c.LeaderFillIngestor.parse_fill(w, {
            "user": w, "coin": coin, "side": "B", "px": "100",
            "sz": "1", "time": c.utc_now_ms(), "tid": tid + n,
            "dir": "Open Long", "startPosition": "0"}, "POLL")
            for n, w in enumerate(LEADERS)]
        assert all(f is not None for f in fills), ("SETUP/parser", fills)
        assert {f.leader_wallet: f.coin for f in fills} == {w: coin for w in LEADERS}
        assert len({f.leader_fill_id for f in fills}) == 2
        return fills

    def dispatch(f):
        # Inject fixed eligible intent at the sender boundary; real send_if_allowed,
        # resolver, ownership/final gates, journal and audit remain unchanged.
        # No claim that the upstream builder would admit a nonexistent market.
        iid = c.stable_hash(["r9", f.leader_fill_id])
        sleeve = ledger.sleeve_id(f.leader_wallet, f.coin)
        intent = c.Intent(iid, f, "BUY", 1.0, 100.0, "ON", "fixed",
                          "ENTRY_ALLOWED", "ENTRY", sleeve,
                          ledger.position_id(f.leader_wallet, f.coin, "LONG", iid),
                          "FLAT", ledger.wallet_coin_position(f.leader_wallet, f.coin),
                          ledger.coin_net(f.coin), False, False,
                          c.utc_now_ms(), "lifecycle=ENTRY")
        audit.append_order_intent(intent)
        assert not dispatch_context, "SETUP: nested dispatch"
        identity = (f.leader_wallet, f.leader_fill_id, iid)
        dispatch_context.append((identity, len(calls)))
        try:
            ok, status = gw.send_if_allowed(intent)
        finally:
            dispatch_context.clear()
        assert recovery_kicks.count(identity) == 1, ("SETUP: expected one recovery kick", identity)
        print("R9_RECOVERY_KICK_SUPPRESSED", identity, flush=True)
        def owned(row):
            return (row.get("leader_wallet"), row.get("leader_fill_id"),
                    row.get("intent_id")) == identity
        rows = [r for r in c.read_csv_rows(c.RECONCILIATION_CSV) if owned(r)]
        print("R9_DECISION", identity, f.coin, ok, status, rows, flush=True)
        return intent, ok, status, rows, owned

    def terminal_row(row, coin):
        return (row.get("event") == "SEND_TERMINAL"
                and row.get("coin") == coin
                and str(row.get("engine_can_send")).lower() == "false"
                and bool((row.get("notes") or "").strip()))

    def named_absence(row, coin):
        # Parse the actual reason clause, never raw_coin or identity fields.
        # Accept an explicit absence statement naming this DEX/asset only.
        notes = row.get("notes") or ""
        clauses = [p.strip().lower() for p in notes.split(";")
                   if p.strip().lower().startswith("reason=")]
        dex = coin.split(":")[0].lower()
        names = (dex, coin.lower())
        subjects = [f"{kind} {name}" for kind in ("dex", "coin", "asset")
                    for name in names]
        subjects += [f"{kind} '{name}'" for kind in ("dex", "coin", "asset")
                     for name in names]
        statements = [subject + suffix for subject in subjects for suffix in (
            " does not exist on the follower network",
            " is absent from the follower network",
            " is missing on the follower network",
            " is not listed on the follower network",
        )]
        reason_ok = any(clause[7:].strip().rstrip(".") in statements for clause in clauses)
        # A generic cache refresh is not a confirmed absence terminal.
        return (terminal_row(row, coin)
                and row.get("terminal_state") not in {
                    "", "SYMBOL_CACHE_MISS_NEEDS_REFRESH", "META_UNAVAILABLE",
                    "BLOCKED_NO_TERMINAL_RECORDED", None}
                and reason_ok)

    def no_wire_for(owned):
        # A skipped identity must never acquire a pending or physical order.
        return not any(owned(r) for r in c.read_csv_rows(c.SEND_ATTEMPTS_CSV))

    with patch.object(c, "HLAccount", Account), patch.object(c, "HLExchange", Exchange), \
         patch.object(c, "_SDKCloid", None), patch.object(c, "follower_mid_snapshot", mid_snapshot), \
         patch.object(c, "follower_mid", lambda coin: mid_snapshot(coin)[0]), \
         patch.object(gw, "_kick_close_reservation_recovery", suppress_recovery_kick):
        # Real positive control: two leaders, same perp, separate wire/OID/ledger attribution.
        matcher = c.CopyFillMatcher(ledger, audit)
        intents = {}
        for f in parse_pair("BTC", 10):
            before = len(calls)
            intent, ok, status, rows, owned = dispatch(f)
            intents[intent.intent_id] = intent
            assert ok and status == "ORDER_FILLED" and len(calls) == before + 1, (
                "SETUP/positive sender control", f.leader_wallet, status, rows, calls)
            oid, coin, buy, size, px, reduce, pending = calls[-1]
            assert coin == "BTC" and buy and size == 1 and not reduce and owned(pending)
            sent = [r for r in c.read_csv_rows(c.SEND_ATTEMPTS_CSV)
                    if owned(r) and r.get("exchange_order_id") == str(oid)
                    and r.get("status") == "ORDER_FILLED"]
            assert len(sent) == 1, ("SETUP/OID journal", sent)
            assert sent[0]["cloid"] == pending["cloid"]
            assert matcher.match_and_apply({"oid": oid, "hash": "r9-copy-" + str(oid),
                                            "tid": oid, "coin": coin, "side": "B",
                                            "sz": str(size), "px": str(px),
                                            "time": c.utc_now_ms()}, intents), "SETUP/OID match"
            copied = [r for r in c.read_csv_rows(c.LIVE_FILLS_CSV)
                      if owned(r) and r.get("exchange_order_id") == str(oid)]
            assert len(copied) == 1 and float(copied[0]["fill_size"]) == 1
            c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE,
                                {"positions_by_coin": {"BTC": {"signed_size": len(calls)}}})
        assert len(calls) == 2 and len({x[0] for x in calls}) == 2
        assert all(ledger.wallet_coin_position(w, "BTC") == 1 for w in LEADERS)
        print("R9_SETUP_OK: parser, real positive dispatch and durable OID attribution", flush=True)

        # #41 is the raw-index skip classification, NOT proven spot identity.
        for f in parse_pair(SPOT, 20):
            before = len(calls)
            _, ok, status, rows, owned = dispatch(f)
            assert not ok and len(calls) == before and no_wire_for(owned) and any(
                terminal_row(r, SPOT) and r.get("terminal_state") == "SPOT_MARKET_SKIPPED"
                for r in rows), ("CONTROL/raw-index spot-skip classification", status, rows)
        print("R9_RAW_INDEX_CONTROL_PASS", flush=True)

        # Same missing asset, but availability is UNKNOWN. Require an actual
        # durable unresolved decision, not silence or an unrelated refusal.
        c._FOLLOWER_DEX_NAMES.update(names=None, ms=c.utc_now_ms())
        for f in parse_pair(MISSING, 40):
            assert c._follower_dex_names() is None
            before = len(calls)
            _, ok, status, rows, owned = dispatch(f)
            assert not ok and len(calls) == before and no_wire_for(owned) and any(
                terminal_row(r, MISSING)
                and r.get("terminal_state") == "SYMBOL_CACHE_MISS_NEEDS_REFRESH"
                and r.get("action") == "REFRESH_ASSET_UNIVERSE_CACHE"
                for r in rows) and not any(named_absence(r, MISSING) for r in rows), (
                    "CONTROL/unknown availability", status, rows)
        print("R9_UNKNOWN_CONTROL_PASS", flush=True)

        # Change only availability evidence; same asset, fresh immutable tids.
        # The once-per-DEX warning cannot stand in for two leader decisions.
        c._FOLLOWER_DEX_NAMES.update(names={"r9present"}, ms=c.utc_now_ms())
        for f in parse_pair(MISSING, 30):
            known = c._follower_dex_names()
            assert known == {"r9present"} and "r9missing" not in known
            assert "r9missing" not in c.follower_dex_scope()
            before = len(calls)
            _, ok, status, rows, owned = dispatch(f)
            check(not ok and len(calls) == before and no_wire_for(owned)
                  and any(named_absence(r, MISSING) for r in rows),
                  "confirmed follower absence " + f.leader_wallet, (status, rows))

    print("R9_INVARIANT_FAILURES", failures, flush=True)
    assert not failures, failures


def test_R9_perp_coverage():
    assert os.getenv("R9_OFFLINE_SANDBOX") == "1", "SETUP: verified external sandbox required"
    assert sys.dont_write_bytecode, "SETUP: run fresh with python -I -B"
    # The disposable sandbox owns the directory; keep evidence on RED.
    _run(Path(tempfile.mkdtemp(prefix="r9_offline_")).resolve())


if __name__ == "__main__":
    test_R9_perp_coverage()
