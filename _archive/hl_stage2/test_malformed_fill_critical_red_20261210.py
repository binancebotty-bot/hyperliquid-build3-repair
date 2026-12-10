"""Review finding (12-10, CRITICAL): a leader fill that fails to parse was dropped silently (parse_fill returned None) and the
poll cursor could move past it. A malformed fill must raise a CRITICAL alert and force integrity RED. It must never be a
silent drop. A well-formed fill still parses and raises nothing."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="malformed_fill_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(_TMP), "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LIVE_CONFIG_FILE": str(_TMP / "live_config.json"), "HL_LIVE_WS_ENABLED": "0",
})
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _test_isolation  # noqa: F401,E402
import HL_Live_Copy_Service_Core as c  # noqa: E402

W = "0x" + "a" * 40


def good_raw(**over):
    raw = {"user": W, "coin": "BTC", "side": "B", "px": "100.0", "sz": "1.5", "time": c.utc_now_ms(), "hash": "0xabc", "tid": 7}
    raw.update(over)
    return raw


class MalformedFillIsLoud(unittest.TestCase):
    def setUp(self):
        c._MALFORMED_LEADER_FILLS.clear()
        if os.path.exists(c.MALFORMED_LEADER_FILLS_FILE):
            os.remove(c.MALFORMED_LEADER_FILLS_FILE)
        if os.path.exists(c.MALFORMED_LEADER_FILLS_ACK_FILE):
            os.remove(c.MALFORMED_LEADER_FILLS_ACK_FILE)

    def test_blank_coin_raises_critical_and_is_recorded(self):
        fill = c.LeaderFillIngestor.parse_fill(W, good_raw(coin=""), "POLL")
        self.assertIsNone(fill)
        self.assertEqual(len(c._MALFORMED_LEADER_FILLS), 1, "blank-coin fill was dropped without a CRITICAL record")

    def test_zero_size_raises_critical(self):
        self.assertIsNone(c.LeaderFillIngestor.parse_fill(W, good_raw(sz="0"), "POLL"))
        self.assertEqual(len(c._MALFORMED_LEADER_FILLS), 1)

    def test_malformed_fill_survives_restart_and_integrity_stays_red(self):
        # Coordinator review (12-10, HIGH): the record must be durable. A restart (memory cleared, new process) must still be RED.
        cases = [("blank coin", good_raw(coin=""), W),
                 ("zero size", good_raw(sz="0"), W),
                 ("invalid wallet", {k: v for k, v in good_raw().items() if k not in ("user", "wallet")}, "0xnotawallet")]
        for name, raw, wallet in cases:
            with self.subTest(case=name):
                c.LeaderFillIngestor.parse_fill(wallet, raw, "POLL")
                c._MALFORMED_LEADER_FILLS.clear()   # restart: this process forgets everything it held in memory
                st = c.build_live_integrity_status()
                self.assertEqual(st.get("status"), "RED", f"{name}: integrity not RED after restart: {st.get('status')}")
                self.assertTrue(any("MALFORMED_LEADER_FILL" in r for r in st.get("reasons", [])), name)
                self.assertTrue(os.path.exists(c.MALFORMED_LEADER_FILLS_FILE), f"{name}: no durable record written")
                os.remove(c.MALFORMED_LEADER_FILLS_FILE)
                c._MALFORMED_LEADER_FILLS.clear()

    def test_operator_ack_clears_red_on_a_live_engine_and_after_restart(self):
        # Coordinator (12-10): a malformed-fill RED needs an operator path. Ack works while the engine runs (memory still holds the key),
        # clears the malformed reason at once, stays cleared after a restart, writes its own resolved row, and never blocks sends.
        # Checks are on the malformed reason only: this test world is RED for unrelated audit-proof reasons.
        def malformed_reasons():
            return [r for r in c.build_live_integrity_status().get("reasons", []) if "MALFORMED_LEADER_FILL" in r]
        raw = good_raw(coin="")  # one stored fill: a poll re-read returns the same content (same time), so the same key
        c.LeaderFillIngestor.parse_fill(W, raw, "POLL")
        self.assertTrue(malformed_reasons(), "no malformed reason before the ack")
        key = sorted(c._malformed_leader_fill_keys())[0]
        self.assertTrue(c.ack_malformed_leader_fill(key, operator="test"), "ack refused a recorded key")
        self.assertEqual(malformed_reasons(), [], "acknowledged fill still raised on a live engine")
        c._MALFORMED_LEADER_FILLS.clear()      # restart
        self.assertEqual(malformed_reasons(), [], "acknowledged fill came back after restart")
        c.LeaderFillIngestor.parse_fill(W, raw, "POLL")   # the poll window re-reads the same fill
        self.assertEqual(malformed_reasons(), [], "an acknowledged fill was re-raised by the poll window")
        self.assertFalse(c.ack_malformed_leader_fill("not-a-recorded-key", operator="test"), "ack accepted an unknown key")

    def test_ack_script_acknowledges_in_a_fresh_process_and_integrity_clears(self):
        import subprocess
        raw = good_raw(coin="")
        c.LeaderFillIngestor.parse_fill(W, raw, "POLL")
        key = sorted(c._malformed_leader_fill_keys())[0]
        script = os.path.join(os.path.dirname(os.path.abspath(c.__file__)), "tools", "ack_malformed_fill.py")
        env = dict(os.environ)
        listed = subprocess.run([sys.executable, script, "--list"], env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn(key, listed.stdout)
        done = subprocess.run([sys.executable, script, key, "--operator", "test"], env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        refused = subprocess.run([sys.executable, script, "not-a-key"], env=env, capture_output=True, text=True, timeout=120)
        self.assertNotEqual(refused.returncode, 0, "the script accepted an unknown key")
        c._MALFORMED_LEADER_FILLS.clear()   # a fresh process holds nothing in memory
        self.assertFalse([r for r in c.build_live_integrity_status().get("reasons", []) if "MALFORMED_LEADER_FILL" in r],
                         "integrity still raises the acknowledged fill")

    def test_invalid_wallet_fill_is_recorded_not_dropped(self):
        # F1 (coordinator review 12-10): an invalid wallet used to return None before any record, so the fill vanished silently.
        raw = good_raw()
        raw.pop("user", None)
        self.assertIsNone(c.LeaderFillIngestor.parse_fill("0xnotawallet", raw, "POLL"))
        self.assertEqual(len(c._MALFORMED_LEADER_FILLS), 1, "invalid-wallet fill was dropped without a CRITICAL record")

    def test_malformed_fill_forces_integrity_red(self):
        c.LeaderFillIngestor.parse_fill(W, good_raw(coin=""), "POLL")
        st = c.build_live_integrity_status()
        self.assertEqual(st.get("status"), "RED", st)
        self.assertTrue(any("MALFORMED" in str(r) for r in st.get("reasons", [])), st.get("reasons"))

    def test_well_formed_fill_parses_and_raises_nothing(self):
        fill = c.LeaderFillIngestor.parse_fill(W, good_raw(), "POLL")
        self.assertIsNotNone(fill)
        self.assertEqual(len(c._MALFORMED_LEADER_FILLS), 0)

    def test_same_malformed_fill_seen_twice_is_one_alert(self):
        raw = good_raw(coin="")
        c.LeaderFillIngestor.parse_fill(W, raw, "POLL")
        c.LeaderFillIngestor.parse_fill(W, raw, "POLL")  # the poll window is read again next cycle
        self.assertEqual(len(c._MALFORMED_LEADER_FILLS), 1)


if __name__ == "__main__":
    unittest.main()
