# Matrix worker reports (UNVERIFIED by Hermes except where stated)

REPORT_*.md are raw outputs of delegated GPT-6 Luna workers against 717de075. Hermes did NOT re-run them.
Known weakness: test_matrix_ordset.py (12 tests all skipped) is NOT coverage and was deliberately not committed;
test_matrix_risk.py has RISK-009/010 failing at OWNERSHIP_GATE_MISSING_EXCHANGE_PROOF before reaching the targeted
control (likely fixture, not engine) and was not committed. Coverage of NOT_TESTED rows in ORD/ENG/RISK/PRICE/SET/B4-I
is therefore LOW: only B4-I22 (test_matrix_price.py) and the four-close test below are new.

Verified by Hermes (own runs, venv python, testnet env, scratch TMPDIR):
- test_matrix_four_close_distinct.py: ad532a1f -> 2 failed (4 distinct EXIT closes each reach the order seam,
  sold 0.004 vs owned 0.00154; exit 1); 717de075 -> 2 passed (1 order, others PENDING_EXIT_GUARD_ACTIVE; exit 0).
  Fixture stubs permissive _pre_exchange_asset_safety / _pre_send_ownership_gate / _validate_final_wire_order;
  guard, close plan and reservation are real. Fixture sz_decimals=3, so each order sizes 0.001. Mutation not run.
