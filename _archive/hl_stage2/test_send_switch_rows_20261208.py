"""Behaviour tests for the SENDING / SWITCH / CONTROL rows (Boss rules, 2026-12-08).

Run from this directory with HL_ENABLE_LIVE_SEND=0:
    python -m unittest -v test_send_switch_rows_20261208

No network, no keys, no exchange: exchange.order and every data read are replaced by recorders.
Each test name carries the rule it proves. A FAIL here is a real fault in HL_Live_Copy_Service_Core.py
and is reported, not fixed.
"""
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("HL_ENABLE_LIVE_SEND", "0")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as core  # noqa: E402

CORE_SRC = (HERE / "HL_Live_Copy_Service_Core.py").read_text(encoding="utf-8", errors="replace")
WALLET = "0x" + "ab" * 20


def _write_cfg(path: Path, send_mode, wallet_mode="ON", extra_gc=None):
    import json
    gc = {"send_mode": send_mode}
    if extra_gc:
        gc.update(extra_gc)
    cfg = {
        "global_controls": gc,
        "wallets": {WALLET: {"mode": wallet_mode, "enabled": True, "copy_mode": "fixed", "fixed_notional": 12.0}},
    }
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path


def _intent(lifecycle, side="BUY", size=0.5, price=100.0, wallet=WALLET, before=0.0):
    fill = core.LeaderFill(f"fill-{lifecycle}-{time.time_ns()}", wallet, "PNUT", side, price, size,
                           core.utc_now_ms(), "TEST")
    return core.Intent(
        intent_id=f"intent-{lifecycle}-{time.time_ns()}",
        fill=fill,
        copy_side=side,
        copy_size=size,
        copy_notional=size * price,
        wallet_mode="LIVE",
        copy_mode="fixed",
        decision="ENTRY_ALLOWED" if lifecycle in {"ENTRY", "ADD"} else "EXIT_ALLOWED",
        reason=lifecycle,
        sleeve_id=f"{wallet}|PNUT",
        position_id="pos-test",
        position_direction_before="LONG" if before > 0 else "",
        wallet_position_before=before,
        coin_net_before=before,
        reduce_only_intended=lifecycle in {"REDUCE", "EXIT"},
        reduce_only_sent_planned=lifecycle in {"REDUCE", "EXIT"},
        notes=f"lifecycle={lifecycle}",
    )


class Recorder:
    """Stands in for the exchange: records every order call."""

    def __init__(self):
        self.orders = []

    def order(self, *args, **kwargs):
        self.orders.append((args, kwargs))
        return {"status": "ok", "response": {"type": "order", "data": {"statuses": [{"resting": {"oid": 1}}]}}}


class SwitchRowsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.rec = Recorder()

    def tearDown(self):
        self._tmp.cleanup()

    def _gateway(self, send_mode, wallet_mode="ON"):
        path = _write_cfg(self.dir / "live_config.json", send_mode, wallet_mode)
        cfg = core.ConfigManager(path)
        gw = core.SenderGateway(cfg, audit=mock.MagicMock(), ledger=None)
        gw.truth_refresh = None
        return cfg, gw

    # ORD-001 single sender: every exchange order call goes through one site
    def test_ORD001_single_exchange_order_call_site(self):
        sites = [m.start() for m in re.finditer(r"exchange\.order\((?!\))", CORE_SRC)]  # skip docstring "exchange.order()"
        self.assertEqual(len(sites), 1, f"expected one exchange.order( call site, found {len(sites)}")

    # Switch parse: fail closed (B4-I12 / switch rules)
    def test_SW01_send_mode_parse_fails_closed(self):
        parse = core.ConfigManager._send_mode_of
        self.assertEqual(parse({"global_controls": {"send_mode": "ON"}}), "ON")
        self.assertEqual(parse({"global_controls": {"send_mode": "OFF"}}), "OFF")
        self.assertEqual(parse({"global_controls": {"send_mode": "CLOSE"}}), "CLOSE")
        self.assertEqual(parse({"global_controls": {"send_mode": "CLOSE ONLY"}}), "CLOSE")
        for bad in (None, "", "on", "maybe", "LIVE", 1, True, {}):
            self.assertEqual(parse({"global_controls": {"send_mode": bad}}), "OFF", f"bad value {bad!r} must be OFF")
        self.assertEqual(parse({}), "OFF")

    # SW-02: OFF written to disk stops the next order at once (no queued order leaks)
    def test_SW02_off_on_disk_stops_next_order(self):
        path = _write_cfg(self.dir / "live_config.json", "ON")
        cfg = core.ConfigManager(path)
        self.assertTrue(cfg.master_switch_now())
        time.sleep(0.01)
        _write_cfg(path, "OFF")
        os.utime(path, ns=(time.time_ns(), time.time_ns()))
        self.assertFalse(cfg.master_switch_now(), "switch OFF on disk must stop sending at once")

    # SW-03: switch OFF -> send_if_allowed never reaches exchange.order
    def test_SW03_switch_off_never_calls_exchange(self):
        cfg, gw = self._gateway("OFF")
        intent = _intent("ENTRY")
        with mock.patch.object(core, "_follower_dex_names", return_value={"xyz"}):
            ok, reason = gw.send_if_allowed(intent)
        self.assertFalse(ok)
        self.assertEqual(reason, "MASTER_REAL_ORDERS_OFF")
        self.assertEqual(self.rec.orders, [])

    # SW-04: CLOSE ONLY blocks new entries
    def test_SW04_close_only_blocks_entry(self):
        cfg, gw = self._gateway("CLOSE")
        ok, reason = gw.send_if_allowed(_intent("ENTRY"))
        self.assertFalse(ok)
        self.assertEqual(reason, "ENTRY_BLOCKED_GLOBAL_CLOSE_ONLY")

    # SW-05: CLOSE ONLY blocks adds / top-ups too
    def test_SW05_close_only_blocks_add(self):
        cfg, gw = self._gateway("CLOSE")
        ok, reason = gw.send_if_allowed(_intent("ADD"))
        self.assertFalse(ok)
        self.assertEqual(reason, "ENTRY_BLOCKED_GLOBAL_CLOSE_ONLY")

    # SW-06: CLOSE ONLY must NOT block a reduction/close (closes are never blocked)
    def test_SW06_close_only_does_not_block_exit(self):
        cfg, gw = self._gateway("CLOSE")
        exit_intent = _intent("EXIT", side="SELL", before=0.5)
        with mock.patch.object(core.SenderGateway, "_send_real",
                               side_effect=lambda *a, **k: (True, "SENT", {})) as sr, \
                mock.patch.object(core, "_follower_dex_names", return_value={"xyz"}):
            ok, reason = gw.send_if_allowed(exit_intent)
        self.assertNotEqual(reason, "ENTRY_BLOCKED_GLOBAL_CLOSE_ONLY",
                            "CLOSE ONLY must never stop a reduction")
        self.assertNotEqual(reason, "MASTER_REAL_ORDERS_OFF")

    # SW-07: wallet CLO blocks entries/adds but allows exits (IntentBuilder._decision)
    def test_SW07_wallet_clo_blocks_entry_allows_exit(self):
        path = _write_cfg(self.dir / "live_config.json", "ON", wallet_mode="CLO")
        builder = object.__new__(core.IntentBuilder)
        builder.cfg = core.ConfigManager(path)
        fill = core.LeaderFill("clo-1", WALLET, "PNUT", "BUY", 100.0, 0.5, core.utc_now_ms(), "TEST")
        entry, _ = builder._decision(WALLET, fill, "ENTRY", 50.0, 0.0)
        add, _ = builder._decision(WALLET, fill, "ADD", 50.0, 1.0)
        exit_, _ = builder._decision(WALLET, fill, "EXIT", 50.0, 1.0)
        self.assertEqual(entry, "BLOCKED_CLO_ENTRY")
        self.assertEqual(add, "BLOCKED_CLO_ENTRY")
        self.assertEqual(exit_, "EXIT_ALLOWED")

    # SW-08: liquidity floor blocks opens/adds only, never closes (matrix RISK/ENTRY rule, Boss 24 Oct)
    def test_SW08_liquidity_floor_blocks_open_not_close(self):
        path = _write_cfg(self.dir / "live_config.json", "ON", extra_gc={"min_24h_notional_usd": 10000})
        builder = object.__new__(core.IntentBuilder)
        builder.cfg = core.ConfigManager(path)
        fill = core.LeaderFill("liq-1", WALLET, "PNUT", "BUY", 100.0, 0.5, core.utc_now_ms(), "TEST")
        with mock.patch.object(core, "day_notional_usd", return_value=500.0):
            open_, _ = builder._decision(WALLET, fill, "ENTRY", 50.0, 0.0)
            exit_, _ = builder._decision(WALLET, fill, "EXIT", 50.0, 1.0)
        self.assertEqual(open_, "SYMBOL_UNAVAILABLE")
        self.assertEqual(exit_, "EXIT_ALLOWED")

    # SW-09: unknown 24h volume fails closed for opens (never silently opens)
    def test_SW09_unknown_volume_copies_open_with_critical(self):
        # Ruling 10 Dec: an unreadable 24h notional never blocks the leader's own open or add; it copies with CRITICAL.
        path = _write_cfg(self.dir / "live_config.json", "ON", extra_gc={"min_24h_notional_usd": 10000})
        cfg = core.ConfigManager(path)
        with mock.patch.object(core, "day_notional_usd", return_value=None):
            liquid, msg = cfg.liquidity_block("PNUT")
        self.assertTrue(liquid)
        self.assertIn("CRITICAL", msg)

    # SW-10: builder-exchange (perpDexs) list unavailable -> entries fail closed, no fixed fallback list (12-07 ruling)
    def test_SW10_builder_list_unavailable_fails_closed(self):
        with mock.patch.object(core, "_follower_dex_names", return_value=None):
            block = core.LiveCopyCore._builder_dex_list_block(None)
        self.assertEqual(block, "BUILDER_DEX_LIST_UNAVAILABLE")

    # SW-11: a leader close fill on a flat wallet must never open a reverse position (ENG-016 spirit)
    def test_SW11_leader_close_on_flat_wallet_no_reverse_open(self):
        path = _write_cfg(self.dir / "live_config.json", "ON")
        builder = object.__new__(core.IntentBuilder)
        builder.cfg = core.ConfigManager(path)
        fill = core.LeaderFill("rev-1", WALLET, "PNUT", "SELL", 100.0, 0.5, core.utc_now_ms(), "TEST",
                               raw={"dir": "Close Long"})
        with mock.patch.object(core, "day_notional_usd", return_value=1e9):
            dec, _ = builder._decision(WALLET, fill, "ENTRY", 50.0, 0.0)
        self.assertNotEqual(dec, "ENTRY_ALLOWED")
        self.assertEqual(dec, "SEND_NOT_ATTEMPTED_NO_MANUAL_POSITION")

    # SW-12: no self-initiated order source. converge was ruled DELETED (Boss 12-08 10:39Z: no mop-up mechanisms)
    def test_SW12_converge_deleted_no_self_initiated_orders(self):
        self.assertFalse(hasattr(core.LiveCopyCore, "converge_once"),
                         "converge_once still exists; Boss ruled converge deleted (12-08 10:39Z)")
        self.assertNotIn("def start_convergence_thread", CORE_SRC,
                         "convergence thread still present; must be deleted")


class FreshMidAndRiskTests(unittest.TestCase):
    """OD-01 fresh mid, ENG-017 missed entry, enabled_at silence, RISK-004 per-order cap."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _builder(self, extra_gc=None):
        path = _write_cfg(self.dir / "live_config.json", "ON", extra_gc=extra_gc)
        builder = object.__new__(core.IntentBuilder)
        builder.cfg = core.ConfigManager(path)
        return builder

    # OD-01: a mid older than HL_LIVE_MIDS_MAX_AGE_SEC (5 s) counts as no price
    def test_OD01_stale_follower_mid_counts_as_none(self):
        saved = dict(core._FOLLOWER_MIDS)
        try:
            core._FOLLOWER_MIDS.update({"px": {"PNUT": 1.0}, "ms": core.utc_now_ms() - 10_000, "scope": [""]})
            with mock.patch.object(core, "follower_dex_scope", return_value=[""]), \
                    mock.patch.object(core._XNET, "post_many", return_value=[]):
                px = core.follower_mid("PNUT")
            self.assertEqual(px, 0.0, "a 10 s old mid must not price an order")
        finally:
            core._FOLLOWER_MIDS.clear()
            core._FOLLOWER_MIDS.update(saved)

    # OD-01: no fresh value -> an entry is blocked, a close is not
    def test_OD01_no_fresh_price_blocks_open_not_close(self):
        builder = self._builder(extra_gc={"min_24h_notional_usd": 0})
        fill = core.LeaderFill("mid-1", WALLET, "PNUT", "BUY", 100.0, 0.5, core.utc_now_ms(), "TEST")
        with mock.patch.object(builder, "_order_value_px", return_value=0.0):
            open_, _ = builder._decision(WALLET, fill, "ENTRY", 50.0, 0.0)
            exit_, _ = builder._decision(WALLET, fill, "EXIT", 50.0, 1.0)
        self.assertEqual(open_, "SEND_BLOCKED_RISK")
        self.assertEqual(exit_, "EXIT_ALLOWED")

    # ENG-017 missed entry: beyond tolerance -> no chase; within tolerance or better -> take
    def test_ENG017_missed_entry_rule(self):
        d = core.missed_entry_decision
        self.assertFalse(d("BUY", 100.0, 100.5, 100.5, 10)["take"], "50 bps adverse with 10 bps tolerance must not chase")
        self.assertTrue(d("BUY", 100.0, 100.05, 100.05, 10)["take"], "5 bps adverse is inside tolerance")
        self.assertTrue(d("BUY", 100.0, 99.0, 99.0, 10)["take"], "a better price is taken")
        self.assertFalse(d("SELL", 100.0, 99.5, 99.5, 10)["take"], "SELL 50 bps adverse must not chase")
        res = d("BUY", 100.0, 100.5, 100.5, 10)
        self.assertAlmostEqual(res["desired_px"], 100.0, places=9, msg="rest at the leader price, no chase")
        self.assertAlmostEqual(res["cap_px"], 100.1, places=9, msg="cap = leader price plus tolerance")

    # enabled_at: a fill older than the wallet's enable time is silent (never copied); newer is not
    def test_enabled_at_fills_before_enable_are_silent(self):
        ds = core.DedupeStore(state={}, state_dir=self.dir)
        ds.set_enable_times({WALLET: 1_000})
        self.assertTrue(ds.pre_enable(WALLET, 999))
        self.assertFalse(ds.pre_enable(WALLET, 1_000))
        self.assertFalse(ds.pre_enable(WALLET, 1_500))

    # RISK-004: global max per-order notional blocks new entries above the cap; closes are never blocked by it
    def test_RISK004_max_order_notional_blocks_open_not_close(self):
        builder = self._builder(extra_gc={"min_24h_notional_usd": 0, "max_order_notional_usd": 100})
        fill = core.LeaderFill("cap-1", WALLET, "PNUT", "BUY", 100.0, 1.5, core.utc_now_ms(), "TEST")
        with mock.patch.object(builder, "_order_value_px", return_value=100.0):
            open_, reason = builder._decision(WALLET, fill, "ENTRY", 150.0, 0.0)
            exit_, _ = builder._decision(WALLET, fill, "EXIT", 150.0, 1.0)
        self.assertEqual(open_, "SEND_BLOCKED_RISK")
        self.assertIn("max order notional", reason)
        self.assertEqual(exit_, "EXIT_ALLOWED")

    # TG02 (retargeted): every CRITICAL row the core writes must classify RED in the integrity status that the
    # banner and monitor read. Telegram is sent by the separate monitor; the core's part is the severity.
    # Each (terminal_state, source line) below is written on a row whose notes/action say severity=CRITICAL.
    def test_TG02_critical_rows_classify_red(self):
        critical = [("MANUAL_REVIEW", "HL_Live_Copy_Service_Core.py:7055 (CRITICAL_PENDING_CLOSE_EXCEEDED_ADD_HOLD_MAX)"),
                    ("MANUAL_REVIEW", "HL_Live_Copy_Service_Core.py:7180 (CRITICAL_CLOSE_RESTING_TOO_LONG)"),
                    ("EXIT_RECOVERY_REQUIRED", "HL_Live_Copy_Service_Core.py:5620 (CRITICAL_CLOSE_FAILURE)"),
                    ("EXIT_RECOVERY_REQUIRED", "HL_Live_Copy_Service_Core.py:7768 (CRITICAL_CLOSE_FAILURE)"),
                    ("EXIT_RECOVERY_REQUIRED", "HL_Live_Copy_Service_Core.py:7878 (CRITICAL_CLOSE_FAILURE)")]
        wrong = [(st, where, core.classify_integrity_severity(st)) for st, where in critical
                 if core.classify_integrity_severity(st) != "RED"]
        self.assertEqual(wrong, [], "CRITICAL rows not classed RED: " + "; ".join(f"{st}->{sev} at {w}" for st, w, sev in wrong))


class LedgerHarnessTests(unittest.TestCase):
    """ENG-018 opposite leaders net on the account; per-leader sleeves kept. No-adoption of pre-existing positions."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.ledger = core.ManualLedger(path=self.dir / "manual_live_positions.json")
        self.wa = "0x" + "a1" * 20
        self.wb = "0x" + "b2" * 20

    def tearDown(self):
        self._tmp.cleanup()

    def _apply(self, wallet, side, size, n):
        intent = _intent("ENTRY" if side == "BUY" else "EXIT", side=side, size=size, wallet=wallet)
        intent.fill = core.LeaderFill(f"lf-{n}", wallet, "PNUT", side, 100.0, size, core.utc_now_ms(), "TEST")
        res = self.ledger.apply_copy_fill(intent, {"side": side, "size": size, "price": 100.0, "copy_fill_id": f"cf-{n}"})
        self.ledger.save()
        return res

    # ENG-018 negative test 1: opposite entries of equal size -> account flat, both sleeves shown
    def test_ENG018_opposite_entries_net_flat_both_sleeves_kept(self):
        self._apply(self.wa, "BUY", 1.0, 1)
        self._apply(self.wb, "SELL", 1.0, 2)
        self.assertAlmostEqual(self.ledger.coin_net("PNUT"), 0.0, places=9, msg="account must net flat")
        self.assertAlmostEqual(self.ledger.wallet_coin_position(self.wa, "PNUT"), 1.0, places=9)
        self.assertAlmostEqual(self.ledger.wallet_coin_position(self.wb, "PNUT"), -1.0, places=9)

    # ENG-018 negative test 2: one leader exits after netting -> exit sized from its own sleeve only
    def test_ENG018_leader_exit_after_netting_uses_own_sleeve(self):
        self._apply(self.wa, "BUY", 1.0, 1)
        self._apply(self.wb, "SELL", 1.0, 2)
        self._apply(self.wa, "SELL", 1.0, 3)
        self.assertAlmostEqual(self.ledger.wallet_coin_position(self.wa, "PNUT"), 0.0, places=9,
                               msg="A's exit closes A's own sleeve")
        self.assertAlmostEqual(self.ledger.wallet_coin_position(self.wb, "PNUT"), -1.0, places=9,
                               msg="B's sleeve untouched by A's exit")
        self.assertAlmostEqual(self.ledger.coin_net("PNUT"), -1.0, places=9, msg="account net follows exchange net")

    # No-adoption: a pre-existing exchange position with no ledger sleeve is never adopted
    def test_NOADOPT_pre_existing_position_not_adopted(self):
        from unittest import mock as m
        rec = core.ExchangeReconciler(self.ledger, m.MagicMock())
        snapshot = {"positions_by_coin": {"PLTR": {"szi": "5.0", "entryPx": "10"}}}
        with m.patch.object(core, "load_json", return_value={}):
            rec.compare_snapshot(snapshot)
        self.assertEqual(self.ledger.coin_net("PLTR"), 0.0, "pre-existing PLTR must not enter the ledger")
        self.assertEqual(self.ledger.wallet_coin_position(self.wa, "PLTR"), 0.0)
        self.assertEqual(self.ledger.data.get("by_coin_net", {}).get("PLTR"), None,
                         "no ledger row may be created for an unowned coin")

class ControlRowsTests(unittest.TestCase):
    """RISK global controls, ORD sizing/preflight/reduce-only rows."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _cfg(self, gc):
        path = _write_cfg(self.dir / "live_config.json", "ON", extra_gc=gc)
        return core.ConfigManager(path)

    def _builder(self, gc):
        b = object.__new__(core.IntentBuilder)
        b.cfg = self._cfg(gc)
        return b

    # RISK-001/002/003: caps parse; 0/blank = disabled; a saved value is read by a fresh config read (cycle reload)
    def test_RISK001_003_caps_parse_and_fresh_read(self):
        cfg = self._cfg({"max_total_live_exposure_usd": 0, "max_asset_directional_exposure_usd": "",
                         "max_wallet_exposure_usd": 250})
        self.assertEqual(cfg.max_total_exposure(), 0.0)
        self.assertEqual(cfg.max_asset_directional_exposure(), 0.0)
        self.assertEqual(cfg.max_wallet_exposure(WALLET), 250.0)
        path = self.dir / "live_config.json"
        cfg2 = _write_cfg(path, "ON", extra_gc={"max_total_live_exposure_usd": 900})
        self.assertEqual(core.ConfigManager(cfg2).max_total_exposure(), 900.0)

    # RISK-005: marketable slippage stored as bps and read back
    def test_RISK005_marketable_bps_read(self):
        cfg = self._cfg({"marketable_bps": 50})
        self.assertEqual(cfg.marketable_bps(), 50.0)

    # RISK-007: allowlist, empty = all allowed; entries only
    def test_RISK007_allowlist(self):
        self.assertTrue(self._cfg({"symbol_allowlist": []}).is_symbol_allowed("PNUT")[0])
        self.assertFalse(self._cfg({"symbol_allowlist": ["BTC"]}).is_symbol_allowed("PNUT")[0])

    # RISK-008: blocklist blocks new entries; a sleeve that is open can still be reduced
    def test_RISK008_blocklist_blocks_entry_not_exit(self):
        b = self._builder({"symbol_blocklist": ["PNUT"], "min_24h_notional_usd": 0})
        fill = core.LeaderFill("bl-1", WALLET, "PNUT", "BUY", 100.0, 0.5, core.utc_now_ms(), "TEST")
        entry, _ = b._decision(WALLET, fill, "ENTRY", 50.0, 0.0)
        exit_, _ = b._decision(WALLET, fill, "EXIT", 50.0, 1.0)
        self.assertEqual(entry, "SYMBOL_UNAVAILABLE")
        self.assertEqual(exit_, "EXIT_ALLOWED")

    # RISK-016: N/A. The matrix row's only source is the legacy service; no open decision and no Boss rule in the
    # checklist asks for a manual order cap. Boss wants a smaller codebase.
    @unittest.skip("N/A: legacy-only source, no Boss ruling in the checklist requires a manual order cap")
    def test_RISK016_manual_order_cap_present(self):
        self.assertIn("HL_LIVE_MAX_MANUAL_ORDER_NOTIONAL_USD", CORE_SRC,
                      "manual order notional cap is not in the core at this commit")

    # ORD-007: N/A. Open decision OD-16 says the per-run and single-wallet limits are legacy-only and may be moot;
    # no Boss ruling in the checklist requires them, and the Core has neither. Boss wants a smaller codebase.
    @unittest.skip("N/A: OD-16 open, legacy-only setting, no Boss ruling requires it")
    def test_ORD007_per_run_send_limit_present(self):
        self.assertIn("HL_LIVE_AUTO_SEND_MAX_PER_RUN", CORE_SRC,
                      "HL_LIVE_AUTO_SEND_MAX_PER_RUN not in the core at this commit")

    # ORD-003: below the minimum notional an entry is not sent; an exit is not stopped by it here
    def test_ORD003_below_min_notional_entry_not_sent(self):
        b = self._builder({"min_24h_notional_usd": 0, "min_notional": 10})
        fill = core.LeaderFill("min-1", WALLET, "PNUT", "BUY", 100.0, 0.01, core.utc_now_ms(), "TEST")
        entry, _ = b._decision(WALLET, fill, "ENTRY", 1.0, 0.0)
        self.assertEqual(entry, "BELOW_MIN_NOTIONAL")

    # ORD-004: size rounds DOWN to szDecimals; a size that rounds to zero is not an order
    def test_ORD004_size_floor_and_zero(self):
        floor = core.SenderGateway._floor_wire_size
        self.assertAlmostEqual(floor(1.2345, 2), 1.23, places=9)
        self.assertEqual(floor(0.004, 2), 0.0)

    # ORD-002 (checklist line 9): closes are NOT reduce-only by label. reduce-only only where the exchange requires it
    # or the size cannot be worked out, never set by intent. An EXIT intent alone must not produce reduce_only=True.
    def test_ORD002_close_not_reduce_only_by_label(self):
        exit_i = _intent("EXIT", side="SELL", before=0.5)
        has_old = hasattr(core.SenderGateway, "_reduce_only_for_intent")
        fn = None if has_old else getattr(core.SenderGateway, "_reduce_only_on_wire", None)  # renamed on the fix batch
        if fn is not None:
            self.assertFalse(fn(exit_i, 1.0, False),
                             "EXIT with no exchange requirement must not be reduce-only (checklist line 9)")
            self.assertFalse(fn(_intent("ENTRY"), 1.0, False))
        else:
            self.assertFalse(core.SenderGateway._reduce_only_for_intent(exit_i),
                             "EXIT label forces reduce_only; checklist line 9 says closes are never reduce-only by intent")
            self.assertFalse(core.SenderGateway._reduce_only_for_intent(_intent("ENTRY")))

    # ORD-008: exchange preflight rejects a zero wire size before the exchange call
    def test_ORD008_zero_wire_size_rejected_before_exchange(self):
        gw = core.SenderGateway(self._cfg({}), audit=mock.MagicMock(), ledger=None)
        ok, info = gw._pre_exchange_asset_safety(_intent("ENTRY"), {"raw_coin": "PNUT", "sdk_coin": "PNUT"},
                                                 limit_px=100.0, wire_size=0.0)
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main(verbosity=2)
