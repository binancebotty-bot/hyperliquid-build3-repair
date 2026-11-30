# WHAT RUNS — read this before touching anything

This file says which code is the running engine, which code is the user interface, and what is not ours. If another document disagrees with this file, this file wins for "what runs", and the Boss rulings in `_archive/hl_stage2/HANDOVER_BOSS_RULINGS_30NOV.md` win for behaviour.

## Release

- Branch: `fix/boss-rulings-close-rules`
- Commit: `262cf6a3` (engine files identical to `f04ac199`; later commits are tests and docs only)
- Tag: `release-testnet-262cf6a3` (if created; see the PR that added this file)
- Network: TESTNET only. Leader reads mainnet, follower sends testnet. No mainnet orders unless the Boss gives a go and the start command carries `--confirm-mainnet-follower`.

## Engine (the thing that trades)

- Folder: `_archive/hl_stage2/`
- Entrypoint: `_archive/hl_stage2/HL_Live_Copy_Service_Core.py`
- Start (loop with websocket): `python HL_Live_Copy_Service_Core.py --loop --ws`
  - Other flags are listed in `main()` at the bottom of that file (`--once`, `--poll-live`, `--poll-copy`, `--reconcile-exchange`, `--self-test`). Repair and adoption flags need the engine stopped and a `--dry-run` first.
  - The exact command line used on the PC runner is not written in this repo. Take it from the runbook, not from memory.
- Module it imports: `_archive/hl_stage2/HL_Live_Copy_Service.py` (not an entrypoint for trading).
- Network selection: `exchange_truth.py` (`HL_LEADER_NETWORK`, `HL_FOLLOWER_NETWORK`; defaults mainnet leader, testnet follower).

## User interface (the screen, not the engine)

- File: `_archive/hl_stage2/HL_Copy_App_SSOT.py` (FastAPI)
- Start: `uvicorn HL_Copy_App_SSOT:app --host 127.0.0.1 --port 8000`
  - Or `python HL_Copy_App_SSOT.py`, which uses `HL_APP_PORT` and defaults to **8000**.
  - Port 8127 does not appear in any code or config file in this repo. If a run uses 8127, it was set by `HL_APP_PORT` in the env file outside the repo. Confirm it there before you rely on it.
- The UI writes `live_config.json` in the audit folder for the network pair. It does not trade.

## Config location

- Env file (not in git, never commit it): `_archive/hl_stage2.env`. Override the path with `HL_LIVE_ENV_FILE`.
- Testnet audit and state folder: `_archive/hl_stage2/hl_live_copy_audit_testnet/` (has `network.json`, `owed_closes.json`, `append_only/`).
- Mainnet audit folder (if ever used): `_archive/hl_stage2/hl_live_copy_audit/`. Do not point a testnet run at it.
- The engine and the UI both claim a network stamp in the audit folder and refuse to run if it does not match the network pair.

## Not ours — never touch

- The upstream WALLET FINDER / scout services on ports **8014** and **8012**, and the upstream `CONTROL_STATE.json`. They are not in this build and must not be stopped, restarted or edited from here.
- The old `trading_stack` checkout (a Windows path named in `process/PORT_VS_REBUILD.md`). It is not the engine to run.
- Issue #3 on this repository. Never act on it.

## Tests

- Run from the repo root with plain pytest: `python -m pytest -q`
  - `conftest.py` skips the plain-script suites at collection. `test_script_suites.py` runs each of them as a subprocess, so they still count.
- Run from inside `_archive/hl_stage2/` with `python -m pytest -q` for the same suite.
- Plain-script suites can also be run one at a time, for example `python test_close_boss_rulings.py`. Each prints `RESULT::` and `TOTAL=` lines.
- Known pre-existing failures (not caused by the rulings work): `csv_field_limit`, `j4_pc_run_specs`, `run_report`, `run_report_paging`. `test_run_report` depends on a repo path and passes only in the worktree.

## Where the rulings are

- `_archive/hl_stage2/HANDOVER_BOSS_RULINGS_30NOV.md`, section **"Boss overrides (newest first)"**. It holds each ruling, the checklist line it governs (`ops/BOSS_RULES_CHECKLIST.md` line 9 for closes), and what the code does now.

## Superseded branches

See `SUPERSEDED.md`. Nothing there has been deleted. Do not start from any of those branches.
