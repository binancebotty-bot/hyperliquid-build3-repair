# Runbook: zero restart of the engine and the Live Copy UI (testnet)

Purpose: start the testnet copy engine and the Live Copy UI from nothing, so that no history from before this start is recorded, shown or used. Testnet only. Never touch the upstream engine (WALLET FINDER, ports 8012/8014) or CONTROL_STATE.json.

Read this whole page before you stop anything.

## What a zero restart is, and what it is not

- The engine rebuilds some files from the exchange on every start: the fill-ID record (`dedupe_ids.jsonl`), the live state, the runtime state, the exchange snapshot, the copy-poll state, and the UI's follower-fills cache. Clearing them locally only means they refill from the exchange on the next start.
- Until the silent pre-start change is deployed, a start also writes reconciliation rows for old leader fills (`STALE_SNAPSHOT_REPLAY_SKIPPED`, `MISSED_ENTRY_LEADER_ALREADY_CLOSED`). Check the deployed commit (step 0) before you promise a silent start.
- A restart resets sending to OFF. The engine reads the switch from `global_controls.send_mode` and treats a missing value as OFF.
- Positions the engine did not open are never adopted or closed. They show as known-external (see the wallet runbook) and keep the health amber.

## Step 0: confirm the code you are starting

1. Note the clone folder you will run from, and its commit: `git -C <clone> rev-parse --short HEAD`.
2. Confirm the commit contains `PRE_START_HISTORY_SILENT` and the late-close pre-start check in `HL_Live_Copy_Service_Core.py`, and the `known_external_coins` handling. If not, stop and say so. Do not zero the state for a build that will still write history.
3. Use a clean clone (no uncommitted changes). Check with `git -C <clone> status --porcelain`.

## Step 1: back up by copy (never move or delete first)

1. Choose a dated folder, for example `C:\Users\wigmore\trading_stack\_backups\before_zero_<yyyymmdd_hhmmss>`.
2. Copy the whole audit folder into it: `<clone>\_archive\hl_stage2\hl_live_copy_audit_testnet`.
3. Check the copy has the same file count as the original (`Get-ChildItem -Recurse -File | Measure-Object`).
4. Keep the copy until Boss says you can delete it. Do not delete originals before the copy is verified.

## Step 2: stop the running engine and UI

1. Find the processes: the engine is `python ... HL_Live_Copy_Service_Core.py --loop --ws ...`, and the UI is `python -m uvicorn HL_Copy_App_SSOT:app --port 8000`.
2. Stop only those two process IDs. Never stop all Python processes.
3. Confirm both are gone before you continue.

The PC safety check blocks stopping processes unless Boss has allowed it. Ask Boss once for that permission, and say which two processes.

## Step 3: clear stale state, keep only what is intended

Inside the audit folder, remove these (they are rebuilt or are history):

- `append_only\*.csv` (order intents, send attempts, live fills, reconciliation, errors)
- `dedupe_ids.jsonl`, `fill_trace.jsonl`
- `clean_core_runtime_state.json`, `live_service_state.json`, `live_ws_health.json`, `live_integrity_status.json`
- `exchange_account_snapshot.json`, `exchange_account_snapshot_app.json`, `exchange_account_history.json`
- `copy_poll_state.json`, `account_orphan_positions.json`, `xyz_position_state.json`, `scope_dex_cache.json`, `scope_sweep_state.json`
- `manual_live_positions.json`, `instance.lock`, `core_start_record.json`, `core_startup_temp_scan.json`
- `app_cache\*` (the UI's cache)

Keep:

- `live_config.json` (rewritten in step 4)
- `network.json` (the network stamp)
- `asset_universe_snapshot.json` (market metadata, not history)

Remove by moving to the backup folder, not by deleting.

## Step 4: config, only the intended wallets

1. Start from the backed-up `live_config.json`. Keep only the leader wallets you were asked to load. Match them by full address (never guess from a prefix; match against the wallet list file and report any that do not match). Remove the rest from `wallets`. Do not just switch them off.
2. Add the known-external coins (if any) to `known_external_coins`, as a list such as `["XYZ:PLTR"]`. Only list coins the engine did not open.
3. Write the file as UTF-8 without a byte-order mark. In PowerShell use `[IO.File]::WriteAllText(path, text, (New-Object System.Text.UTF8Encoding($false)))`. `Set-Content -Encoding utf8` writes a BOM, and the UI's loader then silently treats the whole file as empty. The first bytes must not be `EF BB BF`.
4. Check the config: exactly the intended wallets, enabled, `mode` LIVE, and no `send_mode` change (leave `global_controls` as it was; a missing `send_mode` is OFF, which is what you want after a restart).

## Step 5: create the audit CSV headers

The engine does not create headers at start. Health goes red for "audit files are missing" until they exist. Create the four headers with the engine's own function, not by hand:

1. Set `HL_FOLLOWER_NETWORK=testnet` and `HL_LEADER_NETWORK=mainnet` in the environment of that command.
2. From the clone's `_archive\hl_stage2` folder, run a one-line Python call that imports `HL_Live_Copy_Service_Core` and calls `ensure_csv_header` for `ORDER_INTENTS_CSV`, `SEND_ATTEMPTS_CSV`, `LIVE_FILLS_CSV` and `RECONCILIATION_CSV`, with the matching field lists.
3. Check the files are header-only (a few hundred bytes each), not empty.

## Step 6: start the engine and the UI from the clean clone

Use the launcher for that clone. It must:

- set `HL_LEADER_NETWORK=mainnet` and `HL_FOLLOWER_NETWORK=testnet`;
- map the testnet agent key and account address from the testnet env file to `HL_LIVE_HL_PRIVATE_KEY` and `HL_LIVE_HL_ACCOUNT_ADDRESS` in memory only, and set `HL_USER_WALLET` to the account address. Never print or copy the values;
- keep `HL_ENABLE_LIVE_SEND` as it is in the user environment (currently `0`, and the engine's switch controls sending anyway);
- run `python HL_Live_Copy_Service_Core.py --loop --ws --poll-copy` in the clone's `_archive\hl_stage2` folder (the `--poll-copy` flag is what turns the copy-account poll on);
- run `python -m uvicorn HL_Copy_App_SSOT:app --host 127.0.0.1 --port 8000` in the same folder for the UI.

Start each as a hidden process with output redirected to log files. Record the engine PID, the UI PID and the start time.

## Step 7: verify every tab yourself, before you report

Check the live data at `http://127.0.0.1:8000/live-copy.json` and `http://127.0.0.1:8000/api/live-config`, and open the pages `/`, `/model` and `/live-copy`.

- Wallets: exactly the intended wallets. `api/live-config` shows `wallet_count` equal to the number you intended, and `active_wallets` equal to the enabled ones. The page shows no other wallet address.
- Old rows: `reconciliation_rows_total` is zero or only the copy-account baseline note, and `send_terminal_rows` is zero. No `STALE_SNAPSHOT_REPLAY_SKIPPED` or `MISSED_ENTRY` rows.
- Health: `status_banner.health.level` is green. Amber is expected only for known-external positions, and the Reconciliation list should name each one as "not opened by engine, left alone".
- No "settings conflict" entries in the wallet table.
- Sending: `status_banner.sending` is OFF after a restart. Boss clicks ON in the UI. Do not turn it on yourself.

Report what you checked, in plain words.

## Step 8: report

Short plain sentences: engine PID, UI address, start time, the backup folder, what was cleared, the wallets loaded, health, and that sending is OFF until Boss clicks ON.

## Things that have gone wrong before

- A config written with a BOM made the UI silently drop its settings. Always write UTF-8 without a BOM.
- Stopping the engine can be blocked by the PC safety check; ask Boss once.
- A copy of the audit folder that is not checked may be incomplete. Compare file counts before you clear anything.
- Starting from a build without the silent pre-start change re-records old fills. Check step 0 first.
