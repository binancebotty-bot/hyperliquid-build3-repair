# Runbook: adding or removing leader wallets (live or stopped), testnet

Purpose: change which leader wallets the testnet engine follows, while the engine is running or stopped, and prove the page shows exactly the intended wallets. Testnet only. Never adopt or close a position the engine did not open.

## What the engine reads

- The wallet list is `live_config.json` in the audit folder, under `wallets`. Keys are lowercase `0x` addresses. Each wallet has `enabled`, `mode` (LIVE, OFF or CLO), `copy_mode`, `fixed_notional` and similar settings.
- The UI shows the wallets from that same file. The UI picks up a change on the next page load, but the engine reads the wallet list only at start. So an added or removed wallet is only followed by the engine after a restart. The UI says "Restart the engine to follow the changed wallet" when this is the case.
- The UI limits the list to 10 enabled wallets (`max_wallets`).
- Known-external positions are coins listed in `known_external_coins`. They are shown as "not opened by engine, left alone". Only list coins that are actually held on the exchange and that the engine did not open.

## Rules

1. Match addresses by full address. Never add a wallet from a truncated or partial address. Check each candidate against the wallet list file, and name any that do not match.
2. To remove a wallet, delete its entry from `wallets` (after backing up). Switching it off leaves it in the table with "Off" and "settings conflict" marks, which is what Boss does not want.
3. Keep the file as UTF-8 without a byte-order mark. The UI silently ignores the whole file if there is a BOM. Write with `[IO.File]::WriteAllText(path, text, (New-Object System.Text.UTF8Encoding($false)))`.
4. Never change `send_mode` as part of a wallet change. A restart resets it to OFF.
5. Never touch positions. Adding or removing a wallet does not close anything. A wallet that is removed while the engine holds positions from it can leave those positions unowned; list them as known-external and report them, do not close them.

## While the engine is stopped

1. Back up `live_config.json` by copy into a dated backup folder.
2. Edit the `wallets` entries as above, and save as UTF-8 without BOM.
3. Start the engine and UI (see the zero-restart runbook, step 6). The engine follows the new list from its first cycle.

## While the engine is running (live)

1. Back up `live_config.json` by copy.
2. Edit and save the file as above. The UI shows the change on the next page load, and `api/live-config` shows the new `wallet_count` and `active_wallets` straight away.
3. The engine does not follow the change until it restarts. Decide when to restart with Boss, because a restart resets sending to OFF. Boss then clicks ON in the UI.
4. Do not restart without Boss agreeing the timing.

## Known-external positions

- Add a coin to `known_external_coins` only if the exchange really holds it and the engine did not open it. Check on the exchange (read-only `clearinghouseState` for the follower account, with `dex` set to `xyz` for XYZ coins) before you add it.
- Removing a coin from that list brings it back as a mismatch, which keeps the health amber. That is correct when the position is gone; check the exchange first.
- The engine only treats a listed coin as known while its own ledger holds nothing in that coin. If the engine opened part of it, the drift still shows as a mismatch. That is intended.

## Verify the page shows exactly the intended wallets

Use `http://127.0.0.1:8000/api/live-config` and `http://127.0.0.1:8000/live-copy.json`.

1. `api/live-config`: `wallet_count` equals the intended count, `active_wallets` equals the number of enabled intended wallets, and `max_wallets` is 10.
2. `live-copy.json`: `live_wallet_rows` lists exactly the intended addresses, and each row is `COPYING` or the state you expect.
3. Open `http://127.0.0.1:8000/live-copy` and check the wallet table shows only those wallets, with no "settings conflict" text and no old address.
4. `status_banner.health.level` is green, or amber only for the known-external positions, which the Reconciliation list must name.
5. Report what you checked, in plain words.

## Things that have gone wrong before

- A BOM in the config made the UI silently show no settings. Always write without BOM.
- A wallet switched off, not removed, still showed in the table and the page.
- A wallet change while the engine ran was not followed until the restart.
- Adding a wallet from a truncated address is not safe. Always match the full address.
