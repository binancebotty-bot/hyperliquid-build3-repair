# Per-invariant proof table, restart gate (20261209)

Base under test: `f8a3e117` (branch `integ/deploy-candidate-20261209`), checked out with `git archive` into a scratch folder. Tests run from `_archive/hl_stage2`, one file at a time, headless, `python -m pytest <file> -q -p no:cacheprovider`, with the script-style files run as `python <file>`.

Full rows: [PROOF_TABLE.csv](PROOF_TABLE.csv). Raw outputs: [raw/](raw/).

## Counts

- PASS: 0
- FAIL: 3 rows (R18, R19, R20)
- BLOCKED: 19 rows (R01-R17, R21, R22)

Nothing is PASS. Every green row has no independent reviewer yet, and the rules say a row without one is not PASS. Six rows have no collectable pytest test on this SHA, so they cannot be proven at all.

## Red (FAIL)

| Row | Test | Result |
|---|---|---|
| R18 | `test_core_disk_full.py` | 1 of 29 checks failed (E3 JSON write leaves no orphan tmp), exit 1 |
| R19 | `test_c18_429_no_pause.py::LaterEntryAfter429::test_rate_limit_recovery_waits_for_its_429_cooldown` | AssertionError, unexpectedly None |
| R20 | `test_release_through_real_gate.py` | E7 failed, E8 failed, 3 of 8 failed, exit 1 |

These match the baseline reds in the register, except that `test_core_crash_loss_persist_before_ack.py` (R21) passes here when run in isolation (17 passed). The register lists it as red, so that needs a rerun on the same SHA before anyone relies on it.

## No collectable test (BLOCKED, cannot prove)

- R06 pristine zero and any-age replay: no pristine-zero test exists on this SHA.
- R12 builder list fail-closed, R17 launcher and boot lock, R01-R15 partly, and others: the named files are script-style, so pytest collects nothing and only exit 0 is seen. Exit 0 is not a named passing test.
- R14 Telegram alert path: no Telegram test found.

## Gaps for the gate owner

1. Each row needs an independent reviewer who did not write the test.
2. Script-style files need converting to named pytest tests before they count.
3. No row was run on any branch other than `f8a3e117`. The Seed, UI hide, Resting-order, Pacing and Launcher fixes in the register live on other SHAs and are not covered here.
4. `test_core_crash_loss_persist_before_ack` needs a rerun on this SHA to settle the register's red claim.
5. Skipped rows in `test_send_switch_rows_20261208.py` (lines 399, 406) are marked N/A by the file itself, not by a Boss ruling. Boss should confirm.
