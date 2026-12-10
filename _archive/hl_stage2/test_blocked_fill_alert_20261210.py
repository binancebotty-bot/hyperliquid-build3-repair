"""Boss/coordinator 10 Dec: every blocked leader ENTRY or ADD counts as a missed fill and raises a CRITICAL
ALERT row (banner and Telegram read the existing alert rows). One alert per fault, re-armed when it clears.
Run alone: python -m unittest -v test_blocked_fill_alert_20261210 (offline, testnet, fresh process)."""
import importlib
import unittest.mock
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
        # The alert is loud but is not a terminal decision: the missed-entry label rides in notes, so each fill keeps
        # exactly one terminal row (outage replay invariant).
        crit = [r for r in self.audit.rows if r[2].get("severity") == "CRITICAL" and "MISSED_ENTRY_" in str(r[2].get("notes", ""))]
        self.assertEqual(len(crit), 1, [r[2] for r in self.audit.rows])
        self.assertEqual(str(crit[0][2].get("terminal_state", "")), "")


if __name__ == "__main__":
    unittest.main()


class UnreadableCopyAndIntegrityTests(unittest.TestCase):
    """Red-first: an unreadable 24h notional that lets a copy through writes one CRITICAL ALERT row, and any
    CRITICAL alert row inside the window forces the integrity status RED (never GREEN)."""

    @classmethod
    def setUpClass(cls):
        cls.c = importlib.import_module("HL_Live_Copy_Service_Core")

    def setUp(self):
        self.c._BLOCKED_FILL_ALERTED.clear()
        self.c._UNREADABLE_COPY_ALERT_PENDING.clear()
        self.audit = FakeAudit()
        self.eng = SimpleNamespace(audit=self.audit)

    def test_unreadable_copy_through_registers_pending_alert(self):
        cfg = self.c.ConfigManager.__new__(self.c.ConfigManager)
        cfg.config = {"global_controls": {"min_24h_notional_usd": 10000}}
        with unittest.mock.patch.object(self.c, "day_notional_usd", return_value=None):
            ok, _ = cfg.liquidity_block("BTC")
        self.assertTrue(ok)
        self.assertIn("BTC", self.c._UNREADABLE_COPY_ALERT_PENDING)

    def test_sent_copy_of_unreadable_coin_writes_one_critical_row(self):
        self.c._UNREADABLE_COPY_ALERT_PENDING.add("BTC")
        self.c.LiveCopyCore._record_blocked_leader_fill(self.eng, _fill(), _intent("SENT", ""), "SENT")
        crit = [r for r in self.audit.rows if r[2].get("severity") == "CRITICAL" and "24H" in str(r[2].get("terminal_state", ""))]
        self.assertEqual(len(crit), 1, self.audit.rows)
        self.assertNotIn("BTC", self.c._UNREADABLE_COPY_ALERT_PENDING)

    def test_critical_row_inside_window_is_red_and_old_one_is_not(self):
        now = 10_000_000_000
        recent = {"severity": "CRITICAL", "created_at_ms": str(now - 60_000)}
        old = {"severity": "CRITICAL", "created_at_ms": str(now - 25 * 3600 * 1000)}
        info = {"severity": "", "created_at_ms": str(now - 60_000)}
        self.assertEqual(len(self.c.critical_alert_rows([recent, old, info], now, 24 * 3600 * 1000)), 1)

    def test_integrity_builder_forces_red_on_critical_alert_rows(self):
        src = open(self.c.__file__, encoding="utf-8").read()
        self.assertIn("critical_alert_rows(recon", src)
        self.assertIn('reasons.append(f"CRITICAL alert rows present', src)


class SymbolUnavailableIsNotAValidExclusionTests(unittest.TestCase):
    """Red-first: a leader fill not copied because the symbol could not be resolved or priced is never a valid
    exclusion. Deliberate blocks (symbol blocklist) and the configured liquidity floor stay valid exclusions."""

    @classmethod
    def setUpClass(cls):
        cls.c = importlib.import_module("HL_Live_Copy_Service_Core")

    def test_unresolved_coin_is_red_not_valid_exclusion(self):
        self.assertEqual(self.c.symbol_unavailable_classification("SYMBOL_CACHE_MISS for #648561"), "ACTIVE_RED")

    def test_unreadable_or_unpriced_coin_is_red(self):
        self.assertEqual(self.c.symbol_unavailable_classification(
            "24H_NOTIONAL_UNREADABLE for #648561; opens blocked"), "ACTIVE_RED")
        self.assertEqual(self.c.symbol_unavailable_classification("no fresh mid for XYZ"), "ACTIVE_RED")

    def test_deliberate_block_and_liquidity_floor_stay_valid(self):
        self.assertEqual(self.c.symbol_unavailable_classification("SYMBOL_BLOCKED"),
                         "VALID_EXCLUDED_SYMBOL_UNAVAILABLE")
        self.assertEqual(self.c.symbol_unavailable_classification(
            "ILLIQUID_BELOW_24H_NOTIONAL 500 < 10000 USD"), "VALID_EXCLUDED_SYMBOL_UNAVAILABLE")

    def test_builder_uses_the_helper(self):
        src = open(self.c.__file__, encoding="utf-8").read()
        self.assertIn("symbol_unavailable_classification(", src)
