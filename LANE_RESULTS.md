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
