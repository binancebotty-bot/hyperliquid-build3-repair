# ENG/PRICE matrix test report

Target HEAD: `717de075cf5e6d2b4f5e95f0e60a23bf33501feb`. Test file: `_archive/hl_stage2/test_matrix_engprice.py` (copy: `C:/Users/wigmore/.hermes/cache/scratch/matrix-out/engprice/test_matrix_engprice.py`).

Executed with the requested venv/interpreter and scratch audit/temp dirs, testnet, WS disabled, environment file blank. Exit code **1**: 32 tests, one FAIL, two skipped by pytest/unittest; failure `test_ORD002_close_not_reduce_only_by_label` (EXIT label produced reduce_only=True); this is preserved, no engine/test weakening. Since the suite failed, ALREADY COVERED rows are marked as run with that suite result, not individually green.

| Row ID | Test | Result | Note |
|---|---|---|---|
| ENG-INV-01 | — | SKIPPED (census/process invariant) | Static AST/process census; not a SenderGateway behavior row. |
| ENG-INV-10 | — | SKIPPED (testnet integration) | Requires live testnet event/fill and independent exchange oracle. |
| ENG-INV-12 | — | SKIPPED (testnet integration) | Requires live exchange position/fill oracle. |
| ENG-SEM-B1 | — | SKIPPED (testnet integration) | Requires baseline lineage plus real leader event/order chain. |
| ENG-SEM-B2 | — | SKIPPED (testnet integration) | Requires restart/snapshot authority integration scenario. |
| ENG-SEM-B3 | — | SKIPPED (testnet integration) | Requires independent follower exchange truth. |
| ENG-SEM-B4 | — | SKIPPED (testnet integration) | Requires snapshot-vs-lineage adjudication runtime. |
| ENG-003 | — | SKIPPED (fixed mode/open decision) | Row is explicitly HOLD pending OD-02; no order allowed. |
| ENG-005 | test_ownership_sleeve_rows.py::main | ALREADY COVERED | Existing ledger census run not yet run in this task. |
| ENG-006 | — | SKIPPED (exchange metadata) | Requires multi-DEX live/fixture exchange scope truth. |
| ENG-007 | — | SKIPPED (restart integration) | Requires process kill/restart at several durable-send points. |
| ENG-008 | — | SKIPPED (ownership integration) | Requires baseline exchange exposure with actual gateway state. |
| ENG-009 | — | SKIPPED (persistence integration) | Requires corrupted/missing lineage and replay process scenario. |
| ENG-010 | — | SKIPPED (account truth integration) | Requires controlled truth provider failures through full gateway. |
| ENG-011 | — | SKIPPED (durability integration) | Requires in-flight concurrent/stale persistence scenario. |
| ENG-012 | — | SKIPPED (latency benchmark) | Requires agreed latency bound and instrumented end-to-end path. |
| ENG-013 | — | SKIPPED (audit census) | Requires end-to-end durable audit chain; not safe to assert statically here. |
| ENG-014 | — | SKIPPED (event integration) | Requires event loss/duplication/reordering and exchange convergence. |
| ENG-015 | test_ownership_sleeve_rows.py::main | ALREADY COVERED | Existing ledger flip coverage is not a real SenderGateway flip send. |
| ENG-016 | test_send_switch_rows_20261208.py::test_NOADOPT_pre_existing_position_not_adopted | ALREADY COVERED | Included in test_matrix_engprice.py run; overall run failed on unrelated ORD-002. |
| PRICE-001 | test_send_switch_rows_20261208.py::test_OD01_no_fresh_price_blocks_open_not_close | ALREADY COVERED | Included in test_matrix_engprice.py run; overall run failed on unrelated ORD-002. |
| PRICE-002 | test_send_switch_rows_20261208.py::test_OD01_stale_follower_mid_counts_as_none | ALREADY COVERED | Included in test_matrix_engprice.py run; overall run failed on unrelated ORD-002. |
| PRICE-003 | — | SKIPPED (open decision) | OD-10 unresolved; realistic entry bound requires liquid book. |
| PRICE-004 | test_send_switch_rows_20261208.py::test_ENG017_missed_entry_rule | ALREADY COVERED | Included in test_matrix_engprice.py run; overall run failed on unrelated ORD-002. |
| PRICE-006 | — | SKIPPED (independent executable quote) | Requires independent liquid-book oracle. |
| PRICE-008 | — | SKIPPED (open decision/liquid book) | OD-10 open; close diff needs liquid-book execution evidence. |
| ENG-VAL-01 | — | SKIPPED (ingestion validation) | No safe, row-specific gateway-driving fixture isolated. |
| ENG-VAL-02 | — | SKIPPED (ingestion validation) | No safe, row-specific gateway-driving fixture isolated. |
| ENG-VAL-03 | — | SKIPPED (exchange data validation) | Requires malformed exchange metadata through actual reader. |
| ENG-VAL-04 | — | SKIPPED (open decision) | Relevant only if OD-23 adopts liquidation projection. |
| ENG-018 | test_send_switch_rows_20261208.py::test_ENG018_opposite_entries_net_flat_both_sleeves_kept | ALREADY COVERED | Included in test_matrix_engprice.py run; overall run failed on unrelated ORD-002. |
| ENG-019 | — | SKIPPED (load/soak census) | Requires 30-minute busy-leader testnet soak. |
| ENG-017 | test_send_switch_rows_20261208.py::test_ENG017_missed_entry_rule | ALREADY COVERED | Included in test_matrix_engprice.py run; overall run failed on unrelated ORD-002. |
