# C7 / D4 characterization (base 99623ea6ac10d1cec9b3332cef954d40d2d6be0c)

## C7 — PARTIAL

- **10-wallet websocket ceiling: PRESENT.** `_archive/hl_stage2/HL_Live_Copy_Service_Core.py:695` defines `MAX_WALLETS` (default 10, env-overridable); `:9585-9589` slices subscriptions to the cap. The service refuses startup with >10 active wallets and an explicit `TOO_MANY_ACTIVE_WALLETS` diagnostic at `:15064-15067`. The UI also rejects a config write above 10 active wallets at `_archive/hl_stage2/HL_Copy_App_SSOT.py:1076-1078` (`MAX_WALLETS_EXCEEDED`). Startup refusal reads config and does not mutate it.
- **11th rejected loudly: PRESENT at startup/config-save boundaries.** It is not a per-socket refusal after silently accepting the config: startup aborts with the above message; UI saves reject. The websocket manager itself truncates at `:9589`.
- **Excess-wallet polling: PRESENT.** Core `LiveCopyCore.poll_wallets` at `:12746-12755` returns every active non-OFF wallet by default, independently of websocket slots.
- **Retired-wallet `exiting` label: ABSENT.** No retired/exiting label implementation is present in Core or UI (`rg` search for retired/exiting found no matching code). The executable xfail points to the stream/status implementation location `_archive/hl_stage2/HL_Live_Copy_Service_Core.py:3349-3361`.

## D4 — ABSENT

- **Default config location outside state directory: ABSENT.** Core defaults network audit/state location at `_archive/hl_stage2/HL_Live_Copy_Service_Core.py:120-124`, then puts `LIVE_CONFIG_FILE` at `AUDIT_DIR/live_config.json` at `:127`; the UI agrees at `_archive/hl_stage2/HL_Copy_App_SSOT.py:82-90` and `:110-111`. Core `ConfigManager` accepts an explicit `config_path` or defaults to `LIVE_CONFIG_FILE` at `:3186-3187`, but no external default is defined.
- **State recreation survival: ABSENT.** Config shares the state/audit directory; deleting/recreating that directory also deletes config. No relocation or recovery mechanism was found in the default-path logic.
- Repository has no separately named `HL_Live_Copy_Service.py`; the service entry point and engine implementation are in `HL_Live_Copy_Service_Core.py`.

Tests are intentionally limited to existing behavior plus strict xfails for missing behavior; no engine/service files were changed.
