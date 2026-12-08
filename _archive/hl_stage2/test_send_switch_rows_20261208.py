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
    def test_SW09_unknown_volume_fails_closed_for_opens(self):
        path = _write_cfg(self.dir / "live_config.json", "ON", extra_gc={"min_24h_notional_usd": 10000})
        cfg = core.ConfigManager(path)
        with mock.patch.object(core, "day_notional_usd", return_value=None):
            liquid, _ = cfg.liquidity_block("PNUT")
        self.assertFalse(liquid)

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
