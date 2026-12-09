# Build-3 per-rule invariant table — merged head

- **Head:** `f0e4b4159511db4db5ba7c21b08ed5056b19da75` (integ/final-20261208) — reviews named: R45 C2, R46 Q2, R50 D1+3 tests, R52 release guard
- **Counts:** 29 rows — COVERED 23 / COVERED-ON-BRANCH 3 / PARTIAL 1 / PENDING 2 / GAP 0
- **Date (UTC):** 2026-12-09T00:45:00Z
- Bound 1:1 to the Boss checklist IDs C1–C19, D1–D4, the ALERT rule and the later rulings that override them.
- Every COVERED row cites a test run in this pass or a script whose summary was read; PENDING means implementation exists but no test asserts the rule; GAP means the engine contradicts the rule.

| Rule ID | Rule (short) | Enforcing code (function, file:line) | Named test (file::test) | Runner + result | Status |
|---|---|---|---|---|---|
| C1 | Leader close always gets a follower close; never blocked by caps, margin, liquidity, cooldown, tolerance, CLOSE-only. | `_close_wire_plan` / close send path, Core | test_close_boss_rulings.py::test_boss_rulings_on_close_cross_zero_and_mismatch | 1 passed | COVERED |
| C2 | Close beats entry. | priority-close drain, Core | test_c2_close_before_entry_20261208.py (eb39b7c) | 2 tests OK; removing the priority drain => 2 failures (mutation red); independent Luna review R45 PASS | COVERED |
| C3 | Pure close needs no extra margin; reduce-only part first, remainder as entry. | reduce-only repair path, Core | test_core_reduce_only_repair.py | 1 passed | COVERED |
| C4 | Refused close rests at leader price, stays red until flat; leader flat + we not flat => queue close. | close defer / pending-close, Core; `escalate_stale_closes` Core:7373 | test_close_through_book_escalate_red.py; test_close_tolerance_20261208.py::test_stale_standing_close_escalates_once_and_remains_reserved | 1 passed; 11 passed (file) | COVERED |
| C5 | Close sends fill-proven owned size (sleeve cap); not reduce-only except exchange rule/size unknown; flat net => nothing; no ownership => nothing + alert; held close re-sent by owed queue. | `_close_wire_plan`, `_standing_filled_size`, Core | test_close_boss_rulings.py; test_close_held_no_ownership.py | 1 passed; 1 passed | COVERED |
| C6 | User-owned coins traded if the leader trades them; never adopt or close the Boss's own positions. | ownership gate, Core | test_leader_ownership_invariant.py::test_NOADOPT_pre_existing_position_not_adopted | 4 passed (file) | COVERED |
| C7 | Max 10 websocket wallets, 11th rejected loudly, extras poll, retired wallets labelled exiting. | wallet rows, SSOT | test_c7_exiting_label_red.py (lane/c7-exiting-label-20261208 @ 5da6a3fd082239b3a5abb27b02a3a7139b09f833) | TOTAL=4 FAILED=0; retired-with-position labelled Exiting, retired-without-position and active unchanged; screen_run4 86 passed, engine_gaps 24 passed (11-wallet refusal) | COVERED |
| C8 | Liquidity filter skips low-volume OPENS/ADDS only, never closes. | liquidity gate, Core | test_core_liquidity_gate.py (UNDER_FLOOR_BLOCKS_OPEN); test_xyz_liquidity_dex_aware_red.py | 22 checks, 0 failed (survey run) | COVERED |
| C9 | Scope: every perp the leader trades except spot; every skip needs a named reason. | scope/dex resolver, Core | test_c9_perp_dex_scope_red.py (branch test/c15-boss-dust-red-20261208 @ da6537db) | TOTAL=5 FAILED=0 | COVERED-ON-BRANCH |
| C10 | Entry price: follower mid no older than 5s else no order; default slippage 0.2%. | `SenderGateway._send_real` -> follower_mid; DEFAULT_SLIPPAGE_BPS Core:605; ConfigManager.marketable_bps() | test_c10_stale_mid.py + test_c10_default_slippage.py (branch test/red-c10-slippage-20261208 @ dcd37305) | 2 passed; 3 passed | COVERED-ON-BRANCH |
| C11 | Missed entry: take if same/better/within tolerance else rest limit at leader price + diff; no clock expiry. | missed-entry decision, Core | test_core_missed_entry_rule.py (direct); test_send_switch_rows_20261208.py::test_ENG017_missed_entry_rule | TOTAL=89 FAILED=0; 30 passed 2 skipped | COVERED |
| C12 | Netting: opposite leaders net like the exchange with per-leader attribution; never skip opposite entries. | ManualLedger sleeve netting, Core | test_leader_ownership_invariant.py::test_ENG018_opposite_entries_net_flat_both_sleeves_kept | 4 passed (file) | COVERED |
| C13 | Mainnet liquidation parity or better else skip. | liq parity class, Core | test_core_liq_parity.py | 10 checks, 0 failed (survey run) | COVERED |
| C14 | Close flip: send as leader sized; if no other sleeve on the asset, close the whole asset position. | flip handling, Core | test_c14_flat_flip_trim_20261208.py (c2c3033) | 8/8: flat closes whole sleeve 5.0 (residual 5.0 too), flip = close 5.0 + open 2.0, trim stays 1.0; mutations red (flip close 0.0, whole-sleeve 4.5) | COVERED |
| C15 | Dust: nothing left when the asset goes flat. | dust/carry handling, Core | test_c15_boss_dust_rule_red.py (branch test/c15-boss-dust-red-20261208 @ da6537db) | TOTAL=2 FAILED=0 | COVERED-ON-BRANCH |
| C16 | Speed: detection -> exchange reply <= 2s. | send-attempt timing fields, Core | no test reads both engine-recorded instants (see Pending) | — | PENDING |
| C17 | Replay: every leader fill ends copied/replayed/limit+diff/named skip; idempotent; UNRESOLVED=0 at any age. | replay/cursor path, Core | test_core_exit_replay_restart.py; test_core_stale_snapshot_replay.py (script) | 1 passed; script FAILED=0 | COVERED |
| C18 | 429s never pause entries. | 429 refusal + headroom, Core | test_c18_429_no_pause.py | 2 passed; RED on base: 8000 ms delay | COVERED |
| C19 | Mainnet only on the Boss's word. | network gate, Core | test_t1b_startup_orphan.py B10 (skips mainnet without confirmation, no cancel) | survey run (not re-run by coordinator) | COVERED |
| D1 | No patching around faults: loud error, no fallback on guessed state. | fail-closed guards, Core | test_d1_closes_only_degraded_20261208.py + test_d1_settings_must_be_object_20261208.py (1367703/4457011) | 7/7 + 6/6: unreadable settings => engine STARTS closes-only, entries blocked named, closes still send, SETTINGS_UNREADABLE rows raised, entries resume on clean read, operator OFF still blocks; neighbours d2 3 passed, fails_closed 13/13 | COVERED |
| D2 | Settings that exist are readable; a failed read is an engine fault. | load_json swallows exceptions Core:1376-1383; ConfigManager._load defaults Core:3247-3252 | test_d2_settings_read_failure_is_fault_red.py | 3 passed; corrupt raises SETTINGS_UNREADABLE, cycle aborts | COVERED |
| D3 | 24h testnet soak, zero missed closes, zero lost fills. | operational criterion | n/a — soak evidence, not a unit test | — | PENDING |
| D4 | Config persists outside the state folder. | LIVE_CONFIG_FILE = AUDIT_DIR/'live_config.json' Core:127; AUDIT_DIR default Core:120-124 | test_d4_config_outside_state_red.py | 4 passed; split-brain probe 3/3 configs identical; corrupt legacy => SETTINGS_UNREADABLE | COVERED |
| ALERT | Anything red in the banner also goes to Telegram once per fault until clear. | alert path: trading_stack/_tools/hl_monitor.py (not in git, live PID 33320) | test_alert_monitor_dedup.py against byte-identical vendor copy @ 5dbbc8f | TOTAL=10 FAILED=0: dedup per fault, re-arm on clear, retry after failed send, persist on success; LIVE ENV ABSENT so nothing has ever been sent; burst-on-first-send risk (live red_sent=[]) | PARTIAL |
| R-1207 | Close sizing = SLEEVE CAP ONLY, never above the leader's own opened qty. | sleeve cap in `_close_wire_plan`, Core | test_close_boss_rulings.py; test_close_lag_no_clamp.py | 1 passed; script PASS | COVERED |
| R-CONV | 2026-12-08: no converge / no self-heal; exact per-leader bookkeeping. | converge removed, Core | test_send_switch_rows_20261208.py::test_SW12_converge_deleted_no_self_initiated_orders | 30 passed 2 skipped | COVERED |
| R-TOL | 2026-12-08 tolerance: within = send; outside+profit = send; outside+not profit = rest at leader price + alert; leader close resolves rest. | close tolerance block, Core:7806-7812 (double-rest) and rest/send maths | test_close_tolerance_20261208.py (merged head) | 11 passed | COVERED |
| R-REPEAT | Leader never closes: rest stays reserved + 30-minute repeat alert. | `escalate_stale_closes` repeat gate Core:7373-7378 | test_close_tolerance_20261208.py::test_standing_close_alert_repeats_after_31_minutes; ..._repeats_again_after_another_31_minutes; ..._timestamp_survives_restart | 2 passed (named); 11 passed (file) | COVERED |
| R-DUP | Prevent a second resting order for the same close. | Core:7806-7812 | test_close_tolerance_20261208.py::test_duplicate_rest_is_not_placed_twice | 11 passed (file); mutation: guard off => two sends | COVERED |

## Pending / GAP detail

- **C7:** Cap, loud refusal and poll fallback exist and are cited; the branch's passing tests assert truncation/poll rather than the SystemExit message, and the 'exiting' label for retired wallets does not exist.
- **C16:** The engine records send-attempt timings but no test reads both the detection instant and the exchange-reply instant the engine itself wrote; the 2 s bound is therefore unmeasured.
- **D3:** Operational soak criterion — 24 h, zero missed closes, zero lost fills — proven by soak telemetry, not a unit test.
- **ALERT:** PARTIAL. The sender and its per-fault dedup DO exist, in trading_stack/_tools/hl_monitor.py (running as PID 33320), which is outside git: push_settings/push_env renames, telegram_push_text to api.telegram.org, collect_red_faults from live_integrity_status.json, and process_red_faults which sends only current-minus-previous keys, records a key ONLY after a successful send, and drops cleared keys (re-arm). Proven green under a stub (10/10) against a byte-identical vendored copy (sha256 e6c01fcb…). What is missing is the live environment: TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID are unset, so nothing has ever reached Telegram. BURST RISK: live red_sent is [] — the first cycle after the env is supplied will send one message per currently-red fault at once. Evidence: _archive/hl_stage2/ALERT_MONITOR_FINDING_20261208.md.

## Evidence (commands run by the coordinator in this pass)

Runner for every pytest file — one file per process, fresh env dir, Python 3.11, cwd `_archive/hl_stage2`:
```
env -u PYTHONPATH PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 TMP=<d> TMPDIR=<d> TEMP=<d> \
  HL_LIVE_AUDIT_DIR=<d>/audit HL_LIVE_ENV_FILE=/nonexistent HL_LIVE_WS_ENABLED=0 \
  HL_LIVE_HL_PRIVATE_KEY=0x<64 ones> HL_LEADER_NETWORK=testnet HL_FOLLOWER_NETWORK=testnet \
  C:/Users/wigmore/AppData/Local/Programs/Python/Python311/python.exe -m pytest <file> -q -p no:cacheprovider
```
- test_close_tolerance_20261208.py (merged head): 11 passed
- test_close_boss_rulings.py: 1 passed
- test_close_through_book_escalate_red.py: 1 passed
- test_close_held_no_ownership.py: 1 passed
- test_leader_ownership_invariant.py: 4 passed
- test_close_reservation_lifecycle_20261208.py: 13 passed
- test_close_reservation_release_20261208.py: 2 passed
- test_send_switch_rows_20261208.py: 30 passed, 2 skipped
- test_core_reduce_only_repair.py: 1 passed
- test_core_exit_replay_restart.py: 1 passed
- test_core_flip_real_dedupe.py: 21 passed
- test_core_missed_entry_rule.py (direct): TOTAL=89 FAILED=0
- test_core_network_and_global_controls.py (direct): TOTAL=69 FAILED=0
- test_core_liquidity_gate.py, test_core_liq_parity.py, test_core_headroom.py, test_core_dust_rules.py: survey lane runs, all FAILED=0

## Provenance

- Checklist text supplied by the controller on 2026-12-08; `ops/BOSS_RULES_CHECKLIST.md` does not exist in the repository nor on this machine.
- Precedence applied: 2026-12-07 sleeve-cap ruling; 2026-12-08 no-converge ruling; 2026-12-08 tolerance ruling; controller-confirmed reading that C1 is the send obligation while the tolerance ruling decides the form.
- Head is the merged soak candidate; it is NOT certified until the full per-file serial passes.
- Multi-file pytest invocations are invalid in this tree: the Core binds its paths at first import (see CONFTEST_MULTIFILE_FINDING.md).

## Resolved in this revision
- **C18** now COVERED at this head: test_c18_429_no_pause.py, 2 passed; RED on base showed the later entry pushed back 8000 ms.
- **D2** now COVERED at this head: corrupt settings raise SETTINGS_UNREADABLE and run_cycle aborts the cycle (no orders on stale config); absent file still defaults. Reviewer R38 PASS.

## Resolved in v8
- **D4** COVERED at this head: HL_LIVE_CONFIG_FILE override, default outside the state folder, one-time non-overwriting migration, and the UI takes the engine's resolution so the two cannot diverge. Split-brain probe identical in all three configurations; corrupt legacy config raises SETTINGS_UNREADABLE rather than defaulting.
- Two tests that seeded the legacy in-state path (test_core_engine_gaps.py, test_known_external_recon_rows.py) now set HL_LIVE_CONFIG_FILE; both green.

## Resolved in v9
- **C9** scope: COVERED-ON-BRANCH — test_c9_perp_dex_scope_red.py on test/c15-boss-dust-red-20261208 @ da6537db, TOTAL=5 FAILED=0 (default DEX in scope, spot excluded, named skip reasons).
- **C15** dust: COVERED-ON-BRANCH — test_c15_boss_dust_rule_red.py on the same branch, TOTAL=2 FAILED=0 (sub-lot residual held as a pending close rather than dropped).
- **C10** entry price: COVERED-ON-BRANCH — test_c10_stale_mid.py (2 passed) and test_c10_default_slippage.py (3 passed) on test/red-c10-slippage-20261208 @ dcd37305.
- **D4** config location: COVERED at this head (unchanged from v8; formal review R42 PASS, eight migration cases).
- **C16** speed remains PENDING (the verification thread keeps it at sender level). **ALERT** is PARTIAL, not a gap: sender proven under stub, live env pending the Boss.
- Note: the flake fix (test/flake-l7-threshold-v2-20261208 @ c79c088) is test-only and deliberately NOT merged, so the deployed engine code stays exactly 11b88ed.

## Resolved in v10
- **ALERT** moved from PENDING to **GAP** with a red test and a named gap document. It is not an engine change:
  the transport needs credentials the operator is still supplying, so a stubbed-green sender would be a false pass.
- Everything else is unchanged from v9: C9/C10/C15 bound to their branches, D4 covered by R42, C16 still PENDING at sender level.

## Resolved in v11
- **ALERT** re-classed from GAP to **PARTIAL** on the PC thread's monitor finding. My earlier 'no sender anywhere'
  was scoped to this repository and was wrong about the running system: the sender lives in
  trading_stack/_tools/hl_monitor.py (outside git, PID 33320). Branch test/alert-telegram-dedup-20261208 (47fb2ca)
  is retained as the core-side record but its GAP verdict is superseded by this row.
- The rule is proven at monitor level under a stub (10/10). The open item is environmental, not code: live
  credentials absent, plus the documented burst-on-first-send risk when they are supplied.

## KNOWN GAPS AT SOAK START (named, not hidden)
- **C2 close beats entry** — the ordering exists: closes are routed to `_prio_queues` (Core :11326) and
  `_drain_priority_inner` (:11509-11540) drains them before the next entry batch. But no test asserts
  close-before-entry, and the lane that was asked to write one returned without running anything. Unproven, so it
  does not count as closed.
- **C14 close flip, whole asset** — `_cap_close_wire_size` (:6916) caps a close to the leader's sleeve, which is the
  12-07 sleeve-cap ruling. The Boss's flip clause (no other sleeve on the asset => close the WHOLE asset position)
  is not asserted anywhere; `_recompute_net` (:4153) aggregates per coin, so the data to do it exists. Untested.
- **D1 zero orders on a named fault** — `SETTINGS_UNREADABLE` is raised (:1402) and proven raised, but nothing
  asserts the consequence that a live fault places zero orders. The guard is believed to hold; it is not proven.
- These three are recorded rather than papered over. None of them was changed tonight, so none can have
  introduced a regression into the soak build.

## Resolved in v12
- **C7** — the exiting label now exists and is proven (see row). This is the only engine/UI change merged tonight.
- **ALERT** stays PARTIAL: monitor sender proven under stub, live env still absent, burst-on-first-send risk documented.

## Resolved in v13
- **C2** close-beats-entry: COVERED by a real-path test with a red mutation (drain removed => 2 failures),
  independently reviewed (R45).
- **C14** flat / flip / trim: COVERED at the fill->intent builder, which is the layer that actually decides.
  My earlier 'real gap' call came from probing _close_wire_plan with a hand-built intent - the wrong layer -
  and is withdrawn: flat closes the whole sleeve (5.0), a flip closes 5.0 and opens 2.0, a trim stays 1.0.
- **D1** closes-only degraded start: COVERED per the Boss ruling. Unreadable settings no longer stop the
  engine; it starts, blocks entries with a named status, sends closes, raises SETTINGS_UNREADABLE rows and
  resumes entries when the file reads clean. An explicit operator OFF still blocks closes.
- Three tests that encoded the superseded 'raise on unreadable' contract were updated to the ruling, named:
  test_core_send_mode_fails_closed.py, test_d2_settings_read_failure_is_fault_red.py, test_d1_settings_must_be_object_20261208.py.
- **ALERT** remains PARTIAL (monitor sender proven under a stub; live env absent; burst-on-first-send documented).

## Reviews bound to this head
- R45 PASS C2 (test-only, drain mutation red). R46 PASS Q2 (settings-not-an-object). R50 PASS D1 closes-only
  degraded start + the three tests edited to the ruling (three mutations, all red). R52 PASS release self-merge
  guard (guard removed => red). R48/R49/R51 superseded or returned without a defect; each finding was closed.
