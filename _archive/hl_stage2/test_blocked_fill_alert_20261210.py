"""Boss/coordinator 10 Dec: every blocked leader ENTRY or ADD counts as a missed fill and raises a CRITICAL
ALERT row (banner and Telegram read the existing alert rows). One alert per fault, re-armed when it clears.
Run alone: python -m unittest -v test_blocked_fill_alert_20261210 (offline, testnet, fresh process)."""
import importlib
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

_TMP = Path(tempfile.mkdtemp(prefix="blocked_fill_"))
os.environ.update(HL_LEADER_NETWORK="testnet", HL_FOLLOWER_NETWORK="testnet",
                  HL_LIVE_AUDIT_DIR=str(_TMP), HL_LIVE_ENV_FILE=str(_TMP / "absent.env"),
                  HL_LIVE_WS_ENABLED="0", HL_LIVE_SCOPE_SWEEP_THREAD="0",
                  HL_LIVE_PREWARM_SYMBOL_META="0", HL_LIVE_PREWARM_SDK_CLIENT="0")


class FakeAudit:
    def __init__(self):
        self.rows = []

    def append_reconciliation(self, event, status, **kwargs):
        self.rows.append((event, status, kwargs))

    def has_fill_row(self, *_a, **_k):
        return False


def _fill(coin="BTC"):
    return SimpleNamespace(coin=coin, side="BUY", leader_wallet="0x" + "a" * 40, leader_fill_id="f-1")


def _intent(decision, reason, lifecycle="ENTRY", iid="i-1"):
    return SimpleNamespace(decision=decision, reason=reason, intent_id=iid,
                           notes=f"lifecycle={lifecycle};blocked_before_sizing=true")


class BlockedFillAlertTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = importlib.import_module("HL_Live_Copy_Service_Core")

    def setUp(self):
        self.c._BLOCKED_FILL_ALERTED.clear()
        self.audit = FakeAudit()
        self.eng = SimpleNamespace(audit=self.audit)

    def _terminal(self, fill, intent):
        self.c.LiveCopyCore._record_blocked_leader_fill(self.eng, fill, intent, "INTENT_NOT_SEND_ALLOWED")

    def _critical_alerts(self):
        return [r for r in self.audit.rows if r[0] == "ALERT" and r[2].get("severity") == "CRITICAL"]

    def test_blocked_entry_for_risk_reason_raises_critical_alert(self):
        self._terminal(_fill(), _intent("SEND_BLOCKED_RISK", "max wallet exposure exceeded"))
        self.assertEqual(len(self._critical_alerts()), 1, self.audit.rows)

    def test_blocked_add_for_symbol_reason_raises_critical_alert(self):
        self._terminal(_fill("ETH"), _intent("SYMBOL_UNAVAILABLE", "SYMBOL_BLOCKED", lifecycle="ADD", iid="i-2"))
        self.assertEqual(len(self._critical_alerts()), 1, self.audit.rows)

    def test_same_fault_alerts_only_once(self):
        for _ in range(3):
            self._terminal(_fill(), _intent("SEND_BLOCKED_RISK", "max wallet exposure exceeded"))
        self.assertEqual(len(self._critical_alerts()), 1)

    def test_blocked_fill_is_counted_as_a_missed_entry(self):
        self._terminal(_fill(), _intent("SEND_BLOCKED_RISK", "max wallet exposure exceeded"))
        terminal_states = [str(r[2].get("terminal_state", "")) for r in self.audit.rows]
        self.assertTrue(any(t.startswith("MISSED_ENTRY") for t in terminal_states), terminal_states)


if __name__ == "__main__":
    unittest.main()
