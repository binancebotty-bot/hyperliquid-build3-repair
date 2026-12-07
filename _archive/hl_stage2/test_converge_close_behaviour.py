"""Behavioural tests: build() sizes a converge (owned) close through the real IntentBuilder and ledger.

Rule: a converge close is sized by the leader's own sleeve and the fill size only. The exchange net is NOT a cap:
other leaders' sleeves net against it (LIT 5 Dec: A's short -20, B's long +5, net -15; A's full close is 20).
Run: python -m unittest test_converge_close_behaviour
"""
import tempfile
import unittest
from pathlib import Path

import HL_Live_Copy_Service_Core as core

WALLET_A = "0x" + "a" * 40
WALLET_B = "0x" + "b" * 40


class ConvergeCloseBehaviour(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        audit = tmp / "audit"
        overrides = {
            "BASE_DIR": tmp, "ENGINE_OUTPUT_DIR": tmp / "out", "AUDIT_DIR": audit, "APPEND_ONLY_DIR": audit / "append_only",
            "LIVE_CONFIG_FILE": audit / "live_config.json", "EXCHANGE_ACCOUNT_SNAPSHOT_FILE": audit / "exchange_account_snapshot.json",
            "MANUAL_WALLETS_FILE": tmp / "manual_wallets.txt", "WALLET_GATE_FILE": tmp / "wallet_gate.json",
            "UI_STATE_FILE": tmp / "ui_state.json", "RECONCILIATION_CSV": audit / "append_only" / "reconciliation.csv",
        }
        self._saved = {}
        for name, value in overrides.items():
            if hasattr(core, name):
                self._saved[name] = getattr(core, name)
                setattr(core, name, value)
        core.ensure_dirs()
        core.atomic_write_json(overrides["LIVE_CONFIG_FILE"], {
            "auto_send_enabled": True, "global_controls": {"min_notional": 1, "send_mode": "ON"},
            "wallets": {w: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 50}
                        for w in (WALLET_A, WALLET_B)}})
        self.audit = audit
        self.snapshot = overrides["EXCHANGE_ACCOUNT_SNAPSHOT_FILE"]
        self.ledger = core.ManualLedger(path=audit / "positions.json")

    def tearDown(self):
        for name, value in self._saved.items():
            setattr(core, name, value)
        self._tmp.cleanup()

    def _open(self, wallet, coin, side, size, name):
        """Seed a sleeve with the real ledger apply path (the opener itself is blocked without market metadata in tests)."""
        import dataclasses
        opener = core.LeaderFill(f"open-{name}", wallet, coin, side, 2.0, size, 6000, "TEST")
        intent = core.IntentBuilder(core.ConfigManager(), self.ledger).build(opener)
        sized = dataclasses.replace(intent, decision="ENTRY_ALLOWED", copy_side=side, copy_size=size,
                                    copy_notional=size * 2.0)
        self.ledger.apply_copy_fill(sized, {"side": side, "price": 2.0, "size": size, "copy_fill_id": f"cf-{name}"})

    def _set_exchange(self, positions):
        core.atomic_write_json(self.snapshot, {"positions_by_coin": {c: {"signed_size": v} for c, v in positions.items()}})

    def _converge_close(self, wallet, coin, side, size):
        fill = core.LeaderFill(f"converge:{wallet}:{coin}:1", wallet, coin, side, 2.0, size, 7000, "CONVERGE", 0,
                               {"converge_reason": "LEADER_FLAT"})
        return core.IntentBuilder(core.ConfigManager(), self.ledger).build(fill).copy_size

    def test_netted_leader_full_close_sends_its_own_sleeve_not_the_net(self):
        # 5 Dec LIT: A short 20 (sleeve -20), B long 5, exchange net -15. A's full close is 20; capping at the net would
        # leave A with a real -5 unclosed. This test stops anyone re-adding an exchange-net cap.
        self._open(WALLET_A, "LIT", "SELL", 20.0, "a20")
        self._open(WALLET_B, "LIT", "BUY", 5.0, "b5long")
        self._set_exchange({"LIT": -15.0})
        self.assertAlmostEqual(self._converge_close(WALLET_A, "LIT", "BUY", 20.0), 20.0)

    def test_sleeve_equal_to_exchange_closes_full(self):
        self._open(WALLET_A, "LIT", "SELL", 15.0, "a15")
        self._set_exchange({"LIT": -15.0})
        self.assertAlmostEqual(self._converge_close(WALLET_A, "LIT", "BUY", 15.0), 15.0)

    def test_other_leaders_small_sleeve_caps_at_its_own_size(self):
        self._open(WALLET_B, "LIT", "SELL", 5.0, "b5")
        self._set_exchange({"LIT": -15.0})
        self.assertAlmostEqual(self._converge_close(WALLET_B, "LIT", "BUY", 20.0), 5.0)

    def test_unreadable_snapshot_does_not_change_the_close(self):
        self._open(WALLET_A, "LIT", "SELL", 20.0, "a20u")
        if self.snapshot.exists():
            self.snapshot.unlink()
        self.assertAlmostEqual(self._converge_close(WALLET_A, "LIT", "BUY", 20.0), 20.0)

    def test_converge_close_then_not_sent_yields_exactly_one_send_terminal_row(self):
        # end to end on the sender's fallback: a close blocked before send must leave one SEND_TERMINAL row for its fill
        import csv
        import dataclasses
        from types import SimpleNamespace
        self._open(WALLET_A, "LIT", "SELL", 20.0, "a20e2e")
        self._set_exchange({"LIT": -15.0})
        fill = core.LeaderFill("converge:e2e:LIT:1", WALLET_A, "LIT", "BUY", 2.0, 20.0, 7000, "CONVERGE", 0,
                               {"converge_reason": "LEADER_FLAT"})
        intent = core.IntentBuilder(core.ConfigManager(), self.ledger).build(fill)
        self.assertAlmostEqual(intent.copy_size, 20.0)
        blocked = dataclasses.replace(intent, decision="BLOCKED_OFF", reason="wallet OFF")
        owner = next(c for c in vars(core).values() if isinstance(c, type) and "_append_send_terminal" in vars(c))
        owner._append_send_terminal(SimpleNamespace(audit=core.AuditLogWriter()), fill, blocked, "INTENT_NOT_SEND_ALLOWED")
        with open(core.RECONCILIATION_CSV, encoding="utf-8", newline="") as fh:
            mine = [r for r in csv.DictReader(fh) if r.get("leader_fill_id") == fill.leader_fill_id]
        terminal = [r for r in mine if r.get("event") == "SEND_TERMINAL"]
        self.assertEqual(len(terminal), 1, f"want exactly one SEND_TERMINAL row, got {[r.get('event') for r in mine]}")


if __name__ == "__main__":
    unittest.main()
