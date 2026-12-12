#!/usr/bin/env python3
"""C18: a 429 / rate-limit response never pauses LATER entries. Red-first.

Drives the engine's real slot reservation (SenderGateway._reserve_exchange_order_slot) after a real 429 note.
A later entry must get a slot at about 'now' (the normal min gap), not at the end of the 429 cooldown.
A FAIL here is a FINDING about the engine (no engine edits in this task).

Run (from _archive/hl_stage2):  HL_LIVE_ENV_FILE=/nonexistent python -u test_c18_429_no_pause.py
"""
from __future__ import annotations

import os
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

_test_env = {"HL_LIVE_ENV_FILE": "/nonexistent", "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet"}
_old_env = {key: os.environ.get(key) for key in _test_env}
for _key, _value in _test_env.items():
    if _key == "HL_LIVE_ENV_FILE":
        os.environ.setdefault(_key, _value)
    else:
        os.environ[_key] = _value
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import HL_Live_Copy_Service_Core as core  # noqa: E402
for _key, _value in _old_env.items():
    if _value is None:
        os.environ.pop(_key, None)
    else:
        os.environ[_key] = _value


class LaterEntryAfter429(unittest.TestCase):
    def test_later_entry_not_paused_by_429(self):
        gw = object.__new__(core.SenderGateway)
        gw._exchange_order_lock = threading.RLock()
        gw._last_exchange_order_ms = 0
        gw._exchange_rate_limit_cooldown_until_ms = 0
        gw._note_exchange_rate_limit("ClientError(429): Too Many Requests")
        now = core.utc_now_ms()
        slot = gw._reserve_exchange_order_slot()
        gap = int(os.getenv("HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS", "250"))
        self.assertLessEqual(
            slot - now, gap + 50,
            f"later entry pushed back {slot - now} ms by the 429 (cooldown {core.fnum(os.getenv('HL_LIVE_RATE_LIMIT_COOLDOWN_MS'), 8000)} ms)",
        )

    def test_rate_limit_recovery_waits_for_its_429_cooldown(self):
        gateway = object.__new__(core.SenderGateway)
        gateway._exchange_rate_limit_cooldown_until_ms = 9000
        gateway.audit = mock.Mock()
        gateway._pre_exchange_asset_safety = mock.Mock(return_value=(True, {}))
        gateway._format_limit_px = mock.Mock(return_value=10.0)
        gateway._fetch_all_mids = mock.Mock(return_value={"BTC": 10.0})  # pinned-base red seam
        gateway._fetch_all_mids_snapshot = mock.Mock(side_effect=lambda **_: (now[0], {"BTC": 10.0}))
        gateway._already_resting_block = mock.Mock(return_value=None)
        gateway._place_order = mock.Mock(return_value={})
        gateway._parse_hl_response = mock.Mock(return_value=(True, "ORDER_FILLED", "1", ""))
        fill = SimpleNamespace(timestamp_ms=1000, leader_wallet="wallet", leader_fill_id="fill", coin="BTC", price=10.0)
        intent = SimpleNamespace(
            notes="lifecycle=ENTRY", reason="ENTRY", wallet_position_before=0, copy_side="BUY", copy_size=1.0,
            fill=fill, intent_id="intent",
        )
        sleeps = []
        now = [1000]
        def advance(seconds):
            sleeps.append(seconds)
            now[0] += round(seconds * 1000)
        with mock.patch.dict(os.environ, {"HL_LIVE_ENTRY_ADD_RATE_LIMIT_RECOVERY_MAX_AGE_MS": "0"}):
            with mock.patch.object(core, "utc_now_ms", side_effect=lambda: now[0]):
                with mock.patch.object(core.time, "sleep", side_effect=advance):
                    result = gateway._entry_add_rate_limit_recovery(
                        mock.Mock(), "BTC", intent, 2, 1.0, 10.0, 10.0, "429", {}, {},
                    )
        self.assertIsNotNone(result)
        self.assertEqual(sleeps, [8.0], "only the retry waits out the active 429 cooldown")
        gateway._place_order.assert_called_once()


class RecoveryMidFreshness(unittest.TestCase):
    def run_recovery_case(self, *, age=6000, cooldown=0, refresh=None, lifecycle="ENTRY",
                          paced_delay=None, direct_close=False, cache_ttl=2.0, mid_max_age=5.0,
                          mode_after_wait="ON", postwire_429=False):
        gw = object.__new__(core.SenderGateway)
        now = [20_000]
        gw._exchange_rate_limit_cooldown_until_ms = now[0] + cooldown if cooldown else 0
        gw._mids_snapshot = (now[0] - age, {"BTC": 11.0})
        # Keep pinned-base support for running these exact regressions red before changing Core.
        gw._mids_fetched_ms, gw._mids_cache = gw._mids_snapshot
        gw.audit = mock.Mock()
        gw._pre_exchange_asset_safety = mock.Mock(return_value=(True, {}))
        gw._format_limit_px = mock.Mock(return_value=10.0)
        gw._already_resting_block = mock.Mock(return_value=None)
        if paced_delay is None:
            gw._place_order = mock.Mock(return_value={})
        if paced_delay is None:
            gw._parse_hl_response = mock.Mock(return_value=(True, "ORDER_FILLED", "1", ""))
        modes = ["ON"]
        gw.cfg = SimpleNamespace(send_mode_now=lambda: modes[0])
        gw.ledger = None
        gw._flag_entry_filled_after_reduce = mock.Mock()
        gw._append_latency_warning_if_needed = mock.Mock()
        gw._note_sender_key_rejection = mock.Mock()
        gw.classify_latency = mock.Mock(return_value=("INFO", ""))
        def reserve(paced):
            now[0] += paced_delay or 0
            modes[0] = mode_after_wait
        gw._reserve_exchange_order_slot = mock.Mock(side_effect=reserve)
        exchange = SimpleNamespace(order=mock.Mock(return_value={
            "status": "ok", "response": {"data": {"statuses": [{"filled": {"oid": "1"}}]}}
        }))
        if postwire_429:
            exchange.order.side_effect = RuntimeError("ClientError(429): Too Many Requests [synthetic post-wire]")
        gw.fixture_order = exchange.order
        fill = SimpleNamespace(timestamp_ms=10_000, leader_wallet="wallet", leader_fill_id="fill", coin="BTC", price=10.0)
        intent = SimpleNamespace(notes=f"lifecycle={lifecycle}", reason=lifecycle, wallet_position_before=0,
                                 copy_side="BUY", copy_size=1.0, fill=fill, intent_id="intent",
                                 reduce_only_intended=direct_close, sleeve_id="sleeve", position_id="pos",
                                 coin_net_before=0, copy_notional=10.0)
        timing = {}
        gw.fixture_timing = timing
        observations = []
        if postwire_429:
            # Exercise the real parent caller, not a direct recovery invocation.
            gw.cfg.marketable_bps = lambda: 0.0
            gw.cfg.max_close_adverse_diff_pct = gw.cfg.min_notional = gw.cfg.max_order_notional = lambda: 0.0
            gw.cfg.global_controls = {}
            gw._resolve_coin = mock.Mock(return_value={
                "ok": True, "sdk_coin": "BTC", "sz_decimals": 4, "price_max_decimals": 2,
                "perp_dexs": None, "sdk_order_compatible": True, "min_order_value_usd": 0.0, "min_size": 0.0,
            })
            gw._symbol_reject_circuit_active = mock.Mock(return_value=False)
            gw._floor_wire_size = mock.Mock(side_effect=lambda size, _dec: size)
            gw._merge_pending_close = mock.Mock(side_effect=lambda _i, size, *_a: (size, 0.0))
            gw._exit_min_notional_uplift = mock.Mock(side_effect=lambda _i, size, *_a: size)
            gw._get_exchange_client = mock.Mock(return_value=exchange)
            gw._exchange_client_has_symbol = mock.Mock(return_value=True)
            gw._validate_final_wire_order = mock.Mock(return_value=(True, {}))
            gw._ensure_margin_mode = mock.Mock(return_value=None)
            gw._pending_close_settle_sent = mock.Mock()
            gw._entry_add_rate_limit_recovery = mock.Mock(wraps=gw._entry_add_rate_limit_recovery)

        def fake_sleep(seconds):
            observations.append("sleep")
            now[0] += round(seconds * 1000)

        def fake_post(*args, **kwargs):
            observations.append("fetch")
            if refresh is None:
                raise TimeoutError("synthetic failed refresh")
            return mock.Mock(json=mock.Mock(return_value={"BTC": refresh}))

        env = {"HL_LIVE_ENTRY_ADD_RATE_LIMIT_RECOVERY_ENABLED": "1",
               "HL_LIVE_ENTRY_ADD_RATE_LIMIT_RECOVERY_MAX_AGE_MS": "0",
               "HL_LIVE_MIDS_CACHE_TTL_SEC": str(cache_ttl), "HL_LIVE_MIDS_MAX_AGE_SEC": str(mid_max_age)}
        with mock.patch.dict(os.environ, env), mock.patch.object(core, "utc_now_ms", side_effect=lambda: now[0]), \
                mock.patch.object(core.time, "sleep", side_effect=fake_sleep), \
                mock.patch.object(core, "requests", SimpleNamespace(post=fake_post)), \
                mock.patch.object(core, "_sdk_cloid", side_effect=lambda value: value), \
                mock.patch.object(core, "_exchange_accepts_cloid", return_value=True):
            if postwire_429:
                with mock.patch.dict(os.environ, {
                        "HL_LIVE_HL_PRIVATE_KEY": "synthetic-placeholder-not-a-key",
                        "HL_LIVE_MISSED_ENTRY_RULE": "0"}), \
                        mock.patch.object(core, "follower_mid_snapshot", return_value=(10.0, (19999, 24999))), \
                        mock.patch.object(core, "HLAccount", object), mock.patch.object(core, "HLExchange", object), \
                        mock.patch.object(core, "log_error"):
                    result = gw._send_real(intent, timing)
            elif direct_close:
                result = gw._place_order(exchange, "BTC", False, 1.0, 10.0, "Ioc", True,
                                         timing, "close_test_started_ms", cloid=core.generate_cloid(intent.intent_id),
                                         lifecycle="EXIT", intent=intent)
            else:
                result = gw._entry_add_rate_limit_recovery(
                    exchange, "BTC", intent, 2, 1.0, 10.0, 10.0, "429", timing, {},
                )
        return gw, result, observations

    def assert_no_accurate_mid(self, gw, result):
        self.assertIsNone(result)
        gw._place_order.assert_not_called()
        row = gw.audit.append_reconciliation.call_args
        self.assertEqual(row.args, ("ENTRY_ADD_RATE_LIMIT_RECOVERY", "NO_ACCURATE_MID_NO_SEND"))
        self.assertFalse(row.kwargs["engine_can_send"])

    def test_positive_stale_cache_after_failed_refresh_does_not_send(self):
        for lifecycle in ("ENTRY", "ADD"):
            with self.subTest(lifecycle=lifecycle):
                gw, result, observations = self.run_recovery_case(age=5001, lifecycle=lifecycle)
                self.assertEqual(observations, ["fetch"])
                self.assert_no_accurate_mid(gw, result)

    def test_cooldown_cannot_make_the_pre_wait_mid_stale_and_still_send(self):
        gw, result, observations = self.run_recovery_case(age=100, cooldown=8000)
        self.assertEqual(observations, ["sleep", "fetch"])
        self.assert_no_accurate_mid(gw, result)

    def test_fresh_mid_obtained_after_cooldown_allows_one_retry(self):
        gw, result, observations = self.run_recovery_case(age=100, cooldown=8000, refresh=9.0)
        self.assertEqual(observations, ["sleep", "fetch"])
        self.assertTrue(result[0])
        gw._place_order.assert_called_once()
        self.assertEqual(gw._place_order.call_args.args[5], "Ioc")

    def test_last_good_mid_exactly_five_seconds_old_remains_usable(self):
        gw, result, observations = self.run_recovery_case(age=5000, cache_ttl=5.0)
        self.assertEqual(observations, [])
        self.assertTrue(result[0])
        gw._place_order.assert_called_once()
        self.assertEqual(gw._place_order.call_args.args[5], "Gtc")

    def test_last_good_within_accuracy_bound_survives_failed_ttl_refresh(self):
        gw, result, seen = self.run_recovery_case(age=4000, cache_ttl=2, mid_max_age=5)
        self.assertEqual(seen, ["fetch"])
        self.assertTrue(result[0])
        gw._place_order.assert_called_once()

    def test_exit_neither_reads_mid_nor_waits_in_entry_recovery(self):
        gw, result, observations = self.run_recovery_case(age=6000, cooldown=8000, lifecycle="EXIT")
        self.assertIsNone(result)
        self.assertEqual(observations, [])
        gw._place_order.assert_not_called()

    def test_real_order_pacer_allows_exact_five_second_boundary(self):
        gw, result, _ = self.run_recovery_case(age=4999, paced_delay=1, cache_ttl=5.0)
        self.assertTrue(result[0])
        gw.fixture_order.assert_called_once()
        gw._reserve_exchange_order_slot.assert_called_once_with(paced=True)

    def assert_recovery_attempt(self, gw, terminal_status):
        rows = [call.args[0] for call in gw.audit.append_send_attempt.call_args_list]
        self.assertEqual([row["status"] for row in rows], ["pending_send", terminal_status])
        cloid = core.generate_cloid("intent:add-recovery:1.0:10.0:Ioc")
        attempt_id = core.stable_hash(["attempt", "intent", cloid])
        for row in rows:
            self.assertEqual(row["intent_id"], "intent")
            self.assertEqual(row["leader_fill_id"], "fill")
            self.assertEqual(row["attempt_id"], attempt_id)
            self.assertEqual(row["cloid"], cloid)
            self.assertEqual(row["side"], "BUY")
            self.assertEqual(row["limit_price"], 10.0)
            self.assertEqual(row["copy_size"], 1.0)
        self.assertEqual(rows[0]["order_type"], "PHYSICAL_IOC")
        self.assertEqual(rows[0]["exchange_order_id"], "")
        self.assertEqual(rows[0]["exchange_call_started_ms"], "")
        return rows[-1], cloid

    def test_accepted_recovery_mid_allows_one_retry_after_5001ms_pacing(self):
        gw, result, seen = self.run_recovery_case(age=6000, refresh=9.0, paced_delay=5001)
        self.assertEqual(seen, ["fetch"])
        self.assertTrue(result[0])
        self.assertEqual(result[1], "ORDER_FILLED")
        self.assertEqual(str(result[2]["oid"]), "1")
        gw._reserve_exchange_order_slot.assert_called_once_with(paced=True)
        terminal, cloid = self.assert_recovery_attempt(gw, "ORDER_FILLED")
        gw.fixture_order.assert_called_once_with("BTC", True, 1.0, 10.0,
                                                {"limit": {"tif": "Ioc"}}, reduce_only=False, cloid=cloid)
        self.assertEqual(str(terminal["exchange_order_id"]), "1")
        self.assertEqual(terminal["created_at_ms"], 25001)
        self.assertEqual(terminal["exchange_call_started_ms"], 25001)
        self.assertEqual(terminal["exchange_call_finished_ms"], 25001)
        self.assertTrue(gw.fixture_timing["_terminal_row_written"])

    def test_recovery_clock_rollback_still_refuses_before_wire(self):
        gw, result, seen = self.run_recovery_case(age=6000, refresh=9.0, paced_delay=-1)
        self.assertEqual(seen, ["fetch"])
        self.assertIsNone(result)
        gw._reserve_exchange_order_slot.assert_called_once_with(paced=True)
        gw.fixture_order.assert_not_called()
        self.assertFalse(gw.fixture_timing["_physical_order_called"])
        terminal, _ = self.assert_recovery_attempt(gw, "SEND_NOT_ATTEMPTED_STALE_RECOVERY_MID")
        self.assertEqual(terminal["exchange_order_id"], "")
        self.assertEqual(terminal["exchange_call_started_ms"], "")
        self.assertEqual(terminal["exchange_call_finished_ms"], "")
        self.assertIn("fetched_ms=20000; wire_ms=19999; valid_through_ms=25000", terminal["error"])
        row = gw.audit.append_reconciliation.call_args
        self.assertEqual(row.args, ("ENTRY_ADD_RATE_LIMIT_RECOVERY", "NO_ACCURATE_MID_NO_SEND"))
        self.assertFalse(row.kwargs["engine_can_send"])

    def test_postwire_429_never_enters_recovery_or_sends_again(self):
        gw, result, seen = self.run_recovery_case(age=0, paced_delay=0, postwire_429=True)
        self.assertFalse(result[0])
        self.assertEqual(result[1], "EXCHANGE_ERROR")
        self.assertEqual(result[2]["reject_category"], "RATE_LIMIT_OR_TIMEOUT")
        marker = "ClientError(429): Too Many Requests [synthetic post-wire]"
        self.assertIn(marker, result[2]["error"])
        self.assertTrue(result[2]["exchange_called"])
        self.assertTrue(result[2]["timing"]["_physical_order_called"])
        self.assertNotIn("exchange_call_finished_ms", result[2]["timing"])
        self.assertEqual(seen, [])
        gw._entry_add_rate_limit_recovery.assert_not_called()
        gw._reserve_exchange_order_slot.assert_called_once_with(paced=True)
        cloid = core.generate_cloid("intent")
        gw.fixture_order.assert_called_once_with("BTC", True, 1.0, 10.0,
                                                {"limit": {"tif": "Ioc"}}, reduce_only=False, cloid=cloid)
        rows = [call.args[0] for call in gw.audit.append_send_attempt.call_args_list]
        self.assertEqual([row["status"] for row in rows], ["pending_send", "ORDER_UNKNOWN"])
        for row in rows:
            self.assertEqual(row["intent_id"], "intent")
            self.assertEqual(row["leader_fill_id"], "fill")
            self.assertEqual(row["attempt_id"], core.generate_attempt_id("intent"))
            self.assertEqual(row["cloid"], cloid)
            self.assertEqual(row["side"], "BUY")
            self.assertEqual(row["limit_price"], 10.0)
            self.assertEqual(row["copy_size"], 1.0)
            self.assertEqual(row["reduce_only_sent"], "False")
            self.assertEqual(row["exchange_order_id"], "")
            self.assertEqual(row["exchange_call_finished_ms"], "")
        self.assertEqual(rows[0]["order_type"], "REAL_IOC")
        self.assertIn("tif=Ioc", rows[0]["notes"])
        self.assertEqual(rows[0]["exchange_call_started_ms"], "")
        self.assertEqual(rows[-1]["exchange_call_started_ms"], 20000)
        self.assertIn(marker, rows[-1]["error"])

    def test_lower_mid_max_age_is_honored_even_at_higher_cache_ttl(self):
        gw, result, seen = self.run_recovery_case(age=2001, cache_ttl=10, mid_max_age=2)
        self.assertEqual(seen, ["fetch"])
        self.assert_no_accurate_mid(gw, result)

    def test_pre_cooldown_price_is_not_reused_when_refresh_fails(self):
        gw, result, seen = self.run_recovery_case(age=100, cooldown=1000, cache_ttl=5)
        self.assertEqual(seen, ["sleep", "fetch"])
        self.assert_no_accurate_mid(gw, result)

    def test_off_and_close_modes_changed_while_waiting_still_block_entry(self):
        for mode in ("OFF", "CLOSE"):
            with self.subTest(mode=mode):
                gw, result, _ = self.run_recovery_case(age=100, paced_delay=1, mode_after_wait=mode)
                self.assertIsNone(result)
                gw.fixture_order.assert_not_called()
                self.assertFalse(gw.fixture_timing["_physical_order_called"])

    def test_real_close_order_does_not_apply_entry_mid_deadline(self):
        gw, _, observations = self.run_recovery_case(age=6000, paced_delay=1, lifecycle="EXIT", direct_close=True)
        self.assertEqual(observations, [])
        gw.fixture_order.assert_called_once()
        gw._reserve_exchange_order_slot.assert_called_once_with(paced=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
