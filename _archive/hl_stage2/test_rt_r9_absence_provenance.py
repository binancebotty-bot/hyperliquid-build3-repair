"""R9 provenance and close-preservation supplement; offline only.

Run with unchanged approved V3 fixture beside this file, in externally
verified network/filesystem confinement, cleared environment, fresh process:
R9_OFFLINE_SANDBOX=1 python -I -B -u test_rt_r9_absence_provenance.py
Reuse V3 import/guard harness without modifying its source or witness.
"""
from pathlib import Path
import os
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_rt_r9_perp_coverage as harness

MISSING = "R9MISSING:COIN"
PRESENT = "R9PRESENT:COIN"
ABSENT = "SYMBOL_NOT_TRADABLE_BY_SENDER"
UNKNOWN = "SYMBOL_CACHE_MISS_NEEDS_REFRESH"


def witness(c, root):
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
    cfg = c.ConfigManager()
    audit = c.AuditLogWriter()
    ledger = c.ManualLedger()
    gw = c.SenderGateway(cfg, audit, ledger)
    c._LEARNED_DEXES.clear()
    c._FOLLOWER_DEX_DROPPED.clear()
    # Present DEX with metadata already fetched, but no row for this asset.
    gw._builder_meta_fetched["r9present"] = True
    gw._meta_cache.pop(MISSING, None)
    gw._meta_cache.pop(PRESENT, None)
    gw._meta_fetched = gw._core_meta_fetched = True
    gw._load_asset_universe_snapshot()
    assert MISSING not in gw._meta_cache and PRESENT not in gw._meta_cache

    payloads = []
    response = [None, {"name": "r9present"}]
    def fetch(payload):
        assert payload == {"type": "perpDexs"}, payload
        payloads.append(payload)
        if isinstance(response, Exception):
            raise response
        return response

    def cache(names, age):
        c._FOLLOWER_DEX_NAMES.update(names=names, ms=c.utc_now_ms() - age)

    def status(coin=MISSING):
        result = gw._resolve_coin(coin)
        assert not result.get("ok") and result.get("exchange_called") is False, result
        return result["status"]

    with patch.object(c, "EXPOSURE_FETCHER", None), patch.object(c, "MIDS_FETCHER", fetch):
        # Real producer and real Core cache refresh, no injected proof set.
        cache(None, 40000)
        assert status() == ABSENT and c._FOLLOWER_DEX_NAMES["names"] == {"r9present"}
        assert payloads
        assert status(PRESENT) == UNKNOWN
        print("R9_PRODUCER_VALID_AND_PRESENT_META_MISS_PASS", flush=True)
        for bad in ([None, {"name": "r9present"}, {"unexpected": "r9missing"}],
                    [None, {"name": "r9present"}, {"name": {"bad": 1}}],
                    [None, {"name": "r9present"}, None],
                    {"dexes": [{"name": "r9present"}]}):
            response = bad
            cache(None, 40000)
            assert status() == UNKNOWN and c._FOLLOWER_DEX_NAMES["names"] is None, bad
        print("R9_MALFORMED_PRODUCER_PASS", flush=True)
        response = [None]
        cache(None, 40000)
        assert status() == UNKNOWN and c._FOLLOWER_DEX_NAMES["names"] is None
        cache(None, 0)
        assert status() == UNKNOWN
        cache(set(), 0)
        assert status() == UNKNOWN
        response = RuntimeError("offline enumeration unavailable")
        cache({"r9present"}, 300001)
        assert status() == UNKNOWN and c._FOLLOWER_DEX_NAMES["names"] is None
        cache({"r9present"}, -60000)
        assert status() == UNKNOWN
        cache({"r9present"}, 0)
        with c._FOLLOWER_DEX_LOCK:
            assert status() == UNKNOWN
        print("R9_UNKNOWN_EMPTY_STALE_FUTURE_BUSY_PASS", flush=True)

        # Establish a large list through the real producer, including the
        # DEX now alleged absent. Confirm only two independent identical
        # short responses; cached reads and failed/intervening responses
        # must not count. Default DEX is counted in the shrink threshold.
        large = [None] + [{"name": n} for n in
                          ("r9missing", "r9present", "dex3", "dex4", "dex5")]
        short = [None, {"name": "r9present"}]
        other = [None, {"name": "dex3"}]
        gw._builder_meta_fetched["r9missing"] = True
        response = large
        cache(None, 40000)
        assert status() == UNKNOWN
        assert "r9missing" in c._FOLLOWER_DEX_NAMES["names"]
        response = short
        cache(c._FOLLOWER_DEX_NAMES["names"], 300001)
        assert status() == UNKNOWN and c._FOLLOWER_DEX_NAMES["names"] is None
        n = len(payloads)
        assert status() == UNKNOWN and len(payloads) == n
        response = other
        cache(None, 40000)
        assert status() == UNKNOWN
        response = short
        cache(None, 40000)
        assert status() == UNKNOWN
        response = RuntimeError("intervening enumeration failure")
        cache(None, 40000)
        assert status() == UNKNOWN
        response = short
        cache(None, 40000)
        assert status() == UNKNOWN and c._FOLLOWER_DEX_NAMES["names"] is None
        n = len(payloads)
        cache(None, 40000)
        assert status() == ABSENT and len(payloads) == n + 1
        assert c._FOLLOWER_DEX_NAMES["names"] == {"r9present"}
        print("R9_SHRINK_PENDING_AND_IDENTICAL_REPEAT_PASS", flush=True)

        # Restore actual valid producer evidence. Scope below deliberately
        # exercises the real decorated _send_real and its local audit writer,
        # not the upstream ownership/sizing/admission path.
        response = [None, {"name": "r9present"}]
        cache(None, 40000)
        assert status() == ABSENT
        for index, lifecycle in enumerate(("EXIT", "REDUCE")):
            wallet = "0x" + str(index + 1) * 40
            close_ledger = c.ManualLedger(path=root / ("close-" + lifecycle + ".json"))
            gateway = c.SenderGateway(cfg, audit, close_ledger)
            gateway._meta_fetched = gateway._core_meta_fetched = True
            opening_fill = c.LeaderFill("open-" + lifecycle, wallet, MISSING, "BUY",
                                         100.0, 1.0, c.utc_now_ms(), "TEST")
            sleeve = close_ledger.sleeve_id(wallet, MISSING)
            opening = c.Intent("open-intent-" + lifecycle, opening_fill, "BUY", 1.0, 100.0,
                               "ON", "fixed", "ENTRY_ALLOWED", "ENTRY", sleeve, "position",
                               "FLAT", 0.0, 0.0, False, False, c.utc_now_ms(), "lifecycle=ENTRY")
            # Positive synthetic prior copy-fill input through real ledger writer.
            # Not exchange ownership evidence or a claim of actual exchange state.
            close_ledger.apply_copy_fill(opening, {"side": "BUY", "size": 1.0,
                                                   "price": 100.0, "copy_fill_id": "prior-" + lifecycle})
            qty = 1.0 if lifecycle == "EXIT" else 0.5
            fill = c.LeaderFill("close-" + lifecycle, wallet, MISSING, "SELL",
                                 100.0, qty, c.utc_now_ms(), "TEST")
            iid = "close-intent-" + lifecycle
            intent = c.Intent(iid, fill, "SELL", qty, qty * 100.0, "ON", "fixed",
                              "EXIT_ALLOWED", lifecycle, sleeve, "position", "LONG",
                              1.0, 1.0, True, False, c.utc_now_ms(), "lifecycle=" + lifecycle)
            assert close_ledger.reserve_close(sleeve, iid, qty, 1.0) == qty
            close_ledger.settle_close(iid, hold=True)
            before = dict(close_ledger._close_reserved()[iid])
            kicks = []
            def kick():
                assert close_ledger._close_reserved()[iid] == before
                kicks.append(iid)
            def forbidden(*args, **kwargs):
                raise harness.IsolationFailure("unexpected SDK client/order")
            audit.append_order_intent(intent)
            with patch.object(gateway, "_kick_close_reservation_recovery", kick), \
                 patch.object(gateway, "_get_exchange_client", forbidden), \
                 patch.object(gateway, "_place_order", forbidden):
                ok, send_status, result = gateway._send_real(intent)
            assert kicks == [iid]
            assert not ok and send_status == "SEND_NOT_ATTEMPTED_UNSUPPORTED_SYMBOL", result
            assert result["exchange_called"] is False and result["terminal_state"] == ABSENT
            gateway._append_local_block_reconciliation(intent, send_status, result)
            restored = c.ManualLedger(path=close_ledger.path)
            assert restored.wallet_coin_position(wallet, MISSING) == 1.0
            assert restored._close_reserved()[iid] == before and before["hold"] is True
            assert iid not in restored._close_settled_records()
            assert not any(r.get("intent_id") == iid for r in c.read_csv_rows(c.SEND_ATTEMPTS_CSV))
            rows = [r for r in c.read_csv_rows(c.RECONCILIATION_CSV)
                    if r.get("intent_id") == iid and r.get("leader_fill_id") == fill.leader_fill_id
                    and r.get("leader_wallet") == wallet]
            assert any(r.get("event") == "SEND_TERMINAL" and r.get("terminal_state") == ABSENT
                       and str(r.get("engine_can_send")).lower() == "false"
                       and "does not exist on the follower network" in r.get("notes", "")
                       for r in rows), rows
            print("R9_CLOSE_NO_SEND_HELD_PRESERVED", lifecycle, flush=True)
    print("R9_PROVENANCE_SUPPLEMENT_OK", flush=True)


if __name__ == "__main__":
    assert os.getenv("R9_OFFLINE_SANDBOX") == "1"
    assert sys.flags.isolated and sys.dont_write_bytecode
    with patch.object(harness, "_witness", witness):
        harness._run(Path(tempfile.mkdtemp(prefix="r9_provenance_")).resolve())
