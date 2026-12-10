"""Red-first (integration d6fbd626 RETURN, Dash): (1) a sub-minimum close deferred into the pending balance stores the
eligibility cap (this leader's sleeve AND fill-proven ownership), not the raw sleeve. (2) a held flip open is durable
across a restart: it is reloaded at startup even when the copy-poll thread is off, and keeps its ENTRY lifecycle.
Run: python -I -u test_defer_cap_and_held_restart_20261210.py   (from _archive/hl_stage2)"""
import json
import os
import re
import sys
import tempfile
import threading
import unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="defer_cap_held_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
    "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0",
    "HL_LIVE_HL_PRIVATE_KEY": "test-stub-key", "HL_LIVE_DUST_CLOSE_ATTEMPT": "1",
})
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as c  # noqa: E402

LEADER = "0xa1d4fc32f21d9d77a4c20a6ac4b748815912c07c"


class Pending:
    pass


def gateway_with_sleeve(sleeve_size, owned):
    led = c.ManualLedger(path=TMP / "ledger_defer.json")
    led.sleeve(LEADER, "BTC")["signed_size"] = sleeve_size
    led._recompute_net(led.data)
    gw = SimpleNamespace(
        ledger=led,
        pending_close=c.PendingCloseLedger(path=TMP / "pending_defer.json"),
        audit=SimpleNamespace(append_reconciliation=lambda *a, **k: None),
        _persisted_exchange_positions=lambda: ({"BTC": 10.0}, ""),
    )
    gw._fill_owned_value = owned
    return gw


def sell_exit_intent(size):
    fill = c.LeaderFill("defer-cap-fill", LEADER, "BTC", "SELL", 90000.0, size, c.utc_now_ms(), "TEST")
    return c.Intent("defer-cap-intent", fill, "SELL", size, 90000.0 * size, "LIVE", "fixed", "EXIT_ALLOWED", "EXIT",
                    "leader|BTC", "", "LONG", 10.0, 10.0, True, True, c.utc_now_ms(), "lifecycle=EXIT")


class DeferStoresEligibilityCap(unittest.TestCase):
    def test_deferred_balance_is_capped_by_fill_proven_ownership_not_raw_sleeve(self):
        gw = gateway_with_sleeve(10.0, owned=3.0)
        real_owned = c.SenderGateway._fill_proven_owned_strict
        c.SenderGateway._fill_proven_owned_strict = lambda _self, _intent: 3.0
        try:
            gw_bound = SimpleNamespace(**vars(gw))
            # bind the real methods onto the stand-in gateway
            for name in ("_pending_close_eligible", "_pending_close_defer"):
                setattr(gw_bound, name, getattr(c.SenderGateway, name).__get__(gw_bound, c.SenderGateway))
            # _is_pending_release and the dust-close flag are module-level / env: nothing else to bind
            result = gw_bound._pending_close_defer(sell_exit_intent(8.0), "BTC", 8.0, 90000.0, {}, "dust close")
        finally:
            c.SenderGateway._fill_proven_owned_strict = real_owned
        self.assertEqual(result[1]["status"], "PENDING_CLOSE_DEFERRED", result)
        held = gw.pending_close.balance(LEADER, "BTC")
        self.assertAlmostEqual(held, 3.0, places=9,
                               msg=f"deferred balance stored the raw sleeve cap ({held}) instead of the eligibility cap (3.0)")


class HeldFlipOpenSurvivesRestart(unittest.TestCase):
    def test_held_flip_open_reloads_and_keeps_entry_lifecycle(self):
        path = TMP / "held_entries_restart.json"
        intent = c.Intent(
            intent_id="flip-open-1", fill=c.LeaderFill("flip-fill:open", LEADER, "BTC", "BUY", 90000.0, 2.0,
                                                       c.utc_now_ms(), "TEST"),
            copy_side="BUY", copy_size=2.0, copy_notional=180000.0, wallet_mode="LIVE", copy_mode="fixed",
            decision="ENTRY_ALLOWED", reason="ENTRY", sleeve_id="leader|BTC", position_id="", position_direction_before="FLAT",
            wallet_position_before=0.0, coin_net_before=0.0, reduce_only_intended=False, reduce_only_sent_planned=False,
            created_at_ms=c.utc_now_ms(), notes="lifecycle=ENTRY")
        rec = [c._held_entry_record(intent.fill, intent, "WALLET_ADMISSION_HELD")]
        path.write_text(json.dumps(rec), encoding="utf-8")
        holder = SimpleNamespace(_held_path=path, _deferred_lock=threading.Lock(), _deferred_thread=None,
                                 _start_held_entry_thread=lambda: None)
        restored = c.LiveCopyCore._load_held_entries(holder)
        self.assertEqual(restored, 1, "held flip open was not reloaded at startup")
        _fill, back, _reason = holder._held_entries["flip-open-1"]
        self.assertEqual(c.classify_send_lifecycle(back), "ENTRY",
                         "restored flip open reclassified away from ENTRY")

    def test_startup_reloads_held_entries_even_without_copy_poll_thread(self):
        src = (HERE / "HL_Live_Copy_Service_Core.py").read_text(encoding="utf-8")
        main_src = src[src.index("copy_thread = bool(args.loop and args.poll_copy"):]
        reload_at = main_src.find("_load_held_entries()")
        branch_at = main_src.find("if copy_thread:")
        self.assertTrue(reload_at != -1 and branch_at != -1, "startup wiring not found")
        self.assertLess(reload_at, branch_at,
                        "held entries are reloaded only inside the copy-poll thread branch, so a restart without it drops them")


if __name__ == "__main__":
    unittest.main(verbosity=2)
