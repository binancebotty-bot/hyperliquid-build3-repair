# Soak C — leader poll cadence

- Base: `f0e4b4159511db4db5ba7c21b08ed5056b19da75` (verified detached).
- Effective-value path: `LiveCopyCore.run_cycle` calls `_leader_poll_due()` at `HL_Live_Copy_Service_Core.py:13078`; `_leader_poll_due()` obtains `leader_poll_interval_sec()` and gates on elapsed milliseconds at lines 12550–12558. Healthy WS (socket open and all wallets acked) resolves cadence at line 12543; no-feed path clamps its computed fast interval against that same configured maximum at line 12548. The loop CLI has `--poll-live` as a boolean only (lines 15194–15198); `--interval` controls cycle frequency (15202, 15299), not leader cadence. `--copy-poll-interval` is copy-account-only (15203, 15263–15301). `LEADER_POLL_OVERLAP_MS` (line 701) controls reread window, not cadence. `copy_poll_state.json` records copy poll stats and does not set leader cadence. No leader cadence field existed in live_config/ConfigManager: ConfigManager loads config at 3285–3294 and exposes global_controls at 3329–3330.
- Governing default in the running command `--loop --ws --poll-live --poll-copy`: `leader_poll_interval_sec()`; healthy WS makes its 30-second environment fallback the effective cadence. Loop `--interval` is separate.
- Change: default now 60 s; optional `global_controls.leader_poll_interval_sec` wins over environment/default, including both healthy-feed and no-feed cap paths. No WS/send timing changed.

## Test transcripts

RED (f0e4b415 source; effective method tested):
```
FF
assert 30.0 == 60.0  # effective default
assert 30.0 == 45.0  # explicit config override also was not implemented
2 failed in 0.73s
```

GREEN (candidate):
```
.. [100%]
2 passed in 0.64s
```

MUTATION (restored base Core while retaining tests):
```
FF
assert 30.0 == 60.0  # effective default
assert 30.0 == 45.0  # explicit config override regression check
2 failed in 0.73s
```

Exact value change: `HL_LIVE_LEADER_POLL_INTERVAL_SEC` fallback `30.0` → `60.0` in `leader_poll_interval_sec()` at lines 12543 and 12548; added config override `global_controls.leader_poll_interval_sec`.
