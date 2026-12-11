"""Static invariant: every exchange order starts with a leader fill or an owned-close retry."""
import ast
from pathlib import Path
import unittest


CORE = Path(__file__).with_name("HL_Live_Copy_Service_Core.py")


class SendProvenance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree = ast.parse(CORE.read_text(encoding="utf-8-sig"))
        cls.methods = {}
        cls.calls = []
        cls.threads = []

        class Scan(ast.NodeVisitor):
            owner = ""
            method = ""

            def visit_ClassDef(self, node):
                previous = self.owner
                self.owner = node.name
                self.generic_visit(node)
                self.owner = previous

            def visit_FunctionDef(self, node):
                previous = self.method
                self.method = node.name
                cls.methods[(self.owner, node.name)] = node
                self.generic_visit(node)
                self.method = previous

            visit_AsyncFunctionDef = visit_FunctionDef

            def visit_Call(self, node):
                name = node.func.attr if isinstance(node.func, ast.Attribute) else (
                    node.func.id if isinstance(node.func, ast.Name) else "")
                if name in {"order", "_place_order", "send_if_allowed", "_send_real",
                            "_queue_exit_recovery_if_needed", "_entry_add_rate_limit_recovery"}:
                    cls.calls.append((name, self.owner, self.method, node.lineno))
                if name == "Thread":
                    target = next((kw.value for kw in node.keywords if kw.arg == "target"), None)
                    if isinstance(target, ast.Attribute):
                        target = target.attr
                    elif isinstance(target, ast.Name):
                        target = target.id
                    else:
                        target = ""
                    cls.threads.append((target, self.owner, self.method, node.lineno))
                self.generic_visit(node)

        Scan().visit(cls.tree)

    def test_wire_order_has_one_gated_entry_point(self):
        source = CORE.read_text(encoding="utf-8-sig")
        self.assertNotIn("HL_LIVE_CONVERGE", source)
        self.assertNotIn("CONVERGE", source)
        orders = [(owner, method) for name, owner, method, _ in self.calls if name == "order"]
        self.assertEqual(orders, [("SenderGateway", "_place_order")])
        places = {(owner, method) for name, owner, method, _ in self.calls if name == "_place_order"}
        self.assertEqual(places, {
            ("SenderGateway", "_send_real"),
            ("SenderGateway", "_queue_exit_recovery_if_needed"),
            ("SenderGateway", "_entry_add_rate_limit_recovery"),
        })
        for helper in ("_queue_exit_recovery_if_needed", "_entry_add_rate_limit_recovery"):
            callers = [method for name, _owner, method, _line in self.calls if name == helper]
            self.assertTrue(callers)
            # Triage C: the recovery helpers are called from the wire path (_send_real), which is reached only through
            # the switch-gated callers checked below (send_if_allowed, and the aged-close retry that runs only when
            # master_switch_now() is true, core guard_standing_closes).
            self.assertEqual(set(callers), {"_send_real"})
        real_callers = {method for name, owner, method, _ in self.calls
                        if name == "_send_real" and owner == "SenderGateway"}
        self.assertEqual(real_callers, {"send_if_allowed", "guard_standing_closes"},
                         "_send_real must be reached only through the switch-gated callers")
        close_recovery = self.methods[("SenderGateway", "_queue_exit_recovery_if_needed")]
        close_fields = {n.attr for n in ast.walk(close_recovery) if isinstance(n, ast.Attribute)}
        self.assertTrue({"ledger", "sleeve", "leader_wallet", "coin", "position_id"} <= close_fields)
        real_entries = {(owner, method) for name, owner, method, _ in self.calls
                        if name == "_send_real" and owner == "SenderGateway"}
        self.assertEqual(real_entries, {
            ("SenderGateway", "send_if_allowed"),
            ("SenderGateway", "guard_standing_closes"),
        })
        sender = self.methods[("SenderGateway", "send_if_allowed")]
        sender_calls = [(n.func.attr, n.lineno) for n in ast.walk(sender)
                        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
        ownership_gate = min(line for name, line in sender_calls if name == "_pre_send_ownership_gate")
        real_send = min(line for name, line in sender_calls if name == "_send_real")
        self.assertLess(ownership_gate, real_send)
        standing = self.methods[("SenderGateway", "guard_standing_closes")]
        standing_fields = {n.attr for n in ast.walk(standing) if isinstance(n, ast.Attribute)}
        self.assertTrue({"_standing_closes", "_send_real", "leader_fill_id"} <= standing_fields)
        self.assertIn("_fresh_exchange_net", standing_fields)
        fresh_read = min(n.lineno for n in ast.walk(standing) if isinstance(n, ast.Call)
                         and isinstance(n.func, ast.Attribute) and n.func.attr == "_fresh_exchange_net")
        standing_send = min(n.lineno for n in ast.walk(standing) if isinstance(n, ast.Call)
                            and isinstance(n.func, ast.Attribute) and n.func.attr == "_send_real")
        self.assertLess(fresh_read, standing_send)

    def test_all_sender_entries_are_fills_or_durable_owned_close_retries(self):
        entries = [(owner, method) for name, owner, method, _ in self.calls if name == "send_if_allowed"]
        self.assertEqual(set(entries), {
            ("LiveCopyCore", "_process_leader_fill_inner"),
            ("LiveCopyCore", "_retry_close_recovery_rows"),
            ("LiveCopyCore", "_retry_held_entries"),
        })
        retry = self.methods[("LiveCopyCore", "_retry_close_recovery_rows")]
        names = {n.id for n in ast.walk(retry) if isinstance(n, ast.Name)} | {
            n.attr for n in ast.walk(retry) if isinstance(n, ast.Attribute)}
        strings = {n.value for n in ast.walk(retry) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        self.assertTrue({"send_attempt_recovery_rows", "_intent_from_send_attempt"} <= names)
        self.assertTrue({"EXIT_RECOVERY_REQUIRED", "ENGINE_CLOSE_RETRY_REQUIRED",
                         "EXIT_RECOVERY_PENDING_SDK_RETRY"} <= strings)

    def test_send_off_leader_exit_is_queued_as_an_owed_close(self):
        sender = self.methods[("SenderGateway", "send_if_allowed")]
        off_lines = [n.lineno for n in ast.walk(sender) if isinstance(n, ast.Return) and any(
            isinstance(p, ast.Constant) and p.value == "MASTER_REAL_ORDERS_OFF" for p in ast.walk(n))]
        hold_lines = [n.lineno for n in ast.walk(sender) if isinstance(n, ast.Call)
                      and isinstance(n.func, ast.Attribute) and n.func.attr == "_hold_close_no_ownership"]
        self.assertEqual(len(off_lines), 2)
        self.assertEqual(len(hold_lines), 2)
        self.assertTrue(all(any(abs(line - hold) <= 2 for hold in hold_lines) for line in off_lines))

        hold = self.methods[("SenderGateway", "_hold_close_no_ownership")]
        calls = [n for n in ast.walk(hold) if isinstance(n, ast.Call)]
        self.assertTrue(any(isinstance(n.func, ast.Attribute) and n.func.attr == "_sleeve_now" for n in calls))
        self.assertTrue(any(isinstance(n.func, ast.Attribute) and n.func.attr == "add" for n in calls))

    def test_background_threads_cannot_create_a_non_fill_send_path(self):
        targets = {target for target, _owner, _method, _line in self.threads}
        self.assertFalse(any("converge" in target.lower() for target in targets))
        worker = self.methods[("LiveCopyCore", "_hot_send_loop_inner")]
        worker_calls = {n.attr for n in ast.walk(worker) if isinstance(n, ast.Attribute)}
        self.assertTrue({"_drain_priority", "_plan_batch", "_run_plan"} <= worker_calls)
        plan = self.methods[("LiveCopyCore", "_run_plan")]
        self.assertIn("_process_leader_fill", {n.attr for n in ast.walk(plan) if isinstance(n, ast.Attribute)})
        deferred = self.methods[("LiveCopyCore", "_replay_due_held")]  # the due pass; _deferred_loop calls it
        self.assertIn("_dispatch_fill", {n.attr for n in ast.walk(deferred) if isinstance(n, ast.Attribute)})
        loop_calls = {n.attr for n in ast.walk(self.methods[("LiveCopyCore", "_deferred_loop")]) if isinstance(n, ast.Attribute)}
        self.assertIn("_replay_due_held", loop_calls)
        self.assertTrue({"_hot_send_loop", "_lane", "_deferred_loop"} <= targets)
        retry_cycle = self.methods[("LiveCopyCore", "run_cycle")]
        cycle_calls = {n.attr for n in ast.walk(retry_cycle) if isinstance(n, ast.Attribute)}
        self.assertIn("_retry_close_recovery_rows", cycle_calls)


if __name__ == "__main__":
    unittest.main()
