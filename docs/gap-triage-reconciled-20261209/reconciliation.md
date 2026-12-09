# Gap triage reconciliation (2026-12-09)

Source: `docs/final-run-plan-20261209/GAP_TRIAGE.csv` (113 rows). The supplied crosswalk names exact requirement IDs for mapped rows. No requirement IDs were inferred.

## Tag changes

| Row | Old tag | New tag | Requirement ID | Rationale |
|---|---|---|---|---|
| DONE-06 | OTHER-SCOPE | RESTART-CRITICAL | DONE-06 | The final-build crosswalk requires reconciliation of prior red cases; promoted from OTHER-SCOPE. |
| DONE-09 | OTHER-SCOPE | RESTART-CRITICAL | DONE-09 | The final-build crosswalk requires prior red-case reconciliation on the final integrated build; promoted from OTHER-SCOPE. |
| LIFE-006 | OTHER-SCOPE | RESTART-CRITICAL | LIFE-006 | The launcher crosswalk requires the actual Windows entry point and approved interpreter; promoted from OTHER-SCOPE. |

## Unmapped provisional rows

These rows remain tagged `RESTART-CRITICAL` provisionally. The supplied crosswalk provides no exact requirement ID for them, so no mapping is asserted: DONE-02, DONE-03, ENG-SEM-B1, ENG-SEM-B2, ENG-SEM-B3, ENG-SEM-B4, ENG-002, ENG-004, ENG-005, ENG-008, ENG-009, ENG-010, ENG-011, ENG-013, ENG-014, TN-F17, HEALTH-004, LIFE-002, LIFE-009, TN-F19, NET-002, ORD-008, ORD-009, TN-F05, PRICE-002, PRICE-007, INC-01, INC-02, INC-03, INC-04, INC-05, INC-06, INC-07, RISK-001, RISK-002, RISK-003, RISK-004, RISK-005, RISK-007, SET-003, SET-006, TN-F09, TN-F12, UI-WALLET-011, UI-WALLET-012, UI-WALLET-019.

Mapped rows that were already tagged `RESTART-CRITICAL` retain that tag; their rationale records the exact crosswalk requirement ID and its relevance.
