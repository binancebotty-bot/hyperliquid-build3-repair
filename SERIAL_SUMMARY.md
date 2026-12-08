# Serial gate — merged head 99623ea6ac10d1cec9b3332cef954d40d2d6be0c

**Result: 199 / 199 PASS.** 194 engine-harness files (`_archive/hl_stage2/test_*.py`) plus 5 outside-harness files (certification, tools/cert, watchdog ×3).

## Method (the gate contract)
One file per pytest process, fresh `TMP`/`TMPDIR`/`TEMP`/`HL_LIVE_AUDIT_DIR` per file, `env -u PYTHONPATH`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, `-p no:cacheprovider`, Python 3.11, testnet networks, `HL_LIVE_ENV_FILE=/nonexistent`.

Script-style suites (pytest exits 3 or 5, "no tests ran") are then executed directly with the same interpreter and environment. Classification: an explicit summary (`TOTAL=n FAILED=k`, `SUMMARY_PASS ... failed=0`) outranks incidental `FAIL` lines that negative-path cases print; without a summary, PASS requires exit 0, a positive marker, and no `FAIL`/`ERROR`/`RESULT::*_FAIL`/traceback line.

## Why the runner matters
Two wrong runners produced false failure blocks before this one:
1. Classifying every pytest exit 3/5 as FAIL marked ~40 script-style suites failed.
2. Scanning for `FAIL` lines without honouring an explicit `FAILED=0` summary marked suites failed that deliberately print `FAIL` for expected negative paths.

Neither was an engine defect. The tally above is from the corrected classifier, with every row re-run after each correction.

## Flake observed, reported honestly
`test_script_suites.py` (an aggregator that runs the script suites as subprocesses) reported `1 failed, 36 passed` on one run and `37 passed` on the next two runs, including one directly witnessed run. It is timing-sensitive. No individual script suite failed in the direct per-file pass.

## Artefacts
- `SERIAL_RESULTS_V2.csv` — one row per file: `file, pytest_exit, pytest_summary, script_exit, script_summary, verdict, mode`.

## Standing caveats (not gate failures)
- In-process multi-file pytest runs are invalid in this tree: the Core binds `AUDIT_DIR` and derived paths at first import. See `CONFTEST_MULTIFILE_FINDING.md`.
- Known engine gaps recorded in `INVARIANT_TABLE_0f94b153.md` (v6): D2 settings-read silently defaults (Core:1376-1383, 3247-3252); D4 config lives inside the state folder (Core:127).
