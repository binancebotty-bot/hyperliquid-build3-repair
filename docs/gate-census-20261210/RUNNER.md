# Sweep runner (gate-removal branch, 10 Dec 2026)

Purpose: a full per-file, isolated test sweep of one pushed SHA, reported as pass/fail per file, diffed against the base.

Protocol
1. Coder pushes a SHA to a `claude/` or `gpt/` branch of binancebotty-bot/hyperliquid-build3-repair. Nothing else is pushed to main.
2. The PC sweep session checks out that exact SHA into a fresh worktree (never the live engine folder).
3. For every `_archive/hl_stage2/test_*.py`, run it alone, headless, with a timeout of 120 s:
   `python -m pytest -q -p no:cacheprovider <file>` (headless only: no visible windows; CREATE_NO_WINDOW on Windows).
   Record the last line per file.
4. Output: one line per file, `<file> :: <summary>`, ending with `SWEEP_DONE`. Also a list of files with failures or errors.
5. Diff against base f8a3e117: files that newly fail, files that newly pass, and files whose counts changed.
6. Post the result on PR #8 of binancebotty-bot/hermes-gpt-control, with the SHA and the file names first.

Baseline in this folder
- sweep_df211c4_per_file.txt: full sweep on df211c4 (273 lines). Only failures: test_gap_health.py (3, also failing before).
- sweep_e2e64ee_per_file_superseded.txt: older head, superseded.

Who runs step 2 to 6: NOT named here. I do not have a PC thread or session id that runs it, so the coordinator must name one before a sweep can run.
