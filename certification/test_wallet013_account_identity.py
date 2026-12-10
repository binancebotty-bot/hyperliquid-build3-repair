"""Account-wallet identity must fail closed after harmless whitespace/case changes."""

import ast
import re
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional


APP_SOURCE = Path(__file__).resolve().parents[1] / "_archive" / "hl_stage2" / "HL_Copy_App_SSOT.py"


class Wallet013AccountIdentityTest(unittest.TestCase):
    def test_account_wallet_is_disabled_with_account_specific_reason(self):
        tree = ast.parse(APP_SOURCE.read_text(encoding="utf-8-sig"))
        normalizer_node = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "normalize_live_wallet_config"
        )
        namespace = {
            "USER_WALLET": "  0x" + "A" * 40 + " \n",
            "Any": Any,
            "Dict": Dict,
            "List": List,
            "Optional": Optional,
            "parse_bool": lambda value: str(value).strip().lower() in {"1", "true", "yes", "y", "on"},
        }
        exec(compile(ast.Module(body=[normalizer_node], type_ignores=[]), str(APP_SOURCE), "exec"), namespace)

        status = namespace["normalize_live_wallet_config"](
            "0x" + "a" * 40,
            {"mode": "LIVE", "enabled": True},
        )

        self.assertEqual(status["mode"], "OFF")
        self.assertFalse(status["enabled"])
        self.assertFalse(status["service_eligible"])
        self.assertEqual(status["service_eligibility_reason"], "ACCOUNT_WALLET")

    def test_sender_alias_is_not_an_editable_dashboard_identity(self):
        source = APP_SOURCE.read_text(encoding="utf-8-sig")
        self.assertIsNone(re.search(r"<input\b[^>]*\bname=[\"']sender_alias[\"']", source))
        row_payload = re.search(r"function rowPayload\(tr\)\{([^}]+)\}", source)
        self.assertIsNotNone(row_payload)
        self.assertNotIn("sender_alias", row_payload.group(1))

    def test_alias_gate_does_not_hold_an_owned_close_intent(self):
        source = APP_SOURCE.parents[0] / "HL_Live_Copy_Service_Core.py"
        tree = ast.parse(source.read_text(encoding="utf-8-sig"))
        node = next(
            (node for node in tree.body if isinstance(node, ast.FunctionDef)
             and node.name == "_wallet_admission_holds_intent"),
            None,
        )
        self.assertIsNotNone(node, "alias admission must be evaluated per built intent")
        namespace = {"POSITION_EPSILON": 1e-9, "abs": abs}
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), namespace)
        holds = namespace["_wallet_admission_holds_intent"]
        owned_close = type("IntentStub", (), {
            "reduce_only_intended": True,
            "wallet_position_before": 0.5,
        })()
        self.assertFalse(holds("SENDER_ALIAS_UNRESOLVED", owned_close))
        entry = type("IntentStub", (), {
            "reduce_only_intended": False,
            "wallet_position_before": 0.0,
        })()
        self.assertTrue(holds("SENDER_ALIAS_UNRESOLVED", entry))
        unowned_close = type("IntentStub", (), {
            "reduce_only_intended": True,
            "wallet_position_before": 0.0,
        })()
        self.assertTrue(holds("SENDER_ALIAS_UNRESOLVED", unowned_close))


if __name__ == "__main__":
    unittest.main()
