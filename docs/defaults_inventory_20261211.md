# Silent numeric defaults inventory (20261211)

Listed only. **No value was changed.** Coordinator request, 20261211 12:55Z.

Method: a regex over `fnum(...)`, `inum(...)`, `float(...)`, `int(...)` fallbacks and `os.getenv` defaults in `HL_Copy_App_SSOT.py` and `HL_Live_Copy_Service_Core.py`, with the enclosing function name.
Classification is heuristic, from the function name only. Each row needs a human check before any change.

Total rows: 416. Of these, 221 sit in functions whose names suggest the send, size or close path.

| file | line | function | default | class (heuristic) | source excerpt |
|---|---|---|---|---|---|
| HL_Copy_App_SSOT.py | 748 | _clean_wallet_config | `DEFAULT_NORM_BASE` | UI/STATUS/AUDIT (review) | `item["norm_base"] = max(1.0, fnum(cfg.get("norm_base"), DEFAULT_NORM_BASE))` |
| HL_Copy_App_SSOT.py | 750 | _clean_wallet_config | `DEFAULT_FIXED_NOTIONAL` | UI/STATUS/AUDIT (review) | `item["fixed_notional"] = max(0.01, fnum(cfg.get("fixed_notional"), DEFAULT_FIXED_NOTIONAL))` |
| HL_Copy_App_SSOT.py | 821 | load_ui_state | `DEFAULT_NORM_BASE` | UI/STATUS/AUDIT (review) | `raw = {"norm_base": fnum(raw, DEFAULT_NORM_BASE)}` |
| HL_Copy_App_SSOT.py | 832 | load_ui_state | `DEFAULT_NORM_BASE` | UI/STATUS/AUDIT (review) | `norm_base = max(1.0, fnum(raw.get("norm_base"), DEFAULT_NORM_BASE))` |
| HL_Copy_App_SSOT.py | 838 | load_ui_state | `DEFAULT_FIXED_NOTIONAL` | UI/STATUS/AUDIT (review) | `"fixed_notional": max(0.01, fnum(raw.get("fixed_notional"), DEFAULT_FIXED_NOTIONAL)),` |
| HL_Copy_App_SSOT.py | 840 | load_ui_state | `1.0` | UI/STATUS/AUDIT (review) | `"leader_equity_base": (max(1.0, fnum(raw.get("leader_equity_base"), 1.0)) if raw.get("leader_equity_base") not` |
| HL_Copy_App_SSOT.py | 841 | load_ui_state | `DEFAULT_FEE_BPS` | UI/STATUS/AUDIT (review) | `"fee_bps": max(0.0, fnum(raw.get("fee_bps"), DEFAULT_FEE_BPS)),` |
| HL_Copy_App_SSOT.py | 842 | load_ui_state | `DEFAULT_COPY_FRICTION_BPS` | UI/STATUS/AUDIT (review) | `"copy_friction_bps": max(0.0, fnum(raw.get("copy_friction_bps"), DEFAULT_COPY_FRICTION_BPS)),` |
| HL_Copy_App_SSOT.py | 859 | save_ui_state | `DEFAULT_NORM_BASE` | UI/STATUS/AUDIT (review) | `merged["norm_base"] = max(1.0, fnum(merged.get("norm_base"), DEFAULT_NORM_BASE))` |
| HL_Copy_App_SSOT.py | 864 | save_ui_state | `DEFAULT_FEE_BPS` | UI/STATUS/AUDIT (review) | `merged["fee_bps"] = max(0.0, fnum(merged.get("fee_bps"), DEFAULT_FEE_BPS))` |
| HL_Copy_App_SSOT.py | 865 | save_ui_state | `DEFAULT_COPY_FRICTION_BPS` | UI/STATUS/AUDIT (review) | `merged["copy_friction_bps"] = max(0.0, fnum(merged.get("copy_friction_bps"), DEFAULT_COPY_FRICTION_BPS))` |
| HL_Copy_App_SSOT.py | 935 | _global_controls_for_ui | `100.0` | UI/STATUS/AUDIT (review) | `out["close_diff_alert_bps"] = _pct * 100.0 if _pct > 0 else fnum(os.getenv("HL_LIVE_CLOSE_DIFF_ALERT_BPS"), 10` |
| HL_Copy_App_SSOT.py | 1233 | _engine_ws_enabled | `ENV:HL_SCREEN_ENGINE_STALE_SEC=180` | UI/STATUS/AUDIT (review) | `ENGINE_STALE_SEC = float(os.getenv("HL_SCREEN_ENGINE_STALE_SEC", "180"))` |
| HL_Copy_App_SSOT.py | 1407 | _build_health_summary | `3600_000` | UI/STATUS/AUDIT (review) | `active_from = max(inum(st.get("started_at_ms")), now_ms - int(fnum(os.getenv("HL_LIVE_ACTIVE_INTEGRITY_WINDOW_` |
| HL_Copy_App_SSOT.py | 1426 | _build_health_summary | `300_000` | UI/STATUS/AUDIT (review) | `rej_from = now_ms - int(fnum(os.getenv("HL_SCREEN_REJECT_WINDOW_MS"), 300_000))` |
| HL_Copy_App_SSOT.py | 1431 | _build_health_summary | `5` | UI/STATUS/AUDIT (review) | `reject_burst = rejects >= int(fnum(os.getenv("HL_SCREEN_REJECT_BURST_COUNT"), 5))` |
| HL_Copy_App_SSOT.py | 1439 | _build_health_summary | `120_000` | UI/STATUS/AUDIT (review) | `ws_dead = ws_degraded and now_ms - ws_last_alive > int(fnum(os.getenv("HL_SCREEN_WS_DEAD_MS"), 120_000))` |
| HL_Copy_App_SSOT.py | 1686 | _live_audit_summary_full | `ENV:HL_LIVE_AUTO_SEND_WALLET=` | UI/STATUS/AUDIT (review) | `_auto_send_filter = os.getenv("HL_LIVE_AUTO_SEND_WALLET", "").lower().strip()` |
| HL_Copy_App_SSOT.py | 2122 | _public_account_address | `ENV:HL_USER_WALLET=` | SEND/SIZE/CLOSE PATH (review) | `account = _local_env_value("HL_LIVE_HL_ACCOUNT_ADDRESS") or os.getenv("HL_USER_WALLET", "").strip() or _local_` |
| HL_Copy_App_SSOT.py | 4784 | parse_raw_fill_row | `-1` | UI/STATUS/AUDIT (review) | `shard_id=inum(row.get("shard_id"), -1),` |
| HL_Copy_App_SSOT.py | 5782 | build_portfolio_history | `DEFAULT_NORM_BASE` | UI/STATUS/AUDIT (review) | `wallet_allocs = {str(r.get("wallet")): fnum(r.get("alloc"), DEFAULT_NORM_BASE) for r in portfolio_rows}` |
| HL_Copy_App_SSOT.py | 6159 | active_wallet_row | `0` | UI/STATUS/AUDIT (review) | `return any(inum(row.get(k), 0) > 0 for k in ("fill_count", "entry_count", "exit_count", "open_position_count")` |
| HL_Copy_App_SSOT.py | 6341 | validate_render_contract | `DEFAULT_NORM_BASE` | UI/STATUS/AUDIT (review) | `norm_base = fnum(ui.get("norm_base"), DEFAULT_NORM_BASE)` |
| HL_Copy_App_SSOT.py | 6400 | validate_render_contract | `0` | UI/STATUS/AUDIT (review) | `exit_count = inum(r.get("exit_count"), 0)` |
| HL_Copy_App_SSOT.py | 6401 | validate_render_contract | `0` | UI/STATUS/AUDIT (review) | `if exit_count == 0 and inum(r.get("entry_notional_count"), 0) > 0:` |
| HL_Copy_App_SSOT.py | 6403 | validate_render_contract | `DEFAULT_FEE_BPS` | UI/STATUS/AUDIT (review) | `fee_bps = fnum(ui.get("fee_bps"), DEFAULT_FEE_BPS)` |
| HL_Copy_App_SSOT.py | 6404 | validate_render_contract | `DEFAULT_COPY_FRICTION_BPS` | UI/STATUS/AUDIT (review) | `copy_bps = fee_bps + fnum(ui.get("copy_friction_bps"), DEFAULT_COPY_FRICTION_BPS)` |
| HL_Copy_App_SSOT.py | 6606 | render_chart | `0.0` | UI/STATUS/AUDIT (review) | `alloc = fnum(p.get("alloc"), fnum(copy_block.get("alloc"), 0.0))` |
| HL_Copy_App_SSOT.py | 6900 | render_home | `DEFAULT_NORM_BASE` | UI/STATUS/AUDIT (review) | `base = fnum(ui.get("norm_base"), DEFAULT_NORM_BASE)` |
| HL_Copy_App_SSOT.py | 6983 | th | `DEFAULT_FIXED_NOTIONAL` | UI/STATUS/AUDIT (review) | `return banner + HTML_TEMPLATE.format(updated=state.get("updated_at", ""), norm=base, mode=html.escape(engine_s` |
| HL_Copy_App_SSOT.py | 6983 | th | `DEFAULT_FEE_BPS` | UI/STATUS/AUDIT (review) | `return banner + HTML_TEMPLATE.format(updated=state.get("updated_at", ""), norm=base, mode=html.escape(engine_s` |
| HL_Copy_App_SSOT.py | 6983 | th | `DEFAULT_COPY_FRICTION_BPS` | UI/STATUS/AUDIT (review) | `return banner + HTML_TEMPLATE.format(updated=state.get("updated_at", ""), norm=base, mode=html.escape(engine_s` |
| HL_Copy_App_SSOT.py | 7000 | wallet_lead_copy_counts | `0` | SEND/SIZE/CLOSE PATH (review) | `lead_fills = inum(row.get("fill_count"), 0)` |
| HL_Copy_App_SSOT.py | 7003 | wallet_lead_copy_counts | `0` | SEND/SIZE/CLOSE PATH (review) | `lead_exits = inum(row.get("exit_count"), 0)` |
| HL_Copy_App_SSOT.py | 7010 | wallet_lead_copy_counts | `0` | SEND/SIZE/CLOSE PATH (review) | `lead_pos = copy_pos = inum(row.get("open_position_count"), 0)` |
| HL_Copy_App_SSOT.py | 7041 | render_row | `DEFAULT_FIXED_NOTIONAL` | UI/STATUS/AUDIT (review) | `eff_base = fnum(r.get("effective_norm_base"), fnum(r.get("alloc"), base)); eff_fixed = fnum(r.get("effective_f` |
| HL_Copy_App_SSOT.py | 7044 | render_row | `0` | UI/STATUS/AUDIT (review) | `no_closed_trades = inum(r.get("exit_count"), 0) == 0` |
| HL_Copy_App_SSOT.py | 7058 | render_row | `DEFAULT_NORM_BASE` | UI/STATUS/AUDIT (review) | `user_base = max(1.0, fnum(ui.get("user_norm_base"), fnum(ui.get("norm_base"), DEFAULT_NORM_BASE)))` |
| HL_Copy_App_SSOT.py | 8349 | ms | `DEFAULT_NORM_BASE` | UI/STATUS/AUDIT (review) | `f"<div class='metric-line'><span>LEAD DD</span><b class='neg'>{format_dd(get_current_dd(lead, curve, 'lead'), ` |
| HL_Copy_App_SSOT.py | 8350 | ms | `DEFAULT_NORM_BASE` | UI/STATUS/AUDIT (review) | `f"<div class='metric-line'><span>COPY DD</span><b class='neg'>{format_dd(get_current_dd(copy, curve, 'copy'), ` |
| HL_Copy_App_SSOT.py | 8351 | ms | `DEFAULT_NORM_BASE` | UI/STATUS/AUDIT (review) | `f"<div class='metric-line'><span>LEAD MAXDD</span><b class='neg'>{format_dd(get_max_dd(lead, curve, 'lead'), f` |
| HL_Copy_App_SSOT.py | 8352 | ms | `DEFAULT_NORM_BASE` | UI/STATUS/AUDIT (review) | `f"<div class='metric-line'><span>COPY MAXDD</span><b class='neg'>{format_dd(get_max_dd(copy, curve, 'copy'), f` |
| HL_Copy_App_SSOT.py | 8626 | get_integrity_rows | `3600_000` | UI/STATUS/AUDIT (review) | `active_from = max(inum(service.get("started_at_ms")), now_ms - int(fnum(os.getenv("HL_LIVE_ACTIVE_INTEGRITY_WI` |
| HL_Copy_App_SSOT.py | 8764 | get_integrity_rows | `ENV:HL_BANNER_WRITE_INTERVAL_SEC=30` | UI/STATUS/AUDIT (review) | `BANNER_WRITE_INTERVAL_SEC = float(os.getenv("HL_BANNER_WRITE_INTERVAL_SEC", "30"))` |
| HL_Live_Copy_Service_Core.py | 154 | _cycle_telemetry | `5.0` | UI/STATUS/AUDIT (review) | `budget_ms = int(fnum(os.getenv("HL_LIVE_RECON_CYCLE_BUDGET_SEC"), 5.0) * 1000)` |
| HL_Live_Copy_Service_Core.py | 224 | _cycle_ms_stats | `ENV:HL_USER_WALLET=` | UI/STATUS/AUDIT (review) | `USER_WALLET = os.getenv("HL_USER_WALLET", "").strip().lower()` |
| HL_Live_Copy_Service_Core.py | 404 | stale | `2.0` | UI/STATUS/AUDIT (review) | `or utc_now_ms() - m["ms"] > int(fnum(os.getenv("HL_LIVE_MIDS_CACHE_TTL_SEC"), 2.0) * 1000))` |
| HL_Live_Copy_Service_Core.py | 414 | stale | `0.0` | UI/STATUS/AUDIT (review) | `if fnum(value, 0.0) > 0 and math.isfinite(fnum(value, 0.0)):` |
| HL_Live_Copy_Service_Core.py | 414 | stale | `0.0` | UI/STATUS/AUDIT (review) | `if fnum(value, 0.0) > 0 and math.isfinite(fnum(value, 0.0)):` |
| HL_Live_Copy_Service_Core.py | 415 | stale | `0.0` | UI/STATUS/AUDIT (review) | `out[str(key).upper()] = fnum(value, 0.0)` |
| HL_Live_Copy_Service_Core.py | 420 | stale | `5.0` | UI/STATUS/AUDIT (review) | `if not m["ms"] or now - m["ms"] > int(fnum(os.getenv("HL_LIVE_MIDS_MAX_AGE_SEC"), 5.0) * 1000):` |
| HL_Live_Copy_Service_Core.py | 453 | leader_mid | `5.0` | SEND/SIZE/CLOSE PATH (review) | `ttl_ms = (int(fnum(os.getenv("HL_LIVE_MIDS_MAX_AGE_SEC"), 5.0) * 1000) if use_cached` |
| HL_Live_Copy_Service_Core.py | 454 | leader_mid | `2.0` | SEND/SIZE/CLOSE PATH (review) | `else int(fnum(os.getenv("HL_LIVE_MIDS_CACHE_TTL_SEC"), 2.0) * 1000))` |
| HL_Live_Copy_Service_Core.py | 464 | leader_mid | `0.0` | SEND/SIZE/CLOSE PATH (review) | `if fnum(value, 0.0) > 0 and math.isfinite(fnum(value, 0.0)):` |
| HL_Live_Copy_Service_Core.py | 464 | leader_mid | `0.0` | SEND/SIZE/CLOSE PATH (review) | `if fnum(value, 0.0) > 0 and math.isfinite(fnum(value, 0.0)):` |
| HL_Live_Copy_Service_Core.py | 465 | leader_mid | `0.0` | SEND/SIZE/CLOSE PATH (review) | `out[str(key).upper()] = fnum(value, 0.0)` |
| HL_Live_Copy_Service_Core.py | 468 | leader_mid | `5.0` | SEND/SIZE/CLOSE PATH (review) | `if not m["ms"] or now - m["ms"] > int(fnum(os.getenv("HL_LIVE_MIDS_MAX_AGE_SEC"), 5.0) * 1000):` |
| HL_Live_Copy_Service_Core.py | 475 | close_diff_alert_bps | `100.0` | SEND/SIZE/CLOSE PATH (review) | `return pct * 100.0 if pct > 0 else fnum(os.getenv("HL_LIVE_CLOSE_DIFF_ALERT_BPS"), 100.0)` |
| HL_Live_Copy_Service_Core.py | 504 | already_closed_late_entries | `60000` | SEND/SIZE/CLOSE PATH (review) | `late_ms = max(0, int(fnum(os.getenv("HL_LIVE_CATCHUP_NET_AGE_MS"), 60000)))` |
| HL_Live_Copy_Service_Core.py | 506 | already_closed_late_entries | `0` | SEND/SIZE/CLOSE PATH (review) | `for f in sorted(fills, key=lambda x: (int(fnum(x.timestamp_ms, 0)), x.leader_fill_id)):` |
| HL_Live_Copy_Service_Core.py | 516 | already_closed_late_entries | `0.0` | SEND/SIZE/CLOSE PATH (review) | `s = fnum(start, 0.0)` |
| HL_Live_Copy_Service_Core.py | 521 | already_closed_late_entries | `0` | SEND/SIZE/CLOSE PATH (review) | `if opens and now_ms - int(fnum(f.timestamp_ms, 0)) > late_ms:` |
| HL_Live_Copy_Service_Core.py | 529 | _chain_sorted | `0` | UI/STATUS/AUDIT (review) | `ordered = sorted(group, key=lambda x: (int(fnum(x.timestamp_ms, 0)), x.leader_fill_id))` |
| HL_Live_Copy_Service_Core.py | 534 | _chain_sorted | `0` | UI/STATUS/AUDIT (review) | `while j < len(ordered) and int(fnum(ordered[j].timestamp_ms, 0)) == int(fnum(ordered[i].timestamp_ms, 0)):` |
| HL_Live_Copy_Service_Core.py | 534 | _chain_sorted | `0` | UI/STATUS/AUDIT (review) | `while j < len(ordered) and int(fnum(ordered[j].timestamp_ms, 0)) == int(fnum(ordered[i].timestamp_ms, 0)):` |
| HL_Live_Copy_Service_Core.py | 565 | collapse_stale_runs | `600000` | UI/STATUS/AUDIT (review) | `age_ms = max(0, int(fnum(os.getenv("HL_LIVE_CATCHUP_COLLAPSE_AGE_MS"), 600000)))` |
| HL_Live_Copy_Service_Core.py | 569 | collapse_stale_runs | `0` | UI/STATUS/AUDIT (review) | `if (f.source != "POLL" or now_ms - int(fnum(f.timestamp_ms, 0)) <= age_ms` |
| HL_Live_Copy_Service_Core.py | 622 | close_run | `0` | SEND/SIZE/CLOSE PATH (review) | `out.sort(key=lambda x: (int(fnum(x.timestamp_ms, 0)), x.leader_fill_id))` |
| HL_Live_Copy_Service_Core.py | 638 | sender_key_check | `ENV:HL_LIVE_HL_PRIVATE_KEY=` | SEND/SIZE/CLOSE PATH (review) | `key = os.getenv("HL_LIVE_HL_PRIVATE_KEY", "").strip()` |
| HL_Live_Copy_Service_Core.py | 647 | sender_key_check | `ENV:HL_LIVE_HL_ACCOUNT_ADDRESS=` | SEND/SIZE/CLOSE PATH (review) | `account = normalise_wallet(os.getenv("HL_LIVE_HL_ACCOUNT_ADDRESS", "").strip() or signer)` |
| HL_Live_Copy_Service_Core.py | 664 | sender_key_check | `ENV:HL_LIVE_DEFAULT_FIXED_NOTIONAL=10` | SEND/SIZE/CLOSE PATH (review) | `DEFAULT_FIXED_NOTIONAL = float(os.getenv("HL_LIVE_DEFAULT_FIXED_NOTIONAL", "10"))` |
| HL_Live_Copy_Service_Core.py | 665 | sender_key_check | `ENV:HL_LIVE_MIN_NOTIONAL=10` | SEND/SIZE/CLOSE PATH (review) | `DEFAULT_MIN_NOTIONAL = float(os.getenv("HL_LIVE_MIN_NOTIONAL", "10"))` |
| HL_Live_Copy_Service_Core.py | 666 | sender_key_check | `ENV:HL_LIVE_MARKETABLE_BPS=25` | SEND/SIZE/CLOSE PATH (review) | `DEFAULT_MARKETABLE_BPS = float(os.getenv("HL_LIVE_MARKETABLE_BPS", "25"))` |
| HL_Live_Copy_Service_Core.py | 668 | sender_key_check | `ENV:HL_LIVE_MAX_CLOSE_ADVERSE_DIFF_PCT=0.25` | SEND/SIZE/CLOSE PATH (review) | `DEFAULT_MAX_CLOSE_ADVERSE_DIFF_PCT = float(os.getenv("HL_LIVE_MAX_CLOSE_ADVERSE_DIFF_PCT", "0.25"))` |
| HL_Live_Copy_Service_Core.py | 669 | sender_key_check | `ENV:HL_LIVE_HTTP_TIMEOUT_SEC=3` | SEND/SIZE/CLOSE PATH (review) | `HTTP_TIMEOUT_SEC = float(os.getenv("HL_LIVE_HTTP_TIMEOUT_SEC", "3"))` |
| HL_Live_Copy_Service_Core.py | 671 | sender_key_check | `ENV:HL_LIVE_POLL_OVERLAP_MS=300000` | SEND/SIZE/CLOSE PATH (review) | `POLL_OVERLAP_MS = int(os.getenv("HL_LIVE_POLL_OVERLAP_MS", "300000"))` |
| HL_Live_Copy_Service_Core.py | 674 | sender_key_check | `ENV:HL_LIVE_COPY_POLL_HOT_OVERLAP_MS=20000` | SEND/SIZE/CLOSE PATH (review) | `COPY_POLL_HOT_OVERLAP_MS = int(os.getenv("HL_LIVE_COPY_POLL_HOT_OVERLAP_MS", "20000"))` |
| HL_Live_Copy_Service_Core.py | 675 | sender_key_check | `ENV:HL_LIVE_COPY_POLL_SWEEP_SEC=60` | SEND/SIZE/CLOSE PATH (review) | `COPY_POLL_SWEEP_SEC = float(os.getenv("HL_LIVE_COPY_POLL_SWEEP_SEC", "60"))` |
| HL_Live_Copy_Service_Core.py | 678 | sender_key_check | `ENV:HL_LIVE_COPY_FILL_UNKNOWN_OID_GRACE_MS=10000` | SEND/SIZE/CLOSE PATH (review) | `COPY_FILL_UNKNOWN_OID_GRACE_MS = int(os.getenv("HL_LIVE_COPY_FILL_UNKNOWN_OID_GRACE_MS", "10000"))` |
| HL_Live_Copy_Service_Core.py | 755 | __exit__ | `ENV:HL_LIVE_LEADER_POLL_OVERLAP_MS=30000` | UI/STATUS/AUDIT (review) | `LEADER_POLL_OVERLAP_MS = int(os.getenv("HL_LIVE_LEADER_POLL_OVERLAP_MS", "30000"))` |
| HL_Live_Copy_Service_Core.py | 757 | __exit__ | `ENV:HL_LIVE_POLL_MAX_PAGES_PER_WALLET=40` | UI/STATUS/AUDIT (review) | `POLL_MAX_PAGES_PER_WALLET = int(os.getenv("HL_LIVE_POLL_MAX_PAGES_PER_WALLET", "40"))` |
| HL_Live_Copy_Service_Core.py | 758 | __exit__ | `ENV:HL_LIVE_WS_MAX_WALLETS=10` | UI/STATUS/AUDIT (review) | `MAX_WALLETS = int(os.getenv("HL_LIVE_WS_MAX_WALLETS", "10"))` |
| HL_Live_Copy_Service_Core.py | 759 | __exit__ | `ENV:HL_LIVE_POSITION_EPSILON=1e-9` | UI/STATUS/AUDIT (review) | `POSITION_EPSILON = float(os.getenv("HL_LIVE_POSITION_EPSILON", "1e-9"))` |
| HL_Live_Copy_Service_Core.py | 760 | __exit__ | `ENV:HL_LIVE_STALE_REPLAY_GRACE_MS=5000` | UI/STATUS/AUDIT (review) | `STALE_REPLAY_GRACE_MS = int(os.getenv("HL_LIVE_STALE_REPLAY_GRACE_MS", "5000"))` |
| HL_Live_Copy_Service_Core.py | 770 | _lock_for | `ENV:HL_LIVE_LOCK_DIAG_SEC=0.15` | UI/STATUS/AUDIT (review) | `_LOCK_DIAG_SEC = float(os.getenv("HL_LIVE_LOCK_DIAG_SEC", "0.15"))  # an audit append that waits longer than t` |
| HL_Live_Copy_Service_Core.py | 776 | _lock_for | `ENV:HL_LIVE_AUDIT_LOCK_WAIT_SEC=2.0` | UI/STATUS/AUDIT (review) | `_ORDINARY_LOCK_WAIT_SEC = float(os.getenv("HL_LIVE_AUDIT_LOCK_WAIT_SEC", "2.0"))` |
| HL_Live_Copy_Service_Core.py | 881 | leader_timing_columns | `0` | UI/STATUS/AUDIT (review) | `ts = int(fnum(getattr(fill, "timestamp_ms", 0), 0))` |
| HL_Live_Copy_Service_Core.py | 882 | leader_timing_columns | `0` | UI/STATUS/AUDIT (review) | `recv = int(fnum(getattr(fill, "ws_received_ms", 0), 0))` |
| HL_Live_Copy_Service_Core.py | 1055 | classify_send_lifecycle | `0.0` | SEND/SIZE/CLOSE PATH (review) | `before = fnum(getattr(intent, "wallet_position_before", None), 0.0)` |
| HL_Live_Copy_Service_Core.py | 1057 | classify_send_lifecycle | `0.0` | SEND/SIZE/CLOSE PATH (review) | `size = fnum(getattr(intent, "copy_size", None), 0.0)` |
| HL_Live_Copy_Service_Core.py | 1241 | _defer_max_sec | `0.0` | UI/STATUS/AUDIT (review) | `return fnum(os.getenv("HL_LIVE_DEFER_MAX_SEC"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 1252 | _validated_truth_stale_reason | `0` | UI/STATUS/AUDIT (review) | `stamp = int(fnum(raw, 0))` |
| HL_Live_Copy_Service_Core.py | 1253 | _validated_truth_stale_reason | `ENV:HL_LIVE_COPY_POLL_ENTRY_BLOCK_MS=300000` | UI/STATUS/AUDIT (review) | `limit_ms = int(os.getenv("HL_LIVE_COPY_POLL_ENTRY_BLOCK_MS", "300000"))` |
| HL_Live_Copy_Service_Core.py | 1265 | _validated_truth_stale_reason | `ENV:HL_LIVE_SNAPSHOT_ID_GRACE_MS=20000` | UI/STATUS/AUDIT (review) | `grace_ms = int(os.getenv("HL_LIVE_SNAPSHOT_ID_GRACE_MS", "20000"))` |
| HL_Live_Copy_Service_Core.py | 1289 | read_leader_poll_cursors | `0` | SEND/SIZE/CLOSE PATH (review) | `return {str(k): int(fnum(v, 0)) for k, v in raw.items()}` |
| HL_Live_Copy_Service_Core.py | 1320 | stale_snapshot_replay_reason | `0` | SEND/SIZE/CLOSE PATH (review) | `leader_ts = int(fnum(getattr(fill, "timestamp_ms", 0), 0))` |
| HL_Live_Copy_Service_Core.py | 1321 | stale_snapshot_replay_reason | `0` | SEND/SIZE/CLOSE PATH (review) | `raw_created_at_ms = int(fnum(raw.get("created_at_ms"), 0))` |
| HL_Live_Copy_Service_Core.py | 1656 | ensure_csv_header | `ENV:HL_LIVE_AUDIT_ROTATE_KEEP=10` | UI/STATUS/AUDIT (review) | `AUDIT_ROTATE_KEEP = int(os.getenv("HL_LIVE_AUDIT_ROTATE_KEEP", "10"))` |
| HL_Live_Copy_Service_Core.py | 2082 | read_csv_rows | `ENV:HL_LIVE_SEND_ROWS_WINDOW=5000` | UI/STATUS/AUDIT (review) | `_SEND_ROWS_WINDOW = int(os.getenv("HL_LIVE_SEND_ROWS_WINDOW", "5000"))` |
| HL_Live_Copy_Service_Core.py | 2083 | read_csv_rows | `ENV:HL_LIVE_SEND_OID_INDEX_MAX=50000` | UI/STATUS/AUDIT (review) | `_SEND_OID_INDEX_MAX = int(os.getenv("HL_LIVE_SEND_OID_INDEX_MAX", "50000"))  # newest orders; a resting limit ` |
| HL_Live_Copy_Service_Core.py | 2328 | xyz_fill_after_position | `0.0` | SEND/SIZE/CLOSE PATH (review) | `start = fnum(raw_fill.get("startPosition"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 2346 | xyz_observation_preferred | `0` | SEND/SIZE/CLOSE PATH (review) | `cand_ts = int(fnum(candidate.get("timestamp_ms"), 0))` |
| HL_Live_Copy_Service_Core.py | 2347 | xyz_observation_preferred | `0` | SEND/SIZE/CLOSE PATH (review) | `prior_ts = int(fnum(prior.get("timestamp_ms"), 0))` |
| HL_Live_Copy_Service_Core.py | 2350 | xyz_observation_preferred | `0.0` | SEND/SIZE/CLOSE PATH (review) | `cand_size = fnum(candidate.get("signed_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 2351 | xyz_observation_preferred | `0.0` | SEND/SIZE/CLOSE PATH (review) | `prior_size = fnum(prior.get("signed_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 2389 | update_xyz_position_state_from_fills | `0.0` | SEND/SIZE/CLOSE PATH (review) | `"startPosition": fnum(raw.get("startPosition"), 0.0),` |
| HL_Live_Copy_Service_Core.py | 2401 | update_xyz_position_state_from_fills | `0.0` | SEND/SIZE/CLOSE PATH (review) | `"signed_size": fnum(obs.get("signed_size"), 0.0),` |
| HL_Live_Copy_Service_Core.py | 2402 | update_xyz_position_state_from_fills | `0` | SEND/SIZE/CLOSE PATH (review) | `"timestamp_ms": int(fnum(obs.get("timestamp_ms"), 0)),` |
| HL_Live_Copy_Service_Core.py | 2409 | update_xyz_position_state_from_fills | `0.0` | SEND/SIZE/CLOSE PATH (review) | `"startPosition": fnum(obs.get("startPosition"), 0.0),` |
| HL_Live_Copy_Service_Core.py | 2410 | update_xyz_position_state_from_fills | `0.0` | SEND/SIZE/CLOSE PATH (review) | `"fill_size": abs(fnum(obs.get("fill_size"), 0.0)),` |
| HL_Live_Copy_Service_Core.py | 2411 | update_xyz_position_state_from_fills | `0.0` | SEND/SIZE/CLOSE PATH (review) | `"fill_price": fnum(obs.get("fill_price"), 0.0),` |
| HL_Live_Copy_Service_Core.py | 2444 | xyz_state_positions | `0.0` | SEND/SIZE/CLOSE PATH (review) | `size = fnum(row.get("signed_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 2494 | build_live_integrity_status | `ENV:HL_LIVE_COPY_FILL_PENDING_GRACE_MS=600000` | UI/STATUS/AUDIT (review) | `pending_grace_ms = int(os.getenv("HL_LIVE_COPY_FILL_PENDING_GRACE_MS", "600000"))` |
| HL_Live_Copy_Service_Core.py | 2497 | build_live_integrity_status | `ENV:HL_LIVE_LATENCY_INTEGRITY_WINDOW_MS=90000` | UI/STATUS/AUDIT (review) | `latency_warning_window_ms = int(os.getenv("HL_LIVE_LATENCY_INTEGRITY_WINDOW_MS", "90000"))` |
| HL_Live_Copy_Service_Core.py | 2518 | build_live_integrity_status | `0` | UI/STATUS/AUDIT (review) | `if _prev is None or fnum(_r.get("created_at_ms"), 0) >= fnum(_prev.get("created_at_ms"), 0):` |
| HL_Live_Copy_Service_Core.py | 2518 | build_live_integrity_status | `0` | UI/STATUS/AUDIT (review) | `if _prev is None or fnum(_r.get("created_at_ms"), 0) >= fnum(_prev.get("created_at_ms"), 0):` |
| HL_Live_Copy_Service_Core.py | 2520 | build_live_integrity_status | `120.0` | UI/STATUS/AUDIT (review) | `unresolved_grace_ms = int(fnum(os.getenv("HL_LIVE_PENDING_SEND_GRACE_SEC"), 120.0) * 1000)` |
| HL_Live_Copy_Service_Core.py | 2535 | build_live_integrity_status | `0` | UI/STATUS/AUDIT (review) | `restart_ms = int(fnum(service_state.get("started_at_ms"), 0))` |
| HL_Live_Copy_Service_Core.py | 2537 | row_ms | `0` | UI/STATUS/AUDIT (review) | `raw_ms = int(fnum(row.get("created_at_ms"), 0))` |
| HL_Live_Copy_Service_Core.py | 2608 | _manual_sleeve_exists | `0.0` | UI/STATUS/AUDIT (review) | `return abs(fnum(sleeve.get("signed_size"), 0.0)) > 1e-12` |
| HL_Live_Copy_Service_Core.py | 2794 | _resting_join_filled | `0.0` | SEND/SIZE/CLOSE PATH (review) | `size = fnum(m.group(2), 0.0)` |
| HL_Live_Copy_Service_Core.py | 2795 | _resting_join_filled | `0.0` | SEND/SIZE/CLOSE PATH (review) | `filled = sum(fnum(f.get("fill_size"), 0.0) for f in fills if str(f.get("exchange_order_id") or "").strip() == ` |
| HL_Live_Copy_Service_Core.py | 2879 | _resting_join_filled | `0.0` | SEND/SIZE/CLOSE PATH (review) | `wallet_position_before = fnum(row.get("wallet_position_before"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 3109 | _resting_join_filled | `0.0` | SEND/SIZE/CLOSE PATH (review) | `signed = fnum(pos.get("signed_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 3123 | _resting_join_filled | `0.0` | SEND/SIZE/CLOSE PATH (review) | `manual_by_coin[coin_key] = {"signed_size": fnum(pos.get("signed_size"), 0.0)}` |
| HL_Live_Copy_Service_Core.py | 3128 | _resting_join_filled | `0.0` | SEND/SIZE/CLOSE PATH (review) | `exchange_size = fnum(exchange_positions.get(coin), 0.0)` |
| HL_Live_Copy_Service_Core.py | 3132 | _resting_join_filled | `0.0` | SEND/SIZE/CLOSE PATH (review) | `manual_size = fnum(manual_row.get("signed_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 3685 | follower_leverage | `3.0` | SEND/SIZE/CLOSE PATH (review) | `return max(1, int(fnum(self.global_controls.get("follower_leverage"), 3.0) or 3))` |
| HL_Live_Copy_Service_Core.py | 3690 | liq_parity_enabled | `ENV:HL_LIVE_LIQ_PARITY=` | SEND/SIZE/CLOSE PATH (review) | `env = str(os.getenv("HL_LIVE_LIQ_PARITY", "")).strip()` |
| HL_Live_Copy_Service_Core.py | 3821 | min_notional | `DEFAULT_MIN_NOTIONAL` | SEND/SIZE/CLOSE PATH (review) | `return max(0.0, fnum(self.global_controls.get("min_notional"), DEFAULT_MIN_NOTIONAL))` |
| HL_Live_Copy_Service_Core.py | 3824 | max_total_exposure | `0.0` | SEND/SIZE/CLOSE PATH (review) | `return max(0.0, fnum(self.global_controls.get("max_total_live_exposure_usd"), 0.0))` |
| HL_Live_Copy_Service_Core.py | 3827 | max_asset_directional_exposure | `0.0` | SEND/SIZE/CLOSE PATH (review) | `return max(0.0, fnum(self.global_controls.get("max_asset_directional_exposure_usd"), 0.0))` |
| HL_Live_Copy_Service_Core.py | 3830 | max_daily_loss | `0.0` | UI/STATUS/AUDIT (review) | `return max(0.0, fnum(self.global_controls.get("max_daily_loss_usd"), 0.0))` |
| HL_Live_Copy_Service_Core.py | 3854 | _by_fill_rank | `ENV:HL_LIVE_WS_RANK_CSV=` | UI/STATUS/AUDIT (review) | `path = str(os.getenv("HL_LIVE_WS_RANK_CSV", "") or "").strip()` |
| HL_Live_Copy_Service_Core.py | 3869 | _by_fill_rank | `0.0` | UI/STATUS/AUDIT (review) | `fills[w] = max(fills.get(w, 0.0), fnum(row.get("fills_24h"), 0.0))` |
| HL_Live_Copy_Service_Core.py | 3885 | max_order_notional | `0.0` | SEND/SIZE/CLOSE PATH (review) | `return max(0.0, fnum(self.global_controls.get("max_order_notional_usd"), 0.0))` |
| HL_Live_Copy_Service_Core.py | 3893 | marketable_bps | `0.0` | SEND/SIZE/CLOSE PATH (review) | `raw = fnum(gc.get("marketable_slippage_pct"), 0.0) * 100.0` |
| HL_Live_Copy_Service_Core.py | 3896 | marketable_bps | `0.0` | SEND/SIZE/CLOSE PATH (review) | `return max(0.0, min(100.0, fnum(raw, 0.0)))` |
| HL_Live_Copy_Service_Core.py | 3899 | max_close_adverse_diff_pct | `0.0` | SEND/SIZE/CLOSE PATH (review) | `return max(0.0, fnum(self.global_controls.get("max_close_adverse_diff_pct"), 0.0))  # 0/missing = OFF` |
| HL_Live_Copy_Service_Core.py | 3909 | liquidity_block | `0.0` | SEND/SIZE/CLOSE PATH (review) | `threshold = fnum(raw, 0.0)` |
| HL_Live_Copy_Service_Core.py | 4048 | _stale_claim_released | `0` | SEND/SIZE/CLOSE PATH (review) | `pid = int(fnum(line[4:], 0))` |
| HL_Live_Copy_Service_Core.py | 4155 | backfill_enable_times | `0` | UI/STATUS/AUDIT (review) | `if not int(fnum(updated.get("enabled_at_ms"), 0)):` |
| HL_Live_Copy_Service_Core.py | 4170 | __init__ | `0` | SETUP/CONFIG (review) | `self.copy_account_baseline_at_ms: int = int(fnum(state.get("copy_account_baseline_at_ms"), 0))` |
| HL_Live_Copy_Service_Core.py | 4171 | __init__ | `0` | SETUP/CONFIG (review) | `self.copy_account_baseline_fill_count: int = int(fnum(state.get("copy_account_baseline_fill_count"), 0))` |
| HL_Live_Copy_Service_Core.py | 4172 | __init__ | `0` | SETUP/CONFIG (review) | `self.copy_account_baseline_max_ts_ms: int = int(fnum(state.get("copy_account_baseline_max_ts_ms"), 0))` |
| HL_Live_Copy_Service_Core.py | 4173 | __init__ | `0` | SETUP/CONFIG (review) | `self.live_start_ms: int = int(fnum(state.get("live_start_ms"), 0))` |
| HL_Live_Copy_Service_Core.py | 4200 | pre_enable | `0` | UI/STATUS/AUDIT (review) | `return ms > 0 and int(fnum(ts_ms, 0)) < ms` |
| HL_Live_Copy_Service_Core.py | 4206 | set_enable_times | `0` | UI/STATUS/AUDIT (review) | `self.wallet_enabled_ms = {normalise_wallet(w): int(v) for w, v in times.items() if int(fnum(v, 0)) > 0}` |
| HL_Live_Copy_Service_Core.py | 4518 | wallet_coin_position | `0.0` | UI/STATUS/AUDIT (review) | `return fnum(sleeve.get("signed_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 4530 | total_abs_exposure_usd | `0.0` | SEND/SIZE/CLOSE PATH (review) | `total += abs(fnum(sleeve.get("signed_size"))) * max(0.0, fnum(mark_prices.get(coin), fnum(sleeve.get("avg_entr` |
| HL_Live_Copy_Service_Core.py | 4540 | wallet_abs_exposure_usd | `0.0` | SEND/SIZE/CLOSE PATH (review) | `total += abs(fnum(sleeve.get("signed_size"))) * max(0.0, fnum(mark_prices.get(coin), fnum(sleeve.get("avg_entr` |
| HL_Live_Copy_Service_Core.py | 4699 | apply_copy_fill | `0.0` | SEND/SIZE/CLOSE PATH (review) | `before = fnum(sleeve.get("signed_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 4706 | apply_copy_fill | `0.0` | SEND/SIZE/CLOSE PATH (review) | `leader_position_before = fnum(getattr(intent, "wallet_position_before", 0.0), 0.0)` |
| HL_Live_Copy_Service_Core.py | 4717 | apply_copy_fill | `0.0` | SEND/SIZE/CLOSE PATH (review) | `old_avg = fnum(sleeve.get("avg_entry_px"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 4792 | close_sleeve_as_exchange_flat | `0.0` | SEND/SIZE/CLOSE PATH (review) | `before = fnum(sleeve.get("signed_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 5101 | append_live_fill_repair_close | `0.0` | SEND/SIZE/CLOSE PATH (review) | `"fill_size": abs(fnum(result.get("wallet_position_before"), 0.0)),` |
| HL_Live_Copy_Service_Core.py | 5168 | leader_equity | `60.0` | UI/STATUS/AUDIT (review) | `ttl_ms = int(max(0.0, fnum(os.getenv("HL_LIVE_LEADER_EQUITY_TTL_SEC"), 60.0)) * 1000)` |
| HL_Live_Copy_Service_Core.py | 5200 | _unowned_inventory_block | `10.0` | UI/STATUS/AUDIT (review) | `if now - self._coin_activity.get(coin, 0) <= int(fnum(os.getenv("HL_LIVE_UNOWNED_SETTLE_SEC"), 10.0) * 1000):` |
| HL_Live_Copy_Service_Core.py | 5220 | follower_exposure | `2.0` | SEND/SIZE/CLOSE PATH (review) | `ttl_ms = int(max(0.0, fnum(os.getenv("HL_LIVE_EXPOSURE_CACHE_TTL_SEC"), 2.0)) * 1000)` |
| HL_Live_Copy_Service_Core.py | 5234 | follower_exposure | `2.0` | SEND/SIZE/CLOSE PATH (review) | `if fail is not None and now - fail[0] <= int(max(0.0, fnum(os.getenv("HL_LIVE_EXPOSURE_FAIL_TTL_SEC"), 2.0)) *` |
| HL_Live_Copy_Service_Core.py | 5281 | _prefetch_exposure | `2.0` | SEND/SIZE/CLOSE PATH (review) | `ttl_ms = int(max(0.0, fnum(os.getenv("HL_LIVE_EXPOSURE_CACHE_TTL_SEC"), 2.0)) * 1000)` |
| HL_Live_Copy_Service_Core.py | 5290 | _prefetch_exposure | `2.0` | SEND/SIZE/CLOSE PATH (review) | `if fail is not None and started - fail[0] <= int(max(0.0, fnum(os.getenv("HL_LIVE_EXPOSURE_FAIL_TTL_SEC"), 2.0` |
| HL_Live_Copy_Service_Core.py | 5321 | _exposure_cap_block | `0.0` | SEND/SIZE/CLOSE PATH (review) | `resting_total = fnum(resting.get("total_usd"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 6190 | _leader_liq_distance | `0.25` | SEND/SIZE/CLOSE PATH (review) | `floor = fnum(os.getenv("HL_LIVE_LIQ_PARITY_FLOOR"), 0.25)` |
| HL_Live_Copy_Service_Core.py | 6197 | _leader_liq_distance | `0.0` | SEND/SIZE/CLOSE PATH (review) | `liq = fnum(pos.get("liquidationPx"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 6214 | _follower_projected_liq_px | `0.0` | SEND/SIZE/CLOSE PATH (review) | `return fnum(reported.get(coin), 0.0) or None, "exchange-reported"` |
| HL_Live_Copy_Service_Core.py | 6225 | _follower_projected_liq_px | `0.0` | SEND/SIZE/CLOSE PATH (review) | `perp_value = fnum(summary.get("accountValue"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 6233 | _follower_projected_liq_px | `0.0` | SEND/SIZE/CLOSE PATH (review) | `spot_total = fnum(snap.get("spot_usdc_total"), 0.0) if snap.get("spot_usdc_read_ok") is True else 0.0` |
| HL_Live_Copy_Service_Core.py | 6237 | _follower_projected_liq_px | `0.0` | SEND/SIZE/CLOSE PATH (review) | `maint = fnum(raw.get("crossMaintenanceMarginUsed"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 6242 | _follower_projected_liq_px | `0.0` | SEND/SIZE/CLOSE PATH (review) | `now_signed = fnum(pos.get("szi"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 6245 | _follower_projected_liq_px | `0.0` | SEND/SIZE/CLOSE PATH (review) | `max_lev = fnum(meta.get("maxLeverage"), 0.0) or 10.0  # unknown: a middling maintenance rate (l = 5%), not the` |
| HL_Live_Copy_Service_Core.py | 6254 | liq_parity_block | `0.0` | SEND/SIZE/CLOSE PATH (review) | `mark = fnum(intent.fill.price, 0.0)` |
| HL_Live_Copy_Service_Core.py | 6266 | liq_parity_block | `0.0` | SEND/SIZE/CLOSE PATH (review) | `if isinstance(sleeve, dict) and abs(fnum(sleeve.get("signed_size"), 0.0)) > POSITION_EPSILON and normalise_wal` |
| HL_Live_Copy_Service_Core.py | 6416 | terminalise_unresolved_sends_at_startup | `0` | SEND/SIZE/CLOSE PATH (review) | `if prev is None or fnum(r.get("created_at_ms"), 0) >= fnum(prev.get("created_at_ms"), 0):` |
| HL_Live_Copy_Service_Core.py | 6416 | terminalise_unresolved_sends_at_startup | `0` | SEND/SIZE/CLOSE PATH (review) | `if prev is None or fnum(r.get("created_at_ms"), 0) >= fnum(prev.get("created_at_ms"), 0):` |
| HL_Live_Copy_Service_Core.py | 6422 | terminalise_unresolved_sends_at_startup | `0` | SEND/SIZE/CLOSE PATH (review) | `if int(fnum(r.get("created_at_ms"), 0)) >= boot - 2000:` |
| HL_Live_Copy_Service_Core.py | 6575 | _register_resting_entry | `0` | SEND/SIZE/CLOSE PATH (review) | `"leader_fill_id": intent.fill.leader_fill_id, "leader_fill_ms": int(fnum(intent.fill.timestamp_ms, 0)),` |
| HL_Live_Copy_Service_Core.py | 6605 | leader_reduced_since | `0` | SEND/SIZE/CLOSE PATH (review) | `return opposite_ms if opposite_ms > int(fnum(fill.timestamp_ms, 0)) else 0` |
| HL_Live_Copy_Service_Core.py | 6645 | refresh_resting_open_sizes | `0` | SEND/SIZE/CLOSE PATH (review) | `if int(fnum(row.get("placed_ms"), 0)) >= started - 1000 and oid not in open_sz:` |
| HL_Live_Copy_Service_Core.py | 6660 | guard_standing_closes | `10.0` | SEND/SIZE/CLOSE PATH (review) | `if now - getattr(self, "_standing_guard_ms", 0) < int(fnum(os.getenv("HL_LIVE_STANDING_GUARD_SEC"), 10.0) * 10` |
| HL_Live_Copy_Service_Core.py | 6667 | guard_standing_closes | `300.0` | SEND/SIZE/CLOSE PATH (review) | `max_age = int(max(0.0, fnum(os.getenv("HL_LIVE_STANDING_CLOSE_MAX_AGE_SEC"), 300.0)) * 1000)` |
| HL_Live_Copy_Service_Core.py | 6671 | guard_standing_closes | `0.0` | SEND/SIZE/CLOSE PATH (review) | `coin, size = str(row.get("coin") or ""), fnum(row.get("size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 6678 | guard_standing_closes | `0` | SEND/SIZE/CLOSE PATH (review) | `if now - int(fnum(row.get("placed_ms"), 0)) > max_age:` |
| HL_Live_Copy_Service_Core.py | 6687 | guard_standing_closes | `0.0` | SEND/SIZE/CLOSE PATH (review) | `cur, ref, tol = fnum(sleeve.get("signed_size"), 0.0), fnum(row.get("sleeve_signed"), 0.0), fnum(row.get("sleev` |
| HL_Live_Copy_Service_Core.py | 6687 | guard_standing_closes | `0.0` | SEND/SIZE/CLOSE PATH (review) | `cur, ref, tol = fnum(sleeve.get("signed_size"), 0.0), fnum(row.get("sleeve_signed"), 0.0), fnum(row.get("sleev` |
| HL_Live_Copy_Service_Core.py | 6687 | guard_standing_closes | `0.0` | SEND/SIZE/CLOSE PATH (review) | `cur, ref, tol = fnum(sleeve.get("signed_size"), 0.0), fnum(row.get("sleeve_signed"), 0.0), fnum(row.get("sleev` |
| HL_Live_Copy_Service_Core.py | 6695 | guard_standing_closes | `0` | SEND/SIZE/CLOSE PATH (review) | `settling = tol > 0 and now - int(fnum(row.get("placed_ms"), 0)) < 30000  # the ledger may not hold the IOC par` |
| HL_Live_Copy_Service_Core.py | 6766 | guard_standing_closes | `8` | SEND/SIZE/CLOSE PATH (review) | `int(fnum(row.get("sz_dec"), 8))) if still_owned else 0.0` |
| HL_Live_Copy_Service_Core.py | 6787 | guard_standing_closes | `0.0` | SEND/SIZE/CLOSE PATH (review) | `price = fnum(row.get("limit_px"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 6802 | guard_standing_closes | `0.0` | SEND/SIZE/CLOSE PATH (review) | `fnum(row.get("led_net"), 0.0), True, False, now,` |
| HL_Live_Copy_Service_Core.py | 6853 | prune_standing_closes | `0` | SEND/SIZE/CLOSE PATH (review) | `and int(fnum(row.get("placed_ms"), 0)) < started - 1000):` |
| HL_Live_Copy_Service_Core.py | 6920 | cancel_resting_entries_against | `0` | SEND/SIZE/CLOSE PATH (review) | `ts = int(fnum(fill.timestamp_ms, 0))` |
| HL_Live_Copy_Service_Core.py | 6954 | _claim_verified_standing_closes | `0` | SEND/SIZE/CLOSE PATH (review) | `and int(fnum(r.get("placed_ms"), 0)) <= ts]` |
| HL_Live_Copy_Service_Core.py | 6963 | _claim_verified_standing_closes | `0.0` | SEND/SIZE/CLOSE PATH (review) | `after = before + ManualLedger.signed_delta(fill.side, fnum(fill.size, 0.0))` |
| HL_Live_Copy_Service_Core.py | 7022 | _withdraw_standing_closes | `0.0` | SEND/SIZE/CLOSE PATH (review) | `filled = self._standing_filled_size_strict(oid, fnum(row.get("size"), 0.0))` |
| HL_Live_Copy_Service_Core.py | 7033 | _withdraw_standing_closes | `0` | SEND/SIZE/CLOSE PATH (review) | `live["fills_unknown_attempts"] = int(fnum(live.get("fills_unknown_attempts"), 0)) + 1` |
| HL_Live_Copy_Service_Core.py | 7057 | _withdraw_standing_closes | `0.0` | SEND/SIZE/CLOSE PATH (review) | `netted_now = fnum(live.get("netted_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 7130 | retry_pending_withdrawal | `0` | SEND/SIZE/CLOSE PATH (review) | `if int(fnum(live.get("fills_unknown_attempts"), 0)) >= STANDING_FILLS_RETRY_CAP:` |
| HL_Live_Copy_Service_Core.py | 7276 | _exchange_client_for_coin | `ENV:HL_LIVE_HL_PRIVATE_KEY=` | UI/STATUS/AUDIT (review) | `private_key = os.getenv("HL_LIVE_HL_PRIVATE_KEY", "").strip()` |
| HL_Live_Copy_Service_Core.py | 7280 | _exchange_client_for_coin | `ENV:HL_LIVE_HL_ACCOUNT_ADDRESS=` | UI/STATUS/AUDIT (review) | `account_address = os.getenv("HL_LIVE_HL_ACCOUNT_ADDRESS", "").strip() or None` |
| HL_Live_Copy_Service_Core.py | 7313 | _reserve_exchange_order_slot | `250` | UI/STATUS/AUDIT (review) | `min_gap_ms = max(0, int(fnum(os.getenv("HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS"), 250)))` |
| HL_Live_Copy_Service_Core.py | 7362 | _note_exchange_rate_limit | `8000` | UI/STATUS/AUDIT (review) | `cooldown_ms = max(0, int(fnum(os.getenv("HL_LIVE_RATE_LIMIT_COOLDOWN_MS"), 8000)))` |
| HL_Live_Copy_Service_Core.py | 7395 | _persisted_exchange_positions | `0.0` | UI/STATUS/AUDIT (review) | `parsed[canonical_coin_key(k)] = fnum(v.get("signed_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 7397 | _persisted_exchange_positions | `0.0` | UI/STATUS/AUDIT (review) | `parsed[canonical_coin_key(k)] = fnum(v, 0.0)` |
| HL_Live_Copy_Service_Core.py | 7462 | _hold_close_no_ownership | `0.0` | SEND/SIZE/CLOSE PATH (review) | `amount = abs(fnum(intent.copy_size, 0.0))` |
| HL_Live_Copy_Service_Core.py | 7486 | _pre_send_ownership_gate | `0.0` | SEND/SIZE/CLOSE PATH (review) | `exchange_net = fnum(exchange.get(coin_key), 0.0)` |
| HL_Live_Copy_Service_Core.py | 7489 | _pre_send_ownership_gate | `0.0` | SEND/SIZE/CLOSE PATH (review) | `live_sleeves = [(w, s) for w, s in sleeves if abs(fnum(s.get("signed_size"), 0.0)) > POSITION_EPSILON]` |
| HL_Live_Copy_Service_Core.py | 7693 | _withdraw_standing_close | `0.0` | SEND/SIZE/CLOSE PATH (review) | `live["netted_size"] = round(fnum(live.get("netted_size"), 0.0) + netted, 10)` |
| HL_Live_Copy_Service_Core.py | 7745 | _withdraw_standing_close | `0.0` | SEND/SIZE/CLOSE PATH (review) | `filled = self._standing_filled_size_strict(oid, fnum(row.get("size"), 0.0))` |
| HL_Live_Copy_Service_Core.py | 7836 | _filled_size | `0.0` | SEND/SIZE/CLOSE PATH (review) | `return abs(fnum(first["filled"].get("totalSz"), 0.0)) if isinstance(first, dict) and "filled" in first else 0.` |
| HL_Live_Copy_Service_Core.py | 7970 | _recover_held_from_rows | `0` | SEND/SIZE/CLOSE PATH (review) | `rank = (1 if oid else 0, fnum(row.get("created_at_ms"), 0))  # a terminal row with an OID beats a pending one` |
| HL_Live_Copy_Service_Core.py | 7985 | _recover_held_from_rows | `0` | SEND/SIZE/CLOSE PATH (review) | `held.sort(key=lambda item: (int(fnum(item[1].get("recovery_attempts"), 0)),` |
| HL_Live_Copy_Service_Core.py | 7986 | _recover_held_from_rows | `0` | SEND/SIZE/CLOSE PATH (review) | `int(fnum(item[1].get("ts_ms"), 0)), item[0]))` |
| HL_Live_Copy_Service_Core.py | 7987 | _recover_held_from_rows | `8` | SEND/SIZE/CLOSE PATH (review) | `cap = min(32, max(0, int(fnum(limit, 8))))` |
| HL_Live_Copy_Service_Core.py | 8017 | _recover_held_from_rows | `0` | SEND/SIZE/CLOSE PATH (review) | `current["recovery_attempts"] = int(fnum(current.get("recovery_attempts"), 0)) + 1` |
| HL_Live_Copy_Service_Core.py | 8040 | _queue_exit_recovery_if_needed | `0.0` | SEND/SIZE/CLOSE PATH (review) | `wallet_pos = fnum(sleeve.get("signed_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 8181 | _entry_add_rate_limit_recovery | `ENV:HL_LIVE_ENTRY_ADD_RATE_LIMIT_RECOVERY_ENABLED=1` | SEND/SIZE/CLOSE PATH (review) | `if not bval(os.getenv("HL_LIVE_ENTRY_ADD_RATE_LIMIT_RECOVERY_ENABLED", "1"), True):` |
| HL_Live_Copy_Service_Core.py | 8185 | _entry_add_rate_limit_recovery | `180000` | SEND/SIZE/CLOSE PATH (review) | `max_age_ms = max(0, int(fnum(os.getenv("HL_LIVE_ENTRY_ADD_RATE_LIMIT_RECOVERY_MAX_AGE_MS"), 180000)))` |
| HL_Live_Copy_Service_Core.py | 8186 | _entry_add_rate_limit_recovery | `0` | SEND/SIZE/CLOSE PATH (review) | `age_ms = utc_now_ms() - int(fnum(intent.fill.timestamp_ms, 0))` |
| HL_Live_Copy_Service_Core.py | 8310 | _base_timing | `0` | SEND/SIZE/CLOSE PATH (review) | `"leader_fill_timestamp_ms": int(fnum(intent.fill.timestamp_ms, 0)),` |
| HL_Live_Copy_Service_Core.py | 8311 | _base_timing | `0` | SEND/SIZE/CLOSE PATH (review) | `"intent_created_at_ms": int(fnum(intent.created_at_ms, 0)) or now,` |
| HL_Live_Copy_Service_Core.py | 8314 | _base_timing | `0` | SEND/SIZE/CLOSE PATH (review) | `ws_received = int(fnum(getattr(intent.fill, "ws_received_ms", 0), 0))` |
| HL_Live_Copy_Service_Core.py | 8327 | _finish_timing | `0` | UI/STATUS/AUDIT (review) | `timing["queue_wait_ms"] = int(fnum(timing.get("send_decision_started_ms"), 0) - fnum(timing.get("ws_received_m` |
| HL_Live_Copy_Service_Core.py | 8327 | _finish_timing | `0` | UI/STATUS/AUDIT (review) | `timing["queue_wait_ms"] = int(fnum(timing.get("send_decision_started_ms"), 0) - fnum(timing.get("ws_received_m` |
| HL_Live_Copy_Service_Core.py | 8340 | _finish_timing | `0` | UI/STATUS/AUDIT (review) | `timing[out] = int(fnum(f, 0) - fnum(s, 0))` |
| HL_Live_Copy_Service_Core.py | 8340 | _finish_timing | `0` | UI/STATUS/AUDIT (review) | `timing[out] = int(fnum(f, 0) - fnum(s, 0))` |
| HL_Live_Copy_Service_Core.py | 8345 | classify_latency | `0` | UI/STATUS/AUDIT (review) | `delay = int(fnum(timing.get("leader_to_send_attempt_ms"), 0))` |
| HL_Live_Copy_Service_Core.py | 8347 | classify_latency | `0` | UI/STATUS/AUDIT (review) | `"queue_wait_ms": int(fnum(timing.get("queue_wait_ms"), 0)),` |
| HL_Live_Copy_Service_Core.py | 8348 | classify_latency | `0` | UI/STATUS/AUDIT (review) | `"leader_to_intent_ms": int(fnum(timing.get("leader_to_intent_ms"), 0)),` |
| HL_Live_Copy_Service_Core.py | 8349 | classify_latency | `0` | UI/STATUS/AUDIT (review) | `"intent_to_send_start_ms": int(fnum(timing.get("intent_to_send_start_ms"), 0)),` |
| HL_Live_Copy_Service_Core.py | 8350 | classify_latency | `0` | UI/STATUS/AUDIT (review) | `"symbol_resolve_ms": int(fnum(timing.get("symbol_resolve_ms"), 0)),` |
| HL_Live_Copy_Service_Core.py | 8351 | classify_latency | `0` | UI/STATUS/AUDIT (review) | `"sdk_client_ms": int(fnum(timing.get("sdk_client_ms"), 0)),` |
| HL_Live_Copy_Service_Core.py | 8352 | classify_latency | `0` | UI/STATUS/AUDIT (review) | `"exchange_call_ms": int(fnum(timing.get("exchange_call_ms"), 0)),` |
| HL_Live_Copy_Service_Core.py | 8376 | _append_latency_warning_if_needed | `0` | UI/STATUS/AUDIT (review) | `delay = int(fnum(timing.get("leader_to_send_attempt_ms"), 0))` |
| HL_Live_Copy_Service_Core.py | 8378 | _append_latency_warning_if_needed | `0` | UI/STATUS/AUDIT (review) | `"queue_wait_ms": int(fnum(timing.get("queue_wait_ms"), 0)),` |
| HL_Live_Copy_Service_Core.py | 8379 | _append_latency_warning_if_needed | `0` | UI/STATUS/AUDIT (review) | `"leader_to_intent_ms": int(fnum(timing.get("leader_to_intent_ms"), 0)),` |
| HL_Live_Copy_Service_Core.py | 8380 | _append_latency_warning_if_needed | `0` | UI/STATUS/AUDIT (review) | `"intent_to_send_start_ms": int(fnum(timing.get("intent_to_send_start_ms"), 0)),` |
| HL_Live_Copy_Service_Core.py | 8381 | _append_latency_warning_if_needed | `0` | UI/STATUS/AUDIT (review) | `"symbol_resolve_ms": int(fnum(timing.get("symbol_resolve_ms"), 0)),` |
| HL_Live_Copy_Service_Core.py | 8382 | _append_latency_warning_if_needed | `0` | UI/STATUS/AUDIT (review) | `"sdk_client_ms": int(fnum(timing.get("sdk_client_ms"), 0)),` |
| HL_Live_Copy_Service_Core.py | 8383 | _append_latency_warning_if_needed | `0` | UI/STATUS/AUDIT (review) | `"exchange_call_ms": int(fnum(timing.get("exchange_call_ms"), 0)),` |
| HL_Live_Copy_Service_Core.py | 8422 | _fresh_exchange_net | `0.0` | UI/STATUS/AUDIT (review) | `return sum(fnum(v.get("net"), 0.0) for k, v in (exp.get("by_coin") or {}).items() if canonical_coin_key(k) == ` |
| HL_Live_Copy_Service_Core.py | 8442 | _fill_proven_owned_strict | `0.0` | UI/STATUS/AUDIT (review) | `signed += ManualLedger.signed_delta(row.get("side"), abs(fnum(row.get("fill_size"), 0.0)))` |
| HL_Live_Copy_Service_Core.py | 8547 | _reconcile_close_reservations | `0.0` | SEND/SIZE/CLOSE PATH (review) | `filled += max(0.0, fnum(attempt.get("filled_size"), 0.0))` |
| HL_Live_Copy_Service_Core.py | 8574 | _reconcile_close_reservations | `0.0` | SEND/SIZE/CLOSE PATH (review) | `max(0.0, fnum(reservation.get("size"), 0.0)), filled))` |
| HL_Live_Copy_Service_Core.py | 8580 | _cap_close_wire_size | `0.0` | SEND/SIZE/CLOSE PATH (review) | `resting = (abs(fnum(standing.get("size"), 0.0))` |
| HL_Live_Copy_Service_Core.py | 8782 | _repair_ledger_if_exchange_flat | `0.0` | UI/STATUS/AUDIT (review) | `owned = fnum(sleeve.get("signed_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 8839 | _pending_exit_blocked | `30000` | SEND/SIZE/CLOSE PATH (review) | `ttl_ms = max(0, int(fnum(os.getenv("HL_LIVE_PENDING_EXIT_GUARD_TTL_MS"), 30000)))` |
| HL_Live_Copy_Service_Core.py | 8840 | _pending_exit_blocked | `0` | SEND/SIZE/CLOSE PATH (review) | `age_ms = now_ms - int(fnum(rec.get("ts_ms"), 0))` |
| HL_Live_Copy_Service_Core.py | 8852 | _pending_exit_blocked | `0.0` | SEND/SIZE/CLOSE PATH (review) | `prev_abs = fnum(rec.get("position_abs_before"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 8868 | _pending_close_for_add | `0.0` | SEND/SIZE/CLOSE PATH (review) | `before = fnum(intent.wallet_position_before, 0.0)` |
| HL_Live_Copy_Service_Core.py | 8895 | _pending_close_for_add | `0` | SEND/SIZE/CLOSE PATH (review) | `age_ms = utc_now_ms() - int(fnum(rec.get("ts_ms"), 0))` |
| HL_Live_Copy_Service_Core.py | 8897 | _pending_close_for_add | `30000` | SEND/SIZE/CLOSE PATH (review) | `ttl_ms = max(0, int(fnum(os.getenv("HL_LIVE_PENDING_EXIT_GUARD_TTL_MS"), 30000)))` |
| HL_Live_Copy_Service_Core.py | 8906 | _pending_close_for_add | `0.0` | SEND/SIZE/CLOSE PATH (review) | `prev = fnum(rec.get("position_abs_before"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 8922 | _hold_add_for_pending_close | `300.0` | SEND/SIZE/CLOSE PATH (review) | `max_sec = max(0.0, fnum(os.getenv("HL_LIVE_ADD_HOLD_MAX_SEC"), 300.0))` |
| HL_Live_Copy_Service_Core.py | 9032 | _close_fault_rows | `120.0` | SEND/SIZE/CLOSE PATH (review) | `limit_ms = int(max(0.0, fnum(os.getenv("HL_LIVE_CLOSE_FAULT_SEC"), 120.0)) * 1000)` |
| HL_Live_Copy_Service_Core.py | 9046 | escalate_stale_closes | `1800.0` | SEND/SIZE/CLOSE PATH (review) | `repeat_ms = int(max(0.0, fnum(os.getenv("HL_LIVE_CLOSE_ALERT_REPEAT_SEC"), 1800.0)) * 1000)` |
| HL_Live_Copy_Service_Core.py | 9063 | escalate_stale_closes | `0` | SEND/SIZE/CLOSE PATH (review) | `rested_sec = (now - int(fnum(row.get("placed_ms"), 0))) / 1000` |
| HL_Live_Copy_Service_Core.py | 9090 | _mark_pending_exit | `0.0` | SEND/SIZE/CLOSE PATH (review) | `"position_abs_before": abs(fnum(intent.wallet_position_before, 0.0)),` |
| HL_Live_Copy_Service_Core.py | 9164 | send_if_allowed | `6.0` | SEND/SIZE/CLOSE PATH (review) | `deadline = time.monotonic() + max(0.0, fnum(os.getenv("HL_LIVE_UNEXPLAINED_WAIT_SEC"), 6.0))` |
| HL_Live_Copy_Service_Core.py | 9332 | _send_real | `ENV:HL_LIVE_HL_PRIVATE_KEY=` | SEND/SIZE/CLOSE PATH (review) | `private_key = os.getenv("HL_LIVE_HL_PRIVATE_KEY", "").strip()` |
| HL_Live_Copy_Service_Core.py | 9412 | _send_real | `0.0` | SEND/SIZE/CLOSE PATH (review) | `missed = missed_entry_decision(intent.copy_side, fnum(intent.fill.price, 0.0), market_px, follower_px, bps)` |
| HL_Live_Copy_Service_Core.py | 9435 | _send_real | `50.0` | SEND/SIZE/CLOSE PATH (review) | `close_base_bps = max(bps + 1.0, fnum(os.getenv("HL_LIVE_CLOSE_OFFSET_BPS"), 50.0))` |
| HL_Live_Copy_Service_Core.py | 9436 | _send_real | `50.0` | SEND/SIZE/CLOSE PATH (review) | `close_step_bps = max(1.0, fnum(os.getenv("HL_LIVE_CLOSE_ESCALATION_STEP_BPS"), 50.0))` |
| HL_Live_Copy_Service_Core.py | 9437 | _send_real | `300.0` | SEND/SIZE/CLOSE PATH (review) | `close_cap_bps = max(close_base_bps, fnum(os.getenv("HL_LIVE_CLOSE_MAX_OFFSET_BPS"), 300.0))` |
| HL_Live_Copy_Service_Core.py | 9438 | _send_real | `5.0` | SEND/SIZE/CLOSE PATH (review) | `close_max_attempts = max(1, min(10, int(fnum(os.getenv("HL_LIVE_CLOSE_MAX_ATTEMPTS"), 5.0))))` |
| HL_Live_Copy_Service_Core.py | 9463 | _send_real | `0.0` | SEND/SIZE/CLOSE PATH (review) | `leader_px = fnum(intent.fill.price, 0.0)` |
| HL_Live_Copy_Service_Core.py | 9473 | _send_real | `0.0` | SEND/SIZE/CLOSE PATH (review) | `entry_price = fnum(sleeve.get("entry_price"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 9522 | _send_real | `0.0` | SEND/SIZE/CLOSE PATH (review) | `symbol_min = fnum(resolved.get("min_order_value_usd"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 9524 | _send_real | `0.0` | SEND/SIZE/CLOSE PATH (review) | `intended_notional = abs(fnum(getattr(intent, "copy_notional", 0.0), 0.0))` |
| HL_Live_Copy_Service_Core.py | 9528 | _send_real | `1.25` | SEND/SIZE/CLOSE PATH (review) | `max_uplift_ratio = max(1.0, fnum(os.getenv("HL_LIVE_MAX_ENTRY_UPLIFT_RATIO"), 1.25))` |
| HL_Live_Copy_Service_Core.py | 9529 | _send_real | `3.0` | SEND/SIZE/CLOSE PATH (review) | `max_uplift_abs = max(0.0, fnum(os.getenv("HL_LIVE_MAX_ENTRY_UPLIFT_ABS_USD"), 3.0))` |
| HL_Live_Copy_Service_Core.py | 9551 | _send_real | `0.0` | SEND/SIZE/CLOSE PATH (review) | `max_order = fnum(self.cfg.max_order_notional(), 0.0)` |
| HL_Live_Copy_Service_Core.py | 9571 | _send_real | `0.0` | SEND/SIZE/CLOSE PATH (review) | `min_size = fnum(resolved.get("min_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 9607 | _send_real | `ENV:HL_LIVE_HL_ACCOUNT_ADDRESS=` | SEND/SIZE/CLOSE PATH (review) | `account_address = os.getenv("HL_LIVE_HL_ACCOUNT_ADDRESS", "").strip() or None` |
| HL_Live_Copy_Service_Core.py | 9806 | _send_real | `100.0` | SEND/SIZE/CLOSE PATH (review) | `retry_bps = max(bps, fnum(os.getenv("HL_LIVE_ENTRY_IOC_RETRY_BPS"), 100.0))` |
| HL_Live_Copy_Service_Core.py | 9865 | _send_real | `3.0` | SEND/SIZE/CLOSE PATH (review) | `deadline = time.monotonic() + max(0.0, fnum(os.getenv("HL_LIVE_NETTING_RETRY_WAIT_SEC"), 3.0))` |
| HL_Live_Copy_Service_Core.py | 9900 | _send_real | `0.0` | SEND/SIZE/CLOSE PATH (review) | `newly_owed = round(max(0.0, abs(wire_size) - fnum(timing.get("owed_drain"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 9901 | _send_real | `0.0` | SEND/SIZE/CLOSE PATH (review) | `- fnum(timing.get("pending_close_merged"), 0.0)), 10)` |
| HL_Live_Copy_Service_Core.py | 10013 | _get_exchange_client | `10.0` | UI/STATUS/AUDIT (review) | `exchange_kwargs["timeout"] = max(1.0, fnum(os.getenv("HL_LIVE_ORDER_TIMEOUT_SEC"), 10.0))` |
| HL_Live_Copy_Service_Core.py | 10055 | warm_exchange_client | `ENV:HL_LIVE_HL_PRIVATE_KEY=` | UI/STATUS/AUDIT (review) | `private_key = os.getenv("HL_LIVE_HL_PRIVATE_KEY", "").strip()` |
| HL_Live_Copy_Service_Core.py | 10064 | warm_exchange_client | `ENV:HL_LIVE_HL_ACCOUNT_ADDRESS=` | UI/STATUS/AUDIT (review) | `account_address = os.getenv("HL_LIVE_HL_ACCOUNT_ADDRESS", "").strip() or None` |
| HL_Live_Copy_Service_Core.py | 10117 | _save_asset_universe_snapshot | `0.0` | UI/STATUS/AUDIT (review) | `"maxLeverage": fnum(item.get("maxLeverage"), 0.0),` |
| HL_Live_Copy_Service_Core.py | 10123 | _save_asset_universe_snapshot | `DEFAULT_MIN_NOTIONAL` | UI/STATUS/AUDIT (review) | `"min_order_value_usd": fnum(item.get("min_order_value_usd"), DEFAULT_MIN_NOTIONAL),` |
| HL_Live_Copy_Service_Core.py | 10190 | _load_asset_universe_snapshot | `0.0` | UI/STATUS/AUDIT (review) | `"min_order_value_usd": fnum(row.get("min_order_value_usd"), 0.0),` |
| HL_Live_Copy_Service_Core.py | 10232 | refresh_asset_universe | `ENV:HL_LIVE_ASSET_META_REFRESH_SEC=600` | UI/STATUS/AUDIT (review) | `interval_sec = max(60.0, float(os.getenv("HL_LIVE_ASSET_META_REFRESH_SEC", "600")))` |
| HL_Live_Copy_Service_Core.py | 10253 | refresh_asset_universe | `0.0` | UI/STATUS/AUDIT (review) | `"maxLeverage": fnum(asset.get("maxLeverage"), 0.0),  # kept across refreshes: the margin mode and parity gate ` |
| HL_Live_Copy_Service_Core.py | 10332 | _fetch_core_meta | `0.0` | UI/STATUS/AUDIT (review) | `"maxLeverage": fnum(asset.get("maxLeverage"), 0.0),` |
| HL_Live_Copy_Service_Core.py | 10361 | _fetch_builder_meta | `0.0` | UI/STATUS/AUDIT (review) | `"maxLeverage": fnum(b_asset.get("maxLeverage"), 0.0),` |
| HL_Live_Copy_Service_Core.py | 10372 | _fetch_all_mids | `ENV:HL_LIVE_MIDS_CACHE_TTL_SEC=2` | UI/STATUS/AUDIT (review) | `ttl_ms = int(float(os.getenv("HL_LIVE_MIDS_CACHE_TTL_SEC", "2")) * 1000)` |
| HL_Live_Copy_Service_Core.py | 10383 | _fetch_all_mids | `0.0` | UI/STATUS/AUDIT (review) | `px = fnum(value, 0.0)` |
| HL_Live_Copy_Service_Core.py | 10397 | _reference_price | `0.0` | UI/STATUS/AUDIT (review) | `return fnum(self._mids_cache.get(key), 0.0)` |
| HL_Live_Copy_Service_Core.py | 10405 | _raw_index_price_domain_conflict | `0.0` | UI/STATUS/AUDIT (review) | `raw_mid = fnum(mids.get(raw_key), 0.0)` |
| HL_Live_Copy_Service_Core.py | 10406 | _raw_index_price_domain_conflict | `0.0` | UI/STATUS/AUDIT (review) | `mapped_mid = fnum(mids.get(sdk_key), 0.0)` |
| HL_Live_Copy_Service_Core.py | 10410 | _raw_index_price_domain_conflict | `5.0` | UI/STATUS/AUDIT (review) | `threshold = max(1.0, fnum(os.getenv("HL_LIVE_RAW_INDEX_PRICE_DOMAIN_RATIO"), 5.0))` |
| HL_Live_Copy_Service_Core.py | 10486 | _effective_symbol_min_notional | `0.0` | SEND/SIZE/CLOSE PATH (review) | `symbol_min = fnum(resolved.get("min_order_value_usd"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 10499 | _parse_minimum_value_usd | `0.0` | UI/STATUS/AUDIT (review) | `return fnum(m.group(1), 0.0) if m else 0.0` |
| HL_Live_Copy_Service_Core.py | 10530 | _learn_size_or_notional_reject | `0.0` | SEND/SIZE/CLOSE PATH (review) | `symbols[key]["min_order_value_usd"] = max(fnum(symbols[key].get("min_order_value_usd"), 0.0), learned_min)` |
| HL_Live_Copy_Service_Core.py | 10547 | _learn_size_or_notional_reject | `0.0` | SEND/SIZE/CLOSE PATH (review) | `item["min_order_value_usd"] = max(fnum(item.get("min_order_value_usd"), 0.0), learned_min)` |
| HL_Live_Copy_Service_Core.py | 10585 | _closes_whole_account_position | `0.0` | SEND/SIZE/CLOSE PATH (review) | `ex_net = fnum(exchange.get(key), 0.0)` |
| HL_Live_Copy_Service_Core.py | 10640 | _pending_close_defer | `0.0` | SEND/SIZE/CLOSE PATH (review) | `size = abs(fnum(requested, 0.0))` |
| HL_Live_Copy_Service_Core.py | 10691 | release_parked_min_notional_closes | `0.0` | SEND/SIZE/CLOSE PATH (review) | `side, amount = str(e.get("side") or ""), fnum(e.get("balance"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 10695 | release_parked_min_notional_closes | `0.0` | SEND/SIZE/CLOSE PATH (review) | `mid = fnum(mid_fn(coin), 0.0)` |
| HL_Live_Copy_Service_Core.py | 10732 | _release_intent | `0.0` | SEND/SIZE/CLOSE PATH (review) | `fnum(self.ledger.coin_net(coin), 0.0), True, True, created_at_ms=now,` |
| HL_Live_Copy_Service_Core.py | 10756 | _exit_min_notional_uplift | `10.0` | SEND/SIZE/CLOSE PATH (review) | `max_over_usd = max(0.0, fnum(os.getenv("HL_LIVE_EXIT_UPLIFT_MAX_ABS_USD"), 10.0))` |
| HL_Live_Copy_Service_Core.py | 10790 | _pending_close_settle_sent | `0.0` | SEND/SIZE/CLOSE PATH (review) | `filled = fnum(response["response"]["data"]["statuses"][0]["filled"]["totalSz"], 0.0) if status == "ORDER_FILLE` |
| HL_Live_Copy_Service_Core.py | 10802 | _pending_close_settle_sent | `0.0` | SEND/SIZE/CLOSE PATH (review) | `filled = fnum(response["response"]["data"]["statuses"][0]["filled"]["totalSz"], 0.0)` |
| HL_Live_Copy_Service_Core.py | 10948 | _pre_exchange_asset_safety | `90.0` | UI/STATUS/AUDIT (review) | `max_dev = max(0.0, fnum(os.getenv("HL_LIVE_MAX_REF_PRICE_DEVIATION_PCT"), 90.0))` |
| HL_Live_Copy_Service_Core.py | 11096 | _resolved_from_meta_item | `0.0` | UI/STATUS/AUDIT (review) | `"min_order_value_usd": fnum(item.get("min_order_value_usd"), 0.0),` |
| HL_Live_Copy_Service_Core.py | 11108 | _close_ioc_retry_limit_px | `0.0` | SEND/SIZE/CLOSE PATH (review) | `previous_px = fnum(intent.fill.price, 0.0)` |
| HL_Live_Copy_Service_Core.py | 11431 | __init__ | `ENV:HL_LIVE_WS_HEARTBEAT_SEC=25` | SETUP/CONFIG (review) | `self._heartbeat_interval: float = float(os.getenv("HL_LIVE_WS_HEARTBEAT_SEC", "25"))` |
| HL_Live_Copy_Service_Core.py | 11483 | _resubscribe_missing | `60.0` | UI/STATUS/AUDIT (review) | `every_ms = int(max(1.0, fnum(os.getenv("HL_LIVE_WS_RESUBSCRIBE_SEC"), 60.0)) * 1000)` |
| HL_Live_Copy_Service_Core.py | 11622 | write_health | `ENV:HL_LIVE_WS_WALLET_STALE_MS=120000` | UI/STATUS/AUDIT (review) | `wallet_stale_threshold_ms = int(os.getenv("HL_LIVE_WS_WALLET_STALE_MS", "120000"))` |
| HL_Live_Copy_Service_Core.py | 11627 | write_health | `ENV:HL_LIVE_WS_STARTUP_GRACE_MS=30000` | UI/STATUS/AUDIT (review) | `startup_grace_ms = int(os.getenv("HL_LIVE_WS_STARTUP_GRACE_MS", "30000"))` |
| HL_Live_Copy_Service_Core.py | 11634 | write_health | `ENV:HL_LIVE_WS_SUBSCRIBE_GRACE_MS=30000` | UI/STATUS/AUDIT (review) | `sub_grace_ms = int(os.getenv("HL_LIVE_WS_SUBSCRIBE_GRACE_MS", "30000"))` |
| HL_Live_Copy_Service_Core.py | 11661 | write_health | `60000.0` | UI/STATUS/AUDIT (review) | `start_grace_ms = int(fnum(os.getenv("HL_LIVE_WS_START_GRACE_MS"), 60000.0))` |
| HL_Live_Copy_Service_Core.py | 11767 | poll_copy_account_fills | `0` | SEND/SIZE/CLOSE PATH (review) | `out.sort(key=lambda r: (int(fnum(r.get("timestamp_ms"), 0)),` |
| HL_Live_Copy_Service_Core.py | 11768 | poll_copy_account_fills | `0.0` | SEND/SIZE/CLOSE PATH (review) | `-abs(fnum(r.get("startPosition"), 0.0)) if CopyFillMatcher._is_liquidation_fill(r) else 0.0,` |
| HL_Live_Copy_Service_Core.py | 12024 | _apply_oid_matched_copy_fill | `0.0` | SEND/SIZE/CLOSE PATH (review) | `"fee": fnum(copy_fill.get("fee"), 0.0),` |
| HL_Live_Copy_Service_Core.py | 12111 | _unmatched_terminal_state | `ENV:HL_LIVE_COPY_MATCH_WINDOW_MS=600000` | UI/STATUS/AUDIT (review) | `window_ms = int(os.getenv("HL_LIVE_COPY_MATCH_WINDOW_MS", "600000"))` |
| HL_Live_Copy_Service_Core.py | 12133 | _missed_exit_recovery_candidates | `ENV:HL_LIVE_COPY_MATCH_WINDOW_MS=600000` | SEND/SIZE/CLOSE PATH (review) | `window_ms = int(os.getenv("HL_LIVE_COPY_MATCH_WINDOW_MS", "600000"))` |
| HL_Live_Copy_Service_Core.py | 12151 | _missed_exit_recovery_candidates | `0.0` | SEND/SIZE/CLOSE PATH (review) | `intended = abs(fnum(row.get("copy_size"), 0.0))` |
| HL_Live_Copy_Service_Core.py | 12176 | _choose_intent | `ENV:HL_LIVE_COPY_MATCH_WINDOW_MS=600000` | UI/STATUS/AUDIT (review) | `window_ms = int(os.getenv("HL_LIVE_COPY_MATCH_WINDOW_MS", "600000"))` |
| HL_Live_Copy_Service_Core.py | 12203 | _unmatched_reason | `ENV:HL_LIVE_COPY_MATCH_WINDOW_MS=600000` | UI/STATUS/AUDIT (review) | `window_ms = int(os.getenv("HL_LIVE_COPY_MATCH_WINDOW_MS", "600000"))` |
| HL_Live_Copy_Service_Core.py | 12232 | _xyz_durable_state_matches_flat_fill | `0.0` | SEND/SIZE/CLOSE PATH (review) | `if abs(fnum(row.get("signed_size"), 0.0)) > POSITION_EPSILON:` |
| HL_Live_Copy_Service_Core.py | 12235 | _xyz_durable_state_matches_flat_fill | `0` | SEND/SIZE/CLOSE PATH (review) | `row_ts = int(fnum(row.get("timestamp_ms"), 0))` |
| HL_Live_Copy_Service_Core.py | 12275 | _try_apply_liquidation | `0.0` | SEND/SIZE/CLOSE PATH (review) | `start = fnum(copy_fill.get("startPosition"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 12279 | _try_apply_liquidation | `0.0` | SEND/SIZE/CLOSE PATH (review) | `sleeves = [(w, fnum(m[coin].get("signed_size"), 0.0))` |
| HL_Live_Copy_Service_Core.py | 12282 | _try_apply_liquidation | `0.0` | SEND/SIZE/CLOSE PATH (review) | `and fnum(m[coin].get("signed_size"), 0.0) * start > POSITION_EPSILON ** 2]` |
| HL_Live_Copy_Service_Core.py | 12345 | _try_apply_proven_xyz_flat_close | `0.0` | SEND/SIZE/CLOSE PATH (review) | `start = fnum(copy_fill.get("startPosition"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 12363 | _try_apply_proven_xyz_flat_close | `0.0` | SEND/SIZE/CLOSE PATH (review) | `manual_size = fnum(sleeve.get("signed_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 12541 | _match_and_apply | `0.0` | SEND/SIZE/CLOSE PATH (review) | `"fee": fnum(copy_fill.get("fee"), 0.0),` |
| HL_Live_Copy_Service_Core.py | 12601 | fetch_snapshot | `0.0` | UI/STATUS/AUDIT (review) | `spot_total, spot_ok = fnum(usdc[0].get("total"), 0.0), True` |
| HL_Live_Copy_Service_Core.py | 12642 | _compute_xyz_net_from_fills | `0.0` | SEND/SIZE/CLOSE PATH (review) | `return {c: round(fnum(v.get("signed_size"), 0.0), 10) for c, v in latest.items() if abs(fnum(v.get("signed_siz` |
| HL_Live_Copy_Service_Core.py | 12642 | _compute_xyz_net_from_fills | `0.0` | SEND/SIZE/CLOSE PATH (review) | `return {c: round(fnum(v.get("signed_size"), 0.0), 10) for c, v in latest.items() if abs(fnum(v.get("signed_siz` |
| HL_Live_Copy_Service_Core.py | 12678 | _positions_from_snapshot | `0.0` | UI/STATUS/AUDIT (review) | `size = fnum(pos.get("szi"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 12690 | _exchange_signed_size | `0.0` | SEND/SIZE/CLOSE PATH (review) | `return fnum(ex.get(key), 0.0)` |
| HL_Live_Copy_Service_Core.py | 12692 | _exchange_signed_size | `0.0` | SEND/SIZE/CLOSE PATH (review) | `return fnum(ex, 0.0)` |
| HL_Live_Copy_Service_Core.py | 12716 | _fresh_persisted_coin_net | `0.0` | UI/STATUS/AUDIT (review) | `total += fnum(sleeve.get("signed_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 12726 | audit_orphan_attribution | `0.0` | UI/STATUS/AUDIT (review) | `str(coin).upper(): fnum(v.get("signed_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 12740 | audit_orphan_attribution | `0.0` | UI/STATUS/AUDIT (review) | `owned_net = fnum(manual.get(coin_u), 0.0)` |
| HL_Live_Copy_Service_Core.py | 12744 | audit_orphan_attribution | `0.0` | UI/STATUS/AUDIT (review) | `service_live_net = fnum(ev.get("live_net"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 12808 | compare_snapshot | `0.0` | UI/STATUS/AUDIT (review) | `manual = {coin: fnum(v.get("signed_size"), 0.0) for coin, v in (self.ledger.data.get("by_coin_net") or {}).ite` |
| HL_Live_Copy_Service_Core.py | 12813 | compare_snapshot | `0.0` | UI/STATUS/AUDIT (review) | `m = fnum(manual.get(coin), 0.0)` |
| HL_Live_Copy_Service_Core.py | 12870 | __init__ | `30.0` | SETUP/CONFIG (review) | `self._hb_integrity_interval = max(1.0, fnum(os.getenv("HL_LIVE_INTEGRITY_HEARTBEAT_SEC"), 30.0))` |
| HL_Live_Copy_Service_Core.py | 12944 | write | `5.0` | UI/STATUS/AUDIT (review) | `summary.budget_exceeded = cycle_ms > int(fnum(os.getenv("HL_LIVE_RECON_CYCLE_BUDGET_SEC"), 5.0) * 1000)` |
| HL_Live_Copy_Service_Core.py | 12977 | _write_now | `0.0` | UI/STATUS/AUDIT (review) | `"max_wallet_exposure_usd": max(0.0, fnum(cfg.global_controls.get("max_wallet_exposure_usd"), 0.0)),` |
| HL_Live_Copy_Service_Core.py | 13002 | _write_now | `0` | UI/STATUS/AUDIT (review) | `"ws_status": ws.get("ws_status") or ("WS_DEGRADED" if fnum(ws.get("stale_count"), 0) > 0 else "WS_OK"),` |
| HL_Live_Copy_Service_Core.py | 13034 | _write_core_state | `0` | UI/STATUS/AUDIT (review) | `_last_leader_poll_status_ms = int(fnum(_existing_rt.get("last_leader_poll_status_ms"), 0))` |
| HL_Live_Copy_Service_Core.py | 13120 | __init__ | `24` | SETUP/CONFIG (review) | `self.hot_send_workers = max(1, min(32, int(fnum(os.getenv("HL_LIVE_HOT_SEND_WORKERS"), 24))))` |
| HL_Live_Copy_Service_Core.py | 13247 | _dispatch_fill | `0` | UI/STATUS/AUDIT (review) | `self._pending_ts[key] = (str(fill.leader_wallet).lower(), int(fnum(fill.timestamp_ms, 0)))` |
| HL_Live_Copy_Service_Core.py | 13271 | _dispatch_fill | `ENV:HL_LIVE_EARLY_PREWARM=1` | UI/STATUS/AUDIT (review) | `if fill.source == "WS_CAPTURED" and os.getenv("HL_LIVE_EARLY_PREWARM", "1") != "0":` |
| HL_Live_Copy_Service_Core.py | 13299 | _pending_sweeper | `5.0` | SEND/SIZE/CLOSE PATH (review) | `time.sleep(max(0.2, fnum(os.getenv("HL_LIVE_PENDING_SWEEP_SEC"), 5.0)))` |
| HL_Live_Copy_Service_Core.py | 13301 | _pending_sweeper | `60.0` | SEND/SIZE/CLOSE PATH (review) | `limit = int(fnum(os.getenv("HL_LIVE_PENDING_ROW_SEC"), 60.0) * 1000)` |
| HL_Live_Copy_Service_Core.py | 13319 | _dump_stuck_workers | `120.0` | UI/STATUS/AUDIT (review) | `limit = int(fnum(os.getenv("HL_LIVE_STUCK_SEC"), 120.0) * 1000)` |
| HL_Live_Copy_Service_Core.py | 13420 | leader_cursor_next | `0` | UI/STATUS/AUDIT (review) | `held = [int(fnum(f.timestamp_ms, 0)) for (f, _at) in self._deferred.values() if str(f.leader_wallet).lower() =` |
| HL_Live_Copy_Service_Core.py | 13501 | _run_plan | `6` | UI/STATUS/AUDIT (review) | `inner = max(1, int(fnum(os.getenv("HL_LIVE_HOT_INNER"), 6)))` |
| HL_Live_Copy_Service_Core.py | 13557 | _hot_send_loop_inner | `500` | SEND/SIZE/CLOSE PATH (review) | `batch_max = max(1, int(fnum(os.getenv("HL_LIVE_HOT_BATCH_MAX"), 500)))` |
| HL_Live_Copy_Service_Core.py | 13807 | _retry_close_recovery_rows | `5000` | SEND/SIZE/CLOSE PATH (review) | `delay_ms = max(1, int(fnum(os.getenv("HL_LIVE_CLOSE_RETRY_INTERVAL_MS"), 5000)))` |
| HL_Live_Copy_Service_Core.py | 13827 | _retry_close_recovery_rows | `0` | SEND/SIZE/CLOSE PATH (review) | `created_ms = int(fnum(row.get("created_at_ms"), 0))` |
| HL_Live_Copy_Service_Core.py | 13986 | _terminal_after_exception | `5.0` | UI/STATUS/AUDIT (review) | `delay = max(0.5, fnum(os.getenv("HL_LIVE_DEFER_RETRY_SEC"), 5.0))` |
| HL_Live_Copy_Service_Core.py | 14162 | _process_leader_fill_inner | `3600.0` | UI/STATUS/AUDIT (review) | `cutoff = utc_now_ms() - int(fnum(os.getenv("HL_LIVE_INTENT_RETAIN_SEC"), 3600.0) * 1000)  # fill matches by or` |
| HL_Live_Copy_Service_Core.py | 14459 | _retry_held_entries | `5000.0` | SEND/SIZE/CLOSE PATH (review) | `due[intent_id] = time.monotonic() + max(0.0, fnum(os.getenv("HL_LIVE_CLOSE_RETRY_INTERVAL_MS"), 5000.0)) / 100` |
| HL_Live_Copy_Service_Core.py | 14499 | _hold_wallet_admission | `5.0` | UI/STATUS/AUDIT (review) | `delay = max(0.5, fnum(os.getenv("HL_LIVE_DEFER_RETRY_SEC"), 5.0))` |
| HL_Live_Copy_Service_Core.py | 14524 | _defer_unreadable_truth | `0.0` | UI/STATUS/AUDIT (review) | `if fnum(os.getenv("HL_LIVE_DEFER_MAX_SEC"), 0.0) < 0:  # negative = no hold at all (tests only); else held unt` |
| HL_Live_Copy_Service_Core.py | 14535 | _defer_unreadable_truth | `5.0` | UI/STATUS/AUDIT (review) | `notes=f"entry held, not lost: {reason}; retried every {fnum(os.getenv('HL_LIVE_DEFER_RETRY_SEC'), 5.0):g}s unt` |
| HL_Live_Copy_Service_Core.py | 14536 | _defer_unreadable_truth | `300.0` | UI/STATUS/AUDIT (review) | `f"alert after {fnum(os.getenv('HL_LIVE_DEFER_ALERT_SEC'), 300.0):g}s")` |
| HL_Live_Copy_Service_Core.py | 14540 | _defer_unreadable_truth | `5.0` | UI/STATUS/AUDIT (review) | `delay = max(0.5, fnum(os.getenv("HL_LIVE_DEFER_RETRY_SEC"), 5.0))` |
| HL_Live_Copy_Service_Core.py | 14552 | _alert_held_past_limit | `300.0` | SEND/SIZE/CLOSE PATH (review) | `limit_ms = int(fnum(os.getenv("HL_LIVE_DEFER_ALERT_SEC"), 300.0) * 1000)` |
| HL_Live_Copy_Service_Core.py | 14617 | _read_fills_of_withdrawn_limits | `0` | SEND/SIZE/CLOSE PATH (review) | `since = max(0, max(min(int(fnum(r.get("placed_ms"), 0)) for r in rows), last_copy_poll_ms) - POLL_OVERLAP_MS)` |
| HL_Live_Copy_Service_Core.py | 14690 | leader_poll_interval_sec | `60.0` | SEND/SIZE/CLOSE PATH (review) | `return max(0.0, fnum(self.cfg.global_controls.get("leader_poll_interval_sec"), fnum(os.getenv("HL_LIVE_LEADER_` |
| HL_Live_Copy_Service_Core.py | 14695 | leader_poll_interval_sec | `60.0` | SEND/SIZE/CLOSE PATH (review) | `return min(fast, max(0.0, fnum(self.cfg.global_controls.get("leader_poll_interval_sec"), fnum(os.getenv("HL_LI` |
| HL_Live_Copy_Service_Core.py | 14729 | _daily_loss_block | `30.0` | UI/STATUS/AUDIT (review) | `if not cached or now - cached[1] > int(max(0.0, fnum(os.getenv("HL_LIVE_DAILY_PNL_TTL_SEC"), 30.0)) * 1000):` |
| HL_Live_Copy_Service_Core.py | 14778 | run_scope_sweep | `900.0` | UI/STATUS/AUDIT (review) | `keep_ms = int(fnum(os.getenv("HL_LIVE_SCOPE_SWEEP_MAX_AGE_SEC"), 900.0) * 1000)` |
| HL_Live_Copy_Service_Core.py | 14781 | run_scope_sweep | `0` | UI/STATUS/AUDIT (review) | `if isinstance(v, list) and len(v) == 2 and 0 <= started - int(fnum(v[0], 0)) <= keep_ms:` |
| HL_Live_Copy_Service_Core.py | 14782 | run_scope_sweep | `0` | UI/STATUS/AUDIT (review) | `cache.setdefault(str(d), (int(fnum(v[0], 0)), tuple(str(x) for x in v[1])))` |
| HL_Live_Copy_Service_Core.py | 14787 | run_scope_sweep | `240.0` | UI/STATUS/AUDIT (review) | `fresh_ms = int(fnum(os.getenv("HL_LIVE_SCOPE_DEX_FRESH_SEC"), 240.0) * 1000)` |
| HL_Live_Copy_Service_Core.py | 14789 | run_scope_sweep | `8` | UI/STATUS/AUDIT (review) | `workers = max(1, min(8, int(fnum(os.getenv("HL_LIVE_READ_CONCURRENCY"), 8))))` |
| HL_Live_Copy_Service_Core.py | 14790 | run_scope_sweep | `480.0` | UI/STATUS/AUDIT (review) | `per_min = max(10.0, fnum(os.getenv("HL_LIVE_SCOPE_SWEEP_WEIGHT_PER_MIN"), 480.0))` |
| HL_Live_Copy_Service_Core.py | 14803 | run_scope_sweep | `1.0` | UI/STATUS/AUDIT (review) | `if self._hot_stop_event.wait(min(8, 1 << attempt) * max(0.0, fnum(os.getenv("HL_LIVE_SCOPE_BACKOFF_MULT"), 1.0` |
| HL_Live_Copy_Service_Core.py | 14807 | run_scope_sweep | `600.0` | UI/STATUS/AUDIT (review) | `deadline = time.monotonic() + max(30.0, fnum(os.getenv("HL_LIVE_SCOPE_SWEEP_DEADLINE_SEC"), 600.0))` |
| HL_Live_Copy_Service_Core.py | 14829 | run_scope_sweep | `900.0` | UI/STATUS/AUDIT (review) | `max_age = int(fnum(os.getenv("HL_LIVE_SCOPE_SWEEP_MAX_AGE_SEC"), 900.0) * 1000)` |
| HL_Live_Copy_Service_Core.py | 14858 | _scope_sweep_note | `3.0` | UI/STATUS/AUDIT (review) | `if (self._scope_fail_streak >= int(fnum(os.getenv("HL_LIVE_SCOPE_FAIL_ROW_AFTER"), 3.0))` |
| HL_Live_Copy_Service_Core.py | 14885 | _scope_sweep_loop | `300.0` | UI/STATUS/AUDIT (review) | `self._hot_stop_event.wait(max(30.0, fnum(os.getenv("HL_LIVE_SCOPE_SWEEP_SEC"), 300.0)) if clean` |
| HL_Live_Copy_Service_Core.py | 14886 | _scope_sweep_loop | `30.0` | UI/STATUS/AUDIT (review) | `else max(15.0, fnum(os.getenv("HL_LIVE_SCOPE_RETRY_SEC"), 30.0)))` |
| HL_Live_Copy_Service_Core.py | 14903 | _scope_sweep_block | `900.0` | UI/STATUS/AUDIT (review) | `if not ok or utc_now_ms() - ok["ms"] > int(fnum(os.getenv("HL_LIVE_SCOPE_SWEEP_MAX_AGE_SEC"), 900.0) * 1000):` |
| HL_Live_Copy_Service_Core.py | 14941 | _copy_poll_once | `0` | SEND/SIZE/CLOSE PATH (review) | `copy_resume_ms = max((int(fnum(r.get("timestamp_ms"), 0)) for r in copy_fills), default=0) + \` |
| HL_Live_Copy_Service_Core.py | 14998 | _copy_poll_once | `10` | SEND/SIZE/CLOSE PATH (review) | `batch = max(1, int(fnum(os.getenv("HL_LIVE_COPY_APPLY_BATCH"), 10)))` |
| HL_Live_Copy_Service_Core.py | 15025 | _copy_poll_once | `ENV:HL_LIVE_SNAPSHOT_REFRESH_INTERVAL_SEC=5` | SEND/SIZE/CLOSE PATH (review) | `refresh_interval_ms = int(float(os.getenv("HL_LIVE_SNAPSHOT_REFRESH_INTERVAL_SEC", "5")) * 1000)` |
| HL_Live_Copy_Service_Core.py | 15026 | _copy_poll_once | `0` | SEND/SIZE/CLOSE PATH (review) | `last_snapshot_refresh_ms = int(fnum(copy_state.get("last_exchange_snapshot_refresh_ms"), 0))` |
| HL_Live_Copy_Service_Core.py | 15061 | _copy_poll_once | `0` | SEND/SIZE/CLOSE PATH (review) | `"last_exchange_snapshot_refresh_ms": snapshot_ms or int(fnum(copy_state.get("last_exchange_snapshot_refresh_ms` |
| HL_Live_Copy_Service_Core.py | 15102 | start_copy_poll_thread | `ENV:HL_LIVE_HTTP_KEEPALIVE=1` | SEND/SIZE/CLOSE PATH (review) | `if os.getenv("HL_LIVE_HTTP_KEEPALIVE", "1") != "0" and not bval(os.getenv("HL_LIVE_DISABLE_NETWORK_REFRESH"), ` |
| HL_Live_Copy_Service_Core.py | 15103 | start_copy_poll_thread | `20.0` | SEND/SIZE/CLOSE PATH (review) | `_XNET.start_keepalive(sorted({HL_INFO_URL, HL_LEADER_INFO_URL}), fnum(os.getenv("HL_LIVE_HTTP_KEEPALIVE_SEC"),` |
| HL_Live_Copy_Service_Core.py | 15147 | run_cycle | `0` | UI/STATUS/AUDIT (review) | `fnum(state_for_age.get("last_exchange_snapshot_refresh_ms"), 0)` |
| HL_Live_Copy_Service_Core.py | 15188 | run_cycle | `ENV:HL_LIVE_BLOCK_ENTRIES_ON_UNRECONCILED_FILLS=1` | UI/STATUS/AUDIT (review) | `and bval(os.getenv("HL_LIVE_BLOCK_ENTRIES_ON_UNRECONCILED_FILLS", "1"), True)):` |
| HL_Live_Copy_Service_Core.py | 15192 | run_cycle | `0` | UI/STATUS/AUDIT (review) | `if int(fnum(_prev_counts.get("filled_without_live_fill_beyond_grace"), 0)) > 0:` |
| HL_Live_Copy_Service_Core.py | 15415 | run_cycle | `5.0` | UI/STATUS/AUDIT (review) | `fnum(os.getenv("HL_LIVE_INTEGRITY_MIN_INTERVAL_SEC"), 5.0),` |
| HL_Live_Copy_Service_Core.py | 16744 | repair_flat_ledger_only_positions | `0.0` | UI/STATUS/AUDIT (review) | `manual_size = fnum(sleeve.get("signed_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 16752 | repair_flat_ledger_only_positions | `0.0` | UI/STATUS/AUDIT (review) | `exchange_size = fnum(xyz_row.get("signed_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 16762 | repair_flat_ledger_only_positions | `0.0` | UI/STATUS/AUDIT (review) | `active_manual_size += fnum(aw_sleeve.get("signed_size"), 0.0)` |
| HL_Live_Copy_Service_Core.py | 16885 | copy_cursor_ms | `0` | SEND/SIZE/CLOSE PATH (review) | `if isinstance(small, dict) and int(fnum(small.get("last_copy_poll_ms"), 0)) > 0:` |
| HL_Live_Copy_Service_Core.py | 16886 | copy_cursor_ms | `0` | SEND/SIZE/CLOSE PATH (review) | `return int(fnum(small.get("last_copy_poll_ms"), 0))` |
| HL_Live_Copy_Service_Core.py | 16888 | copy_cursor_ms | `0` | SEND/SIZE/CLOSE PATH (review) | `return int(fnum(rt.get("last_copy_poll_ms"), 0)) if isinstance(rt, dict) else 0` |
| HL_Live_Copy_Service_Core.py | 16926 | _read_all_copy_fills | `0` | SEND/SIZE/CLOSE PATH (review) | `return sorted(seen.values(), key=lambda r: int(fnum(r.get("time"), 0))), "FILLS_COMPLETE"` |
| HL_Live_Copy_Service_Core.py | 16927 | _read_all_copy_fills | `0` | SEND/SIZE/CLOSE PATH (review) | `last = max(int(fnum(r.get("time"), 0)) for r in data if isinstance(r, dict))` |
| HL_Live_Copy_Service_Core.py | 16951 | repair_ledger_catch_up | `0` | UI/STATUS/AUDIT (review) | `times = [int(fnum(r.get("created_at_ms"), 0)) for r in read_csv_rows(SEND_ATTEMPTS_CSV)]` |
| HL_Live_Copy_Service_Core.py | 17026 | held | `0` | SEND/SIZE/CLOSE PATH (review) | `for raw, _oid, row in sorted(unowned, key=lambda u: (int(fnum(u[0].get("time"), 0)),` |
| HL_Live_Copy_Service_Core.py | 17027 | held | `0.0` | SEND/SIZE/CLOSE PATH (review) | `-abs(fnum(u[0].get("startPosition"), 0.0)) if u[2] is None else 0.0)):` |
| HL_Live_Copy_Service_Core.py | 17032 | held | `0.0` | SEND/SIZE/CLOSE PATH (review) | `if not tol(net_now, fnum(raw.get("startPosition"), 0.0)):` |
| HL_Live_Copy_Service_Core.py | 17054 | held | `0` | SEND/SIZE/CLOSE PATH (review) | `for raw, oid, row in sorted(unowned, key=lambda u: (int(fnum(u[0].get("time"), 0)),` |
| HL_Live_Copy_Service_Core.py | 17055 | held | `0.0` | SEND/SIZE/CLOSE PATH (review) | `-abs(fnum(u[0].get("startPosition"), 0.0)) if u[2] is None else 0.0)):` |
| HL_Live_Copy_Service_Core.py | 17141 | repair_adopt_oids | `0` | SEND/SIZE/CLOSE PATH (review) | `times = [int(fnum(r.get("created_at_ms"), 0)) for r in read_csv_rows(SEND_ATTEMPTS_CSV)]` |
| HL_Live_Copy_Service_Core.py | 17142 | repair_adopt_oids | `0` | SEND/SIZE/CLOSE PATH (review) | `times += [int(fnum(r.get("created_at_ms"), 0)) for r in read_csv_rows(ORDER_INTENTS_CSV)]` |
| HL_Live_Copy_Service_Core.py | 17237 | repair_adopt_oids | `0.0` | SEND/SIZE/CLOSE PATH (review) | `"fill_notional": size * px, "fee": fnum(raw.get("fee"), 0.0), "source": OPERATOR_ADOPT_SOURCE,` |
| HL_Live_Copy_Service_Core.py | 17387 | main | `ENV:HL_LIVE_COPY_POLL_INTERVAL_SEC=2` | SETUP/CONFIG (review) | `parser.add_argument("--copy-poll-interval", type=float, default=float(os.getenv("HL_LIVE_COPY_POLL_INTERVAL_SE` |
| HL_Live_Copy_Service_Core.py | 17454 | main | `ENV:HL_LIVE_COPY_POLL_THREAD=1` | SETUP/CONFIG (review) | `copy_thread = bool(args.loop and args.poll_copy and bval(os.getenv("HL_LIVE_COPY_POLL_THREAD", "1"), True))` |
| HL_Live_Copy_Service_Core.py | 17455 | main | `5.0` | SETUP/CONFIG (review) | `core.state_writer.start_heartbeat(fnum(os.getenv("HL_LIVE_HEARTBEAT_SEC"), 5.0))` |
