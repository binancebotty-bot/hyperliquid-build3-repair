"""Behavioural tests: build() sizes a converge (owned) close through the real IntentBuilder and ledger.

Rules: a close is capped by the exchange net only when that net is positively known and on the sleeve's side.
Netting (other leaders on the other side) or an unknown net keeps the sleeve cap. Closes are never sized to 0 here.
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

    def test_lit_sleeve_larger_than_exchange_caps_at_exchange_net(self):
        # 5 Dec incident: sleeve short 20, exchange short 15 -> a BUY 20 converge close sends 15, not 20
        self._open(WALLET_A, "LIT", "SELL", 20.0, "a20")
        self._set_exchange({"LIT": -15.0})
        self.assertAlmostEqual(self._converge_close(WALLET_A, "LIT", "BUY", 20.0), 15.0)

    def test_cap_below_sleeve_writes_visible_audit_row(self):
        self._open(WALLET_A, "LIT", "SELL", 20.0, "a20audit")
        self._set_exchange({"LIT": -15.0})
        self._converge_close(WALLET_A, "LIT", "BUY", 20.0)
        text = core.RECONCILIATION_CSV.read_text(encoding="utf-8") if core.RECONCILIATION_CSV.exists() else ""
        self.assertIn("CONVERGE_CLOSE_CAPPED", text)
        self.assertIn("LIT", text)

    def test_sleeve_equal_to_exchange_closes_full(self):
        self._open(WALLET_A, "LIT", "SELL", 15.0, "a15")
        self._set_exchange({"LIT": -15.0})
        self.assertAlmostEqual(self._converge_close(WALLET_A, "LIT", "BUY", 15.0), 15.0)

    def test_netted_account_owned_close_sends_sleeve_size(self):
        # A long 10 and B short 15 on the same coin: exchange net is short 5. A's SELL 10 is an owned close and must send 10.
        self._open(WALLET_A, "ETH", "BUY", 10.0, "a10")
        self._open(WALLET_B, "ETH", "SELL", 15.0, "b15")
        self._set_exchange({"ETH": -5.0})
        self.assertAlmostEqual(self._converge_close(WALLET_A, "ETH", "SELL", 10.0), 10.0)

    def test_unreadable_xyz_net_owned_close_still_sends(self):
        # XYZ read failed: the coin is absent from the snapshot. An owned close of the sleeve must still send, sleeve-capped.
        self._open(WALLET_A, "XYZ:GOLD", "BUY", 10.0, "x10")
        self._set_exchange({})
        self.assertAlmostEqual(self._converge_close(WALLET_A, "XYZ:GOLD", "SELL", 10.0), 10.0)

    def test_unreadable_snapshot_keeps_sleeve_cap(self):
        self._open(WALLET_A, "LIT", "SELL", 20.0, "a20u")
        if self.snapshot.exists():
            self.snapshot.unlink()
        self.assertAlmostEqual(self._converge_close(WALLET_A, "LIT", "BUY", 20.0), 20.0)

    def test_other_leaders_small_sleeve_caps_at_its_own_size(self):
        self._open(WALLET_B, "LIT", "SELL", 5.0, "b5")
        self._set_exchange({"LIT": -15.0})
        self.assertAlmostEqual(self._converge_close(WALLET_B, "LIT", "BUY", 20.0), 5.0)


    def test_capped_close_does_not_mark_fill_as_rowed(self):
        # the sender relies on a fill staying unrowed for its own terminal row: the cap audit must not mark it rowed
        marked = []
        original = core.AuditLogWriter._note_fill_row
        core.AuditLogWriter._note_fill_row = lambda self, fid, state="": marked.append(fid)
        try:
            self._open(WALLET_A, "LIT", "SELL", 20.0, "a20row")
            self._set_exchange({"LIT": -15.0})
            self._converge_close(WALLET_A, "LIT", "BUY", 20.0)
        finally:
            core.AuditLogWriter._note_fill_row = original
        self.assertEqual(marked, [], "the capped audit row must not mark the close fill as rowed")

    def test_audit_io_error_never_aborts_the_close(self):
        self._open(WALLET_A, "LIT", "SELL", 20.0, "a20io")
        self._set_exchange({"LIT": -15.0})
        logged = []
        original_append, original_log = core.append_csv, core.log_error

        def broken_append(*a, **k):
            raise OSError("disk full")

        core.append_csv = broken_append
        core.log_error = lambda context, exc: logged.append(context)
        try:
            size = self._converge_close(WALLET_A, "LIT", "BUY", 20.0)
        finally:
            core.append_csv, core.log_error = original_append, original_log
        self.assertAlmostEqual(size, 15.0)
        self.assertIn("converge_close_cap_audit", logged)


    def test_capped_close_then_not_sent_yields_exactly_one_send_terminal_row(self):
        # end to end on the sender's fallback: a capped close, then the intent is blocked before send, must leave one
        # SEND_TERMINAL row for that fill (the cap audit row must not hide it, and the terminal row must not be doubled).
        import csv
        import dataclasses
        from types import SimpleNamespace
        self._open(WALLET_A, "LIT", "SELL", 20.0, "a20e2e")
        self._set_exchange({"LIT": -15.0})
        fill = core.LeaderFill("converge:e2e:LIT:1", WALLET_A, "LIT", "BUY", 2.0, 20.0, 7000, "CONVERGE", 0,
                               {"converge_reason": "LEADER_FLAT"})
        intent = core.IntentBuilder(core.ConfigManager(), self.ledger).build(fill)
        self.assertAlmostEqual(intent.copy_size, 15.0)
        blocked = dataclasses.replace(intent, decision="BLOCKED_OFF", reason="wallet OFF")
        owner = next(c for c in vars(core).values() if isinstance(c, type) and "_append_send_terminal" in vars(c))
        audit = core.AuditLogWriter()
        owner._append_send_terminal(SimpleNamespace(audit=audit), fill, blocked, "INTENT_NOT_SEND_ALLOWED")
        with open(core.RECONCILIATION_CSV, encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        mine = [r for r in rows if r.get("leader_fill_id") == fill.leader_fill_id]
        terminal = [r for r in mine if r.get("event") == "SEND_TERMINAL"]
        self.assertEqual(len(terminal), 1, f"want exactly one SEND_TERMINAL row, got {[r.get('event') for r in mine]}")
        self.assertTrue(any(r.get("event") == "CONVERGE_CLOSE_CAPPED" for r in mine))


if __name__ == "__main__":
    unittest.main()
