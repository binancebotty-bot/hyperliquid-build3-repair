"""Sender identity is the wallet address only; new wallets get an enable time; owned closes stay ungated.

Each check reads the archived app/core source so it runs without a server, a network or credentials.
"""

import ast
import json
import sys
import tempfile
import threading
from unittest import mock
from types import SimpleNamespace
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional


def _flip_open_note():
    """The held-entry loop reads LiveCopyCore._FLIP_OPEN_NOTE from its holder: stubs must carry it too."""
    _isolate()
    import HL_Live_Copy_Service_Core as _core
    return _core.LiveCopyCore._FLIP_OPEN_NOTE


ROOT = Path(__file__).resolve().parents[1]


def _isolate():
    """Test data and network isolation (temp config and fills, no requests) before any core import."""
    sys.path.insert(0, str(ROOT / "_archive" / "hl_stage2"))
    import _test_isolation  # noqa: F401
APP_SOURCE = ROOT / "_archive" / "hl_stage2" / "HL_Copy_App_SSOT.py"
CORE_SOURCE = ROOT / "_archive" / "hl_stage2" / "HL_Live_Copy_Service_Core.py"
WALLET_A = "0x" + "a" * 40
WALLET_B = "0x" + "b" * 40


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8-sig"))


def _function(tree: ast.Module, name: str) -> ast.FunctionDef:
    return next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)


def _endpoint(tree: ast.Module, name: str) -> ast.AsyncFunctionDef:
    return next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == name)


def _calls_in(node: ast.AST) -> List[str]:
    out = []
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            f = sub.func
            out.append(f.id if isinstance(f, ast.Name) else getattr(f, "attr", ""))
    return out


def _load(names: List[str], extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    tree = _tree(APP_SOURCE)
    body = [_function(tree, n) for n in names]
    ns: Dict[str, Any] = {"Any": Any, "Dict": Dict, "List": List, "Optional": Optional,
                          "USER_WALLET": "0x" + "c" * 40,
                          "parse_bool": lambda v: str(v).strip().lower() in {"1", "true", "yes", "y", "on"},
                          "fnum": lambda v, d=0: float(v) if v is not None else d,
                          "ENGINE_IGNORED_WALLET_KEYS": (), "_SENDER_ALIAS_MAX_LEN": 32}
    ns.update(extra or {})
    for n in names:  # helper constants the functions need are copied in by the caller via extra
        pass
    exec(compile(ast.Module(body=body, type_ignores=[]), str(APP_SOURCE), "exec"), ns)
    return ns


class SenderIdentityTest(unittest.TestCase):
    def test_alias_that_is_a_wallet_address_is_rejected(self):
        ns = _load(["_validate_sender_alias"])
        with self.assertRaisesRegex(ValueError, "SENDER_ALIAS_IS_IDENTITY"):
            ns["_validate_sender_alias"]("0x" + "d" * 40, {"wallets": {}}, WALLET_B)

    def test_alias_equal_to_a_tracked_wallet_address_is_rejected_in_any_case(self):
        ns = _load(["_validate_sender_alias"])
        config = {"wallets": {WALLET_A: {"mode": "LIVE"}}}
        with self.assertRaisesRegex(ValueError, "SENDER_ALIAS_IS_IDENTITY"):
            ns["_validate_sender_alias"](WALLET_A.upper().replace("0X", "0x"), config, WALLET_B)

    def test_plain_label_is_accepted_and_blank_means_no_alias(self):
        ns = _load(["_validate_sender_alias"])
        self.assertEqual(ns["_validate_sender_alias"]("desk-a", {"wallets": {}}, WALLET_B), "desk-a")
        self.assertEqual(ns["_validate_sender_alias"]("", {"wallets": {}}, WALLET_B), "")

    def test_invalid_label_shapes_fail_closed(self):
        ns = _load(["_validate_sender_alias"])
        for bad in ("desk a", "../x", "x" * 40, "desk/a"):
            with self.subTest(alias=bad), self.assertRaisesRegex(ValueError, "SENDER_ALIAS_INVALID"):
                ns["_validate_sender_alias"](bad, {"wallets": {}}, WALLET_B)

    def test_add_and_set_wallet_endpoints_validate_the_alias(self):
        tree = _tree(APP_SOURCE)
        for endpoint in ("add_live_config_wallet", "set_live_config_wallet"):
            with self.subTest(endpoint=endpoint):
                self.assertIn("_validate_sender_alias", _calls_in(_endpoint(tree, endpoint)))

    def test_alias_uniqueness_is_case_insensitive(self):
        ns = _load(["_enforce_sender_alias_uniqueness"])
        with self.assertRaisesRegex(ValueError, "DUPLICATE_SENDER_ALIAS"):
            ns["_enforce_sender_alias_uniqueness"]({"wallets": {
                WALLET_A: {"sender_alias": "Desk-A"}, WALLET_B: {"sender_alias": "desk-a"}}})


class NewWalletEligibilityTest(unittest.TestCase):
    def test_newly_added_eligible_wallet_gets_an_enable_time(self):
        ns = _load(["normalize_live_wallet_config", "_normalise_live_wallet_payload", "_eligible_now", "_stamp_enable_transition"])
        new = ns["_normalise_live_wallet_payload"]({"mode": "LIVE", "sender_alias": "desk-a"}, {})
        stamped = ns["_stamp_enable_transition"]({}, new, 1_700_000_000_000)
        self.assertEqual(stamped["enabled_at_ms"], 1_700_000_000_000)
        self.assertTrue(ns["normalize_live_wallet_config"](WALLET_B, stamped)["service_eligible"])

    def test_wallet_that_stays_eligible_keeps_its_original_enable_time(self):
        ns = _load(["normalize_live_wallet_config", "_normalise_live_wallet_payload", "_eligible_now", "_stamp_enable_transition"])
        old = {"mode": "LIVE", "enabled": True, "sender_alias": "desk-a", "enabled_at_ms": 5}
        new = ns["_normalise_live_wallet_payload"]({"mode": "LIVE", "sender_alias": "desk-a"}, old)
        self.assertEqual(ns["_stamp_enable_transition"](old, new, 999)["enabled_at_ms"], 5)

    def test_endpoints_stamp_the_enable_time_on_write(self):
        tree = _tree(APP_SOURCE)
        for endpoint in ("add_live_config_wallet", "set_live_config_wallet", "set_live_config_mode"):
            with self.subTest(endpoint=endpoint):
                self.assertIn("_stamp_enable_transition", _calls_in(_endpoint(tree, endpoint)))


class OwnedCloseRetentionTest(unittest.TestCase):
    def test_owned_close_is_written_as_an_intent_before_the_admission_gate(self):
        tree = _tree(CORE_SOURCE)
        proc = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                    and n.name == "_process_leader_fill_inner")
        calls = [(c.lineno, c) for c in ast.walk(proc) if isinstance(c, ast.Call)]
        append_lines = [ln for ln, c in calls if isinstance(c.func, ast.Attribute) and c.func.attr == "append_order_intent"]
        gate_lines = [ln for ln, c in calls if isinstance(c.func, ast.Name) and c.func.id == "_wallet_admission_holds_intent"]
        self.assertTrue(append_lines and gate_lines)
        self.assertLess(min(append_lines), min(gate_lines),
                        "an owned close must be durably recorded before any admission hold can apply")


if __name__ == "__main__":
    unittest.main()


CORE_HELD = ROOT / "_archive" / "hl_stage2" / "HL_Live_Copy_Service_Core.py"


def _core_method(name: str):
    _isolate()
    import HL_Live_Copy_Service_Core as core
    return getattr(core.LiveCopyCore, name)


class HeldEntryTest(unittest.TestCase):
    def test_intent_level_admission_hold_keeps_the_built_entry(self):
        tree = _tree(CORE_HELD)
        proc = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                    and n.name == "_process_leader_fill_inner")
        holds = [n for n in ast.walk(proc) if isinstance(n, ast.If)
                 and "_wallet_admission_holds_intent" in ast.unparse(n.test)]
        self.assertTrue(holds)
        branch_calls = [_calls_in(ast.Module(body=h.body, type_ignores=[])) for h in holds]
        self.assertTrue(all("_hold_built_entry" in c for c in branch_calls),
                        "a held flip entry must be kept for re-send, not left to a fill re-offer that dedupe drops")

    def test_held_entry_waits_while_the_alias_is_unresolved(self):
        retry = _core_method("_retry_held_entries")
        sent = []
        held_intent = SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), intent_id="i-1", notes="")
        engine = SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), 
            cfg=SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), wallet_admission=lambda _w: "SENDER_ALIAS_UNRESOLVED"),
            _deferred_lock=threading.Lock(),
            _held_entries={"i-1": (SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), leader_wallet=WALLET_B), held_intent, "SENDER_ALIAS_UNRESOLVED")},
            sender=SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), send_if_allowed=lambda i, r: (sent.append(i), (True, "SENT"))[1]),
            _append_send_terminal=lambda *_a: None,
        )
        retry(engine)
        self.assertEqual(sent, [])
        self.assertIn("i-1", engine._held_entries)

    def test_held_entry_is_sent_once_when_the_alias_resolves(self):
        retry = _core_method("_retry_held_entries")
        sent = []
        engine = SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), 
            cfg=SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), wallet_admission=lambda _w: ""),
            _deferred_lock=threading.Lock(),
            _held_entries={"i-1": (SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), leader_wallet=WALLET_B), SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), intent_id="i-1", notes=""), "x")},
            sender=SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), send_if_allowed=lambda i, r: (sent.append(i), (True, "SENT"))[1]),
            _append_send_terminal=lambda *_a: None,
            _persist_held_entries=lambda *_a: None,
        )
        retry(engine)
        retry(engine)
        self.assertEqual(len(sent), 1)
        self.assertEqual(engine._held_entries, {})


class AliasCannotRedirectTest(unittest.TestCase):
    def test_alias_equal_to_another_wallets_name_does_not_redirect(self):
        _isolate()
        import HL_Live_Copy_Service_Core as core
        cfg = core.ConfigManager.__new__(core.ConfigManager)
        cfg.config = {"wallets": {
            WALLET_A: {"mode": "LIVE", "enabled": True, "name": "desk-x"},
            WALLET_B: {"mode": "LIVE", "enabled": True, "sender_alias": "desk-a"},
        }}
        self.assertIsNone(cfg.resolve_sender_alias("desk-x"))
        self.assertEqual(cfg.wallet_admission(WALLET_B), "")
        self.assertEqual(cfg.wallet_admission(WALLET_A), "SENDER_ALIAS_UNRESOLVED")


class HeldEntryRestartTest(unittest.TestCase):
    """A held flip entry survives a restart: it is written to a file and read back, and a restored entry is sent once."""

    def _objects(self):
        sys.path.insert(0, str(ROOT / "_archive" / "hl_stage2"))
        import HL_Live_Copy_Service_Core as core
        fill = core.LeaderFill("fill-9", WALLET_B, "BTC", "BUY", 100.0, 1.0, 10, "TEST")
        intent = core.Intent(
            intent_id="i-9", fill=fill, copy_side="BUY", copy_size=0.1, copy_notional=10.0,
            wallet_mode="LIVE", copy_mode="fixed", decision="ENTRY_ALLOWED", reason="", sleeve_id="s",
            position_id="p", position_direction_before="FLAT", wallet_position_before=0.0,
            coin_net_before=0.0, reduce_only_intended=False, reduce_only_sent_planned=False)
        return core, fill, intent

    def test_held_entry_is_read_back_after_restart(self):
        core, fill, intent = self._objects()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "held_entries.json"
            first = SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), _held_entries={"i-9": (fill, intent, "SENDER_ALIAS_UNRESOLVED")},
                                    _deferred_lock=threading.Lock())
            core.LiveCopyCore._persist_held_entries(first, path)
            started = []
            second = SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), _held_entries={}, _deferred_lock=threading.Lock(), _held_path=path,
                                     _start_held_entry_thread=lambda: started.append(1))
            core.LiveCopyCore._load_held_entries(second)
            self.assertIn("i-9", second._held_entries)
            restored_fill, restored_intent, _ = second._held_entries["i-9"]
            self.assertEqual(restored_fill, fill)
            self.assertEqual(restored_intent, intent)
            self.assertEqual(started, [1], "the restored entry needs the scheduler thread running")

    def test_nested_enable_members_round_trip_through_held_entry_json(self):
        from dataclasses import asdict, replace

        core, fill, intent = self._objects()
        child = replace(fill, leader_fill_id="child-1", raw={"flag": True, "broker": [1, 2]})
        other = replace(fill, leader_fill_id="child-2", timestamp_ms=11,
                        raw={"_ordinary_evidence_conflict": False})
        nested = replace(fill, leader_fill_id="nested", enable_members=(asdict(child),))
        aggregate = replace(fill, enable_members=(asdict(nested), asdict(other)))
        aggregate_intent = replace(intent, fill=aggregate)
        record = json.loads(json.dumps(core._held_entry_record(aggregate, aggregate_intent, "held")))
        restored, restored_intent, reason = core._held_entry_from_record(record)
        self.assertEqual(restored, aggregate)
        self.assertEqual(restored_intent, aggregate_intent)
        self.assertEqual(reason, "held")
        self.assertEqual(restored.enable_members[0]["enable_members"][0]["raw"],
                         {"flag": True, "broker": [1, 2]})

    def test_restored_entry_is_sent_once_and_the_file_clears(self):
        core, fill, intent = self._objects()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "held_entries.json"
            first = SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), _held_entries={"i-9": (fill, intent, "x")}, _deferred_lock=threading.Lock())
            core.LiveCopyCore._persist_held_entries(first, path)
            sent = []
            second = SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), 
                _held_entries={}, _deferred_lock=threading.Lock(), _held_path=path,
                _start_held_entry_thread=lambda: None,
                cfg=SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), wallet_admission=lambda _w: ""),
                sender=SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), send_if_allowed=lambda i, r: (sent.append(i), (True, "SENT"))[1]),
                _append_send_terminal=lambda *_a: None,
            )
            second._persist_held_entries = lambda: core.LiveCopyCore._persist_held_entries(second)
            core.LiveCopyCore._load_held_entries(second)
            core.LiveCopyCore._retry_held_entries(second)
            core.LiveCopyCore._retry_held_entries(second)
            self.assertEqual(len(sent), 1)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), [])


class ResendDedupeTest(unittest.TestCase):
    """A held entry re-sent after a crash must not double-order: an intent that already has a send row is never sent
    again. A send error is logged once a minute, not on every 0.5 s round."""

    def _engine(self, send_attempts_path, sent, raise_on_send=False):
        core_mod = _load_core()
        fill = core_mod.LeaderFill("fill-9", WALLET_B, "BTC", "BUY", 100.0, 1.0, 10, "TEST")
        intent = core_mod.Intent(
            intent_id="i-9", fill=fill, copy_side="BUY", copy_size=0.1, copy_notional=10.0,
            wallet_mode="LIVE", copy_mode="fixed", decision="ENTRY_ALLOWED", reason="", sleeve_id="s",
            position_id="p", position_direction_before="FLAT", wallet_position_before=0.0,
            coin_net_before=0.0, reduce_only_intended=False, reduce_only_sent_planned=False)
        rows = []

        def send(i, _r):
            if raise_on_send:
                raise RuntimeError("exchange timeout")
            sent.append(i)
            return True, "SENT"

        engine = SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), 
            _held_entries={"i-9": (fill, intent, "x")}, _deferred_lock=threading.Lock(),
            _held_path=Path(send_attempts_path).with_name("held.json"),
            _send_attempts_path=send_attempts_path,
            cfg=SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), wallet_admission=lambda _w: ""),
            sender=SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), send_if_allowed=send),
            _append_send_terminal=lambda *_a: None,
            audit=SimpleNamespace(_FLIP_OPEN_NOTE=_flip_open_note(), append_reconciliation=lambda *a, **k: rows.append((a, k))),
            _persist_held_entries=lambda *_a: None,
        )
        engine.rows = rows
        return core_mod, engine

    def test_resend_is_skipped_when_the_intent_already_has_a_send_row(self):
        with tempfile.TemporaryDirectory() as d:
            attempts = Path(d) / "send_attempts.csv"
            attempts.write_text("attempt_id,intent_id,status\na1,i-9,ORDER_FILLED\n", encoding="utf-8")
            sent = []
            core_mod, engine = self._engine(attempts, sent)
            _core_method("_retry_held_entries")(engine)
            self.assertEqual(sent, [], "a crash-recovered entry with a prior send row must not be sent again")
            self.assertEqual(engine._held_entries, {}, "it is closed out on record, not left to retry forever")
            self.assertTrue(engine.rows, "the skip is written to the reconciliation record")

    def test_resend_proceeds_when_no_send_row_exists(self):
        with tempfile.TemporaryDirectory() as d:
            attempts = Path(d) / "send_attempts.csv"
            attempts.write_text("attempt_id,intent_id,status\na1,other,ORDER_FILLED\n", encoding="utf-8")
            sent = []
            _, engine = self._engine(attempts, sent)
            _core_method("_retry_held_entries")(engine)
            self.assertEqual(len(sent), 1)

    def test_unreadable_send_history_fails_closed(self):
        with tempfile.TemporaryDirectory() as d:
            attempts = Path(d) / "send_attempts.csv"
            attempts.mkdir()  # a directory where the file should be: cannot be read as a file
            sent = []
            _, engine = self._engine(attempts, sent)
            _core_method("_retry_held_entries")(engine)
            self.assertEqual(sent, [], "an unreadable send history must not be guessed as clean")

    def test_send_error_is_logged_once_per_minute_not_every_round(self):
        with tempfile.TemporaryDirectory() as d:
            attempts = Path(d) / "send_attempts.csv"
            attempts.write_text("attempt_id,intent_id,status\n", encoding="utf-8")
            sent = []
            core_mod, engine = self._engine(attempts, sent, raise_on_send=True)
            retry = _core_method("_retry_held_entries")
            with mock.patch.object(core_mod, "log_error") as logged:
                for _ in range(5):
                    retry(engine)
            self.assertEqual(logged.call_count, 1)
            self.assertEqual(len(engine._held_entries), 1, "the entry stays held after a failed send")


def _load_core():
    sys.path.insert(0, str(ROOT / "_archive" / "hl_stage2"))
    import HL_Live_Copy_Service_Core as core
    return core
