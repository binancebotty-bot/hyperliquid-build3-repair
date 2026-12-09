# Final-run plan (20261209), scratch only

Candidate SHA: f8a3e117. Source of rows: Reviewer A coverage CSV (PR #8 7557859421, docs/reviewer-a-matrix-20261209 @ 1cad201e), 832 rows.

## Counts (from the CSV)
- Rows with a done-task SHA: 14. Most are not diff-bound or have pass_flag=false. None binds to f8a3e117, so none is carried forward.
- Rows with a named test at base: 1 (test_core_sender_key).
- GAP and GAP-MAINNET rows: 576 (564 testnet, 12 mainnet). Applicability-only and decision rows are excluded.
  - 463 have a keyword-matched candidate test file. This is a heuristic (feature and area words vs test file and function names). Not verified by running.
  - 113 have no candidate test: true gaps needing a test.
- Base tree: 220 test files, 93 with pytest-collectable functions, 378 test functions in total. Script-style files are not pytest tests.

## Minimal run set (to do)
1. Take each candidate file from PLAN_ROWS.csv, verify the named test covers the row, and drop bad matches.
2. Run each collectable file isolated, headless, in scratch, on f8a3e117, with HL_LIVE_ENV_FILE set to a nonexistent path and all state dirs pointed to scratch.
3. Bind results by exact SHA: file, test name, SHA, command, raw output.
4. Write a new test for each of the 113 gaps. Coders only.

## Caveats
- The keyword mapping is loose ("ui" matches many files). Do not count a row as covered before step 1 checks it.
- Mainnet rows are out of restart scope.
