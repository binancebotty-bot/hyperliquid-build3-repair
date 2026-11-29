# Lane Results: per-leader ledger tests

## FLAT coverage follow-up (lane-ledger/flat-coverage)

- Added an open-then-close regression check to `_archive/hl_stage2/test_core_per_leader_ledger.py`. It verifies a zero-sized `FLAT` sleeve has empty `opened_by_intent_id`, `position_id`, and `opened_at_ms == 0`.
- Commands: `& 'C:\Users\wigmore\AppData\Roaming\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe' '_archive/hl_stage2/test_core_per_leader_ledger.py'` before and after.
- Counts: before **5 passed, 0 failed**; after **6 passed, 0 failed**.
- Root cause: this state transition had no assertion. `ManualLedger.apply_copy_fill` already clears all three metadata fields on FLAT, so the new regression passes without a Core change.
- Graphify commands, attempted before source inspection: `uv --cache-dir '.uv-cache' run --python 'C:\Users\wigmore\AppData\Roaming\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe' -- 'C:\Users\wigmore\WINAGENT-HERMES BRIDGE\graphify_query.py' query ledger flat position`; `uv --cache-dir '.uv-cache' run --python 'C:\Users\wigmore\AppData\Roaming\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe' -- 'C:\Users\wigmore\WINAGENT-HERMES BRIDGE\graphify_query.py' explain test_core_per_leader_ledger.py`. Query had no matches; explain returned no entries because `graphify-out/.graphify_analysis.json` is absent. `GRAPH_REPORT.md` was read for navigation.
- Blockers: graphify query data is unavailable in this checkout. No implementation blocker found.

Branch: `lane-ledger/per-leader-tests`
Base: `origin/main` (`eff73dfac67c8557d7f7b8482e7872eddf43d1f3`)

## Changes

- Added five checks in `_archive/hl_stage2/test_core_per_leader_ledger.py` for leader sleeve isolation, both directions of zero crossing, merged fill identity, and one `$12` fixed amount per merged intent.
- Fixed `ManualLedger.apply_copy_fill` so a position that crosses zero starts a new position with the fill price, new intent identity, and new open timestamp; flat positions clear their open metadata.
- Fixed fixed-mode sizing to apply the configured amount once per intent, including a merged fill.

## Commands and results

- `graphify.cmd query --help` — blocked: the wrapper could not find `python`.
- `graphify.cmd query "per-leader ledger zero-crossing merged fills"` — blocked: the wrapper could not find `python`.
- `graphify.cmd explain "ManualLedger.apply_copy_fill"` — blocked: the wrapper could not find `python`. Read `graphify-out/GRAPH_REPORT.md`, `graphify-out/manifest.json`, and the graph JSON for navigation before opening project source.
- `python _archive/hl_stage2/test_core_per_leader_ledger.py` — blocked: Windows denied execution of the `python` command.
- `py -3 _archive/hl_stage2/test_core_per_leader_ledger.py` — blocked: `No installed Python found!`
- Test counts: **0 passed, 0 failed, 5 checks not executed**. The runner failed before importing or executing the test script, so no code-level test result is available.
- `git -c core.whitespace=cr-at-eol diff --check` — passed with no output.
- `git add _archive/hl_stage2/HL_Live_Copy_Service_Core.py _archive/hl_stage2/test_core_per_leader_ledger.py LANE_RESULTS.md` — blocked: Git could not create `.git/index.lock` (`Permission denied`). The workspace grants read-only access to `.git`, so the changes could not be staged or committed and `git push -u origin lane-ledger/per-leader-tests` could not be run.

## Root causes and blockers

- On a sign crossing, `apply_copy_fill` kept the old average entry price and position identifiers for the newly opened opposite position.
- Fixed-mode `_copy_notional` multiplied `$12` by `merged_fill_count`, making one merged intent exceed its configured fixed amount.
- Blocker: this environment has no runnable Python installation, so the focused regression test and broader Python suite could not execute.
- Blocker: the installed Graphify wrapper also requires the unavailable `python` command. The checked-in graph artifacts were used to navigate before source inspection.
- Blocker: `.git` is read-only in this workspace. Git could not stage the changes, preventing the required commit and push.

## Whitespace normalization

- Commands: `uv run --cache-dir .uv-temp-cache --no-project --offline python _archive/hl_stage2/test_core_per_leader_ledger.py` (before and after); `git diff --check`; `uv run --cache-dir .uv-temp-cache --no-project --offline python "C:/Users/wigmore/WINAGENT-HERMES BRIDGE/graphify_query.py" test_core_per_leader_ledger`; `uv run --cache-dir .uv-temp-cache --no-project --offline python "C:/Users/wigmore/WINAGENT-HERMES BRIDGE/graphify_query.py" explain test_core_per_leader_ledger`.
- Test counts: before **5 passed, 0 failed**; after **5 passed, 0 failed**. `git diff --check` passed with no output. Graphify query/explain reported no matches.
- Root cause: `HL_Live_Copy_Service_Core.py` mixed CRLF and LF endings; `LANE_RESULTS.md` had trailing Markdown spaces. Normalized line endings and removed trailing whitespace without changing logic or assertions.
- Blockers: none. The shell `python` command is unavailable; `uv` supplied an offline Python interpreter.
# Lane i08: PROGRAMDATA scope correction

## Root cause and change

The lock path trusted the process `PROGRAMDATA` environment variable. A user process can override that value, so separate sessions could resolve different lock paths despite the variable's usual machine-wide default. On Windows, `_global_instance_lock_path()` now asks the OS for Common AppData (`CSIDL_COMMON_APPDATA`) and stores the lock under `HL_Live_Copy_Service_Core/engine-global.lock`; non-Windows behavior remains under the system temporary directory. The regression now supplies different `PROGRAMDATA`, `LOCALAPPDATA`, and `HL_LIVE_GLOBAL_LOCK_FILE` values for two simulated users and checks that both resolve to the same application-scoped machine path. The separate-process test still uses an isolated temporary lock.

## Commands and results

| Command | Result |
|---|---|
| `$env:UV_CACHE_DIR='C:/Users/wigmore/fresh-lanes/i08-programdata/.uv-cache'; uv run --offline --python 3.12 python 'C:/Users/wigmore/WINAGENT-HERMES BRIDGE/graphify_query.py' query 'I08 PROGRAMDATA scope source violation'` | No matches. The local `graphify-out` has no `.graphify_analysis.json`; the query CLI fell back to the unrelated bridge graph. |
| `$env:UV_CACHE_DIR='C:/Users/wigmore/fresh-lanes/i08-programdata/.uv-cache'; uv run --offline --python 3.14 python 'C:/Users/wigmore/WINAGENT-HERMES BRIDGE/graphify_query.py' query PROGRAMDATA` | Returned bridge-project results, confirming the fallback is not this clone's graph. |
| `$env:UV_CACHE_DIR='C:/Users/wigmore/fresh-lanes/i08-programdata/.uv-cache'; uv run --offline --python 3.14 python 'C:/Users/wigmore/WINAGENT-HERMES BRIDGE/graphify_query.py' explain PROGRAMDATA` | No matches in the fallback graph. |
| `$env:UV_CACHE_DIR='C:/Users/wigmore/fresh-lanes/i08-programdata/.uv-cache'; uv run --offline --python 3.14 python _archive/hl_stage2/test_core_network_and_global_controls.py` (before) | 13 checks passed, 4 failed. The two N6 checks lacked `requests`; the two N8 checks lacked `fastapi`. The script then exited on the FastAPI import error. |
| `$env:UV_CACHE_DIR='C:/Users/wigmore/fresh-lanes/i08-programdata/.uv-cache'; uv run --offline --python 3.14 python _archive/hl_stage2/test_core_network_and_global_controls.py` (after) | 13 checks passed, 4 failed for the same missing dependencies. The new `N7_GLOBAL_LOCK_PATH_MACHINE_PROGRAMDATA_SCOPE` check passed. |
| `$env:UV_CACHE_DIR='C:/Users/wigmore/fresh-lanes/i08-programdata/.uv-cache'; uv pip install --python 'C:/Users/wigmore/AppData/Roaming/uv/python/cpython-3.12-windows-x86_64-none/python.exe' --target .test-deps requests fastapi` | Blocked: package index connection denied by the environment. |
| `$env:UV_CACHE_DIR='C:/Users/wigmore/fresh-lanes/i08-programdata/.uv-cache'; uv run --offline --python 3.14 python -m py_compile _archive/hl_stage2/HL_Live_Copy_Service_Core.py _archive/hl_stage2/test_core_network_and_global_controls.py` | Passed. |
| `git diff --check` | Passed. |

## Blockers

- The requested script does not reach zero failures in this environment: `requests` and `fastapi` are not installed, and package-index access is denied. The I08 scope regression itself passes.
- The clone's `graphify-out` is stale/mismatched and lacks the analysis file needed for a local query, so graphify could not guide source navigation.
# Lane i03-psutil Results

Invariant: `ENG-INV-03` — no new third-party runtime dependency without Architect approval.

## Commands and results

Python 3.12.13 was run from the installed uv-managed interpreter directory:

```powershell
$env:Path = 'C:\Users\wigmore\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none;' + $env:Path
python '_archive/hl_stage2/test_core_headroom_foreign_ws.py'
```

- Before adding F9: **8 passed, 0 failed**.
- Test-first run with F9 added and the original source: **8 passed, 1 failed** (`F9_NO_UNAPPROVED_THIRD_PARTY_IMPORT`, found `psutil`).
- After the source fix: **9 passed, 0 failed**.

The pinned-baseline oracle and all row mutation controls were run with:

```powershell
$env:Path = 'C:\Users\wigmore\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none;' + $env:Path
$repo = (Get-Location).Path
python 'certification/results/rowbound_oracle.py' $repo --baseline 43731b4f1f19a56e835032dabf608a550f925717 --mutate
```

Result: **PASS**; 10 production files parsed, `ENG-INV-03` has no unapproved new dependencies, and all **3/3** invariant mutation controls turned only their target row red while sibling rows stayed green.

The Windows OS lookup path was also exercised without external network access:

```powershell
$env:Path = 'C:\Users\wigmore\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none;' + $env:Path
python -c "import sys; sys.path.insert(0, '_archive/hl_stage2'); import headroom; rows = list(headroom._established_tcp()); assert all(len(row) == 3 and row[0] > 0 and 0 <= row[2] <= 65535 for row in rows); assert headroom._process_name(__import__('os').getpid()); print(f'OS_LOOKUP_PASS rows={len(rows)}')"
```

Result: **PASS**, 157 established TCP rows enumerated and the current process name resolved.

## Root cause and fix

`_archive/hl_stage2/headroom.py` imported `psutil` to map established feed connections to process IDs and names. The dependency was absent from the pinned baseline and explicitly unapproved in `certification/approved_dependencies.json`; the engine import closure reaches `headroom.py`. The prior implementation therefore failed `ENG-INV-03` even though it only used `psutil` as an optional import.

The source now reads established TCP ownership from the Windows TCP table or Linux `/proc`, and gets process names through the OS interfaces. The F9 check in the runnable headroom test rejects third-party imports without weakening the invariant.

## Blockers

None for the offline invariant test. The oracle also found two `psutil` imports in standalone profiling utilities, outside the engine import closure used by this invariant; they do not affect the ENG-INV-03 verdict. No walletproof engine, scout, live trading, deployment, or mainnet operations were used.

## Reviewer follow-up: profiling utilities

### Commands and results

Python 3.12.13 was run from the installed uv-managed interpreter directory:

```powershell
$env:Path = 'C:\Users\wigmore\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none;' + $env:Path
python '_archive/hl_stage2/test_core_headroom.py'
python '_archive/hl_stage2/test_core_headroom_foreign_ws.py'
python 'certification/results/rowbound_oracle.py' (Get-Location).Path --baseline 43731b4f1f19a56e835032dabf608a550f925717 --mutate
python -c "import sys; sys.path.insert(0, '_archive/hl_stage2'); import tools_memory_profile as m; rss=m._rss_mb(); avail=m._avail_mb(); assert rss is None or rss > 0; assert avail is None or avail > 0; print('OS_MEMORY_PROBES_PASS rss_mb=%s avail_mb=%s' % (rss, avail))"
python -c "import sys; sys.path.insert(0, '_archive/hl_stage2'); import bench_memory_profile as b; rss=b.rss_mb(); assert rss > 0 or rss != rss; print('BENCH_RSS_PROBE rss_mb=%s' % rss)"
```

- Before: headroom **14 passed, 0 failed**; foreign-WebSocket **9 passed, 0 failed**.
- Regression check before the fix: **9 passed, 1 failed**, identifying both profiling utilities.
- After: headroom **14 passed, 0 failed**; foreign-WebSocket **10 passed, 0 failed**.
- Oracle: **PASS**, 10 production files parsed, no ENG-INV-03/04/05 violations; **3/3** mutation controls isolated their target row.
- OS telemetry smoke checks passed: RSS resolved in both profiling tools; available memory resolved in `tools_memory_profile.py`.

### Root cause and blocker

`bench_memory_profile.py` and `tools_memory_profile.py` imported optional `psutil` for RSS/available-memory measurements. The reviewer’s oracle includes these files in its dependency scan even though they are outside the engine import closure; `headroom.py` already used standard-library OS queries. Replaced the profiling imports with Windows process/memory APIs through `ctypes` and Linux `/proc` reads. The regression check now enforces no `psutil` imports in all three oracle-listed files. **Blockers: none.**
# Lane results: core invariant test evidence

## Current lane run: 14 core invariant checks

`certification/test_core_invariants.py` is the source-level harness for the 14 numbered invariants in `ARCHITECTURE.md`. Its existing skips for INV-09, INV-10, and INV-14 are explicitly marked `MISSING`; their assertions were not weakened or replaced.

### Count reconciliation

| Evidence | Before correction | After correction |
|---|---:|---:|
| This table | 8 PASS / 0 FAIL / 6 UNKNOWN | 11 PASS / 0 FAIL / 3 MISSING |
| Harness | 11 PASS / 0 FAIL / 3 skipped (MISSING) | 11 PASS / 0 FAIL / 3 skipped (MISSING) |

Root cause: the old table combined current harness results with archived G3 fixture results for INV-09/10 and older source-census classifications for other rows. Those evidence sources do not represent the dedicated current-tree harness. The table below now reports exactly that harness's result for every invariant. Archived fixture runs are not counted as current invariant results.

### Current invariant results

| Invariant | Harness test | Result | Evidence |
|---|---|---|---|
| ENG-INV-01 — One process | `test_inv01_one_process` | **PASS** | Current-tree source guard |
| ENG-INV-02 — Exactly one physical production `.order()` call site | `test_inv02_one_physical_order_callsite` | **PASS** | Current-tree source guard |
| ENG-INV-03 — No unapproved dependency | `test_inv03_no_unapproved_dependency` | **PASS** | Current-tree source guard and approved-dependency list |
| ENG-INV-04 — No new authoritative persistent trading-state store | `test_inv04_only_existing_authoritative_store` | **PASS** | Current-tree source guard |
| ENG-INV-05 — No Build 4 control-plane/platform import | `test_inv05_no_build4_control_plane_import` | **PASS** | Current-tree source guard |
| ENG-INV-06 — No new engine/runtime around Build 3 | `test_inv06_no_second_engine_runtime` | **PASS** | Current-tree source guard |
| ENG-INV-07 — Leader mutable state isolated by `(wallet, coin)` | `test_inv07_leader_mutable_state_scoped_by_wallet_coin` | **PASS** | Current-tree source guard |
| ENG-INV-08 — Startup/recovery truth includes relevant perp DEX scopes; missing scope fails closed | `test_inv08_multidex_truth` | **PASS** | Current-tree source guard |
| ENG-INV-09 — Exchange truth outranks local replay; manual follower-position file is not authoritative | `test_inv09_exchange_truth_beats_manual_position_file` | **MISSING** | Requires replay/recovery against an independent all-DEX exchange-position oracle |
| ENG-INV-10 — API acknowledgement is not settlement; sends need independent MASTER verification | `test_inv10_acknowledgement_is_not_settlement` | **MISSING** | Requires an executed send and independent MASTER-account fill/position oracle |
| ENG-INV-11 — MASTER and signer are distinct; account truth is read from MASTER | `test_inv11_master_and_signer_are_separate` | **PASS** | Current-tree source guard |
| ENG-INV-12 — Convergence moves actual toward desired and preserves unrelated inventory | `test_inv12_convergence_preserves_unrelated_inventory` | **PASS** | Current-tree source guard |
| ENG-INV-13 — Restart/recovery snapshots establish truth for verification only and create zero trade authority | `test_inv13_restart_snapshot_creates_no_trade_authority` | **PASS** | Current-tree source guard |
| ENG-INV-14 — No mainnet/LIVE activation without explicit approval | `test_inv14_no_live_activation_without_explicit_approval` | **MISSING** | Requires an observed LIVE activation attempt and explicit-approval oracle |

These 11 passes are source-level checks, not live exchange certification. INV-09, INV-10, and INV-14 remain MISSING because their required independent runtime or approval oracles were not available. No exchange writes, LIVE/mainnet activation, or deployment were performed.

### Exact commands and results

The first two commands were run before opening repository source. The graphify wrapper could not be used because it invokes `python`, which is not on PATH. Invoking the graphify query script with the installed Python succeeded, but its fallback graph was stale and unrelated to this clone; `explain` returned no matching file.

| Command | Result |
|---|---|
| `& 'C:/Users/wigmore/AppData/Roaming/uv/python/cpython-3.14-windows-x86_64-none/python.exe' 'C:/Users/wigmore/WINAGENT-HERMES BRIDGE/graphify_query.py' query invariant` | Completed before source browsing; returned unrelated bridge graph entries. |
| `& 'C:/Users/wigmore/AppData/Roaming/uv/python/cpython-3.14-windows-x86_64-none/python.exe' 'C:/Users/wigmore/WINAGENT-HERMES BRIDGE/graphify_query.py' explain certification/test_core_invariants.py` | Completed before source browsing; no matching file explanation. |
| `& 'C:/Users/wigmore/AppData/Roaming/uv/python/cpython-3.14-windows-x86_64-none/python.exe' certification/test_core_invariants.py` — before documentation correction | **14 run; 11 passed; 0 failed; 3 skipped (MISSING)**. |
| `& 'C:/Users/wigmore/AppData/Roaming/uv/python/cpython-3.14-windows-x86_64-none/python.exe' certification/test_core_invariants.py` — after documentation correction | **14 run; 11 passed; 0 failed; 3 skipped (MISSING)**. |

The count discrepancy is corrected in this document only; the existing harness already had explicit MISSING skips for all three blocked invariants. The installed Python 3.14 executable was used because the `python` launcher is absent from PATH. The local `graphify-out` index is unavailable, and the graphify fallback is unrelated, so graph-index coverage is a tooling blocker.

## Lane b-zero-remainder (2026-11-28)

- Base: `878507af8caf0ad2ce943479f247d60f7fb193dc`; branch: `lane-b/zero-remainder-fix`.
- Root cause: `_decision()` classified zero-notional reductions/exits as `MANUAL_REVIEW`, and `_close_wire_plan()` used `size or intent.copy_size`, replacing an explicit zero remainder with the original close size.
- Regressions added before the fix: zero-notional REDUCE/EXIT classification in `test_core_proportional_reduction.py`, plus zero remainder cases for both lagging and normal close planning in `test_core_standing_close_guard.py`.
- RED evidence: the proportional script ran 14 tests with 2 failing subtests (REDUCE and EXIT got `MANUAL_REVIEW`); the standing-close script ran 23 checks with 2 failures (lagging and normal close both re-expanded zero to the original size).
- Fix: zero-notional `MANUAL_REVIEW` applies only to ENTRY/ADD; REDUCE/EXIT retain `EXIT_ALLOWED`. `_close_wire_plan()` now uses the explicit `size` argument, including zero.
- Before baseline commands, from `_archive/hl_stage2`:
  - `& 'C:\Users\wigmore\AppData\Roaming\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe' test_core_proportional_reduction.py` — 13 passed, 0 failed.
  - `& 'C:\Users\wigmore\AppData\Roaming\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe' test_core_standing_close_guard.py` — 21 passed, 0 failed.
- After fix, from `_archive/hl_stage2`:
  - `& 'C:\Users\wigmore\AppData\Roaming\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe' test_core_proportional_reduction.py` — 14 passed, 0 failed.
  - `& 'C:\Users\wigmore\AppData\Roaming\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe' test_core_standing_close_guard.py` — 23 passed, 0 failed.
  - `& 'C:\Users\wigmore\AppData\Roaming\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe' test_core_close_to_target.py` — 24 passed, 0 failed.
  - `& 'C:\Users\wigmore\AppData\Roaming\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe' test_core_reduce_only_repair.py` — 5 passed, 0 failed.
- Total focused checks: baseline 34 passed, 0 failed across the two baseline scripts; after 66 passed, 0 failed across four scripts. The two added regressions were observed failing before the production edit and passing after it.
- Graphify blocker: `graphify-out/GRAPH_REPORT.md` reports graph commit `81c394bd` and does not index the current Core file. Queries `graphify_query.py 'MANUAL_REVIEW'` and `graphify_query.py 'zero remainder'` had no matches. I read graphify output before source; the stale graph did not provide current Core navigation.
- Environment blocker: the `python` shim could not launch; `uv` exposed an installed Python runtime, used directly for all test commands above. No blocker remains for the focused verification. No protected engine/scout files, `CONTROL_STATE.json`, wallet material, or environment files were opened or changed.

