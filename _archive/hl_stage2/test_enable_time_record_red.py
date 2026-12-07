"""Red tests for recording the time a wallet is enabled."""
import sys
import unittest
import ast
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Live_Copy_Service_Core as core  # noqa: E402


class EnableTimeRecord(unittest.TestCase):
    def test_flip_false_to_true_writes_enabled_at(self):
        result = core.apply_enable_flip({"enabled": False}, {"enabled": True}, 1234)
        self.assertEqual(result["enabled_at_ms"], 1234)

    def test_true_to_true_keeps_existing_enable_time(self):
        result = core.apply_enable_flip(
            {"enabled": True, "enabled_at_ms": 5678},
            {"enabled": True, "enabled_at_ms": 5678},
            1234,
        )
        self.assertEqual(result["enabled_at_ms"], 5678)

    def test_disable_preserves_time_and_reenable_records_new_flip(self):
        disabled = core.apply_enable_flip(
            {"enabled": True, "enabled_at_ms": 5678}, {"enabled": False}, 1234
        )
        self.assertEqual(disabled["enabled_at_ms"], 5678)
        reenabled = core.apply_enable_flip(disabled, {"enabled": True}, 9876)
        self.assertEqual(reenabled["enabled_at_ms"], 9876)

    def test_backfill_prefers_earliest_audit_or_fixed_run_start(self):
        result = core.backfill_enable_times(
            {"audit": {"enabled": True}, "no_audit": {"enabled": True}},
            {"audit": 4321},
            1796411280000,
        )
        self.assertEqual(result["audit"]["enabled_at_ms"], 4321)
        self.assertEqual(result["no_audit"]["enabled_at_ms"], 1796411280000)

    def test_backfill_keeps_existing_values(self):
        result = core.backfill_enable_times(
            {"wallet": {"enabled": True, "enabled_at_ms": 9876}}, {}, 1234
        )
        self.assertEqual(result["wallet"]["enabled_at_ms"], 9876)

    def test_backfill_matches_audit_wallet_keys_case_insensitively(self):
        result = core.backfill_enable_times(
            {"0xAbC": {"enabled": True}}, {"0xabc": 123}, 999
        )
        self.assertEqual(result["0xAbC"]["enabled_at_ms"], 123)

    def test_ssot_save_uses_core_flip_helper_without_local_copy(self):
        ssot_path = Path(__file__).with_name("HL_Copy_App_SSOT.py")
        tree = ast.parse(ssot_path.read_text(encoding="utf-8-sig"))
        local_helpers = [
            node for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "apply_enable_flip"
        ]
        save = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "_save_live_copy_config"
        )
        calls_core_helper = any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "apply_enable_flip"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "_LIVE_CORE"
            for node in ast.walk(save)
        )
        imports_core = any(
            isinstance(node, ast.Import)
            and any(alias.name == "HL_Live_Copy_Service_Core" and alias.asname == "_LIVE_CORE"
                    for alias in node.names)
            for node in tree.body
        )
        self.assertEqual(local_helpers, [])
        self.assertTrue(imports_core)
        self.assertTrue(calls_core_helper)


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.TestLoader().loadTestsFromTestCase(EnableTimeRecord)
    )
    sys.exit(0 if result.wasSuccessful() else 1)
