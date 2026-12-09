"""Enabled-at cutover keeps outage fills reportable and silences only prior history."""
import sys
import tempfile
import threading
import types
import unittest
import json
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Live_Copy_Service_Core as core  # noqa: E402

WALLET = "0x" + "d" * 40


class PreEnableUsesEnabledAt(unittest.TestCase):
    def test_after_enable_before_engine_start_is_reported_not_history(self):
        engine_start = 2_000_000_000_000
        enabled_at = engine_start - 3 * 86_400_000
        fill = types.SimpleNamespace(leader_fill_id="outage-fill", leader_wallet=WALLET,
                                     timestamp_ms=engine_start - 2 * 86_400_000, coin="BTC", side="BUY", size=1.0, price=100.0,
                                     raw={"merged_fill_ids": []})
        state_dir = Path(tempfile.mkdtemp())
        state_file = state_dir / "state.json"
        state_file.write_text(json.dumps({"seed": {"cutoff_ms": {WALLET: enabled_at}}}), encoding="utf-8")
        store = core.DedupeStore({}, state_dir=state_dir)
        store.set_enable_times({WALLET: enabled_at})
        audit = types.SimpleNamespace(rows=[])
        audit.append_reconciliation = lambda *a, **k: audit.rows.append((a, k))
        fake = types.SimpleNamespace(dedupe=store, _idem_lock=threading.Lock(), _idem_accepted=set(), audit=audit,
                                     _fill_trace=lambda *a, **k: None)
        fake._rows_for_closed_late_siblings = lambda f, why: core.LiveCopyCore._rows_for_closed_late_siblings(fake, f, why)

        with patch.object(core, "CORE_RUNTIME_STATE_FILE", state_file):
            self.assertFalse(store.pre_enable(WALLET, fill.timestamp_ms))
            core.LiveCopyCore._record_late_closed(fake, fill, "closed during outage")
            self.assertEqual(len(audit.rows), 1)
            self.assertTrue(store.pre_enable(WALLET, enabled_at - 1))
            silent = types.SimpleNamespace(leader_fill_id="before-enabled", leader_wallet=WALLET,
                                           timestamp_ms=enabled_at - 1, raw={"merged_fill_ids": []})
            before = len(audit.rows)
            if not store.pre_enable(WALLET, silent.timestamp_ms):
                core.LiveCopyCore._record_late_closed(fake, silent, "closed during outage")
            self.assertEqual(len(audit.rows), before)
            fallback = core.DedupeStore({"live_start_ms": engine_start}, state_dir=Path(tempfile.mkdtemp()))
            self.assertTrue(fallback.pre_enable(WALLET, engine_start - 1))


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(PreEnableUsesEnabledAt)
    )
    print("RESULT::PRE_ENABLE_%s" % ("PASS" if result.wasSuccessful() else "FAIL"))
    sys.exit(0 if result.wasSuccessful() else 1)
