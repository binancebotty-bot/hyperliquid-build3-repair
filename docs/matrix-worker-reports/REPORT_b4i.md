# M-B4I test report

Base HEAD: `717de075cf5e6d2b4f5e95f0e60a23bf33501feb`

| Row ID | Test | Status | One line |
|---|---|---|---|
| B4-I01 | — | SKIPPED(reason) | Build-4 committed-event authority/replay subsystem is absent from Build-3 SenderGateway. |
| B4-I02 | — | SKIPPED(reason) | Build-4 startup/recovery authority subsystem absent; requires restart lifecycle proof. |
| B4-I03 | — | SKIPPED(reason) | Requires websocket plus REST event-feed integration, not a sender-path row. |
| B4-I04 | — | SKIPPED(reason) | Durable event cursor/net recovery pipeline absent from Build-3 sender. |
| B4-I05 | — | SKIPPED(reason) | Full 429/timeout/restart persistence claim requires service lifecycle/replay proof. |
| B4-I06 | — | SKIPPED(reason) | Canonical event identity and ambiguous-submit reconciliation require exchange/process recovery census. |
| B4-I07 | — | SKIPPED(reason) | Fresh authenticated account truth cannot be established from prescribed row-ID fixtures; no credentials/network. |
| B4-I08 | — | SKIPPED(reason) | Build-4 lease/fence subsystem absent; process census required. |
| B4-I09 | — | SKIPPED(reason) | Build-4 runtime/active SSOT absent; mapped to service-state storage, not sender path. |
| B4-I10 | — | SKIPPED(reason) | Per-symbol info/feed/API failure isolation is outside isolated SenderGateway behavior. |
| B4-I11 | `test_owned_sleeve_survival_b4i11_20261208.py::restart survival script` | ALREADY COVERED | PASS; owned sleeve survived restart (1 test). |
| B4-I12 | `test_send_switch_rows_20261208.py::ControlRowsTests.test_ORD002_close_not_reduce_only_by_label` | FAIL | Finding: EXIT label forces reduce_only=True contrary to test assertion; suite exit 1, 29 passed/1 failed/2 skipped. |
| B4-I13 | — | SKIPPED(reason) | Sizing, risk limits and quantization require exchange/equity proof beyond final-placement fake. |
| B4-I14 | `test_ownership_sleeve_rows.py::UNKNOWN_WALLET_READ_ADOPTS_NOTHING` | ALREADY COVERED | PASS; unknown wallet read creates no ownership (17-row harness passed). |
| B4-I15 | — | SKIPPED(reason) | Real margin schema/multi-DEX truth requires authenticated exchange response. |
| B4-I16 | — | SKIPPED(reason) | Diagnostic non-blocking claim spans UI/repository/deployment; requires UI/process census. |
| B4-I17 | — | SKIPPED(reason) | Wallet onboarding cursor/config UI lifecycle is outside SenderGateway. |
| B4-I18 | — | SKIPPED(reason) | Wallet removal/tombstone lifecycle is outside SenderGateway; requires persistent runtime transition. |
| B4-I19 | — | SKIPPED(reason) | Hot reload without restart requires live UI/process census. |
| B4-I20 | — | SKIPPED(reason) | Matrix requires MAINNET liquid-book evidence; cannot emulate as sender-path proof. |
| B4-I21 | — | SKIPPED(reason) | Matrix requires MAINNET liquid-book PRICE_WAIT evidence. |
| B4-I22 | `test_close_rows_b4i22_price005_20261208.py::B4-I22 reduction/exit checks` | ALREADY COVERED | PASS; 6 checks passed, including exit/reduction not trapped. |
| B4-I23 | — | SKIPPED(reason) | Partial-fill truth/ownership reconciliation requires actual exchange fills. |
| B4-I24 | — | SKIPPED(reason) | Restart/handover recovery requires process-level census unavailable here. |
| B4-I25 | `test_ownership_sleeve_rows.py::UNOWNED_EXPOSURE_NEVER_CLOSED` | ALREADY COVERED | PASS; 17-row ownership harness passed. |
| B4-I26 | — | SKIPPED(reason) | Independent oracle is OPEN_DECISION and requires external non-engine oracle. |

B4-I22 was covered by existing base-tree tests; the stated 477f601d branch commit was not used as the detached base.
Fixture runs: close_missing exit 0 (4/4); switch_rows exit 1 (29 passed, 1 failed, 2 skipped); ownership exit 0 (17/17); owned_sleeve_survival exit 0 (1/1); close_rows_b4i22 exit 0 (6/6).
The switch-row failure is retained as a finding; neither engine nor fixture was changed. Test module created/copied as requested; no engine code changed.
