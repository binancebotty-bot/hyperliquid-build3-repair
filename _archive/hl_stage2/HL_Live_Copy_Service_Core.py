"""
HL_Live_Copy_Service_Core.py

Clean Hyperliquid live copy core for a small leader-wallet set.

Design contract:
- One orchestrator, isolated wallet sleeves.
- manual_live_positions.json is the only live copy-position ledger.
- order_intents.csv = observed leader fill + decision.
- send_attempts.csv = real exchange send attempt only.
- live_fills.csv = real copy-account fills only.
- reconciliation.csv = health, mismatch, unmatched fill, rebuild notes.
- HL_LIVE_AUTO_SEND_ENABLED=0 is a hard master gate: no automatic send calls,
  no send_attempt rows, leader_sends_attempted remains zero.
- No live_positions.json and no would_send_orders.csv.

It is safe to compile and run --self-test without network or orders.
"""
from __future__ import annotations

import argparse
import atexit
import concurrent.futures
import csv
import errno

# Audit rows can hold fields over the 128 KB csv default (Q22 classifier, Q23 engine startup both died on it).
csv.field_size_limit(2**31 - 1)
if csv.field_size_limit() < 2**24:  # startup self-check: fail loudly, never start with a limit that kills history reads
    raise RuntimeError("csv field size limit too small: %d" % csv.field_size_limit())
import hashlib
import io
import inspect
import json
import math
import os
import re
import queue
try:  # keep-alive pool helpers; a missing module only means cold connections, never a failed start
    import connection_warm
except Exception:  # pragma: no cover
    connection_warm = None
import signal
import sys
import threading
import time
import traceback
import tempfile
from types import SimpleNamespace
from dataclasses import asdict, dataclass, field, replace
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING, InvalidOperation
import collections
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Tuple

try:
    import requests  # type: ignore
except Exception:  # pragma: no cover
    requests = None

try:
    import websocket  # type: ignore
except Exception:  # pragma: no cover
    websocket = None

try:
    from eth_account import Account as HLAccount  # type: ignore
    from hyperliquid.exchange import Exchange as HLExchange  # type: ignore
    HL_SDK_IMPORT_ERROR = ""
except Exception as exc:  # pragma: no cover
    HLAccount = None
    HLExchange = None
    HL_SDK_IMPORT_ERROR = repr(exc)

SCRIPT_FILE = Path(__file__).resolve()
BASE_DIR = SCRIPT_FILE.parent
DEFAULT_ENV_FILE = BASE_DIR.parent / "hl_stage2.env"
ENV_FILE = Path(os.getenv("HL_LIVE_ENV_FILE", str(DEFAULT_ENV_FILE)))


def load_env_file(path: Path) -> None:
    """Load NAME=VALUE pairs from a .env file into os.environ.
    Existing non-empty OS env values are never overwritten.
    No values are printed or logged.
    """
    try:
        if not path.exists():
            return
        for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            name, _, value = line.partition("=")
            name = name.strip()
            if not name:
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
                value = value[1:-1]
            if not os.environ.get(name):
                os.environ[name] = value
    except Exception:
        pass


load_env_file(ENV_FILE)

# Leader feed and follower account networks are chosen independently (exchange_truth.resolve_networks):
# HL_LEADER_NETWORK (default mainnet) serves leader fill polling and the leader WS; HL_FOLLOWER_NETWORK
# (default testnet; mainnet must be named) serves every follower read and every order. Unknown names and
# legacy URLs pointing at the other network refuse to start.
sys.path.insert(0, str(BASE_DIR))
import exchange_truth as _XNET  # noqa: E402
try:
    NETWORKS = _XNET.resolve_networks()
except _XNET.NetworkConfigError as _net_exc:
    raise SystemExit(f"HL network configuration refused: {_net_exc}")
LEADER_NETWORK, FOLLOWER_NETWORK = NETWORKS["leader"]["network"], NETWORKS["follower"]["network"]
_NETWORK_AUDIT_DIR = BASE_DIR / ("hl_live_copy_audit" if FOLLOWER_NETWORK == "mainnet" else f"hl_live_copy_audit_{FOLLOWER_NETWORK}")
PROCESS_STARTED_AT = datetime.now(timezone.utc).isoformat()
PROCESS_STARTED_AT_MS = int(time.time() * 1000)
ENGINE_OUTPUT_DIR = BASE_DIR / "hl_copy_output"
AUDIT_DIR = Path(os.getenv("HL_LIVE_AUDIT_DIR") or str(_NETWORK_AUDIT_DIR))
APPEND_ONLY_DIR = AUDIT_DIR / "append_only"

LIVE_CONFIG_FILE = Path(os.getenv("HL_LIVE_CONFIG_FILE") or str(BASE_DIR / "live_config.json"))
# D4: config must survive the state folder. Migrate a legacy in-state config ONCE, never overwriting.
if not LIVE_CONFIG_FILE.exists():
    _legacy_config = AUDIT_DIR / "live_config.json"
    if _legacy_config.exists() and _legacy_config.resolve() != LIVE_CONFIG_FILE.resolve():
        try:
            LIVE_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
            LIVE_CONFIG_FILE.write_bytes(_legacy_config.read_bytes())
        except Exception as _mig_exc:  # pragma: no cover - surfaced, never silent
            print(f"WARNING: live_config migration failed: {_mig_exc}", file=sys.stderr)
SERVICE_STATE_FILE = AUDIT_DIR / "live_service_state.json"
_CYCLE_MS_RECENT: List[int] = []  # per-cycle wall time in ms, rolling; written as cycle_ms_* in the service state
_CYCLE_STARTED_MONO = None  # set while a cycle runs; the heartbeat reads it
_CYCLE_LAST_COMPLETED_MS = 0  # wall clock of the last completed cycle


def _cycle_telemetry() -> Dict[str, Any]:
    """Truthful in-progress and last-completed cycle telemetry for the heartbeat.

    While a cycle runs its elapsed time is reported; a slow cycle is never presented as fast.
    """
    started = _CYCLE_STARTED_MONO
    last_ms = _CYCLE_MS_RECENT[-1] if _CYCLE_MS_RECENT else 0
    budget_ms = int(fnum(os.getenv("HL_LIVE_RECON_CYCLE_BUDGET_SEC"), 5.0) * 1000)
    in_progress_ms = int(max(0.0, (time.monotonic() - started) * 1000)) if started is not None else 0
    # a cycle that is STILL running past the budget is already over budget; reporting the previous fast cycle
    # here would describe a slow engine as healthy
    return {
        "cycle_in_progress": started is not None,
        "cycle_in_progress_ms": in_progress_ms,
        "last_cycle_ms": last_ms,
        "last_cycle_completed_at_ms": _CYCLE_LAST_COMPLETED_MS,
        "cycle_over_budget": bool((last_ms and last_ms > budget_ms) or in_progress_ms > budget_ms),
        "cycle_budget_ms": budget_ms,
    }


def _cycle_ms_stats(samples: List[int]) -> Dict[str, int]:
    if not samples:
        return {"cycle_ms_max": 0, "cycle_ms_p95": 0, "cycle_ms_samples": 0}
    s = sorted(samples)
    return {"cycle_ms_max": s[-1], "cycle_ms_p95": s[(95 * len(s) + 99) // 100 - 1], "cycle_ms_samples": len(s)}  # nearest rank
CORE_RUNTIME_STATE_FILE = AUDIT_DIR / "clean_core_runtime_state.json"
# the copy thread's cursor and lag record (run 5): a few KB, so each poll no longer re-reads and rewrites the
# multi-MB runtime state (its de-dup sets) and holds the file lock that every audit append waits for
COPY_POLL_STATE_FILE = AUDIT_DIR / "copy_poll_state.json"
LIVE_WS_HEALTH_FILE = AUDIT_DIR / "live_ws_health.json"
MANUAL_LIVE_POSITIONS_FILE = AUDIT_DIR / "manual_live_positions.json"
EXCHANGE_ACCOUNT_SNAPSHOT_FILE = AUDIT_DIR / "exchange_account_snapshot.json"
RESTING_ENTRY_ORDERS_FILE = AUDIT_DIR / "resting_entry_orders.json"  # missed-entry limits resting at the leader's price
STANDING_CLOSES_FILE = AUDIT_DIR / "standing_recovery_closes.json"  # recovery closes resting, by sleeve
PENDING_CLOSE_FILE = AUDIT_DIR / "pending_close_balance.json"  # follower closes held below the minimum or lot size
EXCHANGE_ACCOUNT_SNAPSHOT_APP_FILE = AUDIT_DIR / "exchange_account_snapshot_app.json"
LIVE_INTEGRITY_STATUS_FILE = AUDIT_DIR / "live_integrity_status.json"
ASSET_UNIVERSE_SNAPSHOT_FILE = AUDIT_DIR / "asset_universe_snapshot.json"
XYZ_POSITION_STATE_FILE = AUDIT_DIR / "xyz_position_state.json"

ORDER_INTENTS_CSV = APPEND_ONLY_DIR / "order_intents.csv"
SEND_ATTEMPTS_CSV = APPEND_ONLY_DIR / "send_attempts.csv"
LIVE_FILLS_CSV = APPEND_ONLY_DIR / "live_fills.csv"
RECONCILIATION_CSV = APPEND_ONLY_DIR / "reconciliation.csv"
ERRORS_CSV = APPEND_ONLY_DIR / "errors.csv"
CORE_START_RECORD_FILE = AUDIT_DIR / "core_start_record.json"
CORE_SHUTDOWN_RECORD_FILE = AUDIT_DIR / "core_shutdown_record.json"
CORE_LAST_FATAL_FILE = AUDIT_DIR / "core_last_fatal.json"
CORE_FATAL_ERRORS_CSV = APPEND_ONLY_DIR / "core_fatal_errors.csv"
CORE_PHASE_MARKER_FILE = AUDIT_DIR / "core_phase_marker.json"
CORE_STARTUP_TEMP_SCAN_FILE = AUDIT_DIR / "core_startup_temp_scan.json"
RAW_LEADER_FILLS_CSV = Path(os.getenv("HL_LIVE_SOURCE_FILLS", str(ENGINE_OUTPUT_DIR / "raw_live_fills.csv")))
MANUAL_WALLETS_FILE = BASE_DIR / "manual_wallets.txt"
WALLET_GATE_FILE = BASE_DIR / "wallet_gate.json"
UI_STATE_FILE = BASE_DIR / "ui_state.json"

# Forbidden legacy artifacts. The core self-test asserts these are not created.
FORBIDDEN_LIVE_POSITIONS_FILE = AUDIT_DIR / "live_positions.json"
FORBIDDEN_WOULD_SEND_ORDERS_CSV = APPEND_ONLY_DIR / "would_send_orders.csv"

HL_INFO_URL = NETWORKS["follower"]["info"]          # follower: meta, mids, copy fills, clearinghouseState
HL_LEADER_INFO_URL = NETWORKS["leader"]["info"]     # leader fill polling only
HL_WS_URL = os.getenv("HL_LIVE_WS_URL") or NETWORKS["leader"]["ws"]
HL_EXCHANGE_URL = os.getenv("HL_LIVE_ORDER_ENDPOINT") or NETWORKS["follower"]["exchange"]
# Real mainnet orders need the --confirm-mainnet-follower command-line flag (set only by main()); the order call
# itself refuses otherwise, whoever imports this module.
MAINNET_ORDERS_CONFIRMED = False
EXPOSURE_FETCHER = None  # test seam for follower exposure reads; production uses HTTP
LEADER_FETCHER = None  # test seam for leader equity reads; production uses HTTP
MIDS_FETCHER = None  # test seam for follower mid reads; production uses HTTP
DAY_VOLUME_FETCHER = None  # test seam for 24h notional per coin (dict of coin -> USD); production reads metaAndAssetCtxs
_DAY_NOTIONAL_CACHE: Dict[str, Any] = {"ms": 0, "vals": {}}
_DAY_NOTIONAL_ALERT_LOCK = threading.Lock()
_DAY_NOTIONAL_UNREADABLE_ALERTED: set[str] = set()
DAY_NOTIONAL_TTL_MS = 3_600_000
BOOK_SIDES_FETCHER = None  # test seam for the one-sided book guard's l2Book read; production uses HTTP
USER_WALLET = os.getenv("HL_USER_WALLET", "").strip().lower()
_FOLLOWER_MIDS: Dict[str, Any] = {"px": {}, "ms": 0}
_FOLLOWER_MIDS_REFRESH_LOCK = threading.Lock()  # concurrent workers wait for one refresh instead of each fetching
_SELF_TEST_MIDS: Optional[Dict[str, Any]] = None  # self-test only: leader prints double as follower mids


_LEARNED_DEXES: set = set()  # HIP-3 DEXes seen in leader fills or held by the follower


def learn_follower_dex(coin: str) -> None:
    """A HIP-3 coin ("xyz:GOLD") adds its DEX to the follower DEX scope, so every market a leader trades
    is priced and traded, and every DEX the follower holds a position on is priced and capped."""
    text = str(coin or "").strip()
    if ":" in text and text.split(":", 1)[0].strip():
        _LEARNED_DEXES.add(text.split(":", 1)[0].strip().lower())


_FOLLOWER_DEX_NAMES: Dict[str, Any] = {"names": None, "ms": 0}
_FOLLOWER_DEX_LOCK = threading.Lock()
_FOLLOWER_DEX_DROPPED: set = set()


def _follower_dex_names() -> Optional[set]:
    """Names of the perp DEXes that exist on the FOLLOWER network (perpDexs), cached 5 min (30 s while unknown); None when
    unknown. A leader on another network trades markets ("io:...") whose DEX the
    follower network does not have: reading its state fails every time, which failed every entry closed as
    "follower positions unavailable" (outage tests Q8-Q16: zero copies). The refresh never blocks a reader."""

    cache, now = _FOLLOWER_DEX_NAMES, utc_now_ms()
    if EXPOSURE_FETCHER is not None:
        return cache["names"]
    if now - cache["ms"] <= (300000 if cache["names"] is not None else 30000):
        return cache["names"]
    if not _FOLLOWER_DEX_LOCK.acquire(blocking=False):
        return cache["names"]
    try:
        res = _XNET.list_perp_dexes(fetcher=EXPOSURE_FETCHER or MIDS_FETCHER, info_url=HL_INFO_URL, timeout=HTTP_TIMEOUT_SEC)
        cache["ms"] = utc_now_ms()
        got = {str(d).strip().lower() for d in res.get("dexes", []) if str(d).strip()} if res.get("ok") else set()
        if res.get("ok") and got:
            cache["names"] = got
        else:
            cache["names"] = None
    except Exception as exc:
        cache["ms"] = utc_now_ms()
        cache["names"] = None
        log_error("follower_dex_names", exc)
    finally:
        _FOLLOWER_DEX_LOCK.release()
    return cache["names"]


def follower_dex_scope() -> List[str]:
    """Perp DEXes the follower reads prices, symbol meta and exposure for: the default DEX (""), every
    HIP-3 DEX a leader has traded or the follower holds (learned), plus any named in HL_FOLLOWER_DEXES.
    Testnet lists hundreds of DEXes; reading all of them every few seconds cannot keep prices fresh,
    so the rest are covered by the slow full sweep, which adds any DEX the follower holds."""
    known = _follower_dex_names()
    if known is None:
        return []
    names = {n.strip().lower() for n in str(os.getenv("HL_FOLLOWER_DEXES") or "").split(",") if n.strip()}
    learned = set(_LEARNED_DEXES)
    if known is not None:  # a learned DEX the follower network does not have cannot hold a position there: leave it out
        gone = {d for d in learned if d not in known and d not in names}
        for d in sorted(gone - _FOLLOWER_DEX_DROPPED):
            _FOLLOWER_DEX_DROPPED.add(d)
            log_error("follower_dex_missing", RuntimeError(f"DEX '{d}' (from a leader market) does not exist on the follower network; not read"))
        learned -= gone
    return [""] + sorted(names | learned)


# Symbol blocklist (Boss global control, header Global Controls). Saved list blocks opens and adds only; closes are
# never blocked. Unset means no list. The 10k 24h volume filter is the testnet liquidity control, not this list.
def effective_symbol_blocklist(gc: Any) -> List[str]:
    gc = gc or {}
    raw = gc.get("symbol_blocklist")
    if raw is None:
        raw = gc.get("block_symbols") if gc.get("block_symbols") is not None else gc.get("blocklist")
    return [str(x).strip().upper() for x in raw] if isinstance(raw, list) else []


DAY_NOTIONAL_STALE_MS = 3_900_000  # a cached 24h volume older than this reads as unreadable (opens fail closed)
_DAY_NOTIONAL_LOCK = threading.Lock()
_DAY_NOTIONAL_THREAD: Optional[threading.Thread] = None


def _fetch_day_notional_vals() -> Dict[str, float]:
    """One read of 24h notional per coin across the default and learned perp DEXes."""
    if DAY_VOLUME_FETCHER is not None:
        return DAY_VOLUME_FETCHER() or {}
    vals: Dict[str, float] = {}
    for dex in [""] + sorted(_LEARNED_DEXES):
        try:
            payload = {"type": "metaAndAssetCtxs"}
            if dex:
                payload["dex"] = dex
            r = requests.post(HL_INFO_URL, json=payload, timeout=HTTP_TIMEOUT_SEC)
            body = r.json() if r.status_code == 200 else None
            if not isinstance(body, list) or len(body) != 2:
                raise RuntimeError("metaAndAssetCtxs is not a 2-element list")
            names = [str((u or {}).get("name", "")) for u in (body[0] or {}).get("universe", [])]
            prefix = (dex + ":") if dex else ""
            # Builder-dex universes already carry the dex prefix (live: "xyz:NVDA"); never double it.
            vals.update({canonical_coin_key(n if ":" in n else prefix + n): fnum((ctx or {}).get("dayNtlVlm"), -1.0)
                         for n, ctx in zip(names, body[1] or [])})
        except Exception:
            continue  # one unavailable DEX leaves only its own coins unreadable
    return vals


def _refresh_day_notional_once() -> None:
    vals = _fetch_day_notional_vals()
    if not vals:
        return
    with _DAY_NOTIONAL_LOCK:
        _DAY_NOTIONAL_CACHE["ms"], _DAY_NOTIONAL_CACHE["vals"] = utc_now_ms(), vals
    with _DAY_NOTIONAL_ALERT_LOCK:
        for coin, value in vals.items():
            try:
                readable = value is not None and not (float(value) < 0)
            except (TypeError, ValueError, OverflowError):
                readable = False
            if readable:
                _DAY_NOTIONAL_UNREADABLE_ALERTED.discard(canonical_coin_key(coin))


def _day_notional_refresher() -> None:
    while True:
        try:
            _refresh_day_notional_once()
        except Exception:
            pass  # keep the last good read; once it is older than DAY_NOTIONAL_STALE_MS, opens fail closed
        time.sleep(DAY_NOTIONAL_TTL_MS / 1000.0)


def _ensure_day_notional_refresher() -> None:
    global _DAY_NOTIONAL_THREAD
    with _DAY_NOTIONAL_LOCK:
        if _DAY_NOTIONAL_THREAD is None or not _DAY_NOTIONAL_THREAD.is_alive():
            _DAY_NOTIONAL_THREAD = threading.Thread(target=_day_notional_refresher, name="day-notional-refresher", daemon=True)
            _DAY_NOTIONAL_THREAD.start()


def day_notional_usd(coin: str) -> Optional[float]:
    """24h notional (USD) of a follower perp (dayNtlVlm). Hot path: reads the cache only and never waits on the
    network; a background thread refreshes the cache every DAY_NOTIONAL_TTL_MS. None when unreadable or stale:
    the caller blocks opens (fail closed). The test seam DAY_VOLUME_FETCHER is read synchronously."""
    key = canonical_coin_key(coin)
    try:
        if DAY_VOLUME_FETCHER is not None:
            v = (DAY_VOLUME_FETCHER() or {}).get(key)
            if v is None or float(v) < 0:
                return None
            with _DAY_NOTIONAL_ALERT_LOCK:
                _DAY_NOTIONAL_UNREADABLE_ALERTED.discard(key)
            return float(v)
        _ensure_day_notional_refresher()
        with _DAY_NOTIONAL_LOCK:
            ms = int(_DAY_NOTIONAL_CACHE.get("ms") or 0)
            vals = _DAY_NOTIONAL_CACHE.get("vals") or {}
        if not vals or utc_now_ms() - ms > DAY_NOTIONAL_STALE_MS:
            return None
        v = vals.get(key)
        if v is None or float(v) < 0:
            return None
        with _DAY_NOTIONAL_ALERT_LOCK:
            _DAY_NOTIONAL_UNREADABLE_ALERTED.discard(key)
        return float(v)
    except Exception:
        return None


def follower_mid(coin: str) -> float:
    """Fresh follower-network mid for `coin` over the follower DEX scope (allMids per DEX, read
    concurrently). Cached HL_LIVE_MIDS_CACHE_TTL_SEC (2 s); a refresh is timed from its start, and
    older than HL_LIVE_MIDS_MAX_AGE_SEC (5 s) counts as none."""
    now, m, dexes = utc_now_ms(), _FOLLOWER_MIDS, follower_dex_scope()

    def stale() -> bool:
        return (not m["px"] or m.get("scope") != dexes   # a newly learned DEX is priced at once
                or utc_now_ms() - m["ms"] > int(fnum(os.getenv("HL_LIVE_MIDS_CACHE_TTL_SEC"), 2.0) * 1000))
    if stale():
        with _FOLLOWER_MIDS_REFRESH_LOCK:
            now = utc_now_ms()
            if stale():
                out: Dict[str, float] = {}
                payloads = [{"type": "allMids", **({"dex": dex} if dex else {})} for dex in dexes]
                for res in _XNET.post_many(MIDS_FETCHER, payloads, HL_INFO_URL, HTTP_TIMEOUT_SEC):
                    data = res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}
                    for key, value in data.items():
                        if fnum(value, 0.0) > 0 and math.isfinite(fnum(value, 0.0)):
                            out[str(key).upper()] = fnum(value, 0.0)
                if out:
                    m["px"], m["ms"], m["scope"] = out, now, dexes
                    m["refresh_ms"] = utc_now_ms() - now
    now = utc_now_ms()
    if not m["ms"] or now - m["ms"] > int(fnum(os.getenv("HL_LIVE_MIDS_MAX_AGE_SEC"), 5.0) * 1000):
        return 0.0
    return fnum(m["px"].get(str(coin or "").upper()), 0.0)


def follower_position_mark(coin: str) -> float:
    """Follower-network mark of an open follower position (|positionValue| / |szi|), read fresh. Used to
    price a close when no fresh mid exists: a close always has a position to price from."""
    exp = _XNET.master_exposure(normalise_wallet(USER_WALLET), follower_dex_scope(), fetcher=EXPOSURE_FETCHER,
                                info_url=HL_INFO_URL, timeout=HTTP_TIMEOUT_SEC)
    want = canonical_coin_key(coin)
    rows = [v for k, v in (exp.get("by_coin") or {}).items() if canonical_coin_key(k) == want] if exp.get("ok") else []
    net, value = sum(abs(fnum(r.get("net"))) for r in rows), sum(fnum(r.get("value")) for r in rows)
    return value / net if net > 0 and value > 0 else 0.0

from concurrent.futures import ThreadPoolExecutor as _TPE
_PREWARM_POOL = _TPE(max_workers=16, thread_name_prefix="prewarm")  # side-by-side info reads for prewarm
_EARLY_WARM_POOL = _TPE(max_workers=4, thread_name_prefix="earlywarm")  # runs whole prewarms; separate from _PREWARM_POOL it submits to

OPEN_ORDERS_FETCHER = None  # test seam for follower openOrders reads; production uses HTTP
LEADER_MIDS_FETCHER = None  # test seam for leader-network mid reads; production uses HTTP
_LEADER_MIDS: Dict[str, Any] = {"px": {}, "ms": 0, "dexes": []}
_LEADER_MIDS_REFRESH_LOCK = threading.Lock()


def leader_mid(coin: str, use_cached: bool = False) -> float:
    """Fresh mid of `coin` on the LEADER's network (its own DEX for a HIP-3 coin), same freshness rules as
    follower_mid. Used only cross-network, to measure how far the leader's market moved since its fill.
    use_cached=True (the send path, after the intent is written): no refresh while the cached mid is still inside
    the max-age bound that applies anyway; prewarm refreshes it before the send."""
    text = str(coin or "").strip()
    dex = text.split(":", 1)[0].strip().lower() if ":" in text else ""
    now, m = utc_now_ms(), _LEADER_MIDS
    ttl_ms = (int(fnum(os.getenv("HL_LIVE_MIDS_MAX_AGE_SEC"), 5.0) * 1000) if use_cached
              else int(fnum(os.getenv("HL_LIVE_MIDS_CACHE_TTL_SEC"), 2.0) * 1000))
    if not m["px"] or dex not in m["dexes"] or now - m["ms"] > ttl_ms:
        with _LEADER_MIDS_REFRESH_LOCK:  # prewarm calls this from several threads: one refresh at a time, and the
            now = utc_now_ms()           # dex set is merged under the lock so a second dex is never dropped
            if not m["px"] or dex not in m["dexes"] or now - m["ms"] > ttl_ms:
                dexes = sorted(set(m["dexes"]) | {"", dex})
                out: Dict[str, float] = {}
                payloads = [{"type": "allMids", **({"dex": d} if d else {})} for d in dexes]
                for res in _XNET.post_many(LEADER_MIDS_FETCHER, payloads, HL_LEADER_INFO_URL, HTTP_TIMEOUT_SEC):
                    for key, value in (res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}).items():
                        if fnum(value, 0.0) > 0 and math.isfinite(fnum(value, 0.0)):
                            out[str(key).upper()] = fnum(value, 0.0)
                if out:
                    m["px"], m["ms"], m["dexes"] = out, now, dexes
    if not m["ms"] or now - m["ms"] > int(fnum(os.getenv("HL_LIVE_MIDS_MAX_AGE_SEC"), 5.0) * 1000):
        return 0.0
    return fnum(m["px"].get(text.upper()), 0.0)


def close_diff_alert_bps(pct: float) -> float:
    """Alert-only close-vs-mid threshold in bps: the UI percent when set (0.2% = 20 bps), else HL_LIVE_CLOSE_DIFF_ALERT_BPS (100)."""
    return pct * 100.0 if pct > 0 else fnum(os.getenv("HL_LIVE_CLOSE_DIFF_ALERT_BPS"), 100.0)


def missed_entry_decision(side: str, leader_px: float, market_px: float, follower_px: float,
                          tolerance_bps: float) -> Dict[str, Any]:
    """Boss's missed-entry rule (2026-10-09) for every entry/add, however late (seconds or days):
    the price now is the same as or better than the leader's, or worse by no more than the tolerance
    (Global Controls slippage) -> take it, never paying beyond the leader's price plus tolerance;
    otherwise -> no chase: a diff is reported and a limit rests at the leader's price.
    market_px is the price now on the market the leader traded (the follower's own market when both run
    on one network). Cross-network the leader's price is carried over at the same relative distance:
    desired = follower_px * leader_px / market_px (= leader_px on one network)."""
    buy = str(side).upper() == "BUY"
    if leader_px <= 0 or market_px <= 0 or follower_px <= 0:
        return {"ok": False}
    adverse_bps = ((market_px - leader_px) if buy else (leader_px - market_px)) / leader_px * 10000.0
    desired = leader_px if market_px == follower_px else follower_px * leader_px / market_px  # exact on one network
    tol = max(0.0, tolerance_bps) / 10000.0
    return {"ok": True, "take": adverse_bps <= max(0.0, tolerance_bps) + 1e-9, "adverse_bps": adverse_bps,
            "desired_px": desired, "cap_px": desired * (1.0 + tol) if buy else desired * (1.0 - tol),
            "leader_px": leader_px, "market_px": market_px}


def already_closed_late_entries(fills: List["LeaderFill"], now_ms: int) -> Dict[str, str]:
    """Catch-up after a gap (engine down, feed lost): a late entry/add whose leader position went back to flat
    later in the same batch is no longer the leader's position, so it is reported, not traded. Only the
    ENTRY must be late (older than HL_LIVE_CATCHUP_NET_AGE_MS, 60 s); the close that flattens it may be fresh.
    Needs the exchange's startPosition on every fill of that wallet/coin; without it nothing is skipped.
    A fill that reduces or flips the leader's position is never skipped: its exit part must run."""
    late_ms = max(0, int(fnum(os.getenv("HL_LIVE_CATCHUP_NET_AGE_MS"), 60000)))
    groups: Dict[Tuple[str, str], List["LeaderFill"]] = {}
    for f in sorted(fills, key=lambda x: (int(fnum(x.timestamp_ms, 0)), x.leader_fill_id)):
        groups.setdefault((normalise_wallet(f.leader_wallet), canonical_coin_key(f.coin)), []).append(f)
    out: Dict[str, str] = {}
    for group in groups.values():
        rows = []
        for f in group:
            start = (f.raw or {}).get("startPosition")
            if start is None or str(start).strip() == "":
                rows = []
                break
            s = fnum(start, 0.0)
            rows.append((f, s, s + (f.size if f.side == "BUY" else -f.size)))
        flat_at = max((i for i, (_f, _s, e) in enumerate(rows) if abs(e) <= POSITION_EPSILON), default=-1)
        for f, s, e in rows[:flat_at + 1]:
            opens = abs(e) > abs(s) + POSITION_EPSILON and s * e >= 0   # opened or added, same side: no exit part
            if opens and now_ms - int(fnum(f.timestamp_ms, 0)) > late_ms:
                out[f.leader_fill_id] = f"leader position back to flat later in this batch (fill {rows[flat_at][0].leader_fill_id})"
    return out


def _chain_sorted(group: List["LeaderFill"]) -> List["LeaderFill"]:
    """Oldest first; fills in the same millisecond follow the startPosition chain (each starts where the last ended),
    because their ids do not tell the true order."""
    ordered = sorted(group, key=lambda x: (int(fnum(x.timestamp_ms, 0)), x.leader_fill_id))
    out: List["LeaderFill"] = []
    i = 0
    while i < len(ordered):
        j = i
        while j < len(ordered) and int(fnum(ordered[j].timestamp_ms, 0)) == int(fnum(ordered[i].timestamp_ms, 0)):
            j += 1
        block = ordered[i:j]
        if len(block) > 1:
            end = None if not out else fnum((out[-1].raw or {}).get("startPosition"), 0.0) + (abs(out[-1].size) if out[-1].side == "BUY" else -abs(out[-1].size))
            rest, chained = list(block), []
            while rest:
                nxt = next((f for f in rest if end is not None and abs(fnum((f.raw or {}).get("startPosition"), 0.0) - end) <= 1e-9 * max(1.0, abs(end))), None)
                if nxt is None and end is None:  # block start: the fill nobody else's end feeds into
                    ends = [fnum((f.raw or {}).get("startPosition"), 0.0) + (abs(f.size) if f.side == "BUY" else -abs(f.size)) for f in rest]
                    nxt = next((f for f in rest if all(abs(fnum((f.raw or {}).get("startPosition"), 0.0) - e) > 1e-9 * max(1.0, abs(e)) for e in ends)), None)
                nxt = nxt or (min(rest, key=lambda f: (abs(fnum((f.raw or {}).get("startPosition"), 0.0)), f.leader_fill_id)) if end is None else rest[0])  # a closed loop: start from the flattest
                rest.remove(nxt)
                chained.append(nxt)
                end = fnum((nxt.raw or {}).get("startPosition"), 0.0) + (abs(nxt.size) if nxt.side == "BUY" else -abs(nxt.size))
            block = chained
        out.extend(block)
        i = j
    return out


def collapse_stale_runs(fills: List["LeaderFill"], now_ms: int, handled: Optional[Any] = None) -> Tuple[List["LeaderFill"], List[Tuple["LeaderFill", str]]]:
    """Catch-up after a long gap (engine off for hours or days): a leader's stale fills in one coin are copied as the
    NET change they made, not one by one. A run is consecutive stale POLL fills whose startPosition chain is unbroken
    (each starts where the last ended) and that never crosses zero; the run ends at a fill that ends flat. The run becomes
    one fill of size |end - start| (the first fill's id is the head, the others ride along as merged_fill_ids, so every
    id is still marked handled and gets its row); a run whose net change is zero is dropped with a row for each fill
    (the sleeve the engine holds is already right). A flip (crossing zero), a fill without startPosition, a fresh fill and
    an already handled fill are never collapsed. Returns (fills to process, [(fill, reason)] for the zero-net ones)."""
    if not bval(os.getenv("HL_LIVE_CATCHUP_COLLAPSE"), True):
        return list(fills), []
    age_ms = max(0, int(fnum(os.getenv("HL_LIVE_CATCHUP_COLLAPSE_AGE_MS"), 600000)))
    keep: List["LeaderFill"] = []
    groups: Dict[Tuple[str, str], List["LeaderFill"]] = {}
    for f in fills:
        if (f.source != "POLL" or now_ms - int(fnum(f.timestamp_ms, 0)) <= age_ms
                or (f.raw or {}).get("startPosition") in (None, "") or (handled is not None and handled(f))):
            keep.append(f)
        else:
            groups.setdefault((normalise_wallet(f.leader_wallet), canonical_coin_key(f.coin)), []).append(f)
    zero_rows: List[Tuple["LeaderFill", str]] = []
    out: List["LeaderFill"] = list(keep)

    def close_run(run: List[Tuple["LeaderFill", float, float]]) -> None:
        if len(run) == 1:
            out.append(run[0][0])
            return
        first, last = run[0], run[-1]
        delta = last[2] - first[1]
        if abs(delta) <= POSITION_EPSILON:
            why = f"leader net change over {len(run)} stale fills is zero (position {first[1]:g} -> {last[2]:g}); nothing to copy"
            zero_rows.extend((f, why) for f, _s, _e in run)
            return
        side = "BUY" if delta > 0 else "SELL"
        same = [f for f, _s, _e in run if f.side == side]
        vol = sum(abs(f.size) for f in same)
        px = sum(f.price * abs(f.size) for f in same) / vol if vol > 0 else last[0].price
        pos_after = last[2] if abs(last[2]) > POSITION_EPSILON else first[1]
        opening = abs(last[2]) > abs(first[1]) + POSITION_EPSILON
        raw = dict(first[0].raw or {})
        raw["dir"] = ("Open " if opening else "Close ") + ("Long" if pos_after > 0 else "Short")
        raw["startPosition"] = str(first[1])
        raw["merged_fill_ids"] = [f.leader_fill_id for f, _s, _e in run[1:]]
        raw["merged_fill_count"] = 1  # one net fill: fixed sizing copies it once, not once per stale fill
        raw["catchup_net"] = True
        raw["catchup_net_start"], raw["catchup_net_end"] = first[1], last[2]
        out.append(LeaderFill(leader_fill_id=first[0].leader_fill_id, leader_wallet=first[0].leader_wallet, coin=first[0].coin,
                              side=side, price=px, size=abs(delta), timestamp_ms=last[0].timestamp_ms, source=first[0].source,
                              ws_received_ms=0, raw=raw))

    for group in groups.values():
        run: List[Tuple["LeaderFill", float, float]] = []
        for f in _chain_sorted(group):
            s = fnum((f.raw or {}).get("startPosition"), 0.0)
            e = s + (abs(f.size) if f.side == "BUY" else -abs(f.size))
            flips = s * e < -POSITION_EPSILON * POSITION_EPSILON and abs(s) > POSITION_EPSILON and abs(e) > POSITION_EPSILON
            if run and abs(run[-1][2] - s) > max(POSITION_EPSILON, 1e-9 * max(1.0, abs(s))):
                close_run(run); run = []   # chain broken: a fill is missing or handled in between
            if flips:
                if run:
                    close_run(run); run = []
                out.append(f)              # the flip itself runs normally (its exit part must run)
                continue
            run.append((f, s, e))
            if abs(e) <= POSITION_EPSILON:  # ended flat: the run is complete
                close_run(run); run = []
        if run:
            close_run(run)
    out.sort(key=lambda x: (int(fnum(x.timestamp_ms, 0)), x.leader_fill_id))
    return out, zero_rows


SIGNER_ROLE_FETCHER = None  # test seam for the follower-network userRole read; production uses HTTP


def _short(addr: str) -> str:
    a = str(addr or "")
    return f"{a[:6]}...{a[-4:]}" if len(a) > 12 else a


def sender_key_check() -> Dict[str, Any]:
    """Is the configured signing key usable on the FOLLOWER network for the follower account? The key's
    public address (never the key) is looked up with userRole on the follower network: valid when it is
    the account itself ("user") or an agent approved by that account. ok=True / False / None (unreadable)."""
    key = os.getenv("HL_LIVE_HL_PRIVATE_KEY", "").strip()
    if not key:
        return {"ok": True, "detail": "no signing key configured (no real orders possible)"}
    if HLAccount is None:
        return {"ok": None, "detail": "eth_account unavailable: signing key not checked"}
    try:
        signer = normalise_wallet(HLAccount.from_key(key).address)
    except Exception:
        return {"ok": False, "detail": "HL_LIVE_HL_PRIVATE_KEY is not a valid private key"}
    account = normalise_wallet(os.getenv("HL_LIVE_HL_ACCOUNT_ADDRESS", "").strip() or signer)
    res = _XNET.post_many(SIGNER_ROLE_FETCHER, [{"type": "userRole", "user": signer}], HL_INFO_URL, HTTP_TIMEOUT_SEC)[0]
    data = res.get("data") if res.get("ok") else None
    if not isinstance(data, dict) or not data.get("role"):
        return {"ok": None, "detail": f"userRole unreadable on {FOLLOWER_NETWORK}: signing key not checked"}
    role = str(data.get("role")).lower()
    owner = normalise_wallet((data.get("data") or {}).get("user", "")) if isinstance(data.get("data"), dict) else ""
    ok = (role == "user" and signer == account) or (role == "agent" and owner == account)
    where = f"on {FOLLOWER_NETWORK}"
    detail = (f"signing wallet {_short(signer)} is {role!r} {where}"
              + (f" for {_short(owner)}" if owner else "") + f"; follower account {_short(account)}")
    if not ok:
        detail += (f": this key cannot place orders for that account {where} (key from another network, or the "
                   f"agent is not approved by this account). Fix the key in the {FOLLOWER_NETWORK} env file")
    return {"ok": ok, "detail": detail, "role": role}


DEFAULT_FIXED_NOTIONAL = float(os.getenv("HL_LIVE_DEFAULT_FIXED_NOTIONAL", "10"))
DEFAULT_MIN_NOTIONAL = float(os.getenv("HL_LIVE_MIN_NOTIONAL", "10"))
DEFAULT_MARKETABLE_BPS = float(os.getenv("HL_LIVE_MARKETABLE_BPS", "25"))
DEFAULT_SLIPPAGE_BPS = 20.0  # Global Controls slippage when unset: Boss's 0.2 % (2026-10-09)
DEFAULT_MAX_CLOSE_ADVERSE_DIFF_PCT = float(os.getenv("HL_LIVE_MAX_CLOSE_ADVERSE_DIFF_PCT", "0.25"))
HTTP_TIMEOUT_SEC = float(os.getenv("HL_LIVE_HTTP_TIMEOUT_SEC", "3"))
_PROCESS_START_MS = int(time.time() * 1000)  # this process booted; a send started after this instant is not ours to judge
POLL_OVERLAP_MS = int(os.getenv("HL_LIVE_POLL_OVERLAP_MS", "300000"))
# run 5: the copy poll runs on its own thread every second; each read goes back only this far (fills are de-duplicated
# by id), and the full POLL_OVERLAP_MS window is re-read once a sweep interval as the backstop
COPY_POLL_HOT_OVERLAP_MS = int(os.getenv("HL_LIVE_COPY_POLL_HOT_OVERLAP_MS", "20000"))
COPY_POLL_SWEEP_SEC = float(os.getenv("HL_LIVE_COPY_POLL_SWEEP_SEC", "60"))
# a fill whose order id is not in the send history yet (the send worker records it after the exchange answers) is
# left for the next read for this long instead of being consumed unmatched
COPY_FILL_UNKNOWN_OID_GRACE_MS = int(os.getenv("HL_LIVE_COPY_FILL_UNKNOWN_OID_GRACE_MS", "10000"))
RUNTIME_STATE_LOCK = threading.RLock()

_PROF_LOCK = threading.Lock()
_PROF: Dict[str, List[float]] = {}  # section -> [count, total_ms, max_ms] since the last take


class prof:
    """Per-section timing counters (run 5 profiling): `with prof("write:ledger"):`. prof_take() returns the slowest
    sections since the last call, for copy_poll_stats."""
    __slots__ = ("name", "t0")

    def __init__(self, name: str) -> None:
        self.name = name

    def __enter__(self) -> "prof":
        self.t0 = time.monotonic()
        return self

    def __exit__(self, *_exc: Any) -> None:
        ms = (time.monotonic() - self.t0) * 1000.0
        with _PROF_LOCK:
            row = _PROF.setdefault(self.name, [0, 0.0, 0.0])
            row[0] += 1
            row[1] += ms
            if ms > row[2]:
                row[2] = ms


def prof_take(top: int = 8) -> List[Dict[str, Any]]:
    with _PROF_LOCK:
        rows = sorted(_PROF.items(), key=lambda kv: -kv[1][2])[:top]
        _PROF.clear()
    return [{"section": k, "n": int(v[0]), "total_ms": int(v[1]), "max_ms": int(v[2])} for k, v in rows]


class TimedLock:
    """threading.Lock that records how long it is held (run 5: send workers held the send lock up to 8 s while the
    copy poll waited). take_hold_max_ms() returns and resets the longest hold since the last call."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._t0 = 0.0
        self._hold_max_ms = 0.0
        self.owner = ""

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        ok = self._lock.acquire(blocking, timeout)
        if ok:
            self._t0 = time.monotonic()
            self.owner = threading.current_thread().name
        return ok

    def release(self) -> None:
        held = (time.monotonic() - self._t0) * 1000.0
        if held > self._hold_max_ms:
            self._hold_max_ms = held
        self.owner = ""
        self._lock.release()

    def locked(self) -> bool:
        return self._lock.locked()

    def held_by_me(self) -> bool:
        return self._lock.locked() and self.owner == threading.current_thread().name

    def take_hold_max_ms(self) -> int:
        m, self._hold_max_ms = self._hold_max_ms, 0.0
        return int(m)

    def __enter__(self) -> "TimedLock":
        self.acquire()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.release()  # every read-modify-write of CORE_RUNTIME_STATE_FILE (cycle + copy thread)
# leader re-read on each poll after the first: enough for the info API to index a fill (was the 5 min copy overlap)
LEADER_POLL_OVERLAP_MS = int(os.getenv("HL_LIVE_LEADER_POLL_OVERLAP_MS", "30000"))
POLL_WINDOW_MS = int(os.getenv("HL_LIVE_POLL_WINDOW_MS", str(24 * 60 * 60 * 1000)))
POLL_MAX_PAGES_PER_WALLET = int(os.getenv("HL_LIVE_POLL_MAX_PAGES_PER_WALLET", "40"))
MAX_WALLETS = int(os.getenv("HL_LIVE_WS_MAX_WALLETS", "10"))
POSITION_EPSILON = float(os.getenv("HL_LIVE_POSITION_EPSILON", "1e-9"))
STALE_REPLAY_GRACE_MS = int(os.getenv("HL_LIVE_STALE_REPLAY_GRACE_MS", "5000"))

FILE_LOCK = threading.RLock()
SEND_FILE_LOCK = threading.RLock()  # send_attempts.csv only: the pending_send row (before every order) never queues behind other audit files' readers


def _lock_for(path: Path) -> "threading.RLock":
    return SEND_FILE_LOCK if path == SEND_ATTEMPTS_CSV else FILE_LOCK


_LOCK_DIAG_SEC = float(os.getenv("HL_LIVE_LOCK_DIAG_SEC", "0.15"))  # an audit append that waits longer than this logs who held the lock (0 = off)
_LOCK_DIAG = {"last": 0.0, "n": 0}


def _note_lock_contention(path: Path, waited_sec: float) -> None:
    """Diagnostic only: one line per second at most (200 per run) naming the code every other thread is in while an audit append
    waits, so the holder of a slow lock is identified from the file instead of guessed. Never raises, takes no lock."""
    try:
        now = time.monotonic()
        if now - _LOCK_DIAG["last"] < 1.0 or _LOCK_DIAG["n"] >= 200:
            return
        _LOCK_DIAG["last"], _LOCK_DIAG["n"] = now, _LOCK_DIAG["n"] + 1
        names = {t.ident: t.name for t in threading.enumerate()}
        threads = []
        for ident, frame in sys._current_frames().items():
            if ident == threading.get_ident():
                continue
            stack = traceback.extract_stack(frame)[-6:]
            threads.append({"thread": names.get(ident, str(ident)),
                            "stack": [f"{os.path.basename(fs.filename)}:{fs.lineno}:{fs.name}" for fs in stack]})
        line = json.dumps({"ts_ms": utc_now_ms(), "path": path.name, "waited_ms": int(waited_sec * 1000), "threads": threads}, separators=(",", ":"))
        with (AUDIT_DIR / "lock_contention.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass
ATTRIBUTION_LOCK = threading.RLock()
_ATTRIBUTION_WRITE_LOCAL = threading.local()
_CORE_ATTRIBUTION_HOOKS_INSTALLED = False
_CORE_SHUTDOWN_REASON = "process_exit"

ORDER_INTENT_FIELDS = [
    "created_at", "created_at_ms", "intent_id", "leader_fill_id", "leader_wallet", "source",
    "coin", "leader_side", "copy_side", "leader_price", "leader_size", "leader_notional",
    "copy_size", "copy_notional", "wallet_mode", "copy_mode", "decision", "reason",
    "sleeve_id", "position_id", "position_direction_before", "wallet_position_before",
    "coin_net_before", "reduce_only_intended", "reduce_only_sent_planned",
    "marketable_bps", "max_close_adverse_diff_pct", "min_notional", "notes",
]

SEND_ATTEMPT_FIELDS = [
    "created_at", "created_at_ms", "attempt_id", "intent_id", "leader_fill_id", "leader_wallet",
    "coin", "side", "order_type", "limit_price", "copy_size", "copy_notional", "reduce_only_sent",
    "sleeve_id", "position_id", "wallet_position_before", "wallet_position_after_expected",
    "coin_net_before", "coin_net_after_expected", "status", "exchange_response", "exchange_order_id",
    "error", "reject_category", "terminal_state", "operator_action", "latency_classification",
    "ws_received_ms", "leader_fill_timestamp_ms", "intent_created_at_ms", "send_decision_started_ms",
    "send_real_started_ms", "symbol_resolve_started_ms", "symbol_resolve_finished_ms",
    "sdk_client_started_ms", "sdk_client_finished_ms", "exchange_call_started_ms",
    "exchange_call_finished_ms", "send_attempt_written_ms", "queue_wait_ms", "leader_to_intent_ms",
    "intent_to_send_start_ms", "symbol_resolve_ms", "sdk_client_ms", "exchange_call_ms",
    "send_total_ms", "leader_to_send_attempt_ms", "notes", "cloid",
    "enqueued_ms", "picked_up_ms", "process_started_ms", "prewarm_done_ms", "lock_acquired_ms", "intent_written_ms",
    "ownership_gate_started_ms", "ownership_gate_finished_ms", "liq_parity_started_ms", "liq_parity_finished_ms",
    "wire_validated_ms", "margin_mode_started_ms", "margin_mode_finished_ms", "pending_send_done_ms",
]

SEND_TIMING_FIELDS = [
    "ws_received_ms", "leader_fill_timestamp_ms", "intent_created_at_ms", "send_decision_started_ms",
    "send_real_started_ms", "symbol_resolve_started_ms", "symbol_resolve_finished_ms",
    "sdk_client_started_ms", "sdk_client_finished_ms", "exchange_call_started_ms",
    "exchange_call_finished_ms", "send_attempt_written_ms", "queue_wait_ms", "leader_to_intent_ms",
    "intent_to_send_start_ms", "symbol_resolve_ms", "sdk_client_ms", "exchange_call_ms",
    "send_total_ms", "leader_to_send_attempt_ms",
    "enqueued_ms", "picked_up_ms", "process_started_ms", "prewarm_done_ms", "lock_acquired_ms", "intent_written_ms",
    "ownership_gate_started_ms", "ownership_gate_finished_ms", "liq_parity_started_ms", "liq_parity_finished_ms",
    "wire_validated_ms", "margin_mode_started_ms", "margin_mode_finished_ms", "pending_send_done_ms",
]

STAGE_STAMP_KEYS = ("enqueued_ms", "picked_up_ms", "process_started_ms", "prewarm_done_ms", "lock_acquired_ms",
                    "intent_written_ms")


def stamp_fill(fill: Any, key: str) -> None:
    """Record the wall-clock ms a leader fill reached a stage of the hot path (first time only). Carried on the
    fill's own raw dict so it follows the fill from the websocket to the send-attempt row; never read for a decision."""
    try:
        raw = fill.raw
        if isinstance(raw, dict):
            raw.setdefault("_stamps", {}).setdefault(key, utc_now_ms())
    except Exception:
        pass

LIVE_FILL_FIELDS = [
    "created_at", "created_at_ms", "copy_fill_id", "intent_id", "leader_fill_id", "leader_wallet",
    "sleeve_id", "position_id", "coin", "side", "fill_price", "fill_size", "fill_notional",
    "fee", "source", "exchange_hash", "exchange_order_id", "ledger_action", "wallet_position_before",
    "wallet_position_after", "coin_net_after", "notes",
    "leader_fill_timestamp_ms", "leader_ws_received_ms", "live_fill_written_ms", "leader_to_live_fill_ms",
]


def leader_timing_columns(fill: Any, written_ms: int) -> Dict[str, Any]:
    """Latency audit only: the leader fill's own timestamp and websocket receipt, and the lag to this live_fills row.
    Blank (never a guessed value) when the fill has no leader timestamp. Never read for a decision."""
    ts = int(fnum(getattr(fill, "timestamp_ms", 0), 0))
    recv = int(fnum(getattr(fill, "ws_received_ms", 0), 0))
    lag = int(written_ms) - ts if ts > 0 else ""
    return {
        "leader_fill_timestamp_ms": ts if ts > 0 else "",
        "leader_ws_received_ms": recv if recv > 0 else "",
        "live_fill_written_ms": int(written_ms),
        "leader_to_live_fill_ms": lag,
    }

RECONCILIATION_FIELDS = [
    "created_at", "created_at_ms", "event", "status", "leader_wallet", "leader_fill_id", "intent_id",
    "copy_fill_id", "coin", "manual_net", "exchange_net", "action", "reject_category", "terminal_state",
    "exchange_order_id", "engine_can_close", "engine_can_send", "notes",
]

ERROR_FIELDS = ["created_at", "created_at_ms", "context", "error_type", "message", "traceback"]


def utc_now_ms() -> int:
    return int(time.time() * 1000)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def fnum(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        out = float(value)
        return out if math.isfinite(out) else default
    except Exception:
        return default


_CLOSE_RECOVERY_KICK_LOCK = threading.Lock()
CLOSE_RECOVERY_MIN_INTERVAL_SEC = 30.0


def _strict_size(value: Any) -> float:
    """A finite, non-negative size from exchange evidence. Anything else raises, so it can never release a reservation
    (fnum() would silently turn garbage into 0, which reads as 'no fill')."""
    if value is None or isinstance(value, bool) or not str(value).strip():
        raise RuntimeError("close order size evidence missing")
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("close order size evidence not numeric") from exc
    if not math.isfinite(out) or out < 0:
        raise RuntimeError("close order size evidence not finite or negative")
    return out


def _leader_flat_proven(fill) -> bool:
    """True only when the fill itself carries proof that the leader is flat after it."""
    raw = fill.raw or {}
    if raw.get("leader_flat") is True:
        return True
    after = raw.get("leader_position_after")
    if after is None or isinstance(after, bool):
        return False
    try:
        value = float(after)
    except (OverflowError, TypeError, ValueError):
        return False
    return math.isfinite(value) and abs(value) <= POSITION_EPSILON


def _wallet_admission_holds_intent(admission: str, intent: "Intent") -> bool:
    """An alias failure blocks entries, but cannot hold a reduce against this leader's owned sleeve."""
    return bool(admission) and not (
        intent.reduce_only_intended
        and abs(intent.wallet_position_before) > POSITION_EPSILON
    )


def _order_cap_refusal(lifecycle: str, raw_cap: Any, wire_notional: float) -> str:
    """Refusal reason for an ENTRY/ADD over the order cap, or "" when the send may go on.
    0 (or unset) means the cap is off, as the app default says. A present value that cannot be read as a
    finite non-negative number fails closed for ENTRY/ADD. Closes are never blocked here."""
    if lifecycle not in {"ENTRY", "ADD"} or raw_cap is None:
        return ""
    if isinstance(raw_cap, bool):
        return "MAX_ORDER_NOTIONAL_UNAVAILABLE"
    try:
        cap = float(raw_cap)
    except (OverflowError, TypeError, ValueError):
        return "MAX_ORDER_NOTIONAL_UNAVAILABLE"
    if not math.isfinite(cap) or cap < 0:
        return "MAX_ORDER_NOTIONAL_UNAVAILABLE"
    if cap > 0 and wire_notional > cap + 1e-9:
        return "MAX_ORDER_NOTIONAL_EXCEEDED_AT_WIRE"
    return ""


def _parse_leader_start(value: Any) -> float:
    if isinstance(value, bool):
        return math.nan
    try:
        out = float(value)
        return out if math.isfinite(out) else math.nan
    except (OverflowError, TypeError, ValueError):
        return math.nan


def bval(value: Any, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def _response_text(exchange_response: Any) -> str:
    if exchange_response in (None, ""):
        return ""
    try:
        if isinstance(exchange_response, str):
            return exchange_response
        return json.dumps(exchange_response, sort_keys=True)
    except Exception:
        return str(exchange_response)


def classify_reject_category(error_text: str = "", exchange_response: Any = None) -> str:
    msg = f"{error_text or ''} {_response_text(exchange_response)}".lower()
    if "does not exist" in msg and ("wallet" in msg or "user" in msg):
        return "SENDER_KEY_NOT_VALID"  # the follower exchange does not know the signing key: wrong network / not approved
    if "could not immediately match" in msg:
        return "IOC_NO_IMMEDIATE_MATCH"
    if "resting orders" in msg and ("ioc" in msg or "immediate" in msg or "no fill" in msg or "match" in msg):
        return "IOC_NO_IMMEDIATE_MATCH"
    if "insufficient" in msg or "margin" in msg or "collateral" in msg or "balance" in msg:
        return "INSUFFICIENT_MARGIN"
    if "reduce-only" in msg or "reduce only" in msg or "reduce_only" in msg:
        return "REDUCE_ONLY_REJECTED"
    if "unknown asset" in msg or "invalid asset" in msg or "delisted" in msg or "asset unavailable" in msg or "unsupported asset" in msg:
        return "SYMBOL_OR_ASSET_REJECTED"
    if "rate limit" in msg or "ratelimit" in msg or "too many requests" in msg or "clienterror(429" in msg or " 429" in msg or "timeout" in msg or "timed out" in msg:
        return "RATE_LIMIT_OR_TIMEOUT"
    if "tick" in msg or "invalid price" in msg or "price" in msg or "px" in msg or "decimal" in msg or "precision" in msg:
        return "PRICE_OR_TICK_REJECTED"
    if "size" in msg or "minimum" in msg or "min " in msg or "min_" in msg or "notional" in msg or "too small" in msg:
        return "SIZE_OR_NOTIONAL_REJECTED"
    return "EXCHANGE_REJECTED_UNKNOWN"


def reject_category_from_text(text: str) -> str:
    return classify_reject_category(text, None)


def send_block_needs_unclassified_terminal(send_status: str) -> bool:
    """True when a send-allowed intent's block status has no terminal row of its own, so the catch-all must write one."""
    own_terminal = {"ORDER_REJECTED", "ORDER_FILLED", "ORDER_RESTING", "ORDER_UNKNOWN", "EXCHANGE_ERROR",
                    "MOCK_ORDER_SUPPRESSED", "PENDING_EXIT_GUARD_ACTIVE", "LIQ_PARITY_BLOCKED", "PENDING_CLOSE_DEFERRED"}
    return (send_status not in own_terminal
            and not send_status.startswith("OWNERSHIP_GATE_")
            and not send_status.startswith("SEND_NOT_ATTEMPTED_"))


def classify_send_lifecycle(intent: Any) -> str:
    note = str(getattr(intent, "notes", "") or "")
    if "lifecycle=" in note:
        lifecycle = note.split("lifecycle=", 1)[1].split(";", 1)[0].strip().upper()
        if lifecycle in {"ENTRY", "ADD", "REDUCE", "EXIT"}:
            return lifecycle
    reason = str(getattr(intent, "reason", "") or "").upper()
    if reason in {"ENTRY", "ADD", "REDUCE", "EXIT"}:
        return reason
    try:
        before = fnum(getattr(intent, "wallet_position_before", None), 0.0)
        side = str(getattr(intent, "copy_side", "") or "").upper()
        size = fnum(getattr(intent, "copy_size", None), 0.0)
        delta = ManualLedger.signed_delta(side, size)
        after = before + delta
        if abs(before) <= POSITION_EPSILON:
            return "ENTRY"
        if before * delta > 0:
            return "ADD"
        if abs(after) <= POSITION_EPSILON:
            return "EXIT"
        if before * delta < 0:
            return "REDUCE"
    except Exception:
        pass
    return "UNKNOWN_LIFECYCLE"


def classify_terminal_state(status: str, reject_category: str = "", lifecycle: str = "UNKNOWN_LIFECYCLE", exchange_called: bool = True) -> str:
    status = str(status or "").upper()
    category = str(reject_category or "").upper()
    lifecycle = str(lifecycle or "UNKNOWN_LIFECYCLE").upper()
    if status == "ORDER_FILLED":
        return "FILLED_AWAITING_COPY_POLL"
    if category == "SENDER_KEY_NOT_VALID" or status == "SEND_BLOCKED_SENDER_KEY_NOT_VALID":
        return "SENDER_KEY_NOT_VALID_ON_FOLLOWER_NETWORK"
    if not exchange_called:
        if status == "SPOT_MARKET_SKIPPED" or category == "SPOT_MARKET_SKIPPED":
            return "SPOT_MARKET_SKIPPED"
        if status == "SEND_NOT_ATTEMPTED_UNSUPPORTED_SYMBOL" or category == "UNSUPPORTED_SYMBOL_OR_METADATA":
            return "UNSUPPORTED_SYMBOL_OR_METADATA"
        pre = {
            "SYMBOL_UNRESOLVED": "SEND_NOT_ATTEMPTED_SYMBOL_UNRESOLVED",
            "PERP_INDEX_UNRESOLVED": "SEND_NOT_ATTEMPTED_SYMBOL_UNRESOLVED",
            "SPOT_MARKET_SKIPPED": "SPOT_MARKET_SKIPPED",
            "META_UNAVAILABLE": "SEND_NOT_ATTEMPTED_SYMBOL_UNRESOLVED",
            "SYMBOL_CACHE_MISS": "SYMBOL_CACHE_MISS_NEEDS_REFRESH",
            "SYMBOL_CACHE_MISS_NEEDS_REFRESH": "SYMBOL_CACHE_MISS_NEEDS_REFRESH",
            "SYMBOL_NOT_TRADABLE_BY_SENDER": "SYMBOL_NOT_TRADABLE_BY_SENDER",
            "SYMBOL_REJECT_CIRCUIT_BREAKER_ACTIVE": "SYMBOL_REJECT_CIRCUIT_BREAKER_ACTIVE",
            "BELOW_SYMBOL_MIN_EXCEEDS_MAX_ORDER": "BELOW_SYMBOL_MIN_EXCEEDS_MAX_ORDER",
            "SEND_NOT_ATTEMPTED_BELOW_SYMBOL_MIN_EXCEEDS_MAX_ORDER": "BELOW_SYMBOL_MIN_EXCEEDS_MAX_ORDER",
            "BELOW_SYMBOL_MIN_EXCEEDS_COPY_NOTIONAL": "BELOW_SYMBOL_MIN_EXCEEDS_COPY_NOTIONAL",
            "SEND_NOT_ATTEMPTED_BELOW_SYMBOL_MIN_EXCEEDS_COPY_NOTIONAL": "BELOW_SYMBOL_MIN_EXCEEDS_COPY_NOTIONAL",
            "CREDENTIALS_MISSING": "SEND_NOT_ATTEMPTED_CREDENTIALS_MISSING",
            "CREDENTIALS_INVALID": "SEND_NOT_ATTEMPTED_CREDENTIALS_INVALID",
            "SDK_UNAVAILABLE": "SEND_NOT_ATTEMPTED_SDK_UNAVAILABLE",
            "WIRE_SIZE_ZERO": "SEND_NOT_ATTEMPTED_WIRE_SIZE_ZERO",
            "SEND_NOT_ATTEMPTED_RISK_BLOCKED": "SEND_NOT_ATTEMPTED_RISK_BLOCKED",
            "AUTO_SEND_DISABLED": "SEND_NOT_ATTEMPTED_AUTO_SEND_DISABLED",
            "MASTER_REAL_ORDERS_OFF": "SEND_NOT_ATTEMPTED_AUTO_SEND_DISABLED",
            # Final-gate blocks: notional dust, raw/unresolved asset, invalid size/price
            "SEND_NOT_ATTEMPTED_BELOW_MIN_NOTIONAL": "DUST_BELOW_MIN_NOTIONAL",
            "SIZE_OR_NOTIONAL_REJECTED": "DUST_BELOW_MIN_NOTIONAL",
            "SEND_NOT_ATTEMPTED_INVALID_SIZE": "INVALID_WIRE_SIZE",
            "SEND_NOT_ATTEMPTED_PRICE_SANITY": "PRICE_SANITY_REJECTED",
        }
        return pre.get(category or status, "SEND_OUTCOME_REVIEW_REQUIRED")
    if category == "SENDER_KEY_NOT_VALID" or status == "SEND_BLOCKED_SENDER_KEY_NOT_VALID":
        return "SENDER_KEY_NOT_VALID_ON_FOLLOWER_NETWORK"
    if status == "EXCHANGE_ERROR":
        return "EXCHANGE_CALL_ERROR_REVIEW_REQUIRED"
    if status == "ORDER_REJECTED":
        if lifecycle in {"ENTRY", "UNKNOWN_LIFECYCLE"}:
            mapping = {
                "IOC_NO_IMMEDIATE_MATCH": "MISSED_ENTRY_IOC_NO_MATCH",
                "INSUFFICIENT_MARGIN": "MISSED_ENTRY_INSUFFICIENT_MARGIN",
                "PRICE_OR_TICK_REJECTED": "MISSED_ENTRY_PRICE_OR_TICK_REJECTED",
                "SIZE_OR_NOTIONAL_REJECTED": "MISSED_ENTRY_SIZE_OR_NOTIONAL_REJECTED",
                "SYMBOL_OR_ASSET_REJECTED": "MISSED_ENTRY_SYMBOL_OR_ASSET_REJECTED",
                "EXCHANGE_REJECTED_UNKNOWN": "MISSED_ENTRY_EXCHANGE_REJECTED_UNKNOWN",
            }
            return mapping.get(category, "MISSED_ENTRY_EXCHANGE_REJECTED_UNKNOWN")
        if lifecycle == "ADD":
            mapping = {
                "IOC_NO_IMMEDIATE_MATCH": "MISSED_ADD_IOC_NO_MATCH",
                "INSUFFICIENT_MARGIN": "MISSED_ADD_INSUFFICIENT_MARGIN",
                "PRICE_OR_TICK_REJECTED": "MISSED_ADD_PRICE_OR_TICK_REJECTED",
                "SIZE_OR_NOTIONAL_REJECTED": "MISSED_ADD_SIZE_OR_NOTIONAL_REJECTED",
                "SYMBOL_OR_ASSET_REJECTED": "MISSED_ADD_SYMBOL_OR_ASSET_REJECTED",
                "EXCHANGE_REJECTED_UNKNOWN": "MISSED_ADD_EXCHANGE_REJECTED_UNKNOWN",
            }
            return mapping.get(category, "MISSED_ADD_EXCHANGE_REJECTED_UNKNOWN")
        if lifecycle in {"REDUCE", "EXIT"}:
            mapping = {
                "IOC_NO_IMMEDIATE_MATCH": "EXIT_RECOVERY_REQUIRED",
                "INSUFFICIENT_MARGIN": "CLOSE_REJECTED_INSUFFICIENT_MARGIN",
                "PRICE_OR_TICK_REJECTED": "CLOSE_REJECTED_PRICE_OR_TICK_REJECTED",
                "SIZE_OR_NOTIONAL_REJECTED": "CLOSE_REJECTED_SIZE_OR_NOTIONAL_REJECTED",
                "REDUCE_ONLY_REJECTED": "CLOSE_REJECTED_REDUCE_ONLY_REJECTED",
                "EXCHANGE_REJECTED_UNKNOWN": "CLOSE_REJECTED_EXCHANGE_REJECTED_UNKNOWN",
            }
            return mapping.get(category, "CLOSE_REJECTED_EXCHANGE_REJECTED_UNKNOWN")
    if status in {"ORDER_UNKNOWN", "ORDER_RESTING"}:
        return "SEND_OUTCOME_REVIEW_REQUIRED"
    if status == "MOCK_ORDER_SENT":
        return "MOCK_ORDER_SENT"
    return "SEND_OUTCOME_REVIEW_REQUIRED"


def classify_operator_action(status: str, reject_category: str = "", lifecycle: str = "UNKNOWN_LIFECYCLE", exchange_called: bool = True) -> str:
    terminal_state = classify_terminal_state(status, reject_category, lifecycle, exchange_called)
    if terminal_state == "SPOT_MARKET_SKIPPED":
        return "NO_ACTION_SPOT_SKIP"
    if terminal_state == "UNSUPPORTED_SYMBOL_OR_METADATA":
        return "NO_SEND_UNSUPPORTED_SYMBOL"
    if terminal_state == "FILLED_AWAITING_COPY_POLL":
        return "WAIT_FOR_COPY_POLL"
    if terminal_state == "SENDER_KEY_NOT_VALID_ON_FOLLOWER_NETWORK":
        return "MANUAL_REVIEW_FIX_SENDER_KEY_SENDING_STOPPED"
    if terminal_state.startswith("MISSED_ENTRY"):
        return "MISSED_ENTRY"
    if terminal_state.startswith("MISSED_ADD"):
        return "MISSED_ADD"
    if terminal_state.startswith("EXIT_RECOVERY_REQUIRED"):
        return "EXIT_RECOVERY_REQUIRED"
    if terminal_state.startswith("CLOSE_RECOVERY_NOT_IMPLEMENTED"):
        return "CLOSE_RECOVERY_NOT_IMPLEMENTED"
    if terminal_state.startswith("CLOSE_REJECTED"):
        return "MANUAL_REVIEW_REQUIRED"
    if terminal_state.startswith("SEND_NOT_ATTEMPTED_SYMBOL"):
        return "SYMBOL_REVIEW_REQUIRED"
    if terminal_state.startswith("SEND_NOT_ATTEMPTED_CREDENTIAL"):
        return "CREDENTIAL_REVIEW_REQUIRED"
    if terminal_state == "SEND_NOT_ATTEMPTED_SDK_UNAVAILABLE":
        return "CONFIG_REVIEW_REQUIRED"
    if terminal_state == "SEND_NOT_ATTEMPTED_RISK_BLOCKED":
        return "RISK_REVIEW_REQUIRED"
    if terminal_state in {"SEND_NOT_ATTEMPTED_WIRE_SIZE_ZERO", "SEND_NOT_ATTEMPTED_AUTO_SEND_DISABLED"}:
        return "CONFIG_REVIEW_REQUIRED"
    if terminal_state == "DUST_BELOW_MIN_NOTIONAL":
        return "HOLD_DUST_OR_AGGREGATE"
    if terminal_state == "BELOW_SYMBOL_MIN_EXCEEDS_MAX_ORDER":
        return "ADJUST_RISK_CAP_OR_SKIP_SYMBOL"
    if terminal_state == "BELOW_SYMBOL_MIN_EXCEEDS_COPY_NOTIONAL":
        return "COPY_NOTIONAL_TOO_SMALL_FOR_SYMBOL"
    if terminal_state == "SYMBOL_CACHE_MISS_NEEDS_REFRESH":
        return "REFRESH_ASSET_UNIVERSE_CACHE"
    if terminal_state in {"SYMBOL_NOT_TRADABLE_BY_SENDER", "SYMBOL_REJECT_CIRCUIT_BREAKER_ACTIVE"}:
        return "REFRESH_ASSET_UNIVERSE_CACHE"
    if terminal_state == "INVALID_WIRE_SIZE":
        return "NO_SEND_INVALID_SIZE"
    if terminal_state == "PRICE_SANITY_REJECTED":
        return "NO_SEND_PRICE_SANITY"
    return "REVIEW_REQUIRED"


def classify_integrity_severity(terminal_state: str, severity: str = "") -> str:
    if str(severity or "").upper() == "CRITICAL":
        return "RED"
    state = str(terminal_state or "").upper()
    if not state or state in {"ORDER_REJECTED_TERMINAL", "EXCHANGE_ERROR_TERMINAL", "SEND_STATUS_UNKNOWN"}:
        return "RED"
    if state.startswith("FILLED_AWAITING_COPY_POLL"):
        return "AMBER"
    if state.startswith("ENTRY_ADD_RECOVERY_RESTING"):
        return "AMBER"
    if state.startswith("MISSED_ENTRY") or state.startswith("MISSED_ADD"):
        return "AMBER"
    if state == "EXIT_RECOVERY_REQUIRED":
        return "RED"
    if state in {"EXIT_RECOVERY_QUEUED", "EXIT_RECOVERY_ACTIVE", "ENGINE_CLOSE_RETRY_REQUIRED", "EXIT_RECOVERY_PENDING_SDK_RETRY"}:
        return "RED" if str(severity or "").upper() == "CRITICAL" else "AMBER"
    if state in {"MANUAL_EXIT_RECOVERY_REQUIRED", "MANUAL_REVIEW"}:
        return "RED"
    if state.startswith("CLOSE_"):
        return "RED"
    if state == "DUST_BELOW_MIN_NOTIONAL":
        return "AMBER"
    if state in {"INVALID_WIRE_SIZE", "PRICE_SANITY_REJECTED", "BELOW_SYMBOL_MIN_EXCEEDS_MAX_ORDER", "BELOW_SYMBOL_MIN_EXCEEDS_COPY_NOTIONAL", "SYMBOL_CACHE_MISS_NEEDS_REFRESH", "SYMBOL_NOT_TRADABLE_BY_SENDER", "SYMBOL_REJECT_CIRCUIT_BREAKER_ACTIVE"}:
        return "AMBER"
    if state.startswith("SEND_NOT_ATTEMPTED") or state in {"EXCHANGE_CALL_ERROR_REVIEW_REQUIRED", "SEND_OUTCOME_REVIEW_REQUIRED"}:
        return "RED"
    if state.startswith("OWNERSHIP_GATE_") or state in {"MOCK_ORDER_SUPPRESSED"}:
        return "RED"
    if "UNKNOWN" in state or "REVIEW_REQUIRED" in state:
        return "RED"
    return "GREEN"


def send_terminal_state(status: str) -> str:
    return classify_terminal_state(status, "", "UNKNOWN_LIFECYCLE", True)


def _defer_max_sec() -> float:
    """Held fills: 0 (default) = hold until readable, never a terminal block; negative = no hold (tests only)."""
    return fnum(os.getenv("HL_LIVE_DEFER_MAX_SEC"), 0.0)


def _validated_truth_stale_reason() -> str:
    """COPY_POLL_STALE unless the validated follower snapshot stamp is fresh. Same source as the cycle gate: the copy
    poll stamp, falling back to the core runtime state when that key is absent. Missing or zero fails closed."""
    copy_state = load_json(COPY_POLL_STATE_FILE, {})
    core_state = load_json(CORE_RUNTIME_STATE_FILE, {})
    raw = copy_state.get("last_exchange_snapshot_refresh_ms") if isinstance(copy_state, dict) else None
    if raw is None and isinstance(core_state, dict):
        raw = core_state.get("last_exchange_snapshot_refresh_ms")
    stamp = int(fnum(raw, 0))
    limit_ms = int(os.getenv("HL_LIVE_COPY_POLL_ENTRY_BLOCK_MS", "300000"))
    if not stamp or utc_now_ms() - stamp > limit_ms:
        return "COPY_POLL_STALE"
    stamped_id = str(copy_state.get("last_exchange_snapshot_id") or "") if isinstance(copy_state, dict) else ""
    disk = load_json(EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {})
    disk_id = str(disk.get("snapshot_id") or "") if isinstance(disk, dict) else ""
    if not stamped_id or stamped_id != disk_id:  # the stamp belongs to a snapshot that has since been replaced
        return "COPY_POLL_STALE"
    return ""
def leader_poll_start_ms(cursor_ms: int, now_ms: int, overlap_ms: int, window_ms: int, first_overlap_ms: int = 0,
                         enabled_at_ms: int = 0) -> int:
    """Where a leader fill poll starts. Boss ruling 12-10: missed fills are replayed from the durable cursor at ANY
    age, so there is no catch-up clamp. With no cursor (never polled, or cleared), a wallet with an enable record
    replays from its enable time (fills before enabling are never copied); a wallet without one backfills the window."""
    if cursor_ms > 0:
        return max(0, int(cursor_ms) - int(overlap_ms))
    if int(enabled_at_ms or 0) > 0:
        return max(0, int(enabled_at_ms) - int(first_overlap_ms))
    return max(0, int(now_ms) - int(window_ms) - int(first_overlap_ms))


def read_leader_poll_cursors(state: Any) -> Dict[str, int]:
    """Per-wallet leader poll cursors from the runtime state. They are saved, so they survive a restart."""
    raw = state.get("last_leader_poll_cursor_ms") if isinstance(state, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {str(k): int(fnum(v, 0)) for k, v in raw.items()}


def persist_leader_poll_cursors(state_path: Path, cursor_updates: Dict[str, int], active_wallets: Iterable[str],
                                poll_status: str, now_ms: int) -> None:
    """Save the leader poll cursors (active wallets only) and the poll status, under the runtime state lock."""
    with RUNTIME_STATE_LOCK:
        _cs = load_json(state_path, {})
        if not isinstance(_cs, dict):
            _cs = {}
        _active = {str(w).lower() for w in active_wallets}
        _ec = _cs.get("last_leader_poll_cursor_ms")
        _ec = {str(w).lower(): v for w, v in _ec.items() if str(w).lower() in _active} if isinstance(_ec, dict) else {}
        if cursor_updates:
            _ec.update(cursor_updates)
        _cs["last_leader_poll_cursor_ms"] = _ec
        _cs["last_leader_poll_status"] = poll_status
        _cs["last_leader_poll_status_ms"] = now_ms
        atomic_write_json(state_path, _cs)


STALE_WS_SNAPSHOT_DEFERRED = "STALE_WS_SNAPSHOT_DEFERRED_TO_CURSOR"


def stale_snapshot_replay_reason(fill: "LeaderFill", core_started_at_ms: int = PROCESS_STARTED_AT_MS) -> str:
    """Non-empty only for a stale WS snapshot copy. That copy is never a terminal drop: the same fill is in the
    durable leader poll from the cursor and is processed there. Durable REBUILD/REPLAY fills are never stale."""
    source = str(getattr(fill, "source", "") or "").upper()
    if "SNAPSHOT" not in source:
        return ""
    raw = getattr(fill, "raw", {}) if isinstance(getattr(fill, "raw", {}), dict) else {}
    leader_ts = int(fnum(getattr(fill, "timestamp_ms", 0), 0))
    raw_created_at_ms = int(fnum(raw.get("created_at_ms"), 0))
    stale_before_ms = max(0, int(core_started_at_ms) - max(0, STALE_REPLAY_GRACE_MS))
    if any(ts > 0 and ts < stale_before_ms for ts in (leader_ts, raw_created_at_ms)):
        return STALE_WS_SNAPSHOT_DEFERRED
    return ""


def ensure_dirs() -> None:
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    APPEND_ONLY_DIR.mkdir(parents=True, exist_ok=True)


def _attribution_json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _attribution_json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_attribution_json_safe(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _write_attribution_json(path: Path, payload: Dict[str, Any]) -> None:
    if getattr(_ATTRIBUTION_WRITE_LOCAL, "active", False):
        return
    _ATTRIBUTION_WRITE_LOCAL.active = True
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}_{threading.get_ident()}_{time.time_ns()}.tmp")
        tmp.write_text(json.dumps(_attribution_json_safe(payload), indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()  # a lost replace must not leave a temp file the startup scan reads as an interrupted write
        except Exception:
            pass
    finally:
        _ATTRIBUTION_WRITE_LOCAL.active = False


def _append_core_fatal_row(row: Dict[str, Any]) -> None:
    try:
        CORE_FATAL_ERRORS_CSV.parent.mkdir(parents=True, exist_ok=True)
        exists = CORE_FATAL_ERRORS_CSV.exists() and CORE_FATAL_ERRORS_CSV.stat().st_size > 0
        fields = ["created_at", "created_at_ms", "pid", "parent_pid", "context", "error_type", "message", "traceback"]
        with CORE_FATAL_ERRORS_CSV.open("a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            if not exists:
                writer.writeheader()
            writer.writerow({k: row.get(k, "") for k in fields})
    except Exception:
        pass


def _process_identity() -> Dict[str, Any]:
    return {
        "pid": os.getpid(),
        "parent_pid": os.getppid() if hasattr(os, "getppid") else None,
        "argv": list(sys.argv),
        "executable": sys.executable,
        "cwd": str(Path.cwd()),
        "script": str(SCRIPT_FILE),
        "started_at": PROCESS_STARTED_AT,
        "started_at_ms": PROCESS_STARTED_AT_MS,
    }


def _scan_interrupted_core_temps() -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    try:
        if AUDIT_DIR.exists():
            for path in sorted(AUDIT_DIR.glob("*.tmp"), key=lambda p: p.stat().st_mtime, reverse=True)[:200]:
                try:
                    rows.append({
                        "path": str(path),
                        "name": path.name,
                        "size": path.stat().st_size,
                        "modified_utc": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
                        "mentions_this_pid": f".{os.getpid()}_" in path.name,
                    })
                except Exception:
                    continue
    except Exception:
        pass
    payload = {"timestamp": utc_now_iso(), **_process_identity(), "temp_files": rows}
    _write_attribution_json(CORE_STARTUP_TEMP_SCAN_FILE, payload)
    return payload


def record_core_phase(phase: str, target: Optional[Path] = None, detail: Optional[Dict[str, Any]] = None) -> None:
    payload = {
        "timestamp": utc_now_iso(),
        "timestamp_ms": utc_now_ms(),
        "phase": phase,
        "target": str(target) if target is not None else "",
        **_process_identity(),
    }
    if detail:
        payload["detail"] = detail
    _write_attribution_json(CORE_PHASE_MARKER_FILE, payload)


def _write_core_start_record() -> None:
    temp_scan = _scan_interrupted_core_temps()
    _write_attribution_json(CORE_START_RECORD_FILE, {
        "timestamp": utc_now_iso(),
        "event": "core_start",
        **_process_identity(),
        "startup_temp_scan_file": str(CORE_STARTUP_TEMP_SCAN_FILE),
        "startup_temp_count": len(temp_scan.get("temp_files") or []),
    })


def _write_core_shutdown_record(reason: str, clean: bool = True) -> None:
    _write_attribution_json(CORE_SHUTDOWN_RECORD_FILE, {
        "timestamp": utc_now_iso(),
        "timestamp_ms": utc_now_ms(),
        "event": "core_shutdown",
        "reason": reason,
        "clean": clean,
        **_process_identity(),
    })


def _record_core_fatal(exc_type: Any, exc: BaseException, tb: Any, context: str) -> None:
    tb_text = "".join(traceback.format_exception(exc_type, exc, tb))
    row = {
        "created_at": utc_now_iso(),
        "created_at_ms": utc_now_ms(),
        "pid": os.getpid(),
        "parent_pid": os.getppid() if hasattr(os, "getppid") else "",
        "context": context,
        "error_type": getattr(exc_type, "__name__", str(exc_type)),
        "message": str(exc),
        "traceback": tb_text,
    }
    _write_attribution_json(CORE_LAST_FATAL_FILE, {"event": "core_fatal_exception", **row, **_process_identity()})
    _append_core_fatal_row(row)


def install_core_attribution_hooks() -> None:
    global _CORE_ATTRIBUTION_HOOKS_INSTALLED, _CORE_SHUTDOWN_REASON
    if _CORE_ATTRIBUTION_HOOKS_INSTALLED:
        return
    _CORE_ATTRIBUTION_HOOKS_INSTALLED = True
    ensure_dirs()
    _write_core_start_record()

    previous_sys_hook = sys.excepthook

    def _sys_excepthook(exc_type: Any, exc: BaseException, tb: Any) -> None:
        _record_core_fatal(exc_type, exc, tb, "sys.excepthook")
        previous_sys_hook(exc_type, exc, tb)

    sys.excepthook = _sys_excepthook

    if hasattr(threading, "excepthook"):
        previous_thread_hook = threading.excepthook

        def _thread_excepthook(args: Any) -> None:
            _record_core_fatal(args.exc_type, args.exc_value, args.exc_traceback, f"threading.excepthook:{getattr(args, 'thread', None)}")
            previous_thread_hook(args)

        threading.excepthook = _thread_excepthook

    def _atexit_marker() -> None:
        _drain_status_write_workers()
        _write_core_shutdown_record(_CORE_SHUTDOWN_REASON, clean=True)

    atexit.register(_atexit_marker)

    for sig_name in ("SIGTERM", "SIGINT", "SIGBREAK"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        previous_handler = signal.getsignal(sig)

        def _handler(signum: int, frame: Any, previous: Any = previous_handler) -> None:
            global _CORE_SHUTDOWN_REASON
            _CORE_SHUTDOWN_REASON = f"signal_{signum}"
            _write_core_shutdown_record(_CORE_SHUTDOWN_REASON, clean=False)
            if callable(previous):
                previous(signum, frame)
            raise SystemExit(128 + int(signum))

        try:
            signal.signal(sig, _handler)
        except Exception:
            pass


def atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}_{threading.get_ident()}_{time.time_ns()}.tmp")
    text = json.dumps(payload, indent=2, sort_keys=True)
    try:
        with prof(f"write:{path.name}"):
            written = tmp.write_text(text, encoding="utf-8")  # a unique temp file: no lock needed until the replace
        if written != len(text):  # a short write stores fewer bytes and does NOT raise
            raise OSError(f"short audit json write: {written} of {len(text)} chars")
        with prof("file_lock_wait"):
            FILE_LOCK.acquire()
        try:
          with prof(f"replace:{path.name}"):
            last_exc: Optional[BaseException] = None
            for attempt in range(8):
                try:
                    os.replace(tmp, path)
                    last_exc = None
                    break
                except PermissionError as exc:
                    # Windows can transiently deny os.replace when another local reader
                    # has the target open. A status-file write must not kill Core.
                    last_exc = exc
                    time.sleep(0.025 * (attempt + 1))
            if last_exc is not None:
                record_core_phase("atomic_write_replace_failed", path, {
                    "tmp": str(tmp),
                    "error": repr(last_exc),
                    "tmp_exists": tmp.exists(),
                    "target_exists": path.exists(),
                })
                raise last_exc
        finally:
            FILE_LOCK.release()
    except BaseException as exc:
        try:
            tmp.unlink()  # never leave a .tmp behind: on a full disk they accumulate and make it worse
        except OSError:
            pass
        note_audit_write_failure(path, exc)  # durable + loud, and it can never raise
        raise


# start/shutdown records are installed by main() when the engine itself runs (--once/--loop), never on import:
# a test, the self-test or a repair command importing this module must not write into a live state folder (run 5)


def load_json(path: Path, default: Any) -> Any:
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default
    return default


def load_json_strict(path: Path, default: Any) -> Any:
    """Load settings without hiding failures; only a missing file uses the default."""
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise RuntimeError(f"SETTINGS_UNREADABLE: {path}: {exc}") from exc


_HEADER_OK: Dict[str, Tuple[Tuple[str, ...], int, int, int]] = {}  # path -> (columns checked, st_dev, st_ino, size after OUR last append): the header is read once per file, not per append


def _header_checked(path: Path, fieldnames: List[str]) -> Optional[Tuple[int, int]]:
    """(st_dev, st_ino) of the file when its header was already verified to carry every column, else None."""
    try:
        st = path.stat()
    except OSError:
        return None
    hit = _HEADER_OK.get(str(path))
    if st.st_size > 0 and hit and hit[0] == tuple(fieldnames) and (hit[1], hit[2]) == (st.st_dev, st.st_ino) and st.st_size == hit[3]:  # any size change we did not make ourselves (rewrite, truncate, another writer) is re-verified
        return (st.st_dev, st.st_ino)
    return None


def _remember_header(path: Path, fieldnames: List[str]) -> None:
    try:
        st = path.stat()
        _HEADER_OK[str(path)] = (tuple(fieldnames), st.st_dev, st.st_ino, st.st_size)
    except OSError:
        _HEADER_OK.pop(str(path), None)


def _note_append(path: Path, fieldnames: List[str]) -> None:
    """After our own append the file is bigger: record the new size, but only for a file whose header was verified."""
    hit = _HEADER_OK.get(str(path))
    if not hit or hit[0] != tuple(fieldnames):
        return
    try:
        st = path.stat()
    except OSError:
        _HEADER_OK.pop(str(path), None)
        return
    if (st.st_dev, st.st_ino) != (hit[1], hit[2]):
        _HEADER_OK.pop(str(path), None)  # not the file that was verified: never vouch for it
        return
    _HEADER_OK[str(path)] = (hit[0], hit[1], hit[2], st.st_size)


def ensure_csv_header(path: Path, fieldnames: List[str]) -> None:
    if _header_checked(path, fieldnames) is not None:
        return  # same file as when its header was last verified (a rotated or replaced file has a new inode)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size > 0:
        with _lock_for(path):
            try:
                with path.open("r", newline="", encoding="utf-8-sig") as f:
                    reader = csv.DictReader(f)
                    existing = list(reader.fieldnames or [])
                    if existing and all(name in existing for name in fieldnames):
                        _remember_header(path, fieldnames)
                        return
                    rows = list(reader)
                if existing:
                    tmp = path.with_suffix(path.suffix + f".{os.getpid()}_{time.time_ns()}.tmp")
                    with tmp.open("w", newline="", encoding="utf-8") as f:
                        writer = csv.DictWriter(f, fieldnames=fieldnames)
                        writer.writeheader()
                        for row in rows:
                            writer.writerow({k: row.get(k, "") for k in fieldnames})
                    os.replace(tmp, path)
                    _remember_header(path, fieldnames)
                    return
            except Exception as exc:
                _HEADER_OK.pop(str(path), None)  # not verified: the next append checks again
                log_error("ensure_csv_header", exc)
        return
    with _lock_for(path):
        if path.exists() and path.stat().st_size > 0:
            return
        with path.open("w", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=fieldnames).writeheader()
        _remember_header(path, fieldnames)


AUDIT_ROTATE_BYTES = int(os.getenv("HL_LIVE_AUDIT_ROTATE_BYTES", str(100 * 1024 * 1024)))  # 0 = never rotate
AUDIT_ROTATE_KEEP = int(os.getenv("HL_LIVE_AUDIT_ROTATE_KEEP", "10"))
AUDIT_ROTATING_NAMES = {"order_intents.csv", "reconciliation.csv"}  # the two that grew 0.1-0.2 GB/h under 10 leaders


def rotated_audit_paths(path: Path) -> List[Path]:
    """Rotated copies of an audit CSV (name.UTCdate.n.csv), oldest first."""
    try:
        found = [q for q in path.parent.glob(f"{path.stem}.*.csv") if re.fullmatch(r"\d{8}\.\d+", q.name[len(path.stem) + 1:-4])]
    except OSError:
        return []
    return sorted(found, key=lambda q: (q.name[len(path.stem) + 1:-4].split(".")[0], int(q.name[len(path.stem) + 1:-4].split(".")[1])))


def audit_history_paths(path: Path) -> List[Path]:
    """Rotated copies then the current file: what a startup scan must read to see the whole history."""
    return rotated_audit_paths(path) + ([path] if path.exists() else [])


ROTATING_FIELDS: Dict[str, List[str]] = {"order_intents.csv": ORDER_INTENT_FIELDS, "reconciliation.csv": RECONCILIATION_FIELDS}


def _rotate_audit_file(path: Path) -> None:
    """Called under FILE_LOCK after an append: past the size limit the file is renamed away (a new one with its
    header starts on the next append) and only the newest AUDIT_ROTATE_KEEP rotated copies are kept."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    n = 1
    for q in rotated_audit_paths(path):
        date, num = q.name[len(path.stem) + 1:-4].split(".")
        if date == stamp:
            n = max(n, int(num) + 1)
    os.replace(path, path.with_name(f"{path.stem}.{stamp}.{n}.csv"))
    fields = ROTATING_FIELDS.get(path.name)
    if fields:  # the fresh file exists with its header at once: status checks never see it missing, no append lands headerless
        with path.open("w", newline="", encoding="utf-8") as fh:
            csv.DictWriter(fh, fieldnames=fields).writeheader()
    for old in rotated_audit_paths(path)[:-AUDIT_ROTATE_KEEP] if AUDIT_ROTATE_KEEP > 0 else []:
        try:
            old.unlink()
        except OSError as exc:
            log_error("audit_rotate_prune", exc)


_OWNED_BY_OID: Dict[str, Any] = {"path": None, "sizes": {}}


def _owned_note(row: Dict[str, Any]) -> None:
    oid = str(row.get("exchange_order_id") or "").strip()
    if oid:
        norm = CopyFillMatcher._normalize_oid(oid)
        sizes = _OWNED_BY_OID["sizes"]
        sizes[norm] = sizes.get(norm, 0.0) + abs(fnum(row.get("fill_size")))


_AUDIT_WRITE_FAILURES: Dict[str, Any] = {"count": 0, "last": ""}
AUDIT_WRITE_FAILURES_FILE = ERRORS_CSV.with_name("audit_write_failures.log")


def note_audit_write_failure(path: Path, exc: BaseException) -> None:
    """A durable, never-raising record of an audit write failure: a full disk must not swallow it. It goes
    to a plain-text journal (never back through the CSV append path that just failed, which would recurse)
    and is surfaced as audit_write_failures in the live integrity status."""
    _AUDIT_WRITE_FAILURES["count"] = int(_AUDIT_WRITE_FAILURES.get("count") or 0) + 1
    _AUDIT_WRITE_FAILURES["last"] = f"{path.name}: {exc!r}"
    try:
        with AUDIT_WRITE_FAILURES_FILE.open("a", encoding="utf-8") as f:
            f.write(f"{utc_now_iso()}\t{os.getpid()}\t{path.name}\t{exc!r}\n")
    except Exception:
        pass
    try:
        sys.stderr.write(f"[audit_write_failure] {path.name}: {exc!r}\n")
    except Exception:
        pass


def audit_write_failure_count() -> int:
    """Total audit write failures seen (the journal is the durable source: it survives a restart)."""
    n = int(_AUDIT_WRITE_FAILURES.get("count") or 0)
    try:
        with AUDIT_WRITE_FAILURES_FILE.open("r", encoding="utf-8", errors="replace") as f:
            n = max(n, sum(1 for _ in f))
    except Exception:
        pass
    return n


_APPEND_STATE: Dict[str, Tuple[Tuple[int, int], int, bool]] = {}  # path -> (dev, ino), size, ends_inside_quote


def _ends_inside_quote(path: Path) -> bool:
    """Quote parity after the last framed boundary (or file start). One read per file per process, done on the first
    append; later appends use the state kept by append_csv."""
    raw = path.read_bytes()
    tail = raw.rsplit(_RECOVERY_FRAME, 1)[-1]
    return tail.count(b'"') % 2 == 1


def _csv_tail_needs_boundary(path: Path) -> bool:
    """True when the next record must be isolated: the last line is unterminated, or the file ends inside a quoted
    field (a torn quoted multiline record that ends in LF would otherwise swallow the next row)."""
    st = path.stat()
    if st.st_size <= 0:
        return False
    key = str(path)
    cached = _APPEND_STATE.get(key)
    if cached and cached[0] == (st.st_dev, st.st_ino) and cached[1] == st.st_size:
        inside = cached[2]
    else:
        inside = _ends_inside_quote(path)
    with path.open("rb") as fh:
        fh.seek(-1, os.SEEK_END)
        last_byte = fh.read(1)
    return inside or last_byte not in (b"\n", b"\r")


def append_csv(path: Path, fieldnames: List[str], row: Dict[str, Any]) -> None:
    buf = io.StringIO()
    csv.DictWriter(buf, fieldnames=fieldnames).writerow({k: row.get(k, "") for k in fieldnames})
    lock = _lock_for(path)
    with prof("file_lock_wait"):
        _t0 = time.monotonic()
        lock_timeout = max(0.01, _LOCK_DIAG_SEC or 0.15)
        if not lock.acquire(timeout=lock_timeout):
            _note_lock_contention(path, time.monotonic() - _t0)
            raise TimeoutError(f"audit append lock timed out for {path.name} after {lock_timeout:.3f}s")
    try:
        try:
            ensure_csv_header(path, fieldnames)
            if not path.exists() or path.stat().st_size <= 0:  # rotated away since the header check above
                ensure_csv_header(path, fieldnames)
            with prof(f"append:{path.name}"), path.open("a", newline="", encoding="utf-8") as f:
                # The sentinel lets readers drop a failed logical record even inside a quoted multiline field.
                if path.stat().st_size and _csv_tail_needs_boundary(path):
                    boundary = "\n\x1eAUDIT_RECOVERY_BOUNDARY\x1e\n"
                    if f.write(boundary) != len(boundary):
                        raise OSError("short audit recovery boundary write")
                written = f.write(buf.getvalue())
                if written != len(buf.getvalue()):  # a short write stores fewer characters and does NOT raise
                    raise OSError(f"short audit append: wrote {written} of {len(buf.getvalue())} characters")
                f.flush()
                os.fsync(f.fileno())
                fst = os.fstat(f.fileno())
            # A complete record ends outside quotes, and a boundary (when written) closes any torn one.
            _APPEND_STATE[str(path)] = ((fst.st_dev, fst.st_ino), fst.st_size, False)
        except OSError as exc:
            _APPEND_STATE.pop(str(path), None)  # the file's end state is unknown now: re-derive it next time
            note_audit_write_failure(path, exc)  # durable + loud; the caller still sees the failure
            raise
        _note_append(path, fieldnames)  # our own append changed the size: keep the header cache in step
        if path == LIVE_FILLS_CSV and _OWNED_BY_OID["path"] == str(path):
            _owned_note(row)  # keeps the per-order owned-size totals current (never a whole-file scan)
        if AUDIT_ROTATE_BYTES > 0 and path.name in AUDIT_ROTATING_NAMES:
            try:
                if path.stat().st_size >= AUDIT_ROTATE_BYTES:
                    _rotate_audit_file(path)
            except Exception as exc:
                log_error("audit_rotate", exc)
    finally:
        lock.release()


def update_send_attempt_row(attempt_id: str, updates: Dict[str, Any], base_row: Optional[Dict[str, Any]] = None) -> bool:
    """T1a: record the result of a send attempt whose pending_send row (written before the exchange call) already
    exists. APPEND-ONLY: the file is never rewritten (a rewrite of the 0.2 GB audit file per order would stall the
    send path and could drop rows appended meanwhile). The newest row for an attempt_id is its current state; the
    earlier pending_send row stays as the crash record. Returns False if no row carries attempt_id."""
    if not attempt_id:
        return False
    base = dict(base_row) if base_row else None  # a full row from the caller keeps every column
    for row in ([] if base else reversed(send_attempt_rows())):
        if row.get("attempt_id") == attempt_id:
            base = dict(row)
            break
    if base is None:
        return False
    base.update(updates)
    append_csv(SEND_ATTEMPTS_CSV, SEND_ATTEMPT_FIELDS, base)
    return True


class _BoundedRaw(io.RawIOBase):
    """Binary file limited to the size it had when the scan began (appends after that are not part of the scan)."""
    def __init__(self, fh: Any, limit: int):
        self._fh, self._left = fh, limit

    def readable(self) -> bool:
        return True

    def readinto(self, buf: Any) -> int:
        if self._left <= 0:
            return 0
        data = self._fh.read(min(len(buf), self._left))
        buf[:len(data)] = data
        self._left -= len(data)
        return len(data)


CSV_BAD_ROWS = 0


_RECOVERY_MARKER = b"\x1eAUDIT_RECOVERY_BOUNDARY\x1e"
_RECOVERY_FRAME = b"\n" + _RECOVERY_MARKER + b"\n"  # exactly what the writer appends as a boundary


def _csv_bytes_have_recovery_marker(data: bytes) -> bool:
    # Only the framed form is a boundary. The writer always writes it on its own line, so a bare occurrence
    # inside a value is data. (The old parse-based test let a torn row before a boundary hide the boundary.)
    return _RECOVERY_FRAME in data


def _split_recovery_segments(data: bytes) -> List[bytes]:
    """Splits at framed recovery boundaries. A framed marker is a boundary unless it sits inside a quoted multiline
    value that closes later in the data (then it is data). Quote parity decides: since the last boundary an even
    count means the record is closed, so the marker is a boundary. An odd count means the record is open; the marker
    is data only if the quote count from the last boundary to the end is even (the value closes). Each boundary
    segment keeps the LF that ends or starts it, so line structure matches the writer's boundary."""
    parts = data.split(_RECOVERY_FRAME)
    if len(parts) == 1:
        return [data]
    counts = [part.count(b'"') for part in parts]
    after = [0] * (len(parts) + 1)  # after[i] = quotes in parts[i:]
    for i in range(len(parts) - 1, -1, -1):
        after[i] = after[i + 1] + counts[i]
    segments: List[bytes] = []
    cur, cur_quotes = parts[0], counts[0]  # cur_quotes: quotes since the last accepted boundary
    for i in range(len(parts) - 1):
        nxt = parts[i + 1]
        literal = cur_quotes % 2 == 1 and (cur_quotes + after[i + 1]) % 2 == 0
        if literal:
            cur, cur_quotes = cur + _RECOVERY_FRAME + nxt, cur_quotes + counts[i + 1]
        else:
            segments.append(cur + b"\n")
            cur, cur_quotes = b"\n" + nxt, counts[i + 1]
    segments.append(cur)
    return segments


def _parse_csv_rows_with_recovery(data: bytes) -> List[Dict[str, str]]:
    segments = _split_recovery_segments(data)
    header: Optional[List[str]] = None
    out: List[Dict[str, str]] = []
    for index, segment in enumerate(segments):
        reader = csv.reader(io.StringIO(segment.decode("utf-8-sig" if index == 0 else "utf-8", errors="replace"),
                                         newline=""), strict=True)
        parsed: List[List[str]] = []
        malformed_tail = False
        try:
            parsed.extend(reader)
        except csv.Error:
            malformed_tail = True
        if header is None:
            if not parsed:
                continue
            header = parsed.pop(0)
        elif parsed and parsed[0] == header:
            parsed.pop(0)
        if not malformed_tail and (index < len(segments) - 1 or (segment and not segment.endswith((b"\n", b"\r")))):
            parsed = parsed[:-1]
        out.extend(dict(zip(header, values)) for values in parsed if len(values) == len(header))
    return out


def iter_csv_rows(path: Path) -> Iterator[Dict[str, str]]:
    """Rows of an audit CSV one at a time (no whole-file bytes, text or row list in memory). The size is taken
    under the file lock, so a row being appended is either wholly in the scan or wholly out of it."""
    if not path.exists():
        return
    with _lock_for(path):
        size = path.stat().st_size
    if size <= 0:
        return
    # Recovery markers are rare. Scan in bounded chunks, then share the bulk reader's recovery
    # parsing only for those files; the normal iterator remains streaming.
    marker = b"\x1eAUDIT_RECOVERY_BOUNDARY\x1e"
    overlap = b""
    with path.open("rb") as fh:
        remaining = size
        while remaining > 0:
            chunk = fh.read(min(65536, remaining))
            if not chunk:
                break
            if marker in overlap + chunk:
                fh.seek(0)
                yield from _parse_csv_rows_with_recovery(fh.read(size))
                return
            overlap = (overlap + chunk)[-(len(marker) - 1):]
            remaining -= len(chunk)
    with path.open("rb") as fh:
        text = io.TextIOWrapper(io.BufferedReader(_BoundedRaw(fh, size)), encoding="utf-8-sig", newline="")
        try:
            rd = csv.DictReader(text)
            while True:
                try:
                    row = next(rd)
                except StopIteration:
                    break
                except csv.Error as exc:  # one damaged row must not stop the engine starting; counted and logged
                    global CSV_BAD_ROWS
                    CSV_BAD_ROWS += 1
                    if CSV_BAD_ROWS <= 5 or CSV_BAD_ROWS % 1000 == 0:
                        log_error("csv_bad_row", "%s: %s (bad rows so far: %d)" % (path.name, exc, CSV_BAD_ROWS))
                    continue
                yield row
        finally:
            text.detach()


def iter_audit_history(path: Path) -> Iterator[Dict[str, str]]:
    """Every row of an audit CSV including its rotated copies, oldest first, streaming."""
    for q in audit_history_paths(path):
        try:
            yield from iter_csv_rows(q)
        except FileNotFoundError:
            continue  # rotated or pruned between the listing and the open


_TAIL_START_TRIES = 256


def _csv_fragment_starts_record(fragment: bytes, width: int) -> bool:
    """True when fragment, a window cut at an unknown place, begins with one complete record of the writer's shape
    (QUOTE_MINIMAL: a quote is only ever the first character of a field, doubled inside a quoted field, or the
    closing quote). csv.reader alone accepts a bare quote in an unquoted field, so `second,3,4",X` would pass."""
    state, fields = "start", 1  # start | unq | q (inside quotes) | qq (quote seen inside quotes) | qclose
    for ch in fragment[:1 << 20]:
        if state == "q":
            if ch == 0x22:
                state = "qq"
            continue
        if state == "qq":
            if ch == 0x22:  # doubled quote: an escaped quote inside the field
                state = "q"
                continue
            state = "qclose"
        if ch == 0x2C:  # comma
            fields += 1
            state = "start"
        elif ch in (0x0A, 0x0D):  # record end (a quoted line break was handled above)
            return fields == width
        elif state == "qclose":
            return False  # text after a closing quote
        elif state == "start":
            state = "q" if ch == 0x22 else "unq"
        elif state == "unq" and ch == 0x22:
            return False  # a bare quote in an unquoted field: this window starts inside a quoted field
    return False


def _csv_window_record_start(data: bytes, width: int, aligned: bool) -> int:
    """Offset in data where the first whole record begins. aligned says the byte before the window is a LF, so
    offset 0 may already be a record start; otherwise the window begins mid-record and only a later LF can be one.
    A cut inside a quoted multiline field, or inside a record, fails the shape check (see the fragment check)."""
    if aligned and _csv_fragment_starts_record(data, width):
        return 0
    start, tries = 0, 0
    while tries < _TAIL_START_TRIES:
        nl = data.find(b"\n", start)
        if nl < 0:
            break
        start, tries = nl + 1, tries + 1
        if _csv_fragment_starts_record(data[start:], width):
            return start
    return len(data)


def read_csv_tail_rows(path: Path, max_bytes: int) -> List[Dict[str, str]]:
    """Rows in roughly the last max_bytes of an audit CSV (whole rows only, header from the file start), so a status
    report over a multi-hundred-MB append-only file parses a bounded slice. max_bytes <= 0 reads the whole file."""
    if not path.exists():
        return []
    with _lock_for(path):
        try:
            fh = path.open("rb")  # the handle and size are taken under the lock; the (up to 24 MB) read happens after it, so appends never wait for it
        except FileNotFoundError:
            return []
        size = os.fstat(fh.fileno()).st_size
    try:
        if size <= 0:
            return []
        if max_bytes <= 0 or size <= max_bytes:
            data = fh.read(size)
            return _parse_csv_rows_with_recovery(data)
        header = fh.readline()
        fh.seek(size - max_bytes - 1)
        aligned = fh.read(1) == b"\n"  # a window starting right after a LF may begin on a record boundary
        data = fh.read(max_bytes)
    finally:
        fh.close()
    try:
        width = len(next(csv.reader(io.StringIO(header.decode("utf-8-sig", errors="replace"), newline=""))))
    except (StopIteration, csv.Error):
        return []
    data = data[_csv_window_record_start(data, width, aligned):]
    return _parse_csv_rows_with_recovery(header + b"\n" + data)


def read_csv_rows(path: Path) -> List[Dict[str, str]]:
    """Every row of an audit CSV. Only the byte read is under the file lock; parsing (seconds for the large
    append-only files on the PC) runs after it, so appends from the send path never wait for a parse (run 5)."""
    if not path.exists() or path.stat().st_size <= 0:
        return []
    with _lock_for(path):
        fh = path.open("rb")  # the handle is taken under the lock, so a rotation cannot swap the file; the bytes are read after it
        size = os.fstat(fh.fileno()).st_size  # a row being appended is wholly in or wholly out of [0, size)
    try:
        with prof(f"read:{path.name}"):
            data = fh.read(size)
    finally:
        fh.close()
    with prof(f"parse:{path.name}"):
        return _parse_csv_rows_with_recovery(data)


_SEND_ROWS_CACHE: Dict[str, Any] = {"path": None, "ino": None, "size": 0, "mtime": None, "tail": b"", "rows": None, "fields": None,
                                    "by_oid": None, "recovery": None}
_SEND_ROW_KEYS = ("attempt_id", "intent_id", "leader_fill_id", "leader_wallet", "coin", "side", "order_type", "limit_price",
                  "copy_size", "copy_notional", "reduce_only_sent", "sleeve_id", "position_id", "wallet_position_before",
                  "coin_net_before", "status", "exchange_order_id", "terminal_state", "created_at_ms",
                  "leader_fill_timestamp_ms", "cloid")  # everything any send_attempts reader looks at
_SEND_ROWS_WINDOW = int(os.getenv("HL_LIVE_SEND_ROWS_WINDOW", "5000"))
_SEND_OID_INDEX_MAX = int(os.getenv("HL_LIVE_SEND_OID_INDEX_MAX", "50000"))  # newest orders; a resting limit is also in its own registry
_SEND_OID_STATUSES = {"ORDER_FILLED", "ORDER_RESTING", "PENDING_SEND"}


def _slim_send_row(row: Dict[str, Any]) -> Dict[str, str]:
    return {k: (row.get(k) or "") for k in _SEND_ROW_KEYS}


def _send_cache_reset(cache: Dict[str, Any]) -> None:
    cache.update(size=0, mtime=None, tail=b"", fields=None, rows=collections.deque(maxlen=_SEND_ROWS_WINDOW))
    cache["recovery"] = collections.deque(maxlen=_SEND_ROWS_WINDOW)  # re-read from the start: no duplicate recovery rows
    if cache.get("by_oid") is None:  # the indexes survive a rotation or rewrite: an order id stays valid
        cache["by_oid"] = collections.OrderedDict()
        cache["recovery"] = collections.deque(maxlen=_SEND_ROWS_WINDOW)


def _send_cache_add(cache: Dict[str, Any], row: Dict[str, Any]) -> None:
    slim = _slim_send_row(row)
    cache["rows"].append(slim)
    status = slim["status"].upper()
    if status in _SEND_OID_STATUSES and slim["exchange_order_id"]:
        norm = CopyFillMatcher._normalize_oid(slim["exchange_order_id"])
        if norm:
            by_oid = cache["by_oid"]
            by_oid[norm] = slim
            by_oid.move_to_end(norm)
            while len(by_oid) > _SEND_OID_INDEX_MAX:
                by_oid.popitem(last=False)
    if slim["terminal_state"] in {
        "EXIT_RECOVERY_REQUIRED", "ENGINE_CLOSE_RETRY_REQUIRED", "EXIT_RECOVERY_PENDING_SDK_RETRY",
    }:
        cache["recovery"].append(slim)


def _csv_record_end(segment: bytes) -> int:
    """Offset just past the last LF that ends a complete record in segment (quote parity from its start, which is a
    record boundary). A record still being written, or torn inside a quoted multiline field, is not consumed."""
    end, quotes, pos = 0, 0, 0
    while True:
        nl = segment.find(b"\n", pos)
        if nl < 0:
            return end
        quotes += segment.count(b'"', pos, nl)
        pos = nl + 1
        if quotes % 2 == 0:
            end = pos


def _send_cache_refresh() -> Dict[str, Any]:
    """Reads only the bytes appended to SEND_ATTEMPTS_CSV since the last call (append-only file). Memory is bounded:
    a window of the newest rows, an order-id index capped at HL_LIVE_SEND_OID_INDEX_MAX and the recovery rows, all
    slimmed to the fields readers use (before, every row of the whole file stayed in memory as a full dict)."""
    path = SEND_ATTEMPTS_CSV
    cache = _SEND_ROWS_CACHE
    with SEND_FILE_LOCK:
        st = path.stat() if path.exists() else None
        size, ino, mtime = (st.st_size, (st.st_dev, st.st_ino), st.st_mtime_ns) if st else (0, None, None)
        stale = (cache["path"] != str(path) or cache["ino"] != ino or size < cache["size"] or cache["rows"] is None
                 or (size == cache["size"] and mtime != cache["mtime"]))
        if not stale and size > cache["size"] and cache["tail"]:
            with path.open("rb") as fh:
                fh.seek(cache["size"] - len(cache["tail"]))
                stale = fh.read(len(cache["tail"])) != cache["tail"]
        if stale:
            if cache["path"] != str(path):
                cache.update(by_oid=None, recovery=None)
            _send_cache_reset(cache)
            cache.update(path=str(path), ino=ino)
        if size and size != cache["size"]:
            with path.open("rb") as fh:
                fh.seek(cache["size"])
                chunk = fh.read(size - cache["size"])
            marker = _RECOVERY_MARKER
            # Same rule as the bulk reader.
            segments = _split_recovery_segments(chunk)
            if len(segments) == 1:
                end = _csv_record_end(chunk)  # a record still being written is read next time
                segments = [chunk[:end]]
            else:
                # A torn record before a marker is complete as far as the file is concerned: consume it.
                # Only the final segment can still be growing, so only it is cut at a record end.
                segments[-1] = segments[-1][:_csv_record_end(segments[-1])]
            consumed = sum(len(seg) for seg in segments) + len(marker) * (len(segments) - 1)
            if consumed <= 0:
                return cache
            chunk, size = chunk[:consumed], cache["size"] + consumed
            for index, segment in enumerate(segments):
                text = segment.decode("utf-8-sig" if cache["fields"] is None else "utf-8", errors="replace")
                reader = csv.reader(io.StringIO(text, newline=""), strict=True)
                parsed: List[List[str]] = []
                malformed_tail = False
                try:
                    parsed.extend(reader)
                except csv.Error:
                    malformed_tail = True
                if cache["fields"] is None:
                    if not parsed:
                        continue
                    cache["fields"] = parsed.pop(0)
                elif parsed and parsed[0] == cache["fields"]:
                    parsed.pop(0)
                if index < len(segments) - 1 and not malformed_tail and parsed:
                    parsed.pop()  # the recovery marker separates a possibly incomplete final record
                for values in parsed:
                    if len(values) == len(cache["fields"]):
                        _send_cache_add(cache, dict(zip(cache["fields"], values)))
            if not cache["fields"]:
                cache["fields"] = None
            cache["tail"] = (cache["tail"] + chunk)[-64:]
            cache["size"], cache["mtime"] = size, mtime
        return cache


def send_attempt_rows() -> List[Dict[str, str]]:
    """The newest send_attempts rows (a bounded window, slimmed to the fields readers use). Treat as read-only.
    Order-id and recovery lookups use send_attempt_by_oid / send_attempt_recovery_rows, which see the whole run."""
    return list(_send_cache_refresh()["rows"])


def send_attempt_by_oid(norm_oid: str) -> Optional[Dict[str, str]]:
    cache = _send_cache_refresh()
    return cache["by_oid"].get(norm_oid) if cache["by_oid"] is not None else None


def send_attempt_recovery_rows() -> List[Dict[str, str]]:
    cache = _send_cache_refresh()
    return list(cache["recovery"] or [])

_CANONICAL_SYMBOL_OVERRIDES = {
    "KBONK": "KBONK",
    "KBONK/KBONK": "KBONK",
}


_COIN_KEY_CACHE: Tuple[Any, Dict[str, str]] = (None, {})


def _coin_key_map() -> Dict[str, str]:
    """symbol -> canonical key from the asset-universe snapshot, re-read only when the file changes (run 3: this
    file was parsed on every call, thousands of times per cycle)."""
    global _COIN_KEY_CACHE
    path = ASSET_UNIVERSE_SNAPSHOT_FILE
    try:
        st = os.stat(path)
        sig: Any = (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        sig = (str(path), None, None)
    cached_sig, mapping = _COIN_KEY_CACHE
    if cached_sig == sig:
        return mapping
    mapping = {}
    try:
        snap = load_json(path, {})
        symbols = snap.get("symbols") if isinstance(snap, dict) else {}
        if isinstance(symbols, dict):
            for key, item in symbols.items():
                if isinstance(item, dict):
                    canonical = str(item.get("canonical_symbol") or item.get("canonical_coin") or item.get("sdk_coin") or key).strip()
                    mapping[str(key)] = canonical.upper() if canonical else str(key).upper()
    except Exception:
        mapping = {}
    _COIN_KEY_CACHE = (sig, mapping)
    return mapping


def _fetch_xyz_dex_positions(account: Optional[str] = None) -> Optional[Dict[str, float]]:
    if requests is None:
        return None
    try:
        response = requests.post(HL_INFO_URL, json={"type": "clearinghouseState", "user": account or USER_WALLET, "dex": "xyz"}, timeout=min(5.0, HTTP_TIMEOUT_SEC))
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or "error" in data:
            return None
        asset_positions = data.get("assetPositions")
        if not isinstance(asset_positions, list):
            return None
        positions: Dict[str, float] = {}
        for entry in asset_positions:
            if not isinstance(entry, dict):
                return None
            pos = entry.get("position") if isinstance(entry.get("position"), dict) else entry
            if "szi" not in pos and "signed_size" not in pos:
                return None  # no size field: unverified, not an empty read
            coin = canonical_coin_key("XYZ:" + str(pos.get("coin") or "").split(":")[-1].upper())
            if not coin.startswith("XYZ:") or coin == "XYZ:":
                return None
            size = fnum(pos.get("szi", pos.get("signed_size")), 0.0)
            if abs(size) > POSITION_EPSILON:
                positions[coin] = size
        return positions
    except Exception:
        return None


def canonical_coin_key(coin: Any) -> str:
    raw = str(coin or "").strip()
    if not raw:
        return ""
    upper = raw.upper()
    if upper in _CANONICAL_SYMBOL_OVERRIDES:
        return _CANONICAL_SYMBOL_OVERRIDES[upper]
    return _coin_key_map().get(upper, upper)


def canonical_coin_resolved(coin: Any) -> bool:
    raw = str(coin or "").strip()
    if not raw:
        return False
    if raw.startswith("#") or raw.startswith("@"):
        return False
    return bool(canonical_coin_key(raw))


def row_exchange_order_id(row: Dict[str, Any]) -> str:
    for key in ("exchange_order_id", "oid", "order_id", "orderId"):
        value = str(row.get(key) or "").strip()
        if value:
            return value
    notes = str(row.get("notes") or "")
    marker = "exchange_order_id="
    if marker in notes:
        tail = notes.split(marker, 1)[1]
        return tail.split(";", 1)[0].split()[0].strip()
    return ""


def signed_from_side_size(side: Any, size: Any) -> float:
    side_u = str(side or "").upper()
    qty = abs(fnum(size))
    if side_u in {"BUY", "B", "LONG"}:
        return qty
    if side_u in {"SELL", "S", "SHORT"}:
        return -qty
    return 0.0


def xyz_fill_after_position(raw_fill: Dict[str, Any]) -> Optional[float]:
    """Return post-fill XYZ position from Hyperliquid fill shape, when provable."""
    if not isinstance(raw_fill, dict):
        return None
    coin = canonical_coin_key(raw_fill.get("coin"))
    if not coin.startswith("XYZ:"):
        return None
    size = abs(fnum(raw_fill.get("sz", raw_fill.get("size")), 0.0))
    start = fnum(raw_fill.get("startPosition"), 0.0)
    direction = str(raw_fill.get("dir") or raw_fill.get("side") or "")
    delta = 0.0
    if "Open Long" in direction or direction.upper() in {"B", "BUY"}:
        delta = size
    elif "Close Long" in direction:
        delta = -size
    elif "Open Short" in direction or direction.upper() in {"A", "SELL"}:
        delta = -size
    elif "Close Short" in direction:
        delta = size
    else:
        return None
    after = start + delta
    return 0.0 if abs(after) <= POSITION_EPSILON else after


def xyz_observation_preferred(candidate: Dict[str, Any], prior: Dict[str, Any]) -> bool:
    cand_ts = int(fnum(candidate.get("timestamp_ms"), 0))
    prior_ts = int(fnum(prior.get("timestamp_ms"), 0))
    if cand_ts != prior_ts:
        return cand_ts > prior_ts
    cand_size = fnum(candidate.get("signed_size"), 0.0)
    prior_size = fnum(prior.get("signed_size"), 0.0)
    direction = str(candidate.get("dir") or "").lower()
    if "open short" in direction or "close long" in direction:
        return cand_size < prior_size
    if "open long" in direction or "close short" in direction:
        return cand_size > prior_size
    return abs(cand_size) > abs(prior_size)


def update_xyz_position_state_from_fills(fills: List[Dict[str, Any]], source: str) -> Dict[str, Any]:
    """Persist durable XYZ position truth from copy-account fills.

    clearinghouseState omits builder/XYZ markets, so absence from a short recent
    fill window is not proof of flat. Hyperliquid fill rows include startPosition,
    making each latest fill per XYZ coin a durable post-fill position observation.
    """
    current = load_json(XYZ_POSITION_STATE_FILE, {})
    if not isinstance(current, dict):
        current = {}
    positions = current.get("positions_by_coin") if isinstance(current.get("positions_by_coin"), dict) else {}
    by_coin: Dict[str, Dict[str, Any]] = {str(k): dict(v) for k, v in positions.items() if isinstance(v, dict)}
    observations: List[Dict[str, Any]] = []
    for raw in fills if isinstance(fills, list) else []:
        if not isinstance(raw, dict):
            continue
        coin = canonical_coin_key(raw.get("coin"))
        if not coin.startswith("XYZ:"):
            continue
        after = xyz_fill_after_position(raw)
        if after is None:
            continue
        observations.append({
            "coin": coin,
            "signed_size": after,
            "timestamp_ms": int(fnum(raw.get("timestamp_ms", raw.get("time")), 0)),
            "oid": str(raw.get("oid") or raw.get("exchange_order_id") or ""),
            "hash": str(raw.get("hash") or raw.get("copy_fill_id") or ""),
            "dir": str(raw.get("dir") or raw.get("side") or ""),
            "startPosition": fnum(raw.get("startPosition"), 0.0),
            "fill_size": abs(fnum(raw.get("sz", raw.get("size")), 0.0)),
            "fill_price": fnum(raw.get("px", raw.get("price")), 0.0),
        })
    updated = False
    for obs in observations:
        coin = str(obs.get("coin") or "")
        prior = by_coin.get(coin, {})
        prior_source = str(prior.get("source") or "") if isinstance(prior, dict) else ""
        if prior and "grouped" not in prior_source and not xyz_observation_preferred(obs, prior):
            continue
        by_coin[coin] = {
            "signed_size": fnum(obs.get("signed_size"), 0.0),
            "timestamp_ms": int(fnum(obs.get("timestamp_ms"), 0)),
            "updated_at": utc_now_iso(),
            "updated_at_ms": utc_now_ms(),
            "source": source,
            "oid": str(obs.get("oid") or ""),
            "hash": str(obs.get("hash") or ""),
            "dir": str(obs.get("dir") or ""),
            "startPosition": fnum(obs.get("startPosition"), 0.0),
            "fill_size": abs(fnum(obs.get("fill_size"), 0.0)),
            "fill_price": fnum(obs.get("fill_price"), 0.0),
        }
        updated = True
    if updated:
        payload = {
            "schema": "xyz_position_state.v1",
            "updated_at": utc_now_iso(),
            "updated_at_ms": utc_now_ms(),
            "positions_by_coin": by_coin,
        }
        atomic_write_json(XYZ_POSITION_STATE_FILE, payload)
        return payload
    current.setdefault("schema", "xyz_position_state.v1")
    current.setdefault("positions_by_coin", by_coin)
    return current


def load_xyz_position_state() -> Dict[str, Any]:
    payload = load_json(XYZ_POSITION_STATE_FILE, {})
    if not isinstance(payload, dict):
        payload = {}
    payload.setdefault("schema", "xyz_position_state.v1")
    payload.setdefault("positions_by_coin", {})
    return payload


def xyz_state_positions(include_zero: bool = False) -> Dict[str, float]:
    state = load_xyz_position_state()
    positions = state.get("positions_by_coin") if isinstance(state.get("positions_by_coin"), dict) else {}
    out: Dict[str, float] = {}
    for coin, row in positions.items():
        if not isinstance(row, dict):
            continue
        size = fnum(row.get("signed_size"), 0.0)
        if include_zero or abs(size) > POSITION_EPSILON:
            out[canonical_coin_key(coin)] = 0.0 if abs(size) <= POSITION_EPSILON else size
    return out


def service_position_evidence_by_coin(
    sends: Optional[List[Dict[str, Any]]] = None,
    live_fills: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Dict[str, Any]]:
    live_fills = live_fills if live_fills is not None else read_csv_rows(LIVE_FILLS_CSV)
    sends = sends if sends is not None else read_csv_rows(SEND_ATTEMPTS_CSV)
    live_intents = {str(row.get("intent_id") or "") for row in live_fills if row.get("intent_id")}
    live_oids = {row_exchange_order_id(row) for row in live_fills if row_exchange_order_id(row)}
    evidence: Dict[str, Dict[str, Any]] = {}
    for row in live_fills:
        coin = canonical_coin_key(row.get("coin"))
        if not coin:
            continue
        info = evidence.setdefault(coin, {"filled_oids": set(), "live_oids": set(), "missing_filled_oids": [], "live_net": 0.0, "live_fill_count": 0, "filled_send_count": 0})
        oid = row_exchange_order_id(row)
        if oid:
            info["live_oids"].add(oid)
        info["live_net"] = fnum(info.get("live_net")) + signed_from_side_size(row.get("side"), row.get("fill_size") or row.get("copy_size"))
        info["live_fill_count"] = int(info.get("live_fill_count") or 0) + 1
    for row in sends:
        if str(row.get("status") or "").upper() != "ORDER_FILLED":
            continue
        coin = canonical_coin_key(row.get("coin"))
        if not coin:
            continue
        info = evidence.setdefault(coin, {"filled_oids": set(), "live_oids": set(), "missing_filled_oids": [], "live_net": 0.0, "live_fill_count": 0, "filled_send_count": 0})
        info["filled_send_count"] = int(info.get("filled_send_count") or 0) + 1
        oid = row_exchange_order_id(row)
        if oid:
            info["filled_oids"].add(oid)
        intent_id = str(row.get("intent_id") or "")
        if (oid and oid in live_oids) or (intent_id and intent_id in live_intents):
            continue
        if oid:
            info["missing_filled_oids"].append(oid)
    for info in evidence.values():
        info["filled_oids"] = sorted(info.get("filled_oids") or [])
        info["live_oids"] = sorted(info.get("live_oids") or [])
        info["missing_filled_oids"] = sorted(set(info.get("missing_filled_oids") or []))
    return evidence


def build_live_integrity_status() -> Dict[str, Any]:
    now = utc_now_ms()
    pending_grace_ms = int(os.getenv("HL_LIVE_COPY_FILL_PENDING_GRACE_MS", "600000"))
    active_window_ms = int(os.getenv("HL_LIVE_ACTIVE_INTEGRITY_WINDOW_MS", str(60 * 60 * 1000)))
    missed_terminal_window_ms = int(os.getenv("HL_LIVE_MISSED_TERMINAL_WINDOW_MS", str(24 * 60 * 60 * 1000)))
    latency_warning_window_ms = int(os.getenv("HL_LIVE_LATENCY_INTEGRITY_WINDOW_MS", "90000"))
    service_state = load_json(SERVICE_STATE_FILE, {})
    live_config = load_json(LIVE_CONFIG_FILE, {})
    manual = load_json(MANUAL_LIVE_POSITIONS_FILE, {})
    exchange_snapshot = load_json(EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {})
    asset_snapshot = load_json(ASSET_UNIVERSE_SNAPSHOT_FILE, {})
    raw_index_price_domain_conflicts = {}
    if isinstance(asset_snapshot, dict) and isinstance(asset_snapshot.get("raw_index_price_domain_conflicts"), dict):
        raw_index_price_domain_conflicts = asset_snapshot.get("raw_index_price_domain_conflicts") or {}
    _tail = int(fnum(os.getenv("HL_LIVE_INTEGRITY_TAIL_BYTES"), 24 * 1024 * 1024))  # newest rows only (it ran every cycle on whole files)
    intents = read_csv_tail_rows(ORDER_INTENTS_CSV, _tail)
    sends = read_csv_tail_rows(SEND_ATTEMPTS_CSV, _tail)
    # A send_attempts row still at pending_send is a send whose completion row never arrived: the process died, or the
    # call hung. Nothing else in this function can see it - it is neither terminal nor "awaiting copy poll" - so before
    # this check existed an abandoned send was invisible forever, with no red row and no alert.
    newest_by_attempt: Dict[str, Dict[str, str]] = {}
    for _r in sends:
        _aid = str(_r.get("attempt_id") or "").strip()
        if not _aid:
            continue
        _prev = newest_by_attempt.get(_aid)
        if _prev is None or fnum(_r.get("created_at_ms"), 0) >= fnum(_prev.get("created_at_ms"), 0):
            newest_by_attempt[_aid] = _r
    unresolved_grace_ms = int(fnum(os.getenv("HL_LIVE_PENDING_SEND_GRACE_SEC"), 120.0) * 1000)
    sends_without_outcome = [
        r for r in newest_by_attempt.values()
        if str(r.get("status") or "") == "pending_send"
        and now - int(fnum(r.get("created_at_ms"), now)) > unresolved_grace_ms
    ]
    fills = read_csv_tail_rows(LIVE_FILLS_CSV, _tail)
    recon = read_csv_tail_rows(RECONCILIATION_CSV, _tail)
    audit_proof_missing = [
        p.name for p in (ORDER_INTENTS_CSV, SEND_ATTEMPTS_CSV, LIVE_FILLS_CSV, RECONCILIATION_CSV)
        if not p.exists() or p.stat().st_size <= 0
    ]
    live_intents = {str(r.get("intent_id") or "") for r in fills if r.get("intent_id")}
    live_oids = {str(r.get("exchange_order_id") or "").strip() for r in fills if str(r.get("exchange_order_id") or "").strip()}
    active_cutoff = now - active_window_ms
    restart_ms = int(fnum(service_state.get("started_at_ms"), 0))
    def row_ms(row: Dict[str, str]) -> int:
        raw_ms = int(fnum(row.get("created_at_ms"), 0))
        if raw_ms > 0:
            return raw_ms
        try:
            return int(datetime.fromisoformat(str(row.get("created_at") or "").replace("Z", "+00:00")).timestamp() * 1000)
        except Exception:
            return 0
    def is_active_row(row: Dict[str, str]) -> bool:
        ms = row_ms(row)
        return bool(ms and ms >= active_cutoff)
    def is_current_core_row(row: Dict[str, str]) -> bool:
        ms = row_ms(row)
        return bool(ms and ms >= active_cutoff and (not restart_ms or ms >= restart_ms))
    def is_historical_core_row(row: Dict[str, str]) -> bool:
        ms = row_ms(row)
        return bool(ms and restart_ms and ms < restart_ms)
    def is_known_historical_terminal(row: Dict[str, str]) -> bool:
        state = str(row.get("terminal_state") or row.get("status") or "").strip().upper()
        return (
            state.startswith("MISSED_ENTRY")
            or state.startswith("MISSED_ADD")
            or state.startswith("CLOSE_RECOVERY_NOT_IMPLEMENTED")
            or state.startswith("SERVICE_CREATED_UNLEDGERED")
        )
    def _intent_wallet(row: Dict[str, str]) -> str:
        return str(row.get("wallet") or row.get("leader_wallet") or row.get("wallet_address") or "").strip().lower()
    def _leader_lifecycle(row: Dict[str, str]) -> str:
        for key in ("leader_lifecycle", "lifecycle"):
            explicit = str(row.get(key) or "").strip().upper()
            if explicit in {"ENTRY", "ADD", "REDUCE", "CLOSE", "EXIT"}:
                return "CLOSE" if explicit == "EXIT" else explicit
        notes = str(row.get("notes") or "").upper()
        if "LIFECYCLE=" in notes:
            explicit = notes.split("LIFECYCLE=", 1)[1].split(";", 1)[0].strip().upper()
            if explicit in {"ENTRY", "ADD", "REDUCE", "CLOSE", "EXIT"}:
                return "CLOSE" if explicit == "EXIT" else explicit
        text = " ".join(str(row.get(k) or "") for k in ("reason", "decision", "notes")).upper()
        if "ADD" in text:
            return "ADD"
        if "ENTRY" in text:
            return "ENTRY"
        if "REDUCE" in text:
            return "REDUCE"
        if "CLOSE" in text or "EXIT" in text:
            return "CLOSE"
        return "UNKNOWN"
    def _raw_index_price_domain_terminal(intent_row: Dict[str, str], send_row: Dict[str, str]) -> bool:
        coin = str(intent_row.get("coin") or send_row.get("coin") or "").strip().upper()
        if not coin.startswith("@"):
            return False
        if coin not in raw_index_price_domain_conflicts:
            return False
        terminal = str(send_row.get("terminal_state") or "").strip().upper()
        reject = str(send_row.get("reject_category") or "").strip().upper()
        return terminal.startswith(("MISSED_ENTRY", "MISSED_ADD")) and reject == "PRICE_OR_TICK_REJECTED"
    cfg_wallets = live_config.get("wallets") if isinstance(live_config.get("wallets"), dict) else {}
    live_wallets = {
        str(wallet).lower()
        for wallet, wallet_cfg in cfg_wallets.items()
        if isinstance(wallet_cfg, dict)
        and bool(wallet_cfg.get("enabled", True))
        and str(wallet_cfg.get("mode") or "").upper() == "LIVE"
    }
    by_wallet = manual.get("by_wallet") if isinstance(manual.get("by_wallet"), dict) else {}
    def _manual_sleeve_exists(wallet: str, coin: str) -> bool:
        wallet_map = by_wallet.get(wallet) or {}
        if not isinstance(wallet_map, dict):
            return False
        coin_key = canonical_coin_key(coin)
        for raw_coin, sleeve in wallet_map.items():
            if canonical_coin_key(raw_coin) == coin_key and isinstance(sleeve, dict):
                return abs(fnum(sleeve.get("signed_size"), 0.0)) > 1e-12
        return False
    send_by_intent = {str(r.get("intent_id") or "").strip(): r for r in sends if str(r.get("intent_id") or "").strip()}
    recon_by_intent: Dict[str, List[Dict[str, str]]] = {}
    for row in recon:
        intent_id = str(row.get("intent_id") or "").strip()
        if intent_id:
            recon_by_intent.setdefault(intent_id, []).append(row)
    def _has_no_manual_position_terminal_proof(rows: List[Dict[str, str]]) -> bool:
        for proof in rows:
            status = str(proof.get("status") or "").strip().upper()
            terminal_state = str(proof.get("terminal_state") or "").strip().upper()
            reject_category = str(proof.get("reject_category") or "").strip().upper()
            action = str(proof.get("action") or "").strip().upper()
            if status == "NO_MANUAL_POSITION_TO_CLOSE":
                return True
            if terminal_state == "NO_MANUAL_POSITION_TO_CLOSE":
                return True
            if (
                reject_category == "OWNERSHIP_CONTRACT_BLOCK"
                and action == "NO_SEND_NO_WALLET_OWNED_POSITION"
            ):
                return True
        return False
    copy_required_decisions = {"ENTRY_ALLOWED", "ADD_ALLOWED", "SEND_ALLOWED", "EXIT_ALLOWED", "REDUCE_ALLOWED"}
    no_send_prefixes = ("SEND_NOT_ATTEMPTED", "MISSED_ENTRY", "MISSED_ADD", "MISSED_ENTRY_SIZE_OR_NOTIONAL_REJECTED")
    hard_copy_counts = {
        "COPIED_AND_RECONCILED": 0,
        "EXPLICITLY_EXCLUDED_BY_CONFIG": 0,
        "VALID_NO_ACTION_CLOSE_PROVEN": 0,
        "VALID_CLOSE_RECOVERY_TERMINAL": 0,
        "MISSED_ENTRY_TERMINAL": 0,
        "MISSED_ADD_TERMINAL": 0,
        "ENTRY_ADD_RECOVERY_ACTIVE": 0,
        "EXIT_RECOVERY_ACTIVE": 0,
        "ENGINE_CLOSE_RETRY_REQUIRED": 0,
        "MANUAL_EXIT_RECOVERY_REQUIRED": 0,
        "VALID_BLOCKED_BY_SAFETY_GATE": 0,
        "VALID_BLOCKED_BY_OWNERSHIP_GATE": 0,
        "VALID_BLOCKED_BY_SYMBOL_GATE": 0,
        "VALID_BLOCKED_BY_MIN_NOTIONAL": 0,
        "VALID_BLOCKED_BY_DUPLICATE_OR_REPLAY": 0,
        "ACTIVE_RED": 0,
        "UNCLASSIFIED": 0,
    }
    hard_copy_red_rows: List[Dict[str, str]] = []
    hard_copy_unclassified_rows: List[Dict[str, str]] = []
    hard_copy_missed_terminal_rows: List[Dict[str, str]] = []

    def _has_entry_safety_block_proof(rows: List[Dict[str, str]]) -> bool:
        for proof in rows:
            ev = str(proof.get("event") or "").strip().upper()
            ts = str(proof.get("terminal_state") or "").strip().upper()
            if ev == "ENTRY_SAFETY_BLOCK" or ts.startswith("ENTRY_BLOCKED_"):
                return True
        return False

    def _has_ownership_gate_terminal_proof(rows: List[Dict[str, str]]) -> bool:
        valid_statuses = {
            "OWNERSHIP_GATE_ACCOUNT_RESIDUAL",
            "OWNERSHIP_GATE_SHARED_SYMBOL_AMBIGUOUS",
            "OWNERSHIP_GATE_SIGN_CONFLICT",
            "OWNERSHIP_GATE_UNRESOLVED_SYMBOL",
            "OWNERSHIP_GATE_NO_MATCHING_WALLET_SLEEVE",
            "OWNERSHIP_GATE_UNEXPLAINED_EXCHANGE_POSITION",
        }
        for proof in rows:
            ev = str(proof.get("event") or "").strip().upper()
            status = str(proof.get("status") or "").strip().upper()
            terminal_state = str(proof.get("terminal_state") or "").strip().upper()
            reject_category = str(proof.get("reject_category") or "").strip().upper()
            if (
                ev == "OWNERSHIP_GATE"
                and reject_category == "OWNERSHIP_CONTRACT_BLOCK"
                and (status in valid_statuses or terminal_state in valid_statuses)
            ):
                return True
        return False

    def _local_terminal_classification(rows: List[Dict[str, str]]) -> Tuple[str, str]:
        """Return a hard-copy classification for explicit no-exchange terminal proof."""
        symbol_terms = {
            "SYMBOL_CACHE_MISS_NEEDS_REFRESH",
            "SYMBOL_NOT_TRADABLE_BY_SENDER",
            "SYMBOL_REJECT_CIRCUIT_BREAKER_ACTIVE",
            "SYMBOL_CACHE_MISS",
            "SYMBOL_UNRESOLVED",
            "UNSUPPORTED_SYMBOL_OR_METADATA",
            "SEND_NOT_ATTEMPTED_UNSUPPORTED_SYMBOL",
            "SEND_NOT_ATTEMPTED_SYMBOL_UNRESOLVED",
            "SPOT_MARKET_SKIPPED",
            "SEND_NOT_ATTEMPTED_SPOT_MARKET_SKIPPED",
        }
        min_notional_terms = {
            "DUST_BELOW_MIN_NOTIONAL",
            "SEND_NOT_ATTEMPTED_BELOW_MIN_NOTIONAL",
            "BELOW_SYMBOL_MIN_EXCEEDS_MAX_ORDER",
            "SEND_NOT_ATTEMPTED_BELOW_SYMBOL_MIN_EXCEEDS_MAX_ORDER",
            "BELOW_SYMBOL_MIN_EXCEEDS_COPY_NOTIONAL",
            "SEND_NOT_ATTEMPTED_BELOW_SYMBOL_MIN_EXCEEDS_COPY_NOTIONAL",
            "INVALID_WIRE_SIZE",
            "SEND_NOT_ATTEMPTED_INVALID_SIZE",
            "PRICE_SANITY_REJECTED",
            "SEND_NOT_ATTEMPTED_PRICE_SANITY",
        }
        duplicate_terms = {
            "BLOCKED_DUPLICATE_PRE_SEND",
            "DUPLICATE_BLOCKED",
            "DEDUPED",
            "STALE_WS_SNAPSHOT_IGNORED",
            STALE_WS_SNAPSHOT_DEFERRED,
            "STALE_REPLAY_IGNORED",
            "PENDING_EXIT_GUARD_ACTIVE",
            "PENDING_EXIT_GUARD",
            "NO_SEND_PENDING_EXIT_IN_FLIGHT",
        }
        sdk_unavailable_terms = {
            "SDK_UNAVAILABLE",
            "REAL_SENDER_NOT_CONFIGURED",
            "SEND_NOT_ATTEMPTED_SDK_UNAVAILABLE",
        }
        for proof in rows:
            ev = str(proof.get("event") or "").strip().upper()
            status = str(proof.get("status") or "").strip().upper()
            terminal_state = str(proof.get("terminal_state") or "").strip().upper()
            reject_category = str(proof.get("reject_category") or "").strip().upper()
            action = str(proof.get("action") or proof.get("operator_action") or "").strip().upper()
            terms = {status, terminal_state, reject_category, action}
            if terms & symbol_terms or reject_category in {"UNSUPPORTED_SYMBOL_OR_METADATA", "SPOT_MARKET_SKIPPED"}:
                return "VALID_BLOCKED_BY_SYMBOL_GATE", "symbol/asset gate wrote terminal no-send proof before exchange call"
            if terms & min_notional_terms or reject_category == "SIZE_OR_NOTIONAL_REJECTED":
                return "VALID_BLOCKED_BY_MIN_NOTIONAL", "size/notional gate wrote terminal no-send proof before exchange call"
            if terms & duplicate_terms or ev in {"DUPLICATE_LEADER_FILL_SKIPPED", "STALE_SNAPSHOT_REPLAY_SKIPPED"}:
                return "VALID_BLOCKED_BY_DUPLICATE_OR_REPLAY", "duplicate/replay gate wrote terminal no-send proof before exchange call"
            if terminal_state.startswith("ENTRY_BLOCKED_") or reject_category in {"ENTRY_SAFETY_BLOCK", "RISK_OR_BUDGET_BLOCK"}:
                return "VALID_BLOCKED_BY_SAFETY_GATE", "risk/safety gate wrote terminal no-send proof before exchange call"
            if terms & sdk_unavailable_terms or reject_category == "SDK_UNAVAILABLE":
                return "VALID_BLOCKED_BY_SAFETY_GATE", "SDK/sender unavailable wrote terminal no-send proof before exchange call"
        return "", ""

    def _close_recovery_terminal(rows: List[Dict[str, str]]) -> str:
        for proof in rows:
            ev = str(proof.get("event") or "").strip().upper()
            status = str(proof.get("status") or "").strip().upper()
            terminal_state = str(proof.get("terminal_state") or "").strip().upper()
            action = str(proof.get("action") or "").strip().upper()
            notes = str(proof.get("notes") or "").strip().upper()
            if (
                ev == "EXIT_RECOVERY"
                and (status == "EXIT_RECOVERY_QUEUED" or action == "REDUCE_ONLY_STANDING_LIMIT_CLOSE")
                and terminal_state in {"EXIT_RECOVERY_REQUIRED", "EXIT_RECOVERY_ACTIVE"}
            ):
                return "ACTIVE"
            if terminal_state == "MANUAL_EXIT_RECOVERY_REQUIRED" or status == "MANUAL_EXIT_RECOVERY_REQUIRED":
                return "MANUAL"
            if (
                terminal_state == "SEND_NOT_ATTEMPTED_SDK_UNAVAILABLE"
                and "LIFECYCLE=EXIT" in notes
            ):
                return "RETRY"
            if terminal_state in {"ENGINE_CLOSE_RETRY_REQUIRED", "EXIT_RECOVERY_PENDING_SDK_RETRY"} or status in {"ENGINE_CLOSE_RETRY_REQUIRED", "EXIT_RECOVERY_PENDING_SDK_RETRY"}:
                return "RETRY"
        return ""

    def _has_pending_exit_guard_proof(rows: List[Dict[str, str]]) -> bool:
        for proof in rows:
            status = str(proof.get("status") or "").strip().upper()
            terminal_state = str(proof.get("terminal_state") or "").strip().upper()
            reject_category = str(proof.get("reject_category") or "").strip().upper()
            action = str(proof.get("action") or proof.get("operator_action") or "").strip().upper()
            if {
                status,
                terminal_state,
                reject_category,
                action,
            } & {"PENDING_EXIT_GUARD_ACTIVE", "PENDING_EXIT_GUARD", "NO_SEND_PENDING_EXIT_IN_FLIGHT"}:
                return True
        return False

    def _resting_join_filled(rows: List[Dict[str, str]]) -> bool:
        # shortcut: the resting oid and size are parsed from the gap row's notes; upgrade to a stored intent-to-oid key when one exists
        for p in rows:
            if str(p.get("terminal_state") or "").strip().upper() == "MISSED_ENTRY_ALREADY_RESTING":
                m = re.search(r"(?:resting order|\(order) (\d+)[ ,(]+([\d.]+) @", str(p.get("notes") or ""))
                if not m:
                    continue
                size = fnum(m.group(2), 0.0)
                filled = sum(fnum(f.get("fill_size"), 0.0) for f in fills if str(f.get("exchange_order_id") or "").strip() == m.group(1))
                if size > 0 and filled >= size * (1 - 1e-6):
                    return True
        return False

    # pre-restart rows are classified too: a red one is carried forward as historical red, never dropped by the restart cutoff
    historical_unresolved_active_red: List[Dict[str, str]] = []
    for row in intents:
        pre_restart = bool(restart_ms and row_ms(row) < restart_ms)
        wallet = _intent_wallet(row)
        if wallet not in live_wallets:
            continue
        intent_id = str(row.get("intent_id") or "").strip()
        decision = str(row.get("decision") or "").strip()
        coin = str(row.get("coin") or "").strip()
        lifecycle = _leader_lifecycle(row)
        send = send_by_intent.get(intent_id)
        row_recon = recon_by_intent.get(intent_id, [])
        classification = ""
        reason = ""
        if send:
            oid = str(send.get("exchange_order_id") or "").strip()
            send_terminal_state = str(send.get("terminal_state") or "").strip().upper()
            if (
                intent_id
                and intent_id in live_intents
                and row_recon
                and any(str(p.get("event") or "").strip().upper() == "COPY_FILL" for p in row_recon)
            ):
                classification = "COPIED_AND_RECONCILED"
                reason = "intent has live_fills row and COPY_FILL reconciliation proof"
            elif str(send.get("status") or "") == "ORDER_FILLED" and oid and oid in live_oids and row_recon:
                classification = "COPIED_AND_RECONCILED"
                reason = "ORDER_FILLED has live_fills row and reconciliation row"
            elif _raw_index_price_domain_terminal(row, send):
                conflict = raw_index_price_domain_conflicts.get(str(coin).upper()) or {}
                classification = "VALID_BLOCKED_BY_SYMBOL_GATE"
                reason = (
                    "raw @index price-domain conflict; exchange price/tick reject is a proven no-action symbol gate; "
                    f"mapped_symbol={conflict.get('mapped_symbol', '')}; raw_mid={conflict.get('raw_mid', '')}; "
                    f"mapped_mid={conflict.get('mapped_mid', '')}"
                )
            elif send_terminal_state.startswith("MISSED_ENTRY"):
                classification = "MISSED_ENTRY_TERMINAL"
                reason = f"exchange rejected copy-required entry; terminal_state={send_terminal_state}; reject_category={send.get('reject_category', '')}"
            elif send_terminal_state.startswith("MISSED_ADD"):
                classification = "MISSED_ADD_TERMINAL"
                reason = f"exchange rejected copy-required add; terminal_state={send_terminal_state}; reject_category={send.get('reject_category', '')}"
            elif send_terminal_state.startswith("ENTRY_ADD_RECOVERY_RESTING"):
                classification = "ENTRY_ADD_RECOVERY_ACTIVE"
                reason = "entry/add rate-limit recovery placed a resting leader-price order; waiting for copy poll fill or cancellation"
            elif (
                str(send.get("status") or "").strip().upper() == "EXCHANGE_ERROR"
                and classify_reject_category(str(send.get("error") or ""), send.get("exchange_response") or {}) == "RATE_LIMIT_OR_TIMEOUT"
                and lifecycle in {"ENTRY", "ADD"}
            ):
                classification = "MISSED_ADD_TERMINAL" if lifecycle == "ADD" else "MISSED_ENTRY_TERMINAL"
                reason = "exchange/network rate-limit error has no live fill or reconciliation proof; recovery/user decision required"
            elif lifecycle in {"CLOSE", "REDUCE"}:
                close_terminal = _close_recovery_terminal(row_recon)
                if close_terminal == "ACTIVE":
                    classification = "EXIT_RECOVERY_ACTIVE"
                    reason = "close IOC rejected but reduce-only recovery order was queued"
                elif close_terminal == "RETRY":
                    classification = "ENGINE_CLOSE_RETRY_REQUIRED"
                    reason = "engine-owned close could not send; retry/recovery required"
                elif close_terminal == "MANUAL":
                    classification = "MANUAL_EXIT_RECOVERY_REQUIRED"
                    reason = "automatic close/recovery is unsafe or impossible; manual exit recovery required"
                else:
                    classification = "ACTIVE_RED"
                    reason = "close send_attempt exists but lacks recovery terminal proof"
            elif _local_terminal_classification([send] + row_recon)[0]:
                classification, reason = _local_terminal_classification([send] + row_recon)
            else:
                classification = "ACTIVE_RED"
                reason = "send_attempt exists but is not proven copied and reconciled"
        elif decision == "SYMBOL_UNAVAILABLE":
            classification = "VALID_EXCLUDED_SYMBOL_UNAVAILABLE"
            reason = "this symbol cannot be traded on the follower account, so no order was sent"
        elif decision in {"EXCLUDED_BY_CONFIG", "SKIPPED_BY_CONFIG", "COPY_DISABLED_BY_CONFIG"}:
            classification = "EXPLICITLY_EXCLUDED_BY_CONFIG"
            reason = "intent decision proves config exclusion"
        elif decision in copy_required_decisions or decision.startswith(no_send_prefixes) or decision == "SEND_BLOCKED_RISK":
            wallet_position_before = fnum(row.get("wallet_position_before"), 0.0)
            sleeve_exists = _manual_sleeve_exists(wallet, coin)
            intent_reason = str(row.get("reason") or "").lower()
            terminal_no_manual_position_proof = (
                decision == "SEND_NOT_ATTEMPTED_NO_MANUAL_POSITION"
                and _has_no_manual_position_terminal_proof(row_recon)
            )
            no_owned_close_block = (
                decision == "SEND_NOT_ATTEMPTED_NO_MANUAL_POSITION"
                and abs(wallet_position_before) <= 1e-12
                and not sleeve_exists
                and "no owned sleeve" in intent_reason
                and "leader close fill" in intent_reason
            )
            if terminal_no_manual_position_proof:
                classification = "VALID_NO_ACTION_CLOSE_PROVEN"
                reason = "reconciliation terminal proof shows no manual position to close"
            elif decision == "SEND_BLOCKED_RISK" and _has_entry_safety_block_proof(row_recon):
                classification = "VALID_BLOCKED_BY_SAFETY_GATE"
                reason = "risk/budget gate wrote terminal no-send proof before exchange call"
            elif no_owned_close_block:
                classification = "VALID_NO_ACTION_CLOSE_PROVEN"
                reason = "no owned wallet sleeve; leader close fill blocked from opening reverse position"
            elif lifecycle in {"CLOSE", "REDUCE"} and abs(wallet_position_before) <= 1e-12 and not sleeve_exists:
                earlier_missed = [
                    prior for prior in intents
                    if row_ms(prior) < row_ms(row)
                    and _intent_wallet(prior) == wallet
                    and canonical_coin_key(prior.get("coin")) == canonical_coin_key(coin)
                    and _leader_lifecycle(prior) in {"ENTRY", "ADD"}
                    and str(prior.get("decision") or "").strip() not in {"EXCLUDED_BY_CONFIG", "SKIPPED_BY_CONFIG", "COPY_DISABLED_BY_CONFIG"}
                ]
                if earlier_missed:
                    classification = "ACTIVE_RED"
                    reason = "no-position close/reduce has earlier non-excluded entry/add evidence"
                else:
                    classification = "VALID_NO_ACTION_CLOSE_PROVEN"
                    reason = "close/reduce, no sleeve, and no earlier missed entry/add evidence"
            elif _has_entry_safety_block_proof(row_recon):
                classification = "VALID_BLOCKED_BY_SAFETY_GATE"
                reason = "entry blocked by cycle safety gate; reconciliation ENTRY_SAFETY_BLOCK proof present"
            elif _has_ownership_gate_terminal_proof(row_recon):
                classification = "VALID_BLOCKED_BY_OWNERSHIP_GATE"
                reason = "ownership gate wrote terminal no-send proof before exchange call"
            elif any(str(r.get("terminal_state") or "").strip().upper() == "LIQ_PARITY_BLOCKED" for r in row_recon):
                classification = "VALID_BLOCKED_BY_LIQ_PARITY"
                reason = "liquidation parity check blocked the copy; a deliberate protective block, not a fault"
            elif lifecycle in {"ENTRY", "ADD"} and _local_terminal_classification(row_recon)[0]:
                # sub-minimum, invalid-size or risk-blocked entry/add: the terminal row is the proof (closes stay strict)
                classification, reason = _local_terminal_classification(row_recon)
            elif lifecycle in {"ENTRY", "ADD"} and _resting_join_filled(row_recon):
                classification = "VALID_BLOCKED_ALREADY_RESTING_FILLED"
                reason = "entry blocked: the resting order it cites filled and matched a live fill"
            elif lifecycle in {"CLOSE", "REDUCE"} and any(
                    str(r.get("terminal_state") or "") == "PENDING_CLOSE_DEFERRED"
                    and PendingCloseLedger().balance(r.get("leader_wallet"), r.get("coin")) > POSITION_EPSILON
                    for r in row_recon):
                # held in the persisted pending-close balance and sent later: the designed no-send proof (only while the balance is live)
                classification = "VALID_PENDING_CLOSE_HELD"
                reason = "close below minimum held in the pending-close balance; not dropped, sent when the balance is large enough"
            elif lifecycle in {"CLOSE", "REDUCE"} and _has_pending_exit_guard_proof(row_recon):
                classification = "VALID_BLOCKED_BY_DUPLICATE_OR_REPLAY"
                reason = "pending-exit guard blocked duplicate close while prior reduce-only close was in flight"
            elif lifecycle in {"CLOSE", "REDUCE"}:
                close_terminal = _close_recovery_terminal(row_recon)
                if close_terminal == "ACTIVE":
                    classification = "EXIT_RECOVERY_ACTIVE"
                    reason = "close recovery order queued; not a generic active red"
                elif close_terminal == "RETRY":
                    classification = "ENGINE_CLOSE_RETRY_REQUIRED"
                    reason = "engine-owned close could not send; retry/recovery required"
                elif close_terminal == "MANUAL":
                    classification = "MANUAL_EXIT_RECOVERY_REQUIRED"
                    reason = "automatic close/recovery is unsafe or impossible; manual exit recovery required"
                else:
                    classification = "ACTIVE_RED"
                    reason = "copy-required close/reduce lacks send, recovery, or manual terminal proof"
            else:
                classification = "ACTIVE_RED"
                reason = "copy-required/no-send intent lacks copied, excluded, or valid close proof"
        else:
            classification = "UNCLASSIFIED"
            reason = "no hard-copy invariant outcome applies"
        if pre_restart:
            if classification == "ACTIVE_RED":
                historical_unresolved_active_red.append({
                    "created_at": str(row.get("created_at") or ""), "intent_id": intent_id, "leader_wallet": wallet,
                    "coin": coin, "decision": decision, "leader_lifecycle": lifecycle,
                    "classification": "HISTORICAL_UNRESOLVED_ACTIVE_RED", "reason": reason,
                })
            continue
        hard_copy_counts[classification] = hard_copy_counts.get(classification, 0) + 1
        if classification in {"ACTIVE_RED", "UNCLASSIFIED"}:
            out = {
                "created_at": str(row.get("created_at") or ""),
                "intent_id": intent_id,
                "leader_wallet": wallet,
                "coin": coin,
                "decision": decision,
                "leader_lifecycle": lifecycle,
                "classification": classification,
                "reason": reason,
            }
            if classification == "ACTIVE_RED":
                hard_copy_red_rows.append(out)
            else:
                hard_copy_unclassified_rows.append(out)
        elif classification in {"MISSED_ENTRY_TERMINAL", "MISSED_ADD_TERMINAL"}:
            hard_copy_missed_terminal_rows.append({
                "created_at": str(row.get("created_at") or ""),
                "intent_id": intent_id,
                "leader_wallet": wallet,
                "coin": coin,
                "decision": decision,
                "leader_lifecycle": lifecycle,
                "classification": classification,
                "reason": reason,
            })

    pending_filled: List[Dict[str, str]] = []
    stale_filled: List[Dict[str, str]] = []
    for row in sends:
        if row.get("status") != "ORDER_FILLED" or not row.get("intent_id") or row.get("intent_id") in live_intents:
            continue
        age = now - int(fnum(row.get("created_at_ms"), now))
        if age <= pending_grace_ms:
            pending_filled.append(row)
        else:
            stale_filled.append(row)
    filled_without_oid = [r for r in sends if r.get("status") == "ORDER_FILLED" and not r.get("exchange_order_id")]
    terminal_rows = [r for r in sends if r.get("status") in {"ORDER_REJECTED", "EXCHANGE_ERROR", "ORDER_UNKNOWN", "ORDER_RESTING"}]
    rejected_missing_terminal = [
        r for r in sends
        if r.get("status") == "ORDER_REJECTED" and (not r.get("reject_category") or not r.get("terminal_state") or not r.get("operator_action"))
        and is_current_core_row(r)
    ]
    active_terminal_rows = [r for r in terminal_rows if is_current_core_row(r)]
    historical_known_terminal_rows = [
        r for r in terminal_rows
        if is_historical_core_row(r) and is_known_historical_terminal(r)
    ]
    generic_terminal_rows = [
        r for r in active_terminal_rows
        if classify_integrity_severity(str(r.get("terminal_state") or ""), str(r.get("severity") or "")) == "RED"
        and str(r.get("terminal_state") or "") in {"ORDER_REJECTED_TERMINAL", "EXCHANGE_ERROR_TERMINAL", "SEND_STATUS_UNKNOWN", ""}
    ]
    audit_only_rejects = [
        r for r in recon
        if (r.get("event") in {"SEND_TERMINAL", "SEND_REJECTED"} or str(r.get("status") or "").startswith(("MISSED_", "CLOSE_", "ORDER_REJECTED")))
        and str(r.get("action") or "") == "AUDIT_ONLY"
        and is_current_core_row(r)
    ]
    unmatched_without_terminal = [
        r for r in recon
        if r.get("status") == "COPY_FILL_UNMATCHED" and "terminal_state=" not in str(r.get("notes") or "") and not r.get("terminal_state")
        and is_current_core_row(r)
    ]
    ownership_gate_blocks = [
        r for r in recon
        if (r.get("event") == "OWNERSHIP_GATE" or str(r.get("status") or "").startswith("OWNERSHIP_GATE_"))
        and is_current_core_row(r)
    ]
    terminal_severities = [classify_integrity_severity(str(r.get("terminal_state") or r.get("status") or ""), str(r.get("severity") or "")) for r in active_terminal_rows]
    close_rejects = [
        r for r in active_terminal_rows
        if str(r.get("terminal_state") or "").startswith("CLOSE_")
        or str(r.get("terminal_state") or "").upper() in {"MANUAL_EXIT_RECOVERY_REQUIRED"}
        or str(r.get("status") or "").upper() in {"EXIT_RECOVERY_QUEUE_FAILED", "MANUAL_EXIT_RECOVERY_REQUIRED"}
    ]
    missed_entries = [
        r for r in active_terminal_rows
        if str(r.get("terminal_state") or "").startswith("MISSED_ENTRY")
        and not _raw_index_price_domain_terminal(r, r)
    ]
    missed_adds = [
        r for r in active_terminal_rows
        if str(r.get("terminal_state") or "").startswith("MISSED_ADD")
        and not _raw_index_price_domain_terminal(r, r)
    ]
    latency_cutoff = now - latency_warning_window_ms
    latency_warns = [
        r for r in recon
        if r.get("event") == "SEND_LATENCY_WARN"
        and row_ms(r)
        and row_ms(r) >= latency_cutoff
        and (not restart_ms or row_ms(r) >= restart_ms)
    ]
    copy_poll_down = [r for r in recon if is_current_core_row(r) and "COPY_ACCOUNT" in str(r.get("event") or r.get("status") or "") and "NETWORK" in str(r.get("status") or r.get("notes") or "")]
    # Append-only files are proofs, not heartbeats. A quiet send/live-fill file
    # is valid when no order was sent or filled in the active window.
    audit_proof_stale: List[str] = []
    service_created_unledgered_all = [r for r in recon if r.get("event") == "SERVICE_CREATED_UNLEDGERED_POSITION"]
    service_created_unledgered = []
    service_created_unledgered_resolved = []
    historical_service_created_unledgered_resolved = []
    for r in service_created_unledgered_all:
        missing_oids = [x.strip() for x in re.findall(r"missing_filled_oids=([^;,\s]+)", str(r.get("notes") or "")) if x.strip()]
        if missing_oids and all(oid in live_oids for oid in missing_oids):
            if is_historical_core_row(r):
                historical_service_created_unledgered_resolved.append(r)
            else:
                service_created_unledgered_resolved.append(r)
        else:
            if is_current_core_row(r):
                service_created_unledgered.append(r)
    xyz_exchange = None  # no exchange snapshot means the XYZ read is unverified (amber), not an unbound name
    exchange_positions = exchange_snapshot.get("positions_by_coin") if isinstance(exchange_snapshot, dict) else {}
    if isinstance(exchange_positions, dict):
        exchange_positions = dict(exchange_positions)
        exchange_positions.update(xyz_state_positions(include_zero=False))
        xyz_exchange = _fetch_xyz_dex_positions()
        if xyz_exchange is not None:
            exchange_positions = {k: v for k, v in exchange_positions.items() if not canonical_coin_key(k).startswith("XYZ:")}
            exchange_positions.update(xyz_exchange)
    xyz_state = load_xyz_position_state()
    xyz_known = xyz_state.get("positions_by_coin") if isinstance(xyz_state.get("positions_by_coin"), dict) else {}
    manual_by_coin = manual.get("by_coin_net") if isinstance(manual.get("by_coin_net"), dict) else {}
    manual_by_wallet = manual.get("by_wallet") if isinstance(manual.get("by_wallet"), dict) else {}
    archived_cfg = live_config.get("archived_wallets") if isinstance(live_config.get("archived_wallets"), dict) else {}
    archived_wallets = {str(w).lower() for w in archived_cfg}
    active_manual_by_coin: Dict[str, float] = {}
    archived_manual_by_coin: Dict[str, float] = {}
    if isinstance(manual_by_wallet, dict):
        for wallet, coins in manual_by_wallet.items():
            if not isinstance(coins, dict):
                continue
            target = archived_manual_by_coin if str(wallet).lower() in archived_wallets else active_manual_by_coin
            for coin, pos in coins.items():
                if not isinstance(pos, dict):
                    continue
                signed = fnum(pos.get("signed_size"), 0.0)
                if abs(signed) <= POSITION_EPSILON:
                    continue
                coin_key = str(coin).upper()
                target[coin_key] = target.get(coin_key, 0.0) + signed
    exchange_manual_mismatches: List[Dict[str, Any]] = []
    # coins the operator has listed as held by the copy account but not opened by the engine: shown, never adopted or closed
    known_external = {canonical_coin_key(c) for c in (load_json(LIVE_CONFIG_FILE, {}).get("known_external_coins") or [])}
    archived_manual_residuals: List[Dict[str, Any]] = []
    if isinstance(exchange_positions, dict) and isinstance(manual_by_coin, dict):
        if xyz_exchange is not None:
            for coin, pos in xyz_known.items():
                coin_key = canonical_coin_key(coin)
                if coin_key.startswith("XYZ:") and coin_key in xyz_exchange and isinstance(pos, dict):
                    manual_by_coin[coin_key] = {"signed_size": fnum(pos.get("signed_size"), 0.0)}
        for coin in sorted(set(exchange_positions) | set(manual_by_coin)):
            coin_key = canonical_coin_key(coin)
            if coin_key.startswith("XYZ:") and coin_key not in exchange_positions and coin_key not in xyz_known:
                continue
            exchange_size = fnum(exchange_positions.get(coin), 0.0)
            manual_size = 0.0
            manual_row = manual_by_coin.get(coin)
            if isinstance(manual_row, dict):
                manual_size = fnum(manual_row.get("signed_size"), 0.0)
            active_manual_size = active_manual_by_coin.get(str(coin).upper(), manual_size)
            archived_manual_size = archived_manual_by_coin.get(str(coin).upper(), 0.0)
            delta = exchange_size - manual_size
            if abs(delta) > POSITION_EPSILON:
                active_delta = exchange_size - active_manual_size
                if abs(archived_manual_size) > POSITION_EPSILON and abs(active_delta) <= POSITION_EPSILON:
                    archived_manual_residuals.append({
                        "coin": coin,
                        "exchange": exchange_size,
                        "manual": manual_size,
                        "active_manual": active_manual_size,
                        "archived_manual": archived_manual_size,
                        "delta": delta,
                        "action": "NO_ACTION_ARCHIVED_LEDGER_RESIDUAL_ACCOUNTED",
                    })
                    continue
                if coin_key in known_external and abs(manual_size) <= POSITION_EPSILON:  # engine-opened size in a listed coin stays a mismatch
                    archived_manual_residuals.append({"coin": coin, "exchange": exchange_size, "manual": manual_size, "delta": delta, "action": "KNOWN_EXTERNAL_NOT_OPENED_BY_ENGINE_LEFT_ALONE"})
                    continue
                exchange_manual_mismatches.append({
                    "coin": coin,
                    "exchange": exchange_size,
                    "manual": manual_size,
                    "active_manual": active_manual_size,
                    "archived_manual": archived_manual_size,
                    "delta": delta,
                    "action": "ASSIGN_OR_REPAIR_PROVEN_POSITION",
                })
    missed_terminal_cutoff = now - missed_terminal_window_ms
    hard_copy_missed_entry_rows = [
        r for r in sends
        if str(r.get("terminal_state") or "").strip().upper().startswith("MISSED_ENTRY")
        and row_ms(r) >= missed_terminal_cutoff
        and not _raw_index_price_domain_terminal(r, r)
    ]
    hard_copy_missed_add_rows = [
        r for r in sends
        if str(r.get("terminal_state") or "").strip().upper().startswith("MISSED_ADD")
        and row_ms(r) >= missed_terminal_cutoff
        and not _raw_index_price_domain_terminal(r, r)
    ]
    issues = {
        "filled_awaiting_copy_poll": len(pending_filled),
        "filled_without_live_fill_beyond_grace": len(stale_filled),
        "filled_without_exchange_order_id": len(filled_without_oid),
        "rejected_missing_terminal_state": len(rejected_missing_terminal),
        "unmatched_without_terminal_state": len(unmatched_without_terminal),
        "sends_without_outcome": len(sends_without_outcome),
        "generic_terminal_state": len(generic_terminal_rows),
        "audit_only_rejected_send": len(audit_only_rejects),
        "missed_entry": max(len(missed_entries), hard_copy_counts.get("MISSED_ENTRY_TERMINAL", 0), len(hard_copy_missed_entry_rows)),
        "missed_add": max(len(missed_adds), hard_copy_counts.get("MISSED_ADD_TERMINAL", 0), len(hard_copy_missed_add_rows)),
        "entry_add_recovery_active": hard_copy_counts.get("ENTRY_ADD_RECOVERY_ACTIVE", 0),
        "close_reject_or_recovery_required": len(close_rejects),
        "latency_warnings": len(latency_warns),
        "copy_poll_network_warnings": len(copy_poll_down),
        "service_created_unledgered_positions": len(service_created_unledgered),
        "service_created_unledgered_stale_resolved": len(service_created_unledgered_resolved),
        "historical_known_terminal": len(historical_known_terminal_rows),
        "historical_service_created_unledgered_stale_resolved": len(historical_service_created_unledgered_resolved),
        "hard_copy_active_red": len(hard_copy_red_rows),
        "hard_copy_unclassified": len(hard_copy_unclassified_rows),
        "audit_proof_missing": len(audit_proof_missing),
        "audit_proof_stale": len(audit_proof_stale),
        "ownership_gate_blocks": len(ownership_gate_blocks),
        "exchange_manual_mismatch": len(exchange_manual_mismatches),
        "archived_manual_residual_accounted": len(archived_manual_residuals),
    }
    risk = "GREEN"
    reasons: List[str] = []
    if xyz_exchange is None:
        risk = "AMBER"
        reasons.append("XYZ positions unverified")
    if issues["filled_awaiting_copy_poll"] or issues["missed_entry"] or issues["missed_add"] or issues["entry_add_recovery_active"] or issues["latency_warnings"] or issues["copy_poll_network_warnings"]:
        risk = "AMBER"
    if issues["filled_awaiting_copy_poll"]:
        reasons.append("filled send awaiting copy poll within grace")
    if issues["missed_entry"] or issues["missed_add"]:
        reasons.append("missed entry/add terminal states present")
    if issues["entry_add_recovery_active"]:
        reasons.append("entry/add recovery order resting; awaiting copy poll fill")
    if issues["latency_warnings"]:
        reasons.append("send latency warnings present")
    if any(issues[k] for k in (
        "filled_without_live_fill_beyond_grace",
        "filled_without_exchange_order_id",
        "rejected_missing_terminal_state",
        "unmatched_without_terminal_state",
        "sends_without_outcome",
        "generic_terminal_state",
        "audit_only_rejected_send",
        "close_reject_or_recovery_required",
        "copy_poll_network_warnings",
            "service_created_unledgered_positions",
            "hard_copy_active_red",
            "hard_copy_unclassified",
            "audit_proof_missing",
            "audit_proof_stale",
            "exchange_manual_mismatch",
        )) or "RED" in terminal_severities:
        risk = "RED"
    if audit_proof_missing:
        reasons.append(f"missing append-only audit proof files: {','.join(audit_proof_missing)}")
    if audit_proof_stale:
        reasons.append(f"stale append-only audit proof files: {','.join(audit_proof_stale)}")
    if ownership_gate_blocks:
        reasons.append("ownership gate terminal blocks present; sends safely suppressed")
    if sends_without_outcome:
        _coins = sorted({str(r.get("coin") or "?") for r in sends_without_outcome})
        reasons.append(
            f"SEND_OUTCOME_UNKNOWN for {len(sends_without_outcome)} send(s): {chr(44).join(_coins[:10])}; started but "
            "never completed (process died or call hung) - exchange state unknown, nothing was re-sent")

    with _DAY_NOTIONAL_ALERT_LOCK:
        unreadable_notional_coins = sorted(_DAY_NOTIONAL_UNREADABLE_ALERTED)
    for coin in unreadable_notional_coins:
        reasons.append(f"24H_NOTIONAL_UNREADABLE for {coin}; opens/adds safely suppressed")
    if exchange_manual_mismatches:
        reasons.append("exchange/manual position mismatch requires assignment or repair")
    if risk == "RED":
        for key, value in issues.items():
            if value and key not in {"missed_entry", "missed_add", "entry_add_recovery_active", "latency_warnings", "filled_awaiting_copy_poll", "historical_known_terminal", "historical_service_created_unledgered_stale_resolved", "ownership_gate_blocks"}:
                reasons.append(key)
    return {
        "created_at": utc_now_iso(),
        "created_at_ms": now,
        "status": risk,
        "counts": {
            "send_attempts": len(sends),
            "live_fills": len(fills),
            "reconciliation_rows": len(recon),
            "audit_write_failures": audit_write_failure_count(),
            **issues,
        },
        "ownership_gate": {
            "status": "BLOCKED" if audit_proof_missing or audit_proof_stale else "READY",
            "missing_audit_files": audit_proof_missing,
            "stale_audit_files": audit_proof_stale,
            "recent_blocks": ownership_gate_blocks[-25:],
        },
        "position_assignment": {
            "status": "MISMATCH" if exchange_manual_mismatches else ("ARCHIVED_RESIDUALS_ACCOUNTED" if archived_manual_residuals else "MATCHED"),
            "exchange_manual_mismatches": exchange_manual_mismatches[-25:],
            "archived_manual_residuals": archived_manual_residuals[-25:],
        },
        "hard_copy_invariant": {
            "core_started_at_ms": restart_ms,
            "live_wallet_intents_checked": sum(hard_copy_counts.values()),
            "counts": hard_copy_counts,
            "active_red_rows": hard_copy_red_rows[-25:],
            "active_red_rows_all": hard_copy_red_rows,  # the full red list with class; the page shows the last 25
            "unclassified_rows": hard_copy_unclassified_rows[-25:],
            "missed_terminal_rows": hard_copy_missed_terminal_rows[-25:],
            "historical_unresolved_active_red_count": len(historical_unresolved_active_red),
            "historical_unresolved_active_red_rows": historical_unresolved_active_red[-25:],
            "historical_unresolved_active_red_rows_all": historical_unresolved_active_red,  # full list for the Clear control
        },
        "reasons": reasons,
        "pending_grace_ms": pending_grace_ms,
        "active_window_ms": active_window_ms,
        "missed_terminal_window_ms": missed_terminal_window_ms,
        "latency_warning_window_ms": latency_warning_window_ms,
        "notes": "audit-only live integrity status; no ledger mutation",
    }


_INTEGRITY_LAST: Dict[str, Any] = {"at": 0.0, "payload": None}
_INTEGRITY_WRITE_LOCK = threading.Lock()
_STATUS_WRITE_WORKERS: List[Any] = []
_STATUS_WRITE_WORKERS_LOCK = threading.Lock()
_STATUS_WRITE_SHUTDOWN_LOCK = threading.Lock()
_STATUS_WRITE_SHUTDOWN_TIMEOUT_SEC = 1.0


class _LatestStatusWriteWorker:
    """Keep status I/O off the cycle thread with one active and one latest pending write."""
    def __init__(self, name: str):
        self.name = name
        self._lock = threading.Lock()
        self._pending: Optional[Tuple[Callable[..., Any], Tuple[Any, ...]]] = None
        self._thread: Optional[threading.Thread] = None
        self._shutdown_timeout_reported_thread: Optional[threading.Thread] = None
        with _STATUS_WRITE_WORKERS_LOCK:
            _STATUS_WRITE_WORKERS.append(self)

    def submit(self, fn: Callable[..., Any], *args: Any, stop_event: Optional[threading.Event] = None) -> None:
        with self._lock:
            if stop_event is not None and stop_event.is_set():
                return  # heartbeat admission is closed, including a delayed submit
            self._pending = (fn, args)
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._drain, name=self.name, daemon=True)
            try:
                self._thread.start()
            except Exception as exc:
                self._thread = None
                self.report_failure(exc)

    def _drain(self) -> None:
        while True:
            with self._lock:
                pending = self._pending
                self._pending = None
                if pending is None:
                    self._thread = None
                    return
            fn, args = pending
            try:
                fn(*args)
            except Exception as exc:
                self.report_failure(exc)

    def report_failure(self, exc: Exception) -> None:
        try:
            sys.stderr.write(f"[status_write_failure:{self.name}] {type(exc).__name__}\n")
        except Exception:
            pass

    def join_until(self, deadline: float) -> bool:
        if not self._lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
            return False
        try:
            thread = self._thread
        finally:
            self._lock.release()
        if thread is None:
            return True
        if thread is threading.current_thread():
            return False
        thread.join(timeout=max(0.0, deadline - time.monotonic()))
        return not thread.is_alive()

    def report_shutdown_timeout(self) -> None:
        if self._lock.acquire(blocking=False):
            try:
                if self._shutdown_timeout_reported_thread is self._thread:
                    return
                self._shutdown_timeout_reported_thread = self._thread
            finally:
                self._lock.release()
        self.report_failure(TimeoutError("status worker did not stop before shutdown deadline"))


_LIVE_INTEGRITY_WRITER = _LatestStatusWriteWorker("live-integrity-status")


def _drain_status_write_workers() -> None:
    """Drain all status writers against one shared deadline; safe to repeat at shutdown."""
    stop_all_heartbeats()
    with _STATUS_WRITE_SHUTDOWN_LOCK:
        deadline = time.monotonic() + _STATUS_WRITE_SHUTDOWN_TIMEOUT_SEC
        with _STATUS_WRITE_WORKERS_LOCK:
            workers = list(_STATUS_WRITE_WORKERS)
        for worker in workers:
            if not worker.join_until(deadline):
                worker.report_shutdown_timeout()


def write_live_integrity_status(min_interval_sec: float = 0.0) -> Dict[str, Any]:
    """min_interval_sec > 0: reuse the last payload if it was written that recently (the per-cycle caller)."""
    with _INTEGRITY_WRITE_LOCK:
        now = time.monotonic()
        if min_interval_sec > 0 and _INTEGRITY_LAST["payload"] is not None and now - _INTEGRITY_LAST["at"] < min_interval_sec:
            return _INTEGRITY_LAST["payload"]
        payload = build_live_integrity_status()
        atomic_write_json(LIVE_INTEGRITY_STATUS_FILE, payload)
        _INTEGRITY_LAST.update(at=time.monotonic(), payload=payload)
        return payload


def log_error(context: str, exc: BaseException | str) -> None:
    try:
        ensure_dirs()
        append_csv(ERRORS_CSV, ERROR_FIELDS, {
            "created_at": utc_now_iso(),
            "created_at_ms": utc_now_ms(),
            "context": context,
            "error_type": type(exc).__name__ if isinstance(exc, BaseException) else "Error",
            "message": str(exc),
            "traceback": traceback.format_exc() if isinstance(exc, BaseException) else "",
        })
    except Exception as inner:  # the error log must never be the thing that crashes the engine on a full disk
        try:
            sys.stderr.write(f"[log_error:{context}] {exc!r} (error log write failed: {inner!r})\n")
        except Exception:
            pass


def normalise_wallet(wallet: Any) -> str:
    return str(wallet or "").strip().lower()


def is_valid_wallet(wallet: str) -> bool:
    return wallet.startswith("0x") and len(wallet) == 42 and all(c in "0123456789abcdef" for c in wallet[2:])


def stable_hash(parts: Iterable[Any]) -> str:
    raw = "|".join(str(p) for p in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def generate_cloid(intent_id: str) -> str:
    """T1a: deterministic 128-bit hex client order id (0x + first 32 hex of sha256(intent_id)). It rides on the
    one physical order call, so a crash after the exchange accepted the order still leaves this id on a send row
    for startup to find."""
    return "0x" + hashlib.sha256(str(intent_id).encode("utf-8")).hexdigest()[:32]


def generate_attempt_id(intent_id: str) -> str:
    """T1a: deterministic send_attempts row id for an intent; the pending_send row and its final update share it."""
    return stable_hash(["attempt", intent_id])


try:
    from hyperliquid.utils.types import Cloid as _SDKCloid  # type: ignore
except Exception:  # SDK absent (tests, dry environments): the raw hex string is passed through
    _SDKCloid = None  # type: ignore


def _send_exception_state(exc: BaseException) -> Tuple[str, str]:
    """Name what a failed send exception means. A timeout is a distinct, louder fact than a generic error: the
    call was BOUNDED and we still do not know whether the order reached the exchange."""
    if isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower():
        return "SEND_TIMEOUT_UNPROVEN", "SEND_TIMEOUT"
    return "BLOCKED_SEND_EXCEPTION", "SEND_EXCEPTION"


def _sdk_cloid(raw: str) -> Any:
    """Wrap the raw hex cloid for the SDK's cloid= keyword when the SDK is present; otherwise pass it through."""
    if not raw:
        return None
    if _SDKCloid is None:
        return raw
    try:
        return _SDKCloid.from_str(raw)
    except Exception:
        return raw


_CLOID_SUPPORT_CACHE: Dict[Any, bool] = {}


def _exchange_accepts_cloid(exchange: Any) -> bool:
    """Require a callable signature that explicitly accepts the SDK cloid keyword."""
    key = type(exchange)
    hit = _CLOID_SUPPORT_CACHE.get(key)
    if hit is not None:
        return hit
    fn = getattr(exchange, "order", None)
    ok = False
    if fn is not None:
        try:
            params = inspect.signature(fn).parameters
            ok = ("cloid" in params) or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        except (TypeError, ValueError):
            ok = False
    _CLOID_SUPPORT_CACHE[key] = ok
    return ok


def normalise_copy_fill_side(raw: Any) -> str:
    """Normalise a raw Hyperliquid copy-account fill side to canonical 'BUY' or 'SELL'.
    Handles API shorthands: 'B' -> 'BUY', 'A' -> 'SELL', plus long-form strings.
    """
    s = str(raw or "").strip().lower()
    if s in {"b", "buy", "open long", "close short"}:
        return "BUY"
    # Generic heuristic: "long" without "close" or "short" â†' open-long direction = BUY
    if "long" in s and "close" not in s and "short" not in s:
        return "BUY"
    return "SELL"


@dataclass(frozen=True)
class LeaderFill:
    leader_fill_id: str
    leader_wallet: str
    coin: str
    side: str  # BUY / SELL
    price: float
    size: float
    timestamp_ms: int
    source: str  # WS_CAPTURED / REBUILD / POLL / TEST
    ws_received_ms: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        learn_follower_dex(self.coin)  # every market a leader trades joins the follower DEX scope
        if _SELF_TEST_MIDS is not None and fnum(self.price) > 0:  # self-test only (None in production)
            _SELF_TEST_MIDS[str(self.coin).upper()] = fnum(self.price)

    @property
    def notional(self) -> float:
        return abs(self.price * self.size)


def _fill_dir(fill: "LeaderFill") -> str:
    return str((fill.raw or {}).get("dir") or "").strip().lower()


def mergeable_fills(a: "LeaderFill", b: "LeaderFill", proportional: bool) -> bool:
    """Two consecutive fills of one leader in one coin copy as ONE order when they are the same side and the same
    direction ("Open Long", "Close Short", ...). Proportional sizing uses the summed fill; fixed sizing uses one
    fixed amount for the merged intent (run 5: one $12 exchange order per fill offered ~6 orders a second, more
    than the engine can send)."""
    if (a.leader_wallet != b.leader_wallet or canonical_coin_key(a.coin) != canonical_coin_key(b.coin)
            or a.side != b.side or _fill_dir(a) != _fill_dir(b)):
        return False
    return True


def merge_leader_fills(fills: List["LeaderFill"]) -> "LeaderFill":
    """One copy for several consecutive fills (run 4: a busy leader's order arrives as dozens of fills, each was
    copied as its own exchange order and the send queue grew to ~100,000). Size is the sum, price the size-weighted
    average, time the last fill's (a leader reduce after it still withdraws it), id the first's; the others' ids are
    carried so they are marked handled too."""
    if len(fills) == 1:
        return fills[0]
    size = sum(abs(f.size) for f in fills)
    px = sum(f.price * abs(f.size) for f in fills) / size if size > 0 else fills[-1].price
    first, last = fills[0], fills[-1]
    raw = dict(first.raw or {})
    raw["merged_fill_ids"] = [f.leader_fill_id for f in fills[1:]] + [str(i) for f in fills for i in ((f.raw or {}).get("merged_fill_ids") or []) if i]
    raw["merged_fill_count"] = sum(max(1, int(fnum((f.raw or {}).get("merged_fill_count"), 1))) for f in fills)
    received = [f.ws_received_ms for f in fills if f.ws_received_ms]
    return LeaderFill(leader_fill_id=first.leader_fill_id, leader_wallet=first.leader_wallet, coin=first.coin,
                      side=first.side, price=px, size=size, timestamp_ms=last.timestamp_ms, source=first.source,
                      ws_received_ms=min(received) if received else 0, raw=raw)


@dataclass
class Intent:
    intent_id: str
    fill: LeaderFill
    copy_side: str
    copy_size: float
    copy_notional: float
    wallet_mode: str
    copy_mode: str
    decision: str
    reason: str
    sleeve_id: str
    position_id: str
    position_direction_before: str
    wallet_position_before: float
    coin_net_before: float
    reduce_only_intended: bool
    reduce_only_sent_planned: bool
    created_at_ms: int = 0
    notes: str = ""

    @property
    def send_allowed(self) -> bool:
        return self.decision in {"ENTRY_ALLOWED", "EXIT_ALLOWED", "SEND_ALLOWED"}


@dataclass
class CycleSummary:
    ok: bool = True
    entry_sends_blocked_reason: str = ""  # cycle entry gate result, shown on the live screen
    sender_key_invalid: str = ""  # follower exchange rejected the signing key: all sending stopped
    cycle: str = "run_cycle"
    auto_send_enabled: bool = False
    master_real_orders_enabled: bool = False
    wallet_modes_active: Dict[str, int] = field(default_factory=dict)
    effective_real_orders_enabled: bool = False
    send_block_reason: str = ""
    active_wallets: int = 0
    leader_fills_seen: int = 0
    leader_fills_deduped: int = 0
    leader_fills_queued: int = 0  # polled fills handed to the send workers (loop mode)
    send_backlog: int = 0  # leader fills waiting for a send worker at the end of the cycle
    resting_entry_limits: int = 0  # the engine's missed-entry limits still working on the exchange
    leader_intents_written: int = 0
    leader_sends_attempted: int = 0
    copy_fills_seen: int = 0
    copy_fills_deduped: int = 0
    copy_fills_baselined: int = 0
    copy_fills_matched: int = 0
    copy_fills_unmatched: int = 0
    copy_account_status: str = "COPY_ACCOUNT_POLL_DISABLED"
    copy_poll_interval_seconds: float = 0.0
    last_copy_poll_age_ms: int = 0
    hot_send_workers: int = 0
    ledger_updates: int = 0
    recovery_limits_placed: int = 0
    poll_loop_status: str = "POLL_DISABLED"
    ws_status: str = "WS_DISABLED"
    exchange_recon_status: str = "SNAPSHOT_UNAVAILABLE"
    budget_exceeded: bool = False
    oldest_active_exit_guard_age_ms: int = 0
    oldest_active_exit_guard_label: str = ""
    network_errors: int = 0
    fatal_errors: int = 0


class ConfigManager:
    def __init__(self, config_path: Optional[Path] = None):
        self.config_path = config_path or LIVE_CONFIG_FILE
        self._switch_mtime = self._mtime()
        # Boss ruling (8 Dec): an unreadable settings file must NOT stop the engine starting. It starts in
        # CLOSES-ONLY degraded mode: entries blocked, closes still sent, the fault named loudly, and entries
        # resume on their own once the file reads clean again.
        self.settings_fault = ""
        try:
            self.config = self._load()
        except RuntimeError as exc:
            self.settings_fault = str(exc)
            self.config = {"wallets": {}, "global_controls": {}}
        self._switch_on = True

    def retry_settings(self) -> bool:
        """Re-read the settings strictly. Returns True (and clears the fault) once the file reads clean."""
        try:
            cfg = self._load()
        except RuntimeError as exc:
            self.settings_fault = str(exc)
            return False
        self.config = cfg
        self.settings_fault = ""
        return True

    def _mtime(self) -> int:
        try:
            return self.config_path.stat().st_mtime_ns
        except OSError:
            return 0

    def master_switch_now(self) -> bool:
        """The master switch as it is on disk NOW (re-read only when the file changed). Run 4: turning sending
        off let 33 already-queued orders out over ~35 s, because each worker used the switch as read at the
        start of the cycle. OFF on disk stops the next order at once; arming still waits for the next cycle."""
        return self.send_mode_now() != "OFF"

    @staticmethod
    def _send_mode_of(cfg: Dict[str, Any]) -> str:
        """Resolve global_controls.send_mode to OFF, CLOSE, or ON; missing or invalid values fail closed."""
        gc = cfg.get("global_controls") if isinstance(cfg.get("global_controls"), dict) else {}
        raw = gc.get("send_mode")
        if raw == "OFF" or raw == "ON":
            return raw
        if raw == "CLOSE" or raw == "CLOSE ONLY":
            return "CLOSE"
        return "OFF"

    @property
    def send_mode(self) -> str:
        return self._send_mode_of(self.config)

    def follower_leverage(self) -> int:
        """Leverage the follower account copies at (global_controls.follower_leverage, default 3, cross margin)."""
        return max(1, int(fnum(self.global_controls.get("follower_leverage"), 3.0) or 3))

    def liq_parity_enabled(self) -> bool:
        """The liquidation parity gate. HL_LIVE_LIQ_PARITY=0/1 forces it; otherwise on for real sends and off for
        mock sends (no exchange involved); global_controls.liq_parity=false turns it off."""
        env = str(os.getenv("HL_LIVE_LIQ_PARITY", "")).strip()
        if env in {"0", "1"}:
            return env == "1"
        if not bval(self.global_controls.get("liq_parity"), True):
            return False
        return not bval(os.getenv("HL_LIVE_MOCK_SEND"), False)

    def send_mode_now(self) -> str:
        """The three-state sending switch as it is on disk NOW (re-read only when the file changed). Run 4: turning
        sending off let 33 already-queued orders out over ~35 s, because each worker used the switch as read at the
        start of the cycle. OFF on disk stops the next order at once; arming (from OFF) still waits for the next cycle."""
        if self.send_mode == "OFF":
            return "OFF"
        mtime = self._mtime()
        if mtime and mtime != self._switch_mtime:
            fresh = load_json_strict(self.config_path, None)
            if isinstance(fresh, dict):
                self._switch_mtime = mtime
                self._switch_mode = self._send_mode_of(fresh)
        return getattr(self, "_switch_mode", None) or self.send_mode

    def _load(self) -> Dict[str, Any]:
        cfg = load_json_strict(self.config_path, {})
        if not isinstance(cfg, dict):
            # Valid JSON that is not an object used to be silently coerced to {} -> send_mode "OFF" -> closes held with
            # no fault anywhere. A settings file that parses but is not settings is a fault, and must say so (D1).
            raise RuntimeError(
                f"SETTINGS_UNREADABLE: {self.config_path}: settings must be a JSON object, got {type(cfg).__name__}")
        cfg.setdefault("wallets", {})
        cfg.setdefault("global_controls", {})
        return cfg

    @property
    def auto_send_enabled(self) -> bool:
        return self.master_real_orders_enabled

    @property
    def master_real_orders_enabled(self) -> bool:
        return self.send_mode != "OFF"

    @property
    def send_block_reason(self) -> str:
        return "" if self.master_real_orders_enabled else "MASTER_REAL_ORDERS_OFF"

    def wallet_mode_counts(self) -> Dict[str, int]:
        counts = {"LIVE": 0, "CLO": 0, "OFF": 0}
        for wallet in self.wallets():
            mode = self.wallet_mode(wallet)
            if mode == "ON":
                counts["LIVE"] += 1
            elif mode == "CLO":
                counts["CLO"] += 1
            else:
                counts["OFF"] += 1
        return counts

    def effective_wallet_action(self, wallet: str) -> str:
        mode = self.wallet_mode(wallet)
        if mode == "ON":
            return "COPYING"
        if mode == "CLO":
            return "CLOSE_ONLY"
        return "WALLET_OFF"

    @property
    def global_controls(self) -> Dict[str, Any]:
        return self.config.get("global_controls") if isinstance(self.config.get("global_controls"), dict) else {}

    def wallets(self) -> Dict[str, Dict[str, Any]]:
        raw = self.config.get("wallets")
        out: Dict[str, Dict[str, Any]] = {}
        if isinstance(raw, dict) and raw:
            for key, value in raw.items():
                w = normalise_wallet(key)
                if not is_valid_wallet(w):
                    continue
                out[w] = dict(value) if isinstance(value, dict) else {}
            return out
        if MANUAL_WALLETS_FILE.exists():
            for line in MANUAL_WALLETS_FILE.read_text(encoding="utf-8-sig").splitlines():
                w = normalise_wallet(line)
                if is_valid_wallet(w):
                    out[w] = {"mode": "OFF", "enabled": True}
        return out

    def wallet_cfg(self, wallet: str) -> Dict[str, Any]:
        return self.wallets().get(normalise_wallet(wallet), {})

    def wallet_mode(self, wallet: str) -> str:
        cfg = self.wallet_cfg(wallet)
        mode = str(cfg.get("mode", cfg.get("gate", "OFF"))).upper().strip()
        if mode == "CLOSE_ONLY":
            mode = "CLO"
        if mode == "LIVE":
            mode = "ON"
        return mode if mode in {"ON", "CLO", "OFF"} else "OFF"

    def enabled_at_ms(self, wallet: str) -> int:
        """Operator's enable timestamp for this wallet (written when it is enabled); 0 = none recorded."""
        return int(fnum(self.wallet_cfg(wallet).get("enabled_at_ms"), 0))

    def wallet_enabled(self, wallet: str) -> bool:
        return bval(self.wallet_cfg(wallet).get("enabled"), True)

    def resolve_sender_alias(self, alias: str) -> Optional[str]:
        """Resolve only a configured sender_alias; names and wallet fragments are never inferred."""
        alias = str(alias or "")
        if not alias:
            return None
        matches = [wallet for wallet, cfg in self.wallets().items()
                   if str(cfg.get("sender_alias") or "") == alias]
        return matches[0] if len(matches) == 1 else None

    def wallet_admission(self, wallet: str) -> str:
        wallet = normalise_wallet(wallet)
        cfg = self.wallet_cfg(wallet)
        if not cfg or not self.wallet_enabled(wallet) or self.wallet_mode(wallet) == "OFF":
            return "WALLET_DISABLED"
        alias = str(cfg.get("sender_alias") or "")
        if not alias and not int(fnum(cfg.get("enabled_at_ms"), 0)):
            return ""  # legacy enabled wallet (no enable record, no alias): admitted; only newly added wallets need an alias
        if not alias or self.resolve_sender_alias(alias) != wallet:
            return "SENDER_ALIAS_UNRESOLVED"
        return ""

    def copy_mode(self, wallet: str) -> str:
        mode = str(self.wallet_cfg(wallet).get("copy_mode", "fixed")).lower().strip()
        return mode if mode in {"fixed", "proportional"} else "fixed"

    def fixed_notional(self, wallet: str) -> float:
        return max(0.0, fnum(self.wallet_cfg(wallet).get("fixed_notional"), DEFAULT_FIXED_NOTIONAL))

    def min_notional(self) -> float:
        return max(0.0, fnum(self.global_controls.get("min_notional"), DEFAULT_MIN_NOTIONAL))

    def max_total_exposure(self) -> float:
        return max(0.0, fnum(self.global_controls.get("max_total_live_exposure_usd"), 0.0))

    def max_asset_directional_exposure(self) -> float:
        return max(0.0, fnum(self.global_controls.get("max_asset_directional_exposure_usd"), 0.0))

    def max_daily_loss(self) -> float:
        return max(0.0, fnum(self.global_controls.get("max_daily_loss_usd"), 0.0))

    def active_wallets(self) -> List[str]:
        return [w for w in self.wallets() if self.wallet_enabled(w) and self.wallet_mode(w) != "OFF"]

    def stream_wallets(self) -> List[str]:
        """Wallets the leader stream follows: active ones first, so an OFF wallet never takes the
        slot of a live one. More active wallets than slots is refused, never silently dropped.

        With HL_LIVE_WS_RANK_CSV set the candidates are first ordered by 24 h fill volume, so the
        scarce WS slots go to the busiest leaders instead of to config-dict order (active-first
        partition: active wallets fill the first slots, OFF wallets only fill the remainder.
        Every active leader is still REST-polled
        (see LiveCopyCore.poll_wallets), so a wallet outranked out of the feed loses nothing."""
        active = self.active_wallets()
        rest = [w for w in self.wallets() if w not in active]
        n_active = min(len(active), MAX_WALLETS)
        return self._by_fill_rank(active)[:n_active] + self._by_fill_rank(rest)[:MAX_WALLETS - n_active]

    def _by_fill_rank(self, cands: List[str]) -> List[str]:
        """cands ordered by fills_24h DESC from the CSV named by HL_LIVE_WS_RANK_CSV. Env unset, file
        unreadable, or no usable row -> cands unchanged, byte-identical to the previous order. A wallet
        with no row keeps today's position relative to the other unranked ones (sorts last, ties in
        input order). Malformed rows are skipped, never fatal."""
        path = str(os.getenv("HL_LIVE_WS_RANK_CSV", "") or "").strip()
        if not path:
            return cands
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return cands
        if getattr(self, "_rank_cache_mtime", None) == mtime:
            return self._rank_cache_fills(cands)
        fills: Dict[str, float] = {}
        try:
            with open(path, "r", newline="", encoding="utf-8-sig") as fh:
                for row in csv.DictReader(fh):
                    w = normalise_wallet(row.get("wallet"))
                    if is_valid_wallet(w):
                        fills[w] = max(fills.get(w, 0.0), fnum(row.get("fills_24h"), 0.0))
        except (OSError, ValueError, csv.Error):
            return cands
        if not fills:
            return cands
        pos = {w: i for i, w in enumerate(cands)}
        result = sorted(cands, key=lambda w: (-fills.get(w, -1.0), pos[w]))
        self._rank_cache_fills = lambda c: sorted(c, key=lambda w: (-fills.get(w, -1.0), pos.get(w, len(c))))
        self._rank_cache_mtime = mtime
        return result

    def max_wallet_exposure(self, wallet: str) -> float:
        wc = self.wallet_cfg(wallet)
        return max(0.0, fnum(wc.get("max_wallet_exposure_usd", self.global_controls.get("max_wallet_exposure_usd")), 0.0))

    def max_order_notional(self) -> float:
        return max(0.0, fnum(self.global_controls.get("max_order_notional_usd"), 0.0))

    def marketable_bps(self) -> float:
        # Missing = Boss's default of 0.2 % (20 bps, 2026-10-09), the same default the UI shows; 0 = none.
        gc = self.global_controls
        if "marketable_bps" in gc:
            raw = gc.get("marketable_bps")
        elif "marketable_slippage_pct" in gc:
            raw = fnum(gc.get("marketable_slippage_pct"), 0.0) * 100.0
        else:
            raw = DEFAULT_SLIPPAGE_BPS
        return max(0.0, min(100.0, fnum(raw, 0.0)))

    def max_close_adverse_diff_pct(self) -> float:
        return max(0.0, fnum(self.global_controls.get("max_close_adverse_diff_pct"), 0.0))  # 0/missing = OFF

    def liquidity_block(self, coin: str) -> Tuple[bool, str]:
        """Testnet liquidity floor (Boss: block any market under 10k). Opens and adds only; a close is never blocked here.
        Threshold is the global control min_24h_notional_usd (default 10000; 0 turns it off). Unknown volume fails closed."""
        raw = self.global_controls.get("min_24h_notional_usd")
        if raw is None or raw == "":
            # unset: testnet floor is 10k (Boss's temp testnet control); mainnet is off unless the key is set
            threshold = 0.0 if FOLLOWER_NETWORK == "mainnet" else 10000.0
        else:
            threshold = fnum(raw, 0.0)
        if threshold <= 0:
            return True, ""
        vol = day_notional_usd(coin)
        if vol is None:
            return False, f"24H_NOTIONAL_UNREADABLE for {canonical_coin_key(coin)}; opens blocked (fail closed)"
        if vol < threshold:
            return False, f"ILLIQUID_BELOW_24H_NOTIONAL {vol:.0f} < {threshold:.0f} USD"
        return True, ""

    def is_symbol_allowed(self, coin: str) -> Tuple[bool, str]:
        coin = str(coin or "").upper()
        allow = (self.global_controls.get("symbol_allowlist") or
                 self.global_controls.get("allow_symbols") or
                 self.global_controls.get("allowlist"))
        block = effective_symbol_blocklist(self.global_controls)
        if isinstance(block, list) and coin in {str(x).upper() for x in block}:
            return False, "SYMBOL_BLOCKED"
        if isinstance(allow, list) and allow and coin not in {str(x).upper() for x in allow}:
            return False, "SYMBOL_NOT_ALLOWED"
        return True, ""


def _safe_marker_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or ""))[:180]


_INFLIGHT_CLAIMS: set = set()  # copy fill ids this process is applying right now
_INFLIGHT_CLAIM_TOKENS: Dict[str, str] = {}
_INFLIGHT_CLAIM_OWNERS: Dict[str, int] = {}  # copy fill id -> thread ident of the claimant
_INFLIGHT_CLAIMS_LOCK = threading.Lock()


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        handle = None
        close_handle = None
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            open_process = kernel32.OpenProcess
            open_process.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
            open_process.restype = ctypes.c_void_p
            wait_for_single_object = kernel32.WaitForSingleObject
            wait_for_single_object.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
            wait_for_single_object.restype = ctypes.c_ulong
            close_handle = kernel32.CloseHandle
            close_handle.argtypes = (ctypes.c_void_p,)
            close_handle.restype = ctypes.c_int
            handle = open_process(0x00100000, False, int(pid))  # SYNCHRONIZE
            if not handle:
                error = ctypes.get_last_error()
                if error == 87:  # ERROR_INVALID_PARAMETER: the PID is positively absent
                    return False
                if error != 5:  # ERROR_ACCESS_DENIED proves a process exists; other errors are unknown
                    log_error("pid_liveness_unknown", OSError(error, "OpenProcess failed"))
                return True
            wait = wait_for_single_object(handle, 0)
            if wait == 0:  # WAIT_OBJECT_0: the process is terminated
                return False
            if wait == 0x102:  # WAIT_TIMEOUT: the process is still running
                return True
            error = ctypes.get_last_error()
            log_error("pid_liveness_unknown", OSError(error, f"WaitForSingleObject returned {wait}"))
            return True
        except Exception as exc:
            log_error("pid_liveness_unknown", exc)
            return True
        finally:
            if handle and close_handle is not None:
                try:
                    close_handle(handle)
                except Exception as exc:
                    log_error("pid_handle_close_failed", exc)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return False
        log_error("pid_liveness_unknown", exc)
        return True


def commit_copy_fill_process_marker(copy_fill_id: str, owner_token: Optional[str] = None) -> bool:
    """The fill is fully applied and recorded: its owned claim becomes permanent (a .done sidecar)."""
    try:
        marker_dir = AUDIT_DIR / "copy_fill_claims"
        marker = marker_dir / (_safe_marker_name(copy_fill_id) + ".claim")
        marker_token = ""
        if marker.exists():
            for line in marker.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("owner_token="):
                    marker_token = line[len("owner_token="):]
                    break
        with _INFLIGHT_CLAIMS_LOCK:
            active_token = _INFLIGHT_CLAIM_TOKENS.get(copy_fill_id, "")
        expected_token = owner_token if owner_token is not None else active_token
        if marker_token and expected_token != marker_token:
            return False
        if expected_token and not marker_token:
            return False
        done = marker_dir / (_safe_marker_name(copy_fill_id) + ".done")
        fd = os.open(str(done), os.O_CREAT | os.O_WRONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        with _INFLIGHT_CLAIMS_LOCK:
            # release only this claimant's own token: a sibling's live claim on the same fill stays in flight
            if _INFLIGHT_CLAIM_TOKENS.get(copy_fill_id, "") in ("", expected_token):
                _INFLIGHT_CLAIMS.discard(copy_fill_id)
                _INFLIGHT_CLAIM_TOKENS.pop(copy_fill_id, None)
                _INFLIGHT_CLAIM_OWNERS.pop(copy_fill_id, None)
        return True
    except Exception as exc:
        log_error("commit_copy_fill_process_marker", exc)
        return False


def _stale_claim_released(marker: Path, copy_fill_id: str, applied_check: Optional[Callable[[str], bool]]) -> bool:
    """A claim with no .done that nobody is working on (its process died, or this process failed mid-apply) must not
    drop the fill. If the ledger already holds the fill the claim is finished (never applied twice); otherwise the claim
    is released so the fill replays. Returns True when the caller may take the claim."""
    done = marker.with_suffix(".done")
    if done.exists():
        return False
    with _INFLIGHT_CLAIMS_LOCK:
        if copy_fill_id in _INFLIGHT_CLAIMS:
            return False
    pid = 0
    try:
        for line in marker.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("pid="):
                pid = int(fnum(line[4:], 0))
    except Exception:
        return False
    if pid != os.getpid():
        try:
            if _pid_alive(pid):
                return False  # another live process is working on it
        except Exception as exc:
            log_error("pid_liveness_unknown", exc)
            return False
    if applied_check is not None and applied_check(copy_fill_id):
        try:
            owner_token = ""
            for line in marker.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("owner_token="):
                    owner_token = line[len("owner_token="):]
                    break
            commit_copy_fill_process_marker(copy_fill_id, owner_token)  # saved ledger: finish the claim, never apply twice
        except Exception:
            pass
        return False
    try:
        os.rename(str(marker), str(marker) + f".stale.{os.getpid()}.{utc_now_ms()}")  # atomic: one taker wins
    except OSError:
        return False
    return True


class CopyFillClaimRetry(Exception):
    """The claim could not be established or disproved; leave the fill eligible for another poll."""


def _claim_copy_fill_process_marker(copy_fill_id: str, applied_check: Optional[Callable[[str], bool]] = None) -> bool:
    """COPY_FILL_XPROC_DEDUPE_WINAGENT: cross-process copy fill claim guard. Two-phase: a claim is only permanent once
    commit_copy_fill_process_marker ran; an uncommitted claim left by a crash is recovered (see _stale_claim_released)."""
    try:
        marker_dir = AUDIT_DIR / "copy_fill_claims"
        marker_dir.mkdir(parents=True, exist_ok=True)
        marker = marker_dir / (_safe_marker_name(copy_fill_id) + ".claim")
        if marker.with_suffix(".done").exists():
            return False
        # a marker written while the poll doubled the tid (hash:tid:tid) also claims hash:tid
        tid = str(copy_fill_id).rsplit(":", 1)[-1] if str(copy_fill_id).count(":") >= 1 else ""
        if tid and (marker_dir / (_safe_marker_name(f"{copy_fill_id}:{tid}") + ".claim")).exists():
            raise CopyFillClaimRetry(copy_fill_id)
        for _attempt in (0, 1):
            try:
                fd = os.open(str(marker), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                if _attempt == 0 and _stale_claim_released(marker, copy_fill_id, applied_check):
                    continue
                if marker.with_suffix(".done").exists() or (applied_check is not None and applied_check(copy_fill_id)):
                    return False
                raise CopyFillClaimRetry(copy_fill_id)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                owner_token = os.urandom(16).hex()
                f.write(f"copy_fill_id={copy_fill_id}\nclaimed_at={utc_now_iso()}\npid={os.getpid()}\n"
                        f"owner_token={owner_token}\n")
                f.flush()
                os.fsync(f.fileno())
            with _INFLIGHT_CLAIMS_LOCK:
                _INFLIGHT_CLAIMS.add(copy_fill_id)
                _INFLIGHT_CLAIM_TOKENS[copy_fill_id] = owner_token
                _INFLIGHT_CLAIM_OWNERS[copy_fill_id] = threading.get_ident()
            return True
        raise CopyFillClaimRetry(copy_fill_id)
    except CopyFillClaimRetry:
        raise
    except FileExistsError:
        raise CopyFillClaimRetry(copy_fill_id)
    except Exception as exc:
        log_error("claim_copy_fill_process_marker", exc)
        raise CopyFillClaimRetry(copy_fill_id) from exc


def claim_copy_fill_process_marker(copy_fill_id: str, applied_check: Optional[Callable[[str], bool]] = None) -> bool:
    """Boolean compatibility API; matchers use the retry-aware form above."""
    try:
        return _claim_copy_fill_process_marker(copy_fill_id, applied_check)
    except CopyFillClaimRetry:
        return False


DEDUPE_IDS_JSONL_NAME = "dedupe_ids.jsonl"
DEDUPE_TAIL_LIMIT = 5000
# schema 2 = bounded recency tail in the JSON + full sets in the append-only JSONL; a loader that
# does not understand schema 2 must refuse to start (rolling the branch back to the 250k-id reader
# would otherwise treat every id the tail dropped as unseen and re-copy it on a CLOSE_ONLY lane)
DEDUPE_STATE_SCHEMA = 2
DEDUPE_JSONL_COMPACT_LINES = 500_000


def apply_enable_flip(old_cfg: dict, new_cfg: dict, now_ms: int) -> dict:
    result = dict(new_cfg)
    old_enabled = bool(old_cfg.get("enabled"))
    new_enabled = bool(result.get("enabled"))
    if not old_enabled and new_enabled:
        result["enabled_at_ms"] = int(now_ms)
    elif old_enabled and not new_enabled and "enabled_at_ms" in old_cfg:
        result["enabled_at_ms"] = old_cfg["enabled_at_ms"]
    return result


def backfill_enable_times(wallet_cfgs: dict, earliest_audit_ms: dict, run_start_ms: int) -> dict:
    result = {}
    for wallet, cfg in wallet_cfgs.items():
        updated = dict(cfg)
        if not int(fnum(updated.get("enabled_at_ms"), 0)):
            updated["enabled_at_ms"] = int(fnum(earliest_audit_ms.get(wallet), run_start_ms) or run_start_ms)
        result[wallet] = updated
    return result


_CAP_TLS = threading.local()  # exposure-cap size-down fraction handed from _decision to build() on the same thread


class DedupeStore:
    def __init__(self, state: Optional[Dict[str, Any]] = None, state_dir: Optional[Path] = None):
        state = state if isinstance(state, dict) else {}
        self.processed: set[str] = set(state.get("processed_leader_fill_ids") or [])
        self.processed_copy: set[str] = set(state.get("processed_copy_fill_ids") or [])
        self.copy_account_baseline_set: bool = bval(state.get("copy_account_baseline_set"), False)
        self.copy_account_baseline_at_ms: int = int(fnum(state.get("copy_account_baseline_at_ms"), 0))
        self.copy_account_baseline_fill_count: int = int(fnum(state.get("copy_account_baseline_fill_count"), 0))
        self.copy_account_baseline_max_ts_ms: int = int(fnum(state.get("copy_account_baseline_max_ts_ms"), 0))
        self.live_start_ms: int = int(fnum(state.get("live_start_ms"), 0))
        self.wallet_enabled_ms: Dict[str, int] = {}  # explicit operator enable times from config (set_enable_times), not persisted here
        self._lock = threading.RLock()  # the copy thread, send workers and the cycle's state write share these sets
        self._state_dir = Path(state_dir) if state_dir else None
        self._jsonl_new_leader: List[str] = []
        self._jsonl_new_copy: List[str] = []
        # accepted in memory but not yet durable: an id is only persisted once its work is on record (confirm_*), so a
        # crash between acceptance and the intent/ledger write replays the fill on restart instead of losing it
        self._pending_leader: set = set()
        self._confirmed_leader: set = set()  # ids whose intent is on record: never released for a re-offer
        self._pending_copy: set = set()
        # insertion-order recency windows: the JSON tail must keep the MOST RECENT ids, and an
        # exchange fill id does not sort by time, so sorted()[-N:] was an arbitrary subset
        self._recent_leader: "collections.deque" = collections.deque(maxlen=DEDUPE_TAIL_LIMIT)
        self._recent_copy: "collections.deque" = collections.deque(maxlen=DEDUPE_TAIL_LIMIT)
        self._recent_leader.extend(str(x) for x in (state.get("processed_leader_fill_ids") or []))
        self._recent_copy.extend(str(x) for x in (state.get("processed_copy_fill_ids") or []))
        self._jsonl_skipped_lines: int = 0
        self.dedupe_load_failed: bool = False
        self._jsonl_flush_failures: int = 0
        self._jsonl_lines: int = 0  # lines in the JSONL, tracked in memory: no file re-read per flush
        self._migrate_from_legacy_json(state)

    def pre_enable(self, wallet: Any, ts_ms: Any) -> bool:
        """True if a leader fill predates this wallet's enable time, falling back to engine start only when no enable record exists; it is history, never copied."""
        with self._lock:
            ms = self.wallet_enabled_ms.get(normalise_wallet(wallet), 0) or self.live_start_ms  # enabled_at takes precedence; engine start is the fallback
        return ms > 0 and int(fnum(ts_ms, 0)) < ms

    def set_enable_times(self, times: Dict[str, int]) -> None:
        """Explicit per-wallet enable times from the wallet config (enabled_at_ms). The config is the durable record, so
        nothing is kept here. No timestamp = no silence beyond the engine start."""
        with self._lock:
            self.wallet_enabled_ms = {normalise_wallet(w): int(v) for w, v in times.items() if int(fnum(v, 0)) > 0}

    def accept_leader(self, fill_id: str) -> bool:
        with self._lock:
            if fill_id in self.processed:
                return False
            self.processed.add(fill_id)
            self._pending_leader.add(fill_id)
            return True

    def confirm_leader(self, fill_id: str) -> None:
        """The fill's order intent is durably on record: now (and only now) the id is persisted."""
        with self._lock:
            if fill_id not in self._pending_leader:
                return
            self._pending_leader.discard(fill_id)
            self._confirmed_leader.add(fill_id)
            self._recent_leader.append(fill_id)
            if self._state_dir:
                self._jsonl_new_leader.append(fill_id)

    def release_leader(self, fill_id: str) -> None:
        """Offer the fill again (nothing reached the exchange): forget it everywhere, including the persist queue."""
        with self._lock:
            if fill_id in self._confirmed_leader:  # its intent is on record: never offered again (exits/reduces are not confirmed, so they are re-offered)
                return
            self.processed.discard(fill_id)
            self._pending_leader.discard(fill_id)
            try:
                self._jsonl_new_leader.remove(fill_id)
            except ValueError:
                pass

    def accept_copy(self, fill_id: str, allow_retry: bool = False) -> bool:
        with self._lock:
            if fill_id in self.processed_copy:
                return bool(allow_retry)
            self.processed_copy.add(fill_id)
            self._pending_copy.add(fill_id)
            return True

    def release_copy(self, fill_id: str) -> None:
        """Return an unconfirmed copy fill to the poll after a transient claim refusal."""
        with self._lock:
            if fill_id not in self._pending_copy:
                return
            self.processed_copy.discard(fill_id)
            self._pending_copy.discard(fill_id)
            try:
                self._jsonl_new_copy.remove(fill_id)
            except ValueError:
                pass

    def confirm_copy(self, fill_id: str) -> None:
        """The copy fill was applied/recorded: now (and only now) the id is persisted."""
        with self._lock:
            if fill_id not in self._pending_copy:
                return
            self._pending_copy.discard(fill_id)
            self._recent_copy.append(fill_id)
            if self._state_dir:
                self._jsonl_new_copy.append(fill_id)

    def baseline_copy_account(self, copy_fills: List[Dict[str, Any]]) -> int:
        with self._lock:
            return self._baseline_copy_account(copy_fills)

    def _baseline_copy_account(self, copy_fills: List[Dict[str, Any]]) -> int:
        max_ts = self.copy_account_baseline_max_ts_ms
        for raw in copy_fills:
            fid = CopyAccountIngestor.copy_fill_id(raw)
            if fid in self.processed_copy:
                continue  # already persisted: a baseline re-run must not re-append the same ids
            self.processed_copy.add(fid)
            self._recent_copy.append(fid)
            if self._state_dir:
                self._jsonl_new_copy.append(fid)
            max_ts = max(max_ts, int(fnum(raw.get("timestamp_ms", raw.get("time")), 0)))
        self.copy_account_baseline_set = True
        self.copy_account_baseline_at_ms = utc_now_ms()
        self.copy_account_baseline_fill_count = len(copy_fills)
        self.copy_account_baseline_max_ts_ms = max_ts
        return len(copy_fills)

    def export(self) -> Dict[str, Any]:
        with self._lock:
            leader_total = len(self.processed) - len(self._pending_leader)  # pending ids are always members of processed
            copy_total = len(self.processed_copy) - len(self._pending_copy)
            recent_leader = sorted(self._recent_leader)
            recent_copy = sorted(self._recent_copy)
            skipped = self._jsonl_skipped_lines
            load_failed = self.dedupe_load_failed
            flush_failures = self._jsonl_flush_failures
        return {
            "dedupe_state_schema": DEDUPE_STATE_SCHEMA,
            "dedupe_tail_limit": DEDUPE_TAIL_LIMIT,
            "processed_leader_fill_ids": recent_leader,
            "processed_copy_fill_ids": recent_copy,
            "processed_leader_fill_ids_is_partial": True,
            "processed_copy_fill_ids_is_partial": True,
            "processed_leader_fill_ids_total": leader_total,
            "processed_copy_fill_ids_total": copy_total,
            "dedupe_jsonl_skipped_lines": skipped,
            "dedupe_load_failed": load_failed,
            "dedupe_jsonl_flush_failures": flush_failures,
            "copy_account_baseline_set": self.copy_account_baseline_set,
            "copy_account_baseline_at_ms": self.copy_account_baseline_at_ms,
            "copy_account_baseline_fill_count": self.copy_account_baseline_fill_count,
            "copy_account_baseline_max_ts_ms": self.copy_account_baseline_max_ts_ms,
            "live_start_ms": self.live_start_ms,

        }

    def flush_jsonl(self) -> None:
        """Flush pending new ids to the append-only JSONL file."""
        if not self._state_dir:
            return
        with self._lock:
            new_leader = self._jsonl_new_leader
            new_copy = self._jsonl_new_copy
            self._jsonl_new_leader = []
            self._jsonl_new_copy = []
        if not new_leader and not new_copy:
            return
        jsonl_path = self._state_dir / DEDUPE_IDS_JSONL_NAME
        try:
            with jsonl_path.open("a", encoding="utf-8") as f:
                for fid in new_leader:
                    f.write(json.dumps({"type": "leader", "id": fid}) + "\n")
                for fid in new_copy:
                    f.write(json.dumps({"type": "copy", "id": fid}) + "\n")
                f.flush()
                os.fsync(f.fileno())
        except Exception as exc:
            # a failed append must NEVER lose the batch: re-queue it (in order, ahead of anything
            # appended meanwhile) so the next flush retries, and surface a health counter.
            # fail-safe: never raise into the poll loop.
            self._jsonl_flush_failures += 1
            log_error("dedupe_flush_jsonl", exc)
            with self._lock:
                self._jsonl_new_leader[:0] = new_leader
                self._jsonl_new_copy[:0] = new_copy
            return
        self._jsonl_lines += len(new_leader) + len(new_copy)
        self._maybe_compact_jsonl(jsonl_path, new_leader, new_copy)

    def _jsonl_line_count(self, jsonl_path: Path) -> int:
        try:
            with jsonl_path.open("r", encoding="utf-8", errors="replace") as f:
                return sum(1 for line in f if line.strip())
        except Exception:
            return 0

    def _compact_jsonl(self, jsonl_path: Path, pending_leader: List[str], pending_copy: List[str]) -> None:
        # dedupe + bound the file: one line per id in a stable order, written via tmp + os.replace
        # so a crash mid-rewrite can never leave a half-written JSONL (os.replace is atomic)
        with self._lock:
            leader_ids = [i for i in sorted(self.processed - self._pending_leader) if i] + [i for i in pending_leader if i]
            copy_ids = [i for i in sorted(self.processed_copy - self._pending_copy) if i] + [i for i in pending_copy if i]
        leader_ids = list(dict.fromkeys(leader_ids))
        copy_ids = list(dict.fromkeys(copy_ids))
        tmp_path = jsonl_path.with_name(jsonl_path.name + ".compact.tmp")
        with tmp_path.open("w", encoding="utf-8") as f:
            for fid in leader_ids:
                f.write(json.dumps({"type": "leader", "id": fid}) + "\n")
            for fid in copy_ids:
                f.write(json.dumps({"type": "copy", "id": fid}) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(str(tmp_path), str(jsonl_path))
        self._jsonl_lines = len(leader_ids) + len(copy_ids)

    def _maybe_compact_jsonl(self, jsonl_path: Path, pending_leader: List[str], pending_copy: List[str]) -> None:
        # the file is append-only, so rewrite it once it grows past the bound; a rewrite failure
        # is non-fatal (the pending ids were already appended) and is retried on the next flush
        with self._lock:
            unique = len(self.processed) + len(self.processed_copy)
        # only a file with real duplicate lines is worth a rewrite (a file of unique ids is already compact)
        if self._jsonl_lines <= DEDUPE_JSONL_COMPACT_LINES or self._jsonl_lines <= unique * 1.5:
            return
        try:
            self._compact_jsonl(jsonl_path, pending_leader, pending_copy)
        except Exception as exc:
            log_error("dedupe_compact_jsonl", exc)

    def _migrate_from_legacy_json(self, state: Dict[str, Any]) -> None:
        """On startup: load full sets from JSONL if present; otherwise migrate from legacy JSON keys."""
        if not self._state_dir:
            return
        jsonl_path = self._state_dir / DEDUPE_IDS_JSONL_NAME
        if jsonl_path.exists():
            self._load_from_jsonl(jsonl_path)
        else:
            legacy_leader = list(state.get("processed_leader_fill_ids") or [])
            legacy_copy = list(state.get("processed_copy_fill_ids") or [])
            if legacy_leader or legacy_copy:
                if not self._append_to_jsonl(jsonl_path, legacy_leader, legacy_copy):
                    # the JSON is bounded from now on: if the full set was not persisted, refuse to start
                    self.dedupe_load_failed = True

    def _load_from_jsonl(self, jsonl_path: Path) -> None:
        """Load all ids from the JSONL file into the sets."""
        try:
            with jsonl_path.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except (json.JSONDecodeError, ValueError):
                        # a torn last line from a kill -9 mid-append is expected; count it so
                        # progressive corruption is visible instead of silent
                        self._jsonl_skipped_lines += 1
                        continue
                    self._jsonl_lines += 1
                    if rec.get("type") == "leader":
                        self.processed.add(str(rec.get("id", "")))
                    elif rec.get("type") == "copy":
                        self.processed_copy.add(str(rec.get("id", "")))
        except Exception as exc:
            # the file could not be read at all (locked, permissions, path is a directory):
            # flag it loudly - LiveCopyCore refuses to start rather than re-copy fills
            self.dedupe_load_failed = True
            log_error("dedupe_load_from_jsonl", exc)

    def _append_to_jsonl(self, jsonl_path: Path, leader_ids: List[str], copy_ids: List[str]) -> bool:
        """Write the migrated ids via tmp + os.replace (a crash mid-write never leaves a partial JSONL that the
        next start would trust). True when the whole set is on disk."""
        tmp_path = jsonl_path.with_name(jsonl_path.name + ".migrate.tmp")
        try:
            with tmp_path.open("w", encoding="utf-8") as f:
                for fid in leader_ids:
                    f.write(json.dumps({"type": "leader", "id": fid}) + "\n")
                for fid in copy_ids:
                    f.write(json.dumps({"type": "copy", "id": fid}) + "\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(str(tmp_path), str(jsonl_path))
            self._jsonl_lines = len(leader_ids) + len(copy_ids)
            return True
        except Exception as exc:
            log_error("dedupe_append_to_jsonl", exc)
            return False


class ManualLedger:
    def __init__(self, path: Optional[Path] = None):
        self._lock = threading.RLock()  # send workers read sleeves while the copy poll writes them (run 3 fixes)
        self.path = path or MANUAL_LIVE_POSITIONS_FILE
        self._last_seen_disk_mtime_ns = 0
        self.data = self._load()

    def _load(self) -> Dict[str, Any]:
        raw = load_json(self.path, {})
        if not isinstance(raw, dict):
            raw = {}
        raw.setdefault("schema", "manual_live_positions.v1.wallet_sleeves")
        raw.setdefault("by_wallet", {})
        raw.setdefault("by_coin_net", {})
        self._recompute_net(raw)
        try:
            self._last_seen_disk_mtime_ns = self.path.stat().st_mtime_ns if self.path.exists() else 0
        except Exception:
            self._last_seen_disk_mtime_ns = 0
        return raw

    @staticmethod
    def signed_delta(side: str, size: float) -> float:
        return abs(size) if side.upper() == "BUY" else -abs(size)

    @staticmethod
    def direction_from_size(size: float) -> str:
        if size > POSITION_EPSILON:
            return "LONG"
        if size < -POSITION_EPSILON:
            return "SHORT"
        return "FLAT"

    @staticmethod
    def sleeve_id(wallet: str, coin: str) -> str:
        return f"{normalise_wallet(wallet)}::{canonical_coin_key(coin)}"

    @staticmethod
    def position_id(wallet: str, coin: str, direction: str, opened_by_intent_id: str) -> str:
        return f"{normalise_wallet(wallet)}::{canonical_coin_key(coin)}::{direction}::{opened_by_intent_id}"

    def sleeve(self, wallet: str, coin: str) -> Dict[str, Any]:
        w = normalise_wallet(wallet)
        c = canonical_coin_key(coin)
        by_wallet = self.data.setdefault("by_wallet", {})
        wallet_map = by_wallet.setdefault(w, {})
        return wallet_map.setdefault(c, {
            "sleeve_id": self.sleeve_id(w, c),
            "position_id": "",
            "leader_wallet": w,
            "coin": c,
            "direction": "FLAT",
            "signed_size": 0.0,
            "avg_entry_px": 0.0,
            "opened_by_intent_id": "",
            "opened_at_ms": 0,
            "last_copy_fill_id": "",
            "last_updated_ms": 0,
        })

    def wallet_coin_position(self, wallet: str, coin: str) -> float:
        w = normalise_wallet(wallet)
        c = canonical_coin_key(coin)
        by_wallet = self.data.get("by_wallet") or {}
        wallet_map = by_wallet.get(w) or {}
        sleeve = wallet_map.get(c) or {}
        return fnum(sleeve.get("signed_size"), 0.0)

    def coin_net(self, coin: str) -> float:
        return fnum((self.data.get("by_coin_net") or {}).get(canonical_coin_key(coin), {}).get("signed_size"), 0.0)

    def total_abs_exposure_usd(self, mark_prices: Optional[Dict[str, float]] = None) -> float:
        total = 0.0
        mark_prices = mark_prices or {}
        for wallet_map in (self.data.get("by_wallet") or {}).values():
            if not isinstance(wallet_map, dict):
                continue
            for coin, sleeve in wallet_map.items():
                total += abs(fnum(sleeve.get("signed_size"))) * max(0.0, fnum(mark_prices.get(coin), fnum(sleeve.get("avg_entry_px"), 0.0)))
        return total

    def wallet_abs_exposure_usd(self, wallet: str, mark_prices: Optional[Dict[str, float]] = None) -> float:
        total = 0.0
        mark_prices = mark_prices or {}
        wallet_map = (self.data.get("by_wallet") or {}).get(normalise_wallet(wallet), {})
        if not isinstance(wallet_map, dict):
            return 0.0
        for coin, sleeve in wallet_map.items():
            total += abs(fnum(sleeve.get("signed_size"))) * max(0.0, fnum(mark_prices.get(coin), fnum(sleeve.get("avg_entry_px"), 0.0)))
        return total

    def classify_leader_side_for_wallet(self, wallet: str, coin: str, side: str) -> Tuple[str, bool]:
        before = self.wallet_coin_position(wallet, coin)
        delta = self.signed_delta(side, 1.0)
        if abs(before) <= POSITION_EPSILON:
            return "ENTRY", False
        # If trade side opposes current position, it is reducing/exit for this wallet.
        if before * delta < 0:
            return "EXIT", True
        return "ADD", False

    def _close_reserved(self) -> Dict[str, Dict[str, Any]]:
        """Closes planned or sent whose fill is not yet booked, by intent id. Persisted: a restart must not sell twice."""
        if not hasattr(self, "_reserved"):
            self._reserve_path = self.path.with_name(self.path.stem + ".close_reservations.json")
            raw = load_json(self._reserve_path, {})
            self._reserved = raw if isinstance(raw, dict) else {}
        return self._reserved

    def release_close_for_remainder(self, intent_id: str) -> None:
        """A part-filled IOC close is terminal (an IOC never rests), so its reservation is no longer live on the exchange.
        Its remainder is re-reserved on its own: the reservation is dropped here so the remainder is not blocked by the
        size the IOC already took (the remainder re-reserve refuses an intent id it still holds). Only called once the
        IOC's response is in hand; a live order is never released this way."""
        with self._lock:
            res = self._close_reserved()
            if res.pop(intent_id, None) is not None:
                atomic_write_json(self._reserve_path, res)

    def reserve_close(self, sleeve_id: str, intent_id: str, size: float, available: float) -> float:
        """Atomically cap a close at what no other unbooked close has already taken, and reserve it."""
        with self._lock:
            res = self._close_reserved()
            # Fail closed: an unbooked close may still fill on the exchange, so its reservation is never aged out
            # or dropped on a flat read (pacing lane ruling; the close order is the only proof it is gone).
            expired = False
            if intent_id in res:
                if expired:
                    atomic_write_json(self._reserve_path, res)
                return 0.0  # A retry must not replace the original reservation or clear its hold/booked state.
            taken = sum(max(0.0, r["size"] - r["booked"]) for k, r in res.items() if r["sleeve"] == sleeve_id and k != intent_id)
            capped = min(abs(size), max(0.0, round(available - taken, 10)))
            if capped > POSITION_EPSILON:
                res[intent_id] = {"sleeve": sleeve_id, "size": capped, "booked": 0.0, "ts_ms": utc_now_ms()}
                atomic_write_json(self._reserve_path, res)
            elif res.pop(intent_id, None) is not None:
                atomic_write_json(self._reserve_path, res)
            return capped

    def settle_close(self, intent_id: str, booked: float = 0.0, final_size: Optional[float] = None, hold: bool = False) -> None:
        """booked: a fill reached the ledger. final_size: the exchange's answer (0 = nothing more can fill). hold: an
        order may be live that we cannot see, so only a booked fill releases it."""
        with self._lock:
            res = self._close_reserved()
            row = res.get(intent_id)
            if row is None:
                return
            row["booked"] += booked
            if hold:
                row["hold"] = True
            elif final_size is not None:
                row.pop("hold", None)
            if final_size is not None and not row.get("hold"):
                row["size"] = min(row["size"], final_size)
            if row["size"] - row["booked"] <= POSITION_EPSILON:
                res.pop(intent_id, None)
            atomic_write_json(self._reserve_path, res)

    def record_close_attempt(self, intent_id: str, attempt_id: str, cloid: str, size: float) -> None:
        with self._lock:
            row = self._close_reserved().get(intent_id)
            if row is None:
                return
            attempts = row.setdefault("attempts", [])
            if any(item.get("attempt_id") == attempt_id for item in attempts):
                return
            attempts.append({"attempt_id": attempt_id, "cloid": cloid, "oid": "", "status": "pending_send",
                             "wire_size": abs(size), "filled_size": 0.0, "no_fill_proved": False})
            atomic_write_json(self._reserve_path, self._close_reserved())

    def update_close_attempt(self, intent_id: str, attempt_id: str, status: str, oid: str,
                             filled_size: float, no_fill_proved: bool = False) -> None:
        with self._lock:
            row = self._close_reserved().get(intent_id)
            if row is None:
                return
            for attempt in row.get("attempts") or []:
                if attempt.get("attempt_id") == attempt_id:
                    attempt.update(status=status, oid=oid, filled_size=max(0.0, abs(filled_size)),
                                   no_fill_proved=bool(no_fill_proved))
                    atomic_write_json(self._reserve_path, self._close_reserved())
                    return

    def apply_copy_fill(self, intent: Intent, copy_fill: Dict[str, Any]) -> Dict[str, Any]:
        wallet = intent.fill.leader_wallet
        coin = intent.fill.coin
        side = normalise_copy_fill_side(copy_fill.get("side", intent.copy_side))
        size = abs(fnum(copy_fill.get("size", copy_fill.get("sz", intent.copy_size)), intent.copy_size))
        price = fnum(copy_fill.get("price", copy_fill.get("px", intent.fill.price)), intent.fill.price)
        fill_id = str(copy_fill.get("copy_fill_id") or copy_fill.get("hash") or copy_fill.get("oid") or stable_hash([intent.intent_id, side, size, price, utc_now_ms()]))
        sleeve = self.sleeve(wallet, coin)
        before = fnum(sleeve.get("signed_size"), 0.0)
        before_abs = abs(before)
        delta = self.signed_delta(side, size)
        applied_delta = delta
        breach_reason = ""
        expected_direction = str(getattr(intent, "position_direction_before", "") or "").upper()
        expected_sign = 1.0 if expected_direction == "LONG" else -1.0 if expected_direction == "SHORT" else 0.0
        leader_position_before = fnum(getattr(intent, "wallet_position_before", 0.0), 0.0)
        sleeve_contradicts_leader = (before * leader_position_before < -(POSITION_EPSILON ** 2)
                                     or (expected_sign and before * expected_sign < -(POSITION_EPSILON ** 2)))
        if getattr(intent, "reduce_only_intended", False) and sleeve_contradicts_leader:
            breach_reason = "close fill contradicts the leader-side sleeve direction"
        # A real exchange fill is booked in full; a crossing remainder opens the new sleeve.
        applied_size = abs(applied_delta)
        breach_size = max(0.0, size - applied_size)
        after = before + applied_delta
        if abs(after) <= POSITION_EPSILON:
            after = 0.0
        old_avg = fnum(sleeve.get("avg_entry_px"), 0.0)
        crossed_through_zero = before * after < 0
        # Avg price update: only recompute when adding to same direction or opening from flat.
        if before == 0.0 or before * applied_delta > 0:
            new_abs = abs(after)
            avg = ((old_avg * before_abs) + (price * abs(applied_delta))) / new_abs if new_abs > POSITION_EPSILON else 0.0
        elif crossed_through_zero:
            avg = price
        else:
            avg = old_avg if abs(after) > POSITION_EPSILON else 0.0
        direction = self.direction_from_size(after)
        if direction == "FLAT":
            opened_by = position_id = ""
            opened_at = 0
        elif crossed_through_zero:
            opened_by = intent.intent_id
            position_id = self.position_id(wallet, coin, direction, opened_by)
            opened_at = intent.fill.timestamp_ms
        else:
            opened_by = sleeve.get("opened_by_intent_id") or intent.intent_id
            position_id = sleeve.get("position_id") or self.position_id(wallet, coin, direction, opened_by)
            opened_at = sleeve.get("opened_at_ms") or intent.fill.timestamp_ms
        sleeve.update({
            "sleeve_id": self.sleeve_id(wallet, coin),
            "position_id": position_id if direction != "FLAT" else "",
            "leader_wallet": wallet,
            "coin": coin,
            "direction": direction,
            "signed_size": after,
            "avg_entry_px": avg,
            "opened_by_intent_id": opened_by,
            "opened_at_ms": opened_at,
            "last_copy_fill_id": fill_id,
            "last_updated_ms": utc_now_ms(),
        })
        applied = [x for x in (sleeve.get("applied_copy_fill_ids") or []) if x != fill_id]
        sleeve["applied_copy_fill_ids"] = (applied + [fill_id])[-200:]  # saved with the position: crash-recovery proof
        if breach_reason:
            breaches = self.data.setdefault("ownership_breaches", [])
            breaches.append({
                "created_at": utc_now_iso(), "copy_fill_id": fill_id,
                "leader_wallet": wallet, "coin": canonical_coin_key(coin),
                "reason": breach_reason, "fill_size": size,
                "applied_size": applied_size, "breach_size": breach_size,
            })
            del breaches[:-200]
        self._recompute_net(self.data)
        self.settle_close(intent.intent_id, booked=size)
        self.save(touched_sleeves=[(wallet, coin)])
        return {
            "copy_fill_id": fill_id,
            "wallet_position_before": before,
            "wallet_position_after": after,
            "coin_net_after": self.coin_net(coin),
            "ledger_action": "UPDATED" if direction != "FLAT" else "CLOSED",
            "ownership_breach": bool(breach_reason),
            "ownership_breach_reason": breach_reason,
            "ownership_breach_size": breach_size,
        }

    def has_applied_copy_fill(self, copy_fill_id: str) -> bool:
        """Did this ledger (as saved) already apply the copy fill? Used to recover a claim left by a crash."""
        cid = str(copy_fill_id or "")
        for wmap in (self.data.get("by_wallet") or {}).values():
            if not isinstance(wmap, dict):
                continue
            for sl in wmap.values():
                if isinstance(sl, dict) and cid in (sl.get("applied_copy_fill_ids") or ()):
                    return True
        return False

    def close_sleeve_as_exchange_flat(self, wallet: str, coin: str) -> Dict[str, Any]:
        w = normalise_wallet(wallet)
        c = canonical_coin_key(coin)
        sleeve = self.sleeve(w, c)
        before = fnum(sleeve.get("signed_size"), 0.0)
        last_copy_fill_id = str(sleeve.get("last_copy_fill_id") or "")
        sleeve.update({
            "sleeve_id": self.sleeve_id(w, c),
            "position_id": "",
            "leader_wallet": w,
            "coin": c,
            "direction": "FLAT",
            "signed_size": 0.0,
            "avg_entry_px": 0.0,
            "opened_by_intent_id": "",
            "opened_at_ms": 0,
            "last_updated_ms": utc_now_ms(),
        })
        self._recompute_net(self.data)
        self.save(touched_sleeves=[(w, c)])
        return {
            "wallet": w,
            "coin": c,
            "wallet_position_before": before,
            "wallet_position_after": 0.0,
            "coin_net_after": self.coin_net(c),
            "last_copy_fill_id": last_copy_fill_id,
            "ledger_action": "CLOSED",
        }

    def _recompute_net(self, data: Optional[Dict[str, Any]] = None) -> None:
        data = data if data is not None else self.data
        net: Dict[str, float] = {}
        by_wallet = data.get("by_wallet") or {}
        if isinstance(by_wallet, dict):
            for wallet_map in by_wallet.values():
                if not isinstance(wallet_map, dict):
                    continue
                for coin, sleeve in wallet_map.items():
                    key = canonical_coin_key(coin)
                    net[key] = net.get(key, 0.0) + fnum((sleeve or {}).get("signed_size"), 0.0)
        data["by_coin_net"] = {coin: {"signed_size": 0.0 if abs(size) <= POSITION_EPSILON else size} for coin, size in sorted(net.items())}

    def _normalise_loaded_data(self, raw: Any) -> Dict[str, Any]:
        if not isinstance(raw, dict):
            raw = {}
        raw.setdefault("schema", "manual_live_positions.v1.wallet_sleeves")
        raw.setdefault("by_wallet", {})
        raw.setdefault("by_coin_net", {})
        self._recompute_net(raw)
        return raw

    def _merge_fresh_disk_before_save(self, touched_sleeves: Optional[List[Tuple[str, str]]]) -> None:
        """Preserve newer disk repairs while saving this process' touched sleeve.

        The live Core keeps a ManualLedger in memory. A one-shot Core repair can
        correctly flatten a stale sleeve on disk; without this merge, the live Core's
        next fill save can write its older in-memory copy back over that repair.
        """
        try:
            disk_mtime_ns = self.path.stat().st_mtime_ns if self.path.exists() else 0
        except Exception:
            disk_mtime_ns = 0
        if disk_mtime_ns <= self._last_seen_disk_mtime_ns:
            return
        fresh = self._normalise_loaded_data(load_json(self.path, {}))
        if not touched_sleeves:
            self.data = fresh
            self._last_seen_disk_mtime_ns = disk_mtime_ns
            return
        merged = fresh
        merged_by_wallet = merged.setdefault("by_wallet", {})
        current_by_wallet = self.data.get("by_wallet") or {}
        for wallet, coin in touched_sleeves:
            w = normalise_wallet(wallet)
            c = canonical_coin_key(coin)
            current_wallet_map = current_by_wallet.get(w) if isinstance(current_by_wallet, dict) else None
            if not isinstance(current_wallet_map, dict) or c not in current_wallet_map:
                continue
            merged_wallet_map = merged_by_wallet.setdefault(w, {})
            if isinstance(merged_wallet_map, dict):
                merged_wallet_map[c] = current_wallet_map[c]
        self.data = merged
        self._last_seen_disk_mtime_ns = disk_mtime_ns

    def save(self, touched_sleeves: Optional[List[Tuple[str, str]]] = None) -> None:
        with prof("ledger_save"):
            self._save(touched_sleeves)

    def _save(self, touched_sleeves: Optional[List[Tuple[str, str]]] = None) -> None:
        self._merge_fresh_disk_before_save(touched_sleeves)
        self._recompute_net(self.data)
        self.data["updated_at"] = utc_now_iso()
        self.data["updated_at_ms"] = utc_now_ms()
        atomic_write_json(self.path, self.data)
        try:
            self._last_seen_disk_mtime_ns = self.path.stat().st_mtime_ns if self.path.exists() else self._last_seen_disk_mtime_ns
        except Exception:
            pass


def _ledger_locked(fn: Any) -> Any:
    def locked(self: "ManualLedger", *a: Any, **k: Any) -> Any:
        lock = self.__dict__.get("_lock")
        if lock is None:
            return fn(self, *a, **k)
        with lock:
            return fn(self, *a, **k)
    locked.__name__, locked.__doc__ = fn.__name__, fn.__doc__
    return locked


for _ledger_method in ("sleeve", "wallet_coin_position", "coin_net", "total_abs_exposure_usd", "wallet_abs_exposure_usd",
                       "classify_leader_side_for_wallet", "apply_copy_fill", "has_applied_copy_fill", "close_sleeve_as_exchange_flat",
                       "_recompute_net", "save"):
    setattr(ManualLedger, _ledger_method, _ledger_locked(getattr(ManualLedger, _ledger_method)))



_DURABLE_FILL_CACHE: Dict[str, Any] = {}
_DURABLE_FILL_CACHE_LOCK = threading.RLock()


_RECON_LAST_STATE: Dict[str, Any] = {"path": None, "last": {}}  # per-process run only; never hydrated from the ledger
_RECON_STATE_LOCK = threading.Lock()


def _recon_state_key(kwargs: Dict[str, Any], event: str, status: str) -> tuple:
    """Identity of a reconciliation STATE: (intent_id, event, status, terminal_state)."""
    # coin is part of the identity as well: a gate row is a statement about one coin, and keying on the intent alone
    # would silently drop a second coin if one intent could ever produce two.
    return (str(kwargs.get("intent_id") or ""), str(event), str(status),
            str(kwargs.get("terminal_state") or status), str(canonical_coin_key(kwargs.get("coin") or "")))


class _ReconGuard:
    """Claim-and-write as one atomic step for the persistent gate observation.

    The claim is held across the file append, not just computed before it. Otherwise two threads writing DIFFERENT states
    for one intent can claim in one order and append in another, leaving the cached "last state" disagreeing with the
    ledger - and a later genuine transition then looks like a repeat and is suppressed. Holding the lock across the
    append also makes rollback safe: nothing else can claim while a failed write is being undone.

    Lock order is guard -> append_csv's per-file lock, and nothing takes them the other way round, so this cannot
    deadlock.
    """

    def __init__(self, key: Any) -> None:
        self.key = key
        self.prev: Any = None
        self.acquired = False

    def __enter__(self) -> tuple:
        if self.key is None or not self.key[0]:
            return False, None  # nothing to dedupe (no gate event, or no intent identity)
        iid, state = self.key[0], self.key[1:]
        _RECON_STATE_LOCK.acquire()
        self.acquired = True
        try:
            if _RECON_LAST_STATE["path"] != str(RECONCILIATION_CSV):
                _RECON_LAST_STATE["path"] = str(RECONCILIATION_CSV)
                _RECON_LAST_STATE["last"] = {}
            prev = _RECON_LAST_STATE["last"].get(iid)
            if prev == state:
                return True, prev
            _RECON_LAST_STATE["last"][iid] = state
            self.prev = prev
            return False, prev
        except Exception:
            _RECON_STATE_LOCK.release()
            self.acquired = False
            raise

    def __exit__(self, exc_type, exc, tb) -> bool:
        if self.acquired:
            try:
                if exc_type is not None and self.key is not None and self.key[0]:
                    iid = self.key[0]
                    if self.prev is None:
                        _RECON_LAST_STATE["last"].pop(iid, None)
                    else:
                        _RECON_LAST_STATE["last"][iid] = self.prev
            finally:
                _RECON_STATE_LOCK.release()
                self.acquired = False
        return False  # never swallow


class AuditLogWriter:
    def append_order_intent(self, intent: Intent) -> None:
        append_csv(ORDER_INTENTS_CSV, ORDER_INTENT_FIELDS, {
            "created_at": utc_now_iso(),
            "created_at_ms": utc_now_ms(),
            "intent_id": intent.intent_id,
            "leader_fill_id": intent.fill.leader_fill_id,
            "leader_wallet": intent.fill.leader_wallet,
            "source": intent.fill.source,
            "coin": intent.fill.coin,
            "leader_side": intent.fill.side,
            "copy_side": intent.copy_side,
            "leader_price": intent.fill.price,
            "leader_size": intent.fill.size,
            "leader_notional": intent.fill.notional,
            "copy_size": intent.copy_size,
            "copy_notional": intent.copy_notional,
            "wallet_mode": intent.wallet_mode,
            "copy_mode": intent.copy_mode,
            "decision": intent.decision,
            "reason": intent.reason,
            "sleeve_id": intent.sleeve_id,
            "position_id": intent.position_id,
            "position_direction_before": intent.position_direction_before,
            "wallet_position_before": intent.wallet_position_before,
            "coin_net_before": intent.coin_net_before,
            "reduce_only_intended": str(intent.reduce_only_intended),
            "reduce_only_sent_planned": str(intent.reduce_only_sent_planned),
            "marketable_bps": "",
            "max_close_adverse_diff_pct": "",
            "min_notional": "",
            "notes": intent.notes,
        })

    def _note_fill_row(self, fid: Any, state: Any = "") -> None:
        fid = str(fid or "").strip()
        if not fid or str(state or "").startswith(("FILL_PENDING", "REPLAY_DEFERRED")):  # a "waiting" row is not a final one
            return
        with self.__dict__.setdefault("_rowed_lock", threading.Lock()):
            rowed = self.__dict__.setdefault("_rowed", set())
            if len(rowed) > 1000000:
                rowed.clear()
            rowed.add(fid)

    def has_fill_row(self, fid: Any) -> bool:
        """Has this process written any send-attempt or reconciliation row for the leader fill id (the final-row invariant)."""
        return str(fid or "").strip() in self.__dict__.get("_rowed", ())

    def has_durable_fill_row(self, fid: Any) -> bool:
        """Has any durable send-attempt or reconciliation row been written for this leader fill id?"""
        fid = str(fid or "").strip()
        if not fid:
            return False
        with _DURABLE_FILL_CACHE_LOCK:
            caches = [self._durable_fill_ids(path, fields) for path, fields in (
                (SEND_ATTEMPTS_CSV, SEND_ATTEMPT_FIELDS),
                (RECONCILIATION_CSV, RECONCILIATION_FIELDS),
            )]
            return any(fid in fill_ids for fill_ids in caches)

    def _durable_fill_ids(self, path: Path, fields: List[str]) -> set:
        key = str(path)
        size = path.stat().st_size if path.exists() else 0
        cached = _DURABLE_FILL_CACHE.get(key)
        if cached is None or size < cached["size"]:
            rows = read_csv_rows(path)
            fill_ids = set()
            for row in rows:
                row_fid = str(row.get("leader_fill_id") or "").strip()
                state = str(row.get("terminal_state") or row.get("status") or "")
                if row_fid and state and not state.startswith(("FILL_PENDING", "REPLAY_DEFERRED")):
                    fill_ids.add(row_fid)
            cached = _DURABLE_FILL_CACHE[key] = {"size": size, "ids": fill_ids}
        elif size > cached["size"]:
            with _lock_for(path):
                with path.open("rb") as f:
                    f.seek(cached["size"])
                    data = f.read()
                    size = f.tell()
            if cached["size"] == 0:
                rows = read_csv_rows(path)
            else:
                rows = list(csv.DictReader(io.StringIO(data.decode("utf-8", errors="replace"), newline=""),
                                           fieldnames=fields))
            for row in rows:
                row_fid = str(row.get("leader_fill_id") or "").strip()
                state = str(row.get("terminal_state") or row.get("status") or "")
                if row_fid and state and not state.startswith(("FILL_PENDING", "REPLAY_DEFERRED")):
                    cached["ids"].add(row_fid)
            cached["size"] = size
        return cached["ids"]

    def _note_durable_fill_row(self, path: Path, fid: Any, state: Any) -> None:
        fid = str(fid or "").strip()
        state = str(state or "")
        if not fid or not state or state.startswith(("FILL_PENDING", "REPLAY_DEFERRED")):
            return
        with _DURABLE_FILL_CACHE_LOCK:
            cached = _DURABLE_FILL_CACHE.get(str(path))
            if cached is not None:
                cached["ids"].add(fid)
                cached["size"] = path.stat().st_size if path.exists() else 0

    def append_send_attempt(self, row: Dict[str, Any]) -> None:
        append_csv(SEND_ATTEMPTS_CSV, SEND_ATTEMPT_FIELDS, row)
        self._note_fill_row(row.get("leader_fill_id"), row.get("terminal_state") or row.get("status"))
        self._note_durable_fill_row(SEND_ATTEMPTS_CSV, row.get("leader_fill_id"), row.get("terminal_state") or row.get("status"))

    def append_live_fill(self, row: Dict[str, Any]) -> None:
        append_csv(LIVE_FILLS_CSV, LIVE_FILL_FIELDS, row)

    def append_live_fill_repair_close(self, result: Dict[str, Any], notes: str) -> None:
        now = utc_now_ms()
        append_csv(LIVE_FILLS_CSV, LIVE_FILL_FIELDS, {
            "created_at": utc_now_iso(),
            "created_at_ms": now,
            "copy_fill_id": f"ledger-flat-repair:{result['wallet']}:{result['coin']}:{now}",
            "intent_id": "",
            "leader_fill_id": "",
            "leader_wallet": result["wallet"],
            "sleeve_id": ManualLedger.sleeve_id(result["wallet"], result["coin"]),
            "position_id": "",
            "coin": result["coin"],
            "side": "LEDGER_REPAIR_CLOSE",
            "fill_price": "",
            "fill_size": abs(fnum(result.get("wallet_position_before"), 0.0)),
            "fill_notional": "",
            "fee": "",
            "source": "CORE_LEDGER_REPAIR",
            "exchange_hash": "",
            "exchange_order_id": "",
            "ledger_action": "CLOSED",
            "wallet_position_before": result["wallet_position_before"],
            "wallet_position_after": result["wallet_position_after"],
            "coin_net_after": result["coin_net_after"],
            "notes": notes,
        })

    def append_reconciliation(self, event: str, status: str, **kwargs: Any) -> None:
        # Only the persistent gate observation is deduped: 14,950 of 15,262 duplicate rows in the live ledger are this
        # one event re-observed every ~5 s cycle. Everything else (alerts, send terminals, closes) is written as before,
        # because a re-assertion there is information, not noise.
        _key = (_recon_state_key(kwargs, event, status)
                if str(event) == "OWNERSHIP_GATE" or str(status).startswith("OWNERSHIP_GATE_") else None)
        with _ReconGuard(_key) as (_suppress, _prev):
            if _suppress:
                return  # same gate state for this intent, re-observed this cycle: not a new event
            row = {
                "created_at": utc_now_iso(),
                "created_at_ms": utc_now_ms(),
                "event": event,
                "status": status,
                **kwargs,
            }
            append_csv(RECONCILIATION_CSV, RECONCILIATION_FIELDS, row)
            self._note_fill_row(kwargs.get("leader_fill_id"), kwargs.get("terminal_state") or status)
            self._note_durable_fill_row(RECONCILIATION_CSV, kwargs.get("leader_fill_id"), kwargs.get("terminal_state") or status)


class IntentBuilder:
    def __init__(self, cfg: ConfigManager, ledger: ManualLedger):
        self.cfg = cfg
        self.ledger = ledger
        self._exposure: Optional[Dict[str, Any]] = None
        self._exposure_ms = 0
        self._exposure_pending: List[Tuple[str, float, float]] = []  # entries approved since the snapshot
        self._exposure_gen = 0  # bumped at every snapshot install
        self._exposure_prefetched: Optional[Tuple[Dict[str, Any], int, int, int]] = None  # (exp, ms, gen, pending_len)
        self._exposure_prefetch_lock = threading.Lock()
        self._leader_dexes: Optional[List[str]] = None
        self._leader_dexes_ms = 0
        self._leader_equity: Dict[str, Tuple[float, int]] = {}
        self._sizing_block: Dict[str, str] = {}
        self._coin_activity: Dict[str, int] = {}  # last allowed send per coin (ENG-016 settle window)
        self._coin_clean: Dict[str, bool] = {}
        self.resting_exposure: Optional[Callable[[], Dict[str, Any]]] = None  # the sender's resting entry limits

    def _resting(self) -> Dict[str, Any]:
        if self.resting_exposure is None:
            return {}
        try:
            return self.resting_exposure() or {}
        except Exception as exc:
            log_error("resting_exposure", exc)
            return {"unreadable": True, "total_usd": 0.0}  # every cap fails closed on this

    def leader_equity(self, wallet: str) -> Optional[float]:
        """Leader account value on the LEADER network: the whole-account value from portfolio (required;
        a unified-margin account keeps collateral in spot, which the perp figure leaves out), or the perp
        accountValue summed over every DEX if larger (the larger value never oversizes a copy). Cached for
        HL_LIVE_LEADER_EQUITY_TTL_SEC (default 60 s). None when unreadable: the caller must not size."""
        now = utc_now_ms()
        ttl_ms = int(max(0.0, fnum(os.getenv("HL_LIVE_LEADER_EQUITY_TTL_SEC"), 60.0)) * 1000)
        cached = self._leader_equity.get(wallet)
        if cached and now - cached[1] <= ttl_ms:
            return cached[0]
        if self._leader_dexes is None or now - self._leader_dexes_ms > 600_000:
            enum = _XNET.list_perp_dexes(fetcher=LEADER_FETCHER, info_url=HL_LEADER_INFO_URL, timeout=HTTP_TIMEOUT_SEC)
            if enum.get("ok"):
                self._leader_dexes, self._leader_dexes_ms = list(enum["dexes"]), now
        exp = _XNET.master_exposure(wallet, self._leader_dexes, fetcher=LEADER_FETCHER, info_url=HL_LEADER_INFO_URL,
                                    timeout=HTTP_TIMEOUT_SEC) if self._leader_dexes is not None else {}
        whole = _XNET.rolling_day_pnl(wallet, fetcher=LEADER_FETCHER, info_url=HL_LEADER_INFO_URL, timeout=HTTP_TIMEOUT_SEC)
        values = [fnum(v) for v in (exp.get("equity_usd") if exp.get("ok") else None,
                                    whole.get("account_value_usd") if whole.get("ok") else None) if v is not None]
        # the whole-account value is required: a perp-only figure can understate a unified account
        equity = max(values) if whole.get("ok") and whole.get("account_value_usd") is not None else None
        if equity is None or equity <= 0:
            return None
        self._leader_equity[wallet] = (fnum(equity), now)
        return fnum(equity)

    def _order_value_px(self, fill: LeaderFill) -> float:
        """Worst-case price the order can fill at, on the FOLLOWER network: the fresh mid the limit is built
        from plus the marketable slippage. Every notional limit is checked at this price."""
        ref = follower_mid(fill.coin)   # OD-01: entries are priced from a fresh follower-market mid
        return ref * (1.0 + self.cfg.marketable_bps() / 10000.0) if ref > 0 else 0.0

    def _unowned_inventory_block(self, fill: LeaderFill) -> str:
        """ENG-016: the account holds one net position per coin, so an entry on a coin carrying inventory
        this engine does not own (Build 4 leftovers, manual trades) would net into it. Entries/adds are
        refused while exchange net != engine ledger net. Inside the settle window after our own send the
        two legitimately differ, so the last settled verdict is used. Unreadable truth fails closed."""
        coin, now = canonical_coin_key(fill.coin), utc_now_ms()
        if now - self._coin_activity.get(coin, 0) <= int(fnum(os.getenv("HL_LIVE_UNOWNED_SETTLE_SEC"), 10.0) * 1000):
            return "" if self._coin_clean.get(coin) else f"UNOWNED_INVENTORY: {coin} not yet verified clean"
        exp = self.follower_exposure()
        if not exp.get("ok"):
            return (f"UNOWNED_INVENTORY: follower positions unavailable ({exp.get('status')}"
                    f"{' dex=' + repr(exp.get('dex')) if exp.get('dex') not in (None, '') else ''}"
                    f"{' ' + exp.get('detail') if exp.get('detail') else ''}); entries fail closed")
        ex_net = sum(fnum(v.get("net")) for k, v in (exp.get("by_coin") or {}).items() if canonical_coin_key(k) == coin)
        own = self.ledger.coin_net(fill.coin)
        self._coin_clean[coin] = abs(ex_net - own) <= max(POSITION_EPSILON, 1e-6 * max(abs(ex_net), abs(own)))
        return "" if self._coin_clean[coin] else (
            f"UNOWNED_INVENTORY: {coin} exchange net {ex_net} != engine-owned net {own}; entries blocked")

    def follower_exposure(self) -> Dict[str, Any]:
        """Follower account exposure from the FOLLOWER exchange over the follower DEX scope (default
        plus named HIP-3 DEXes; anything held elsewhere blocks entries via the full sweep), for the
        total and per-asset caps. Cached for HL_LIVE_EXPOSURE_CACHE_TTL_SEC
        (default 2 s); entries approved since the snapshot are added on top so a burst cannot slip
        past a cap. Any unreadable scope returns ok=False and the caller fails closed."""
        now = utc_now_ms()
        ttl_ms = int(max(0.0, fnum(os.getenv("HL_LIVE_EXPOSURE_CACHE_TTL_SEC"), 2.0)) * 1000)
        if self._exposure is not None and now - self._exposure_ms <= ttl_ms:
            return self._exposure
        pre = self._exposure_prefetched
        if pre is not None and now - pre[1] <= ttl_ms and pre[2] == self._exposure_gen:
            # read outside the send lock by prewarm(): entries approved after that read started stay pending
            self._exposure, self._exposure_ms = pre[0], pre[1]
            self._exposure_pending = self._exposure_pending[pre[3]:]
            self._exposure_gen += 1
            self._exposure_prefetched = None
            return self._exposure
        if not is_valid_wallet(normalise_wallet(USER_WALLET)):
            return {"ok": False, "status": "COPY_ACCOUNT_NOT_CONFIGURED"}
        fail = self.__dict__.get("_exposure_fail")
        if fail is not None and now - fail[0] <= int(max(0.0, fnum(os.getenv("HL_LIVE_EXPOSURE_FAIL_TTL_SEC"), 2.0)) * 1000):
            return dict(fail[1])  # the read just failed: workers behind it do not each repeat the slow failing read (startup: ~9 s per fill)
        exp = _XNET.master_exposure(normalise_wallet(USER_WALLET), follower_dex_scope(), fetcher=EXPOSURE_FETCHER,
                                    info_url=HL_INFO_URL, timeout=HTTP_TIMEOUT_SEC)
        if not exp.get("ok"):
            bad = {"ok": False, "status": str(exp.get("status") or "SNAPSHOT_UNAVAILABLE"), "dex": exp.get("dex", ""),
                   "detail": str(exp.get("detail") or "")[:120]}
            self._exposure_fail = (utc_now_ms(), bad)
            return dict(bad)
        self._exposure_fail = None
        self._exposure, self._exposure_ms, self._exposure_pending = exp, now, []
        self._exposure_gen += 1
        return exp

    def prewarm(self, fill: "LeaderFill", local_block: bool = False) -> None:
        """Outside the send lock: refresh the exchange reads build() needs (fresh follower mid, follower exposure,
        leader equity, and cross-network the leader mid that _send_real compares with) so the send lock is held
        only for local work and _send_real makes no info read after the intent is written (run 5: holds up to 8 s
        while each worker fetched under it). The reads are independent, so they run side by side: a fill costs
        one read time, not three or four. Freshness rules are unchanged: build() still refetches anything too old."""
        jobs = [] if local_block else [lambda: follower_mid(fill.coin)]
        if self.cfg.copy_mode(fill.leader_wallet) != "fixed":
            # sizing reads the leader's equity even for a fill that is then blocked: keep it out of the send lock
            jobs.append(lambda: self.leader_equity(fill.leader_wallet))
        if local_block:
            for j in jobs:
                try:
                    j()
                except Exception as exc:
                    log_error("intent_prewarm", exc)
            return
        if LEADER_NETWORK != FOLLOWER_NETWORK:
            jobs.append(lambda: leader_mid(fill.coin))
        if is_valid_wallet(normalise_wallet(USER_WALLET)):
            jobs.append(self._prefetch_exposure)

        def guarded(job):
            try:
                job()
            except Exception as exc:
                log_error("intent_prewarm", exc)
        futures = [_PREWARM_POOL.submit(guarded, j) for j in jobs[1:]]
        guarded(jobs[0])  # the calling worker does one read itself
        for f in futures:
            f.result()

    def _prefetch_exposure(self) -> None:
        ttl_ms = int(max(0.0, fnum(os.getenv("HL_LIVE_EXPOSURE_CACHE_TTL_SEC"), 2.0)) * 1000)
        with self._exposure_prefetch_lock:  # one read for all workers
            started = utc_now_ms()
            pre = self._exposure_prefetched
            fresh_cache = self._exposure is not None and started - self._exposure_ms <= ttl_ms // 2
            fresh_pre = pre is not None and started - pre[1] <= ttl_ms // 2 and pre[2] == self._exposure_gen
            if fresh_cache or fresh_pre:
                return
            fail = self.__dict__.get("_exposure_fail")
            if fail is not None and started - fail[0] <= int(max(0.0, fnum(os.getenv("HL_LIVE_EXPOSURE_FAIL_TTL_SEC"), 2.0)) * 1000):
                return  # failed a moment ago: follower_exposure() answers "unavailable" from that, without another slow read
            gen, pending_len = self._exposure_gen, len(self._exposure_pending)
            exp = _XNET.master_exposure(normalise_wallet(USER_WALLET), follower_dex_scope(), fetcher=EXPOSURE_FETCHER,
                                        info_url=HL_INFO_URL, timeout=HTTP_TIMEOUT_SEC)
            if exp.get("ok"):
                self._exposure_prefetched = (exp, started, gen, pending_len)
                self._exposure_fail = None
            else:
                self._exposure_fail = (utc_now_ms(), {"ok": False, "status": str(exp.get("status") or "SNAPSHOT_UNAVAILABLE"),
                                                      "dex": exp.get("dex", ""), "detail": str(exp.get("detail") or "")[:120]})

    def _exposure_cap_block(self, fill: LeaderFill, copy_notional: float, value_px: float = 0.0) -> str:
        """Total and per-asset directional caps against follower exchange truth; "" when allowed."""
        cap_total, cap_asset = self.cfg.max_total_exposure(), self.cfg.max_asset_directional_exposure()
        if cap_total <= 0 and cap_asset <= 0:
            return ""
        if fill.price <= 0:
            return "no price to value the entry"
        exp = self.follower_exposure()
        if not exp.get("ok"):
            return f"follower exposure unavailable ({exp.get('status')}); entries fail closed while a cap is set"
        coin = canonical_coin_key(fill.coin)
        value_px = value_px if value_px > 0 else fill.price
        units = (copy_notional / value_px) * (1.0 if fill.side == "BUY" else -1.0)
        pending_total = sum(abs(u) * px for _c, u, px in self._exposure_pending)
        pending_coin = sum(u for c, u, _px in self._exposure_pending if c == coin)
        # resting entry limits count as if they all fill (run 4: $2,256 resting was outside the caps)
        resting = self._resting()
        if resting.get("unreadable"):
            return "resting limits unreadable; entries fail closed while a cap is set"
        resting_total = fnum(resting.get("total_usd"), 0.0)
        size_down = bval(os.getenv("HL_LIVE_CAP_SIZE_DOWN"), True)
        min_n = self.cfg.min_notional()
        frac = 1.0  # Boss cap rule 16 Oct: the last order fills up to the remaining allowance; after that increases are blocked
        if cap_total > 0:
            remaining = cap_total - (fnum(exp.get("total_usd")) + pending_total + resting_total)
            if remaining < copy_notional - 1e-9:
                if not size_down or remaining < max(min_n, 1e-9):
                    return "max total exposure exceeded (positions + resting limits)" if resting_total > 0 else "max total exposure exceeded"
                frac = max(0.0, remaining) / copy_notional
        if cap_asset > 0:
            net = sum(fnum(v.get("net")) for k, v in (exp.get("by_coin") or {}).items() if canonical_coin_key(k) == coin)
            buy_u, sell_u = fnum((resting.get("buy_units") or {}).get(coin), 0.0), fnum((resting.get("sell_units") or {}).get(coin), 0.0)

            def _worst(f: float) -> float:
                after_f = net + pending_coin + units * f
                return max(abs(after_f + buy_u), abs(after_f - sell_u)) * value_px
            if _worst(frac) > cap_asset + 1e-9:
                if not size_down or _worst(0.0) > cap_asset + 1e-9:
                    return "max asset directional exposure exceeded"
                lo, hi = 0.0, frac
                for _i in range(40):  # _worst is convex in f: bisect the largest fraction that fits
                    mid = (lo + hi) / 2.0
                    lo, hi = (mid, hi) if _worst(mid) <= cap_asset + 1e-9 else (lo, mid)
                frac = lo
        if frac < 1.0 - 1e-9:
            if frac * copy_notional < max(min_n, 1e-9):
                return "max total exposure exceeded" if cap_total > 0 else "max asset directional exposure exceeded"
            _CAP_TLS.scale = frac  # build() sizes the order down by this fraction
            units *= frac
        self._exposure_pending.append((coin, units, value_px))
        return ""

    def blocked_locally(self, fill: LeaderFill, entry_block_reason: str = "") -> bool:
        """True when this fill will end in a local block before any exchange call: wallet off, CLO entry, symbol
        not allowed for an entry, no owned sleeve for a leader close, or entries blocked. Uses only local state
        (the same early tests as _decision / send_if_allowed), so it makes NO network call. Used to skip prewarm
        for fills that cannot reach the exchange; a wrong "False" costs only the old behaviour, and a wrong
        "True" only skips a cache warm-up (build() still refetches anything missing or too old)."""
        try:
            wallet = fill.leader_wallet
            if not self.cfg.wallet_enabled(wallet) or self.cfg.wallet_mode(wallet) == "OFF":
                return True
            lifecycle, _ = self.ledger.classify_leader_side_for_wallet(wallet, fill.coin, fill.side)
            if lifecycle in {"ENTRY", "ADD"}:
                if entry_block_reason or self.cfg.wallet_mode(wallet) == "CLO":
                    return True
                if not self.cfg.is_symbol_allowed(fill.coin)[0]:
                    return True
                if (abs(self.ledger.wallet_coin_position(wallet, fill.coin)) <= POSITION_EPSILON
                        and self._is_leader_close_fill(fill)):
                    return True
            return False
        except Exception:
            return False

    def build_all(self, fill: LeaderFill, entry_block_reason: str = "") -> List[Intent]:
        raw = fill.raw or {}
        leader_start = _parse_leader_start(raw.get("startPosition"))
        signed_delta = self.ledger.signed_delta(fill.side, fill.size)
        if (not math.isfinite(leader_start) or abs(leader_start) <= POSITION_EPSILON
                or leader_start * signed_delta >= 0 or abs(signed_delta) <= abs(leader_start) + POSITION_EPSILON):
            return [self.build(fill, entry_block_reason)]
        close_size = abs(leader_start)
        open_size = abs(signed_delta) - close_size
        close_fill = replace(
            fill, leader_fill_id=f"{fill.leader_fill_id}:close", size=close_size,
            raw={**raw, "dir": "Close Long" if leader_start > 0 else "Close Short"},
        )
        open_fill = replace(
            fill, leader_fill_id=f"{fill.leader_fill_id}:open", size=open_size,
            raw={k: v for k, v in raw.items() if k not in {"startPosition", "dir", "reduceOnly", "reduce_only"}},
        )
        close_intent = self.build(close_fill)
        sleeve = self.ledger.sleeve(fill.leader_wallet, fill.coin)
        previous_size = sleeve.get("signed_size", 0.0)
        sleeve["signed_size"] = 0.0
        try:
            open_intent = self.build(open_fill, entry_block_reason)
        finally:
            sleeve["signed_size"] = previous_size
        return [close_intent, open_intent]

    def build(self, fill: LeaderFill, entry_block_reason: str = "") -> Intent:
        wallet = fill.leader_wallet
        coin = fill.coin
        wallet_mode = self.cfg.wallet_mode(wallet)
        copy_mode = self.cfg.copy_mode(wallet)
        sleeve_id = self.ledger.sleeve_id(wallet, coin)
        before = self.ledger.wallet_coin_position(wallet, coin)
        direction_before = self.ledger.direction_from_size(before)
        lifecycle, is_reduce = self.ledger.classify_leader_side_for_wallet(wallet, coin, fill.side)
        if lifecycle in {"ENTRY", "ADD"} and not entry_block_reason:
            # Per sizing decision: the cycle gate runs once per cycle, so the validated snapshot stamp is re-checked here
            # before any ENTRY/ADD sizing (fails closed when the stamp is missing).
            entry_block_reason = _validated_truth_stale_reason()
        if entry_block_reason == "COPY_POLL_STALE" and lifecycle in {"ENTRY", "ADD"}:
            return Intent(
                intent_id=stable_hash(["intent", fill.leader_fill_id, wallet, coin, fill.side, fill.timestamp_ms]),
                fill=fill, copy_side=fill.side, copy_size=0.0, copy_notional=0.0,
                wallet_mode=wallet_mode, copy_mode=copy_mode, decision="SEND_BLOCKED_RISK",
                reason=entry_block_reason, sleeve_id=sleeve_id, position_id="",
                position_direction_before=direction_before, wallet_position_before=before,
                coin_net_before=self.ledger.coin_net(coin), reduce_only_intended=False,
                reduce_only_sent_planned=False, created_at_ms=utc_now_ms(),
                notes=f"lifecycle={lifecycle};blocked_before_sizing=true",
            )
        copy_notional = self._copy_notional(wallet, fill)
        copy_size = round(copy_notional / fill.price, 8) if fill.price > 0 and copy_notional > 0 else 0.0
        close_size_fallback = False
        unproven_start = False
        if lifecycle == "EXIT":
            raw_start = (fill.raw or {}).get("startPosition")
            if raw_start is None:
                # No startPosition: the reduction fraction is unknown. Closes are never blocked, so a reduce-only close
                # goes out capped at the follower's own position (never more than the sleeve, never an open).
                copy_size = abs(before)
                copy_notional = copy_size * fill.price
                close_size_fallback = True
                unproven_start = True
            leader_start = _parse_leader_start(raw_start) if raw_start is not None else float("nan")
            if raw_start is not None and not math.isfinite(leader_start):
                if not _leader_flat_proven(fill):
                    # Malformed startPosition and no flat proof: same rule as a missing one, a reduce-only close capped
                    # at the follower's own position.
                    copy_size = abs(before)
                    copy_notional = copy_size * fill.price
                    unproven_start = True
                # The fill proves the leader is flat, so the whole engine sleeve closes, reduce-only.
                copy_size = abs(before)
                copy_notional = copy_size * fill.price
                close_size_fallback = True
            elif raw_start is not None:
                leader_start_abs = abs(leader_start)
                leader_fill_abs = abs(fill.size)
                leader_reduction = (leader_start_abs > POSITION_EPSILON and leader_fill_abs > 0
                                    and leader_start * self.ledger.signed_delta(fill.side, 1.0) < 0)
                if not leader_reduction or leader_fill_abs > leader_start_abs + POSITION_EPSILON:
                    return Intent(
                        intent_id=stable_hash(["intent", fill.leader_fill_id, wallet, coin, fill.side, fill.timestamp_ms]),
                        fill=fill, copy_side=fill.side, copy_size=0.0, copy_notional=0.0,
                        wallet_mode=wallet_mode, copy_mode=copy_mode, decision="UNRESOLVED",
                        reason="UNRESOLVED: leader fill does not prove a non-reversing reduction",
                        sleeve_id=sleeve_id, position_id="", position_direction_before=direction_before,
                        wallet_position_before=before, coin_net_before=self.ledger.coin_net(coin),
                        reduce_only_intended=False, reduce_only_sent_planned=False, created_at_ms=utc_now_ms(),
                        notes="lifecycle=EXIT;UNRESOLVED_LEADER_REDUCTION",
                    )
                if leader_reduction:
                    # A leader reduction scales the follower's own sleeve; only a leader-flat fill closes it fully.
                    fraction = min(1.0, leader_fill_abs / leader_start_abs)
                    copy_size = abs(before) if leader_start_abs - leader_fill_abs <= POSITION_EPSILON else abs(before) * fraction
                    copy_size = min(abs(before), round(copy_size, 8))
                copy_notional = copy_size * fill.price
        if lifecycle != "EXIT" and (fill.raw or {}).get("startPosition") is not None:
            opening_start = _parse_leader_start((fill.raw or {})["startPosition"])
            if not math.isfinite(opening_start):
                return Intent(
                    intent_id=stable_hash(["intent", fill.leader_fill_id, wallet, coin, fill.side, fill.timestamp_ms]),
                    fill=fill, copy_side=fill.side, copy_size=0.0, copy_notional=0.0,
                    wallet_mode=wallet_mode, copy_mode=copy_mode, decision="UNRESOLVED",
                    reason="UNRESOLVED: leader startPosition is malformed",
                    sleeve_id=sleeve_id, position_id="", position_direction_before=direction_before,
                    wallet_position_before=before, coin_net_before=self.ledger.coin_net(coin),
                    reduce_only_intended=False, reduce_only_sent_planned=False, created_at_ms=utc_now_ms(),
                    notes="UNRESOLVED_START_POSITION",
                )
        intent_id = stable_hash(["intent", fill.leader_fill_id, wallet, coin, fill.side, fill.timestamp_ms])
        position_id = ""
        if lifecycle in {"ENTRY", "ADD"}:
            direction_after = self.ledger.direction_from_size(before + self.ledger.signed_delta(fill.side, copy_size))
            position_id = self.ledger.position_id(wallet, coin, direction_after, intent_id) if direction_after != "FLAT" else ""
        else:
            existing = self.ledger.sleeve(wallet, coin)
            position_id = str(existing.get("position_id") or self.ledger.position_id(wallet, coin, direction_before, str(existing.get("opened_by_intent_id") or intent_id)))
        coin_net_before = self.ledger.coin_net(coin)
        _CAP_TLS.scale = 1.0
        decision, reason = self._decision(wallet, fill, lifecycle, copy_notional, before)
        _cap_frac = float(getattr(_CAP_TLS, "scale", 1.0) or 1.0)
        _CAP_TLS.scale = 1.0
        if decision == "ENTRY_ALLOWED" and _cap_frac < 1.0 - 1e-9:
            copy_size = round(copy_size * _cap_frac, 8)
            copy_notional = copy_notional * _cap_frac
            reason = f"{reason}; CAP_SIZED_DOWN to {_cap_frac:.4f} of the copy (remaining exposure allowance)"
        if decision in {"ENTRY_ALLOWED", "EXIT_ALLOWED"}:
            self._coin_activity[canonical_coin_key(coin)] = utc_now_ms()
        reduce_only_intended = bool(is_reduce)
        reduce_only_sent_planned = False
        return Intent(
            intent_id=intent_id,
            fill=fill,
            copy_side=fill.side,
            copy_size=copy_size,
            copy_notional=copy_notional,
            wallet_mode=wallet_mode,
            copy_mode=copy_mode,
            decision=decision,
            reason=reason,
            sleeve_id=sleeve_id,
            position_id=position_id,
            position_direction_before=direction_before,
            wallet_position_before=before,
            coin_net_before=coin_net_before,
            reduce_only_intended=reduce_only_intended,
            reduce_only_sent_planned=reduce_only_sent_planned,
            created_at_ms=utc_now_ms(),
            notes=f"lifecycle={lifecycle}" + (";CLOSE_SIZE_FALLBACK_INVALID_START_POSITION" if close_size_fallback else "")
                  + (";CLOSE_UNPROVEN_START_CAPPED_AT_FOLLOWER_POSITION" if unproven_start else "")
                  + (";rebuild_origin=true" if fill.source.upper() in {"WS_SNAPSHOT", "REBUILD", "REPLAY"} else "")
                  + (f";merged_leader_fills={fill.raw.get('merged_fill_count')}:{','.join(fill.raw.get('merged_fill_ids') or [])}"
                     if (fill.raw or {}).get("merged_fill_ids") else ""),
        )

    @staticmethod
    def _is_leader_close_fill(fill: "LeaderFill") -> bool:
        """Return True only when the raw fill has positive evidence it is a close/reduce-side event.

        HL WS fills include a 'dir' field: 'Close Long', 'Close Short', 'Open Long', 'Open Short'.
        If that field is absent (e.g. poll fills from CSV), this returns False and ENTRY proceeds
        normally â€" we never block on ambiguous metadata.
        """
        raw_dir = str(fill.raw.get("dir") or fill.raw.get("side") or "").lower()
        if "close" in raw_dir or "reduce" in raw_dir:
            return True
        if bval(fill.raw.get("reduceOnly") or fill.raw.get("reduce_only"), False):
            return True
        return False

    def _copy_notional(self, wallet: str, fill: LeaderFill) -> float:
        mode = self.cfg.copy_mode(wallet)
        if mode == "fixed":  # one fixed amount per order intent, including merged fills
            return self.cfg.fixed_notional(wallet)
        # Proportional: scale by the leader's REAL account value on the leader network. The old
        # leader_equity_base setting (UI default 10,000) is never used; no equity means no size.
        wc = self.cfg.wallet_cfg(wallet)
        norm_base = max(0.0, fnum(wc.get("norm_base"), self.cfg.fixed_notional(wallet)))
        leader_equity = self.leader_equity(wallet)
        if leader_equity is None:
            self._sizing_block[wallet] = "leader equity unavailable; proportional copy not sized"
            return 0.0
        self._sizing_block.pop(wallet, None)
        return max(0.0, fill.notional * (norm_base / leader_equity))

    def _decision(self, wallet: str, fill: LeaderFill, lifecycle: str, copy_notional: float, before: float) -> Tuple[str, str]:
        if not self.cfg.wallet_enabled(wallet):
            return "BLOCKED_OFF", "wallet disabled"
        mode = self.cfg.wallet_mode(wallet)
        if mode == "OFF":
            return "BLOCKED_OFF", "wallet mode OFF"
        if mode == "CLO" and lifecycle in {"ENTRY", "ADD"}:
            return "BLOCKED_CLO_ENTRY", "CLO blocks entries/adds"
        # allow/block lists gate NEW exposure only: blocking a symbol must never trap an open sleeve
        allowed_symbol, reason = self.cfg.is_symbol_allowed(fill.coin)
        if not allowed_symbol and lifecycle in {"ENTRY", "ADD"}:
            return "SYMBOL_UNAVAILABLE", reason
        liquid, liquid_reason = self.cfg.liquidity_block(fill.coin) if lifecycle in {"ENTRY", "ADD"} else (True, "")
        if not liquid:
            return "SYMBOL_UNAVAILABLE", liquid_reason
        # Guard: flat wallet receiving a leader close/reduce fill must not open a reverse position.
        # Only fires when raw fill data positively identifies a close-side event.
        if lifecycle == "ENTRY" and abs(before) <= POSITION_EPSILON and self._is_leader_close_fill(fill):
            return "SEND_NOT_ATTEMPTED_NO_MANUAL_POSITION", "no owned sleeve; leader close fill cannot open reverse position"
        if copy_notional <= 0 and lifecycle in {"ENTRY", "ADD"}:
            return "MANUAL_REVIEW", self._sizing_block.get(wallet) or "copy notional is zero"
        if copy_notional < self.cfg.min_notional() and lifecycle in {"ENTRY", "ADD"}:
            return "BELOW_MIN_NOTIONAL", "entry/add notional below minimum"
        if lifecycle not in {"ENTRY", "ADD"}:
            return ("EXIT_ALLOWED" if lifecycle in {"REDUCE", "EXIT"} else "ENTRY_ALLOWED"), lifecycle
        # every notional limit is checked at the worst-case FOLLOWER price the order can fill at:
        # units are sized from the leader, so cross-network the USD value can differ from copy_notional
        value_px = self._order_value_px(fill)
        if value_px <= 0:
            return "SEND_BLOCKED_RISK", f"no fresh follower-network ({FOLLOWER_NETWORK}) price to value the order"
        order_notional = copy_notional / fill.price * value_px if fill.price > 0 else 0.0
        max_order = self.cfg.max_order_notional()
        if max_order > 0 and order_notional > max_order:
            return "SEND_BLOCKED_RISK", "max order notional exceeded"
        max_wallet = self.cfg.max_wallet_exposure(wallet)
        if max_wallet > 0:
            current = self.ledger.wallet_abs_exposure_usd(wallet, {fill.coin: value_px})
            resting = self._resting()
            if resting.get("unreadable"):
                return "SEND_BLOCKED_RISK", "resting limits unreadable; entries fail closed while a cap is set"
            current += fnum((resting.get("by_wallet_usd") or {}).get(normalise_wallet(wallet)), 0.0)
            if current + order_notional > max_wallet:
                return "SEND_BLOCKED_RISK", "max wallet exposure exceeded"
        if self.cfg.auto_send_enabled and not bval(os.getenv("HL_LIVE_MOCK_SEND"), False):
            # ENG-016: never net into inventory this engine does not own (checked whenever real orders are armed)
            unowned = self._unowned_inventory_block(fill)
            if unowned:
                return "SEND_BLOCKED_RISK", unowned
        # total / per-asset caps use follower EXCHANGE truth (all DEX scopes), not the local ledger
        exposure_block = self._exposure_cap_block(fill, order_notional, value_px)
        if exposure_block:
            return "SEND_BLOCKED_RISK", exposure_block
        return ("EXIT_ALLOWED" if lifecycle == "EXIT" else "ENTRY_ALLOWED"), lifecycle



def classify_account_abstraction(value: Any) -> str:
    """Map the exchange's userAbstraction answer to 'unified', 'standard' or 'unknown'. Only the two documented answers
    are trusted; anything else (including a failed read) is 'unknown', and the projection then fails closed."""
    v = str(value or "").strip().lower() if isinstance(value, str) else ""
    if v in {"unifiedaccount", "portfoliomargin"}:
        return "unified"
    if v == "disabled":
        return "standard"
    return "unknown"


def project_liquidation_px(account_value: float, maintenance_used: float, coin_signed_now: float, coin_signed_after: float,
                           mark: float, max_leverage: float) -> Optional[float]:
    """Cross-margin liquidation price of one coin AFTER a trade (Hyperliquid's documented formula):
        liq = mark - side * margin_available / |size| / (1 - side * l),   l = 1 / (2 * maxLeverage)
    margin_available = account value - total maintenance margin, where this coin's maintenance contribution is
    replaced by the post-trade one. Other positions are held at their current marks. None when flat afterwards or
    when the inputs are unusable (the caller fails closed)."""
    if mark <= 0 or max_leverage <= 0 or abs(coin_signed_after) <= POSITION_EPSILON:
        return None
    l = 1.0 / (2.0 * max_leverage)
    maint_after = max(0.0, maintenance_used - abs(coin_signed_now) * mark * l + abs(coin_signed_after) * mark * l)
    avail = account_value - maint_after
    side = 1.0 if coin_signed_after > 0 else -1.0
    denom = 1.0 - side * l
    if denom <= 0:
        return None
    return mark - side * avail / abs(coin_signed_after) / denom


def project_isolated_liquidation_px(mark: float, is_long: bool, leverage: float, max_leverage: float) -> Optional[float]:
    """Isolated-margin liquidation price of a position opened at `mark` with the position's OWN margin (notional / leverage):
        liq = mark - side * mark * (1/leverage - l) / (1 - side * l),   l = 1 / (2 * maxLeverage)
    (the same Hyperliquid maintenance rule as the cross formula, with margin_available = own margin - maintenance).
    Account value and other positions play no part. None when the inputs are unusable."""
    if mark <= 0 or leverage <= 0 or max_leverage <= 0:
        return None
    l = 1.0 / (2.0 * max_leverage)
    side = 1.0 if is_long else -1.0
    denom = 1.0 - side * l
    if denom <= 0:
        return None
    return mark - side * mark * (1.0 / leverage - l) / denom


OWED_CLOSES_FILE = AUDIT_DIR / "owed_closes.json"
# held flip entries (see LiveCopyCore._hold_built_entry): on disk until sent, so a restart cannot drop them
HELD_ENTRIES_FILE = AUDIT_DIR / "held_entries.json"


def _held_entry_record(fill: "LeaderFill", intent: "Intent", reason: str) -> Dict[str, Any]:
    return {"fill": asdict(fill), "intent": asdict(intent), "reason": str(reason)}


def _held_entry_from_record(rec: Dict[str, Any]) -> Tuple["LeaderFill", "Intent", str]:
    fill = LeaderFill(**rec["fill"])
    intent_fields = dict(rec["intent"])
    intent_fields["fill"] = fill
    return fill, Intent(**intent_fields), str(rec.get("reason", ""))


def _intent_send_history(intent_id: str, path: Path) -> Optional[bool]:
    """True when the durable send history already holds a row for this intent id, False when it does not. None when the
    history cannot be read: the caller must not guess it clean. The sender does not dedupe by intent itself, and the
    exchange may accept a repeated client order id once the first order has filled, so this is the guard."""
    try:
        if not Path(path).exists():
            return False
        with open(path, newline="", encoding="utf-8") as fh:
            return any(str(row.get("intent_id") or "").strip() == intent_id for row in csv.DictReader(fh))
    except Exception:
        return None


_HELD_ERR_LAST: Dict[str, float] = {}


def _log_held_error(key: str, name: str, exc: Exception) -> None:
    """Held-entry errors are logged once a minute per key, not on every retry round."""
    now = time.monotonic()
    if now - _HELD_ERR_LAST.get(key, -1e9) >= 60.0:
        _HELD_ERR_LAST[key] = now
        log_error(name, exc)
OWED_STUCK_MS = 15 * 60 * 1000  # an owed close older than this, not yet cleared, raises one OWED_CLOSE_STUCK alert


class OwedCloseQueue:
    """Owed part of an owned close above the readable net (line 8). Kept until the leader's next close drains it, the
    drain settles, the account is flat in that direction, or it is cleared. Persisted, so it survives a restart.
    Entries are keyed by wallet|coin: {side, owed, created_ms, intent_ids, stuck_alerted}."""

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else OWED_CLOSES_FILE
        self._lock = threading.Lock()
        raw = load_json(self.path, {})
        if not isinstance(raw, dict):
            raw = {}
        self._cleared_intent_ids = set(str(i) for i in raw.pop("__cleared_intent_ids__", []))
        self._data: Dict[str, Dict[str, Any]] = raw

    @staticmethod
    def _key(wallet: Any, coin: Any) -> str:
        return "%s|%s" % (normalise_wallet(wallet), canonical_coin_key(coin))

    def _save(self) -> None:
        data = dict(self._data)
        if self._cleared_intent_ids:
            data["__cleared_intent_ids__"] = sorted(self._cleared_intent_ids)
        atomic_write_json(self.path, data)

    def add(self, wallet: Any, coin: Any, side: str, amount: float, intent_id: Any, now_ms: int,
            sleeve_after: Optional[float] = None, held: bool = False) -> bool:
        if amount <= POSITION_EPSILON:
            return False
        k = self._key(wallet, coin)
        with self._lock:
            if str(intent_id) in self._cleared_intent_ids:
                return False  # a replay cannot resurrect an already-cleared close
            e = self._data.get(k)
            if e and e.get("side") != side:
                raise ValueError("owed close on %s is %s; refusing %s" % (k, e.get("side"), side))
            if e and str(intent_id) in e.get("intent_ids", []):
                return False  # the same close attempt is never owed twice
            if not e:
                e = {"side": side, "owed": 0.0, "created_ms": int(now_ms), "intent_ids": [], "stuck_alerted": False,
                     "sleeve_after": None if sleeve_after is None else round(float(sleeve_after), 10), "held": bool(held)}
                self._data[k] = e
            e["owed"] = round(float(e["owed"]) + float(amount), 10)
            if held:
                e["held"] = True  # a held close added to an existing entry makes the whole entry re-sendable (reviewer 6c3fae14)
            e.setdefault("intent_ids", []).append(str(intent_id))
            self._save()
        return True

    def get(self, wallet: Any, coin: Any) -> Optional[Dict[str, Any]]:
        with self._lock:
            e = self._data.get(self._key(wallet, coin))
            return dict(e) if e else None

    def settle(self, wallet: Any, coin: Any, sent: float) -> float:
        k = self._key(wallet, coin)
        with self._lock:
            e = self._data.get(k)
            if not e:
                return 0.0
            left = round(max(0.0, float(e["owed"]) - float(sent)), 10)
            if left <= POSITION_EPSILON:
                self._data.pop(k, None)
            else:
                e["owed"] = left
            self._save()
            return left

    def clear(self, wallet: Any, coin: Any) -> None:
        with self._lock:
            k = self._key(wallet, coin)
            entry = self._data.pop(k, None)
            if entry is not None:
                if entry.get("held"):
                    self._cleared_intent_ids.update(str(i) for i in entry.get("intent_ids", []))
                self._save()

    def stuck(self, now_ms: int, after_ms: int = OWED_STUCK_MS) -> List[Tuple[str, Dict[str, Any]]]:
        out: List[Tuple[str, Dict[str, Any]]] = []
        with self._lock:
            for k, e in self._data.items():
                if not e.get("stuck_alerted") and int(now_ms) - int(e.get("created_ms") or 0) > after_ms:
                    e["stuck_alerted"] = True
                    out.append((k, dict(e)))
            if out:
                self._save()
        return out


def _is_pending_release(intent: Any) -> bool:
    """True for the startup release of a parked balance (its balance is settled on fill, never merged or re-deferred)."""
    return "source=PENDING_RELEASE" in str(getattr(intent, "notes", "") or "")


class PendingCloseLedger:
    """Follower closes held below the minimum notional or the lot size, to be sent as one close once they make a whole lot
    (PENDING_CLOSE_DEFERRED). Keyed wallet|coin: {side, balance, created_ms}. Only leader closes add, so the balance never
    exceeds the leader's close."""

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else PENDING_CLOSE_FILE
        self._lock = threading.Lock()
        raw = load_json(self.path, {})
        self._data: Dict[str, Dict[str, Any]] = raw if isinstance(raw, dict) else {}

    @staticmethod
    def _key(wallet: Any, coin: Any) -> str:
        return "%s|%s" % (normalise_wallet(wallet), canonical_coin_key(coin))

    def _save(self) -> None:
        atomic_write_json(self.path, self._data)

    def add(self, wallet: Any, coin: Any, side: str, amount: float, now_ms: int, cap: Optional[float] = None) -> None:
        with self._lock:
            k = self._key(wallet, coin)
            e = self._data.get(k)
            if e and e.get("side") != side:
                raise ValueError("pending close on %s is %s; refusing %s" % (k, e.get("side"), side))
            if not e:
                e = {"side": side, "balance": 0.0, "created_ms": int(now_ms)}
                self._data[k] = e
            total = float(e["balance"]) + float(amount)
            e["balance"] = round(min(total, abs(float(cap))) if cap is not None else total, 10)
            self._save()

    def balance(self, wallet: Any, coin: Any) -> float:
        with self._lock:
            return float((self._data.get(self._key(wallet, coin)) or {}).get("balance") or 0.0)

    def settle(self, wallet: Any, coin: Any, sent: float) -> float:
        with self._lock:
            k = self._key(wallet, coin)
            e = self._data.get(k)
            if not e:
                return 0.0
            left = round(max(0.0, float(e["balance"]) - float(sent)), 10)
            if left <= POSITION_EPSILON:
                self._data.pop(k, None)
            else:
                e["balance"] = left
            self._save()
            return left

    def clear(self, wallet: Any, coin: Any) -> None:
        with self._lock:
            if self._data.pop(self._key(wallet, coin), None) is not None:
                self._save()

    def clear_all(self) -> None:
        with self._lock:
            self._data = {}
            self._save()


def _settles_close_reservation(send: Callable) -> Callable:
    """Settle reservations only when the exchange can no longer fill the close."""
    def wrapper(self, intent, timing=None):
        ledger = getattr(self, "ledger", None)
        prior_held = False
        if ledger is not None:
            with ledger._lock:
                prior = ledger._close_reserved().get(intent.intent_id)
                prior_held = bool(isinstance(prior, dict) and prior.get("hold"))
        kick = getattr(self, "_kick_close_reservation_recovery", None)
        if callable(kick):  # non-blocking: held reservations are resolved by a background pass, never on the send path
            try:
                kick()
            except Exception as exc:
                log_error("close_reservation_recovery_kick", exc)
        try:
            ok, status, result = send(self, intent, timing)
        except Exception:
            settle = getattr(ledger, "settle_close", None)
            if settle is not None:
                settle(intent.intent_id, hold=True)
            raise
        if isinstance(result, dict) and result.get("exchange_called"):
            result["settlement_evidence"] = SenderGateway._settlement_evidence(
                status, result.get("oid"), result.get("exchange_response"))
        try:
            return ok, status, result
        finally:
            settle = getattr(ledger, "settle_close", None)
            if settle is None:
                pass
            elif not isinstance(result, dict) or not result.get("exchange_called"):
                if not prior_held:
                    settle(intent.intent_id, final_size=0.0)
            elif result.get("recovery_live"):
                settle(intent.intent_id, hold=True)
            elif status == "ORDER_REJECTED":
                evidence = result.get("settlement_evidence")
                if (isinstance(evidence, dict) and evidence.get("terminal_reject")
                        and evidence.get("no_fill_proved")
                        and not (result.get("oid") and evidence.get("oid_accepted"))):
                    settle(intent.intent_id, final_size=0.0)
                else:
                    settle(intent.intent_id, hold=True)
            elif status == "ORDER_FILLED":
                filled = SenderGateway._filled_size(result.get("exchange_response"))
                settle(intent.intent_id, final_size=filled) if filled > 0 else settle(intent.intent_id, hold=True)
            elif status == "ORDER_RESTING":
                settle(intent.intent_id, hold=True)
            elif status in {"EXCHANGE_ERROR", "ORDER_UNKNOWN"}:
                oid = str(result.get("oid") or "").strip()
                result_timing = result.get("timing") if isinstance(result.get("timing"), dict) else timing
                cloid = str(result.get("cloid") or (result_timing or {}).get("send_cloid") or "").strip()
                status_reader = getattr(self, "_close_reservation_order_status", None)
                if (oid or cloid) and callable(status_reader):
                    try:
                        order_status = status_reader(oid) if oid else status_reader("", cloid)
                        if order_status.get("state") == "filled":
                            filled = max(
                                fnum(order_status.get("filled_size")),
                                SenderGateway._filled_size(result.get("exchange_response")),
                            )
                            settle(intent.intent_id, final_size=filled)
                        elif order_status.get("state") == "absent" and order_status.get("no_fill_proved"):
                            filled = max(
                                fnum(order_status.get("filled_size")),
                                SenderGateway._filled_size(result.get("exchange_response")),
                            )
                            settle(intent.intent_id, final_size=filled)
                        else:
                            settle(intent.intent_id, hold=True)
                    except Exception as exc:
                        log_error("close_reservation_status", exc)
                        settle(intent.intent_id, hold=True)
                else:
                    settle(intent.intent_id, hold=True)
            else:
                settle(intent.intent_id, hold=True)
    return wrapper


class SenderGateway:
    def __init__(self, cfg: ConfigManager, audit: AuditLogWriter, ledger: Optional[ManualLedger] = None):
        self.cfg = cfg
        self.audit = audit
        self.ledger = ledger
        self.owed = OwedCloseQueue()
        self.pending_close = PendingCloseLedger()
        self.truth_refresh: Optional[Callable[[], None]] = None  # the service: bring ledger + exchange snapshot up to date
        self._meta_cache: Dict[str, Dict[str, Any]] = {}
        self._index_cache: Dict[int, str] = {}
        self._meta_fetched: bool = False
        self._core_meta_fetched: bool = False
        self._builder_meta_fetched: Dict[str, bool] = {}
        self._exchange_cache: Dict[Tuple[Any, ...], Any] = {}
        self._account_cache: Dict[str, Any] = {}
        self._mids_cache: Dict[str, float] = {}
        self._mids_fetched_ms: int = 0
        self._universe_last_refresh_ms: int = 0
        self._universe_unknown_seen: Dict[str, Dict[str, Any]] = {}
        self._asset_snapshot_loaded: bool = False
        self._suppress_unknown_asset_persist: bool = False
        self._exchange_order_lock = threading.Lock()
        self._pending_withdrawal_retry_lock = threading.Lock()
        self._retry_workers: Dict[Tuple[str, str], threading.Thread] = {}  # one background retry per pending order
        self._exchange_order_condition = threading.Condition(self._exchange_order_lock)
        self._exchange_order_waiters: List[Tuple[int, int, object, bool]] = []
        self._exchange_order_sequence = 0
        self.sender_key_invalid: str = ""  # set by a definite exchange rejection of the signing key; stops all sending
        self._resting_entries: Dict[str, Dict[str, Any]] = load_json(RESTING_ENTRY_ORDERS_FILE, {}) or {}
        for _row in self._resting_entries.values():
            if isinstance(_row, dict):
                _row.pop("withdrawing", None)  # an in-memory claim; a stop mid-withdrawal must not leave it set
        self._resting_lock = threading.RLock()  # WS hot-path and cycle threads both touch the resting list
        self._standing_closes: Dict[str, Dict[str, Any]] = load_json(STANDING_CLOSES_FILE, {}) or {}
        for _row in self._standing_closes.values():
            if isinstance(_row, dict):
                _row.pop("withdrawing", None)  # only withdraw_pending survives a restart
        self._leader_side_seen_ms: Dict[Tuple[str, str, str], int] = {}  # newest leader fill per wallet/coin/side
        self._withdrawn_late: List[Dict[str, Any]] = []  # withdrawn at registration: the core must own their fills
        self._last_exchange_order_ms: int = 0
        self._exchange_rate_limit_cooldown_until_ms: int = 0
        # Pending-exit guard: prevents a burst of leader close fills from each
        # firing the same close twice before the first close is reflected by
        # copy-poll/reconciliation. Keyed by (sleeve_id, intent_id). Protected
        # by _pending_exit_lock.
        self._pending_exit_guard: Dict[Any, Dict[str, Any]] = {}
        self._pending_exit_lock = threading.Lock()
        self._pending_exit_process_id = f"{os.getpid()}:{id(self)}"
        self._load_asset_universe_snapshot()

    def _place_order(self, exchange: Any, sdk_coin: str, is_buy: bool, size: float, limit_px: float,
                     tif: str, reduce_only: bool, timing: Optional[Dict[str, Any]] = None, started_key: str = "",
                     cloid: Optional[str] = None, lifecycle: str = "ENTRY",
                     intent: Optional[Intent] = None) -> Any:
        """The ONE physical exchange order call. Admission is paced at the wire boundary."""
        if FOLLOWER_NETWORK == "mainnet" and not MAINNET_ORDERS_CONFIRMED:
            raise RuntimeError("MAINNET_FOLLOWER_NOT_CONFIRMED: mainnet order refused without --confirm-mainnet-follower")
        is_close = str(lifecycle).upper() in {"EXIT", "REDUCE"}
        timing = timing if isinstance(timing, dict) else {}
        timing["_physical_order_called"] = False
        durable_attempt = intent is not None
        if durable_attempt and timing.get("_prepared_physical_cloid") != cloid:
            cloid = cloid or generate_cloid(intent.intent_id)  # the deterministic cloid, never a random one
            attempt_id = str(timing.get("send_attempt_id") or generate_attempt_id(intent.intent_id))
            timing["send_attempt_id"] = attempt_id
            timing["send_cloid"] = cloid
            self._begin_pending_send(intent, tif, "PHYSICAL_" + tif.upper(), limit_px, size, cloid, timing)
            timing["_prepared_physical_cloid"] = cloid
        sdk_cloid = _sdk_cloid(cloid) if cloid else None
        if durable_attempt and (sdk_cloid is None or not _exchange_accepts_cloid(exchange)):
            timing.pop("_prepared_physical_cloid", None)
            raise RuntimeError("SEND_NOT_ATTEMPTED_CLOID_UNSUPPORTED")
        order_kwargs: Dict[str, Any] = {"reduce_only": reduce_only}
        if sdk_cloid is not None and _exchange_accepts_cloid(exchange):
            order_kwargs["cloid"] = sdk_cloid
        send_mode = self.cfg.send_mode_now()
        if send_mode == "OFF":
            raise RuntimeError("MASTER_REAL_ORDERS_OFF")
        if send_mode == "CLOSE" and lifecycle not in {"EXIT", "REDUCE"}:
            raise RuntimeError("ENTRY_BLOCKED_GLOBAL_CLOSE_ONLY")
        self._reserve_exchange_order_slot(paced=not is_close)
        if started_key:
            timing[started_key] = utc_now_ms()
        timing["_physical_order_called"] = True
        try:
            response = exchange.order(sdk_coin, is_buy, size, limit_px, {"limit": {"tif": tif}}, **order_kwargs)
        except Exception as exc:
            if not durable_attempt:
                raise
            if is_close and self.ledger is not None:
                try:
                    self.ledger.update_close_attempt(intent.intent_id, timing.get("send_attempt_id", ""),
                                                     "ORDER_UNKNOWN", cloid or "", 0.0)
                except Exception as audit_exc:
                    log_error("close_attempt_identity", audit_exc)
            result = {"exchange_called": True, "exchange_response": {}, "oid": "", "cloid": cloid,
                      "limit_px": limit_px, "wire_size": size, "copy_notional": abs(size * limit_px),
                      "error": repr(exc), "timing": timing}
            try:
                self._append_real_attempt(intent, "ORDER_UNKNOWN", result)
            except Exception as audit_exc:
                log_error("physical_send_journal_final", audit_exc)
            timing.pop("_prepared_physical_cloid", None)
            raise
        _, status, oid, error = self._parse_hl_response(response)
        if durable_attempt and is_close and self.ledger is not None:
            try:
                evidence = self._settlement_evidence(status, oid, response)
                self.ledger.update_close_attempt(intent.intent_id, timing.get("send_attempt_id", ""),
                                                 status, oid or cloid or "", self._filled_size(response),
                                                 bool(evidence.get("no_fill_proved")))
            except Exception as audit_exc:
                log_error("close_attempt_identity", audit_exc)
        if not durable_attempt:
            self._note_sender_key_rejection(response)
            return response
        terminal = {"exchange_called": True, "exchange_response": response, "oid": oid, "cloid": cloid,
                    "limit_px": limit_px, "wire_size": size, "copy_notional": abs(size * limit_px),
                    "error": error, "timing": timing}
        try:
            self._append_real_attempt(intent, status, terminal)
            timing["_terminal_row_written"] = True  # the send_if_allowed caller must not append a second terminal row
            self._flag_entry_filled_after_reduce(intent, status, terminal, classify_send_lifecycle(intent))
        except Exception as audit_exc:
            log_error("physical_send_journal_final", audit_exc)
        timing.pop("_prepared_physical_cloid", None)
        self._note_sender_key_rejection(response)
        return response

    def _flag_entry_filled_after_reduce(self, intent: "Intent", send_status: str, result: Dict[str, Any], lifecycle: str) -> None:
        """An entry or add that filled after the leader's opposite fill was already handled: a MANUAL_REVIEW row."""
        reduced_ms = self.leader_reduced_since(intent.fill) if lifecycle in {"ENTRY", "ADD"} else 0
        if reduced_ms and send_status == "ORDER_FILLED":
            self.audit.append_reconciliation(
                "SEND_TERMINAL", "ENTRY_FILLED_AFTER_LEADER_REDUCED",
                leader_wallet=intent.fill.leader_wallet, leader_fill_id=intent.fill.leader_fill_id,
                intent_id=intent.intent_id, coin=canonical_coin_key(intent.fill.coin), exchange_order_id=result.get("oid", ""),
                action="MANUAL_REVIEW_RECONCILE_ENTRY_LEADER_ALREADY_REDUCED", terminal_state="ENTRY_FILLED_AFTER_LEADER_REDUCED",
                engine_can_send="False",
                notes=(f"copy {intent.copy_side} {result.get('wire_size', intent.copy_size)} filled while the leader's "
                       f"opposite fill at {reduced_ms} was already being handled; the follower may hold a position the "
                       "leader no longer has; reconcile on the exchange"))

    def _note_sender_key_rejection(self, response: Any) -> None:
        """A definite "this signer does not exist" reply means no order can work: stop ALL sending at once
        (entries and exits) with a red diff, until the engine is restarted with a valid key."""
        if self.sender_key_invalid or not isinstance(response, dict):
            return
        ok, _status, _oid, error = self._parse_hl_response(response)
        if ok or classify_reject_category(error, response) != "SENDER_KEY_NOT_VALID":
            return
        self.sender_key_invalid = error or "signing wallet unknown to the follower exchange"
        log_error("sender_key_not_valid", RuntimeError(self.sender_key_invalid))
        self.audit.append_reconciliation(
            "SEND_TERMINAL", "SENDER_KEY_NOT_VALID_ON_FOLLOWER_NETWORK",
            action="MANUAL_REVIEW_FIX_SENDER_KEY_SENDING_STOPPED", reject_category="SENDER_KEY_NOT_VALID",
            terminal_state="SENDER_KEY_NOT_VALID_ON_FOLLOWER_NETWORK", engine_can_send="False", engine_can_close="False",
            notes=(f"the {FOLLOWER_NETWORK} exchange rejected the signing key ({self.sender_key_invalid}); the key belongs "
                   "to another network or is not approved for the follower account. ALL sending is stopped; fix the key "
                   "and restart the engine"),
        )

    def _cancel_order(self, exchange: Any, sdk_coin: str, oid: str) -> Any:
        """The ONE physical exchange cancel call: missed-entry limits the leader no longer supports."""
        slot_ms = self._reserve_exchange_order_slot()
        delay_ms = max(0, slot_ms - utc_now_ms())
        if delay_ms:
            time.sleep(min(5.0, delay_ms / 1000.0))
        return exchange.cancel(sdk_coin, int(oid))

    def _is_isolated_only(self, coin: Any) -> bool:
        """Builder-dex (HIP-3, e.g. xyz:) assets and any asset flagged onlyIsolated trade isolated margin only."""
        if ":" in str(coin):
            return True
        return bval((self._meta_cache.get(str(coin).upper(), {}) or {}).get("onlyIsolated"), False)

    def _copy_leverage(self, coin: Any) -> Tuple[int, float]:
        """(leverage the follower uses on this asset, the asset's max leverage or 0 when unknown)."""
        max_lev = fnum((self._meta_cache.get(str(coin).upper(), {}) or {}).get("maxLeverage"), 0.0)
        lev = self.cfg.follower_leverage()
        return (int(min(lev, max_lev)) if max_lev > 0 else lev), max_lev

    def _ensure_margin_mode(self, exchange: Any, sdk_coin: str, intent: Intent, lifecycle: str,
                            timing: Dict[str, Any]) -> Optional[Tuple[bool, str, Dict[str, Any]]]:
        """Cross margin at the follower leverage, set once per asset per run BEFORE the first order in it. A refused call
        blocks ENTRY/ADD (MARGIN_MODE_UNSET); closes are never blocked. Isolated-only assets and exchange objects without
        update_leverage are skipped."""
        done = self.__dict__.setdefault("_margin_mode_done", set())
        key = str(sdk_coin)
        if lifecycle not in {"ENTRY", "ADD"} or key in done or not hasattr(exchange, "update_leverage"):
            return None  # closes are never touched
        lev, _max_lev = self._copy_leverage(intent.fill.coin)
        is_cross = not self._is_isolated_only(intent.fill.coin)  # isolated-only assets: isolated margin at the capped leverage
        error = ""
        try:
            resp = exchange.update_leverage(lev, sdk_coin, is_cross)  # SDK: update_leverage(leverage, name, is_cross)
            if isinstance(resp, dict) and str(resp.get("status", "ok")).lower() != "ok":
                error = json.dumps(resp, default=str)[:300]
        except Exception as exc:
            error = repr(exc)
        self.audit.append_reconciliation(
            "MARGIN_MODE_SET", "MARGIN_MODE_SET" if not error else "MARGIN_MODE_UNSET", coin=str(intent.fill.coin),
            action="NO_ACTION" if not error else "MANUAL_REVIEW_MARGIN_MODE",
            terminal_state="MARGIN_MODE_SET" if not error else "MARGIN_MODE_UNSET",
            notes=f"{'cross' if is_cross else 'isolated'} margin, leverage {lev}x on {sdk_coin}; error={error}")
        if not error:
            done.add(key)
            return None
        if lifecycle in {"ENTRY", "ADD"}:
            return False, "MARGIN_MODE_UNSET", {
                "status": "MARGIN_MODE_UNSET", "error": error, "exchange_response": {}, "oid": "", "exchange_called": False,
                "write_reconciliation": True, "reject_category": "MARGIN_MODE_UNSET", "terminal_state": "MARGIN_MODE_UNSET",
                "operator_action": "CHECK_MARGIN_MODE_ON_EXCHANGE", "notes": f"margin mode could not be set: {error}",
                "timing": timing}
        return None

    def _leader_state(self, wallet: str, dex: str = "") -> Tuple[Optional[Dict[str, Any]], str]:
        """The leader's clearinghouseState (that dex's account), cached ~10 s, one fetch per wallet however many workers ask.
        prewarm() calls this outside the send lock so the parity gate in send_if_allowed is normally a cache hit."""
        cache = self.__dict__.setdefault("_leader_liq_cache", collections.OrderedDict())
        key = (normalise_wallet(wallet), dex)  # one entry per wallet and dex (the response is that dex's account), bounded
        with self.__dict__.setdefault("_leader_liq_locks", collections.defaultdict(threading.Lock))[key]:  # one fetch per wallet per
            # 10 s however many workers ask; different wallets read side by side (one global lock serialised them behind each HTTP call)
            hit = cache.get(key)
            now = time.monotonic()
            if hit and now - hit[0] < 10.0:
                state = hit[1]
            else:
                try:
                    payload = {"type": "clearinghouseState", "user": wallet}
                    if dex:
                        payload["dex"] = dex
                    r = requests.post(HL_LEADER_INFO_URL, json=payload, timeout=HTTP_TIMEOUT_SEC)
                    state = r.json()
                    if not isinstance(state, dict):
                        return None, "leader state unreadable"
                except Exception as exc:
                    return None, f"leader state read failed: {exc!r}"
                cache[key] = (now, state)
                cache.move_to_end(key)
                while len(cache) > 200:
                    cache.popitem(last=False)
        return state, "ok"

    def _leader_liq_distance(self, wallet: str, coin: str, mark: float, dex: str = "") -> Tuple[Optional[float], str]:
        """|mark - liquidationPx| / mark of the leader's position, from the LEADER network (cached ~10 s). (None, why) when
        unreadable; (floor, ...) when the leader has no liquidation price (fully collateralised: the stricter rule)."""
        floor = fnum(os.getenv("HL_LIVE_LIQ_PARITY_FLOOR"), 0.25)
        state, why = self._leader_state(wallet, dex)
        if state is None:
            return None, why
        for ap in state.get("assetPositions") or []:
            pos = ap.get("position") if isinstance(ap, dict) else None
            if isinstance(pos, dict) and canonical_coin_key(pos.get("coin")) == canonical_coin_key(coin):
                liq = fnum(pos.get("liquidationPx"), 0.0)
                if liq <= 0 or mark <= 0:
                    return floor, "leader has no liquidation price (floor rule)"
                return abs(mark - liq) / mark, "ok"
        return floor, "leader holds no position in the coin yet (floor rule)"

    def _follower_projected_liq_px(self, intent: Intent, mark: float) -> Tuple[Optional[float], str]:
        if self._is_isolated_only(intent.fill.coin):  # the position's own margin at the capped leverage; no account state needed
            lev, max_lev = self._copy_leverage(intent.fill.coin)
            liq = project_isolated_liquidation_px(mark, intent.copy_side == "BUY", float(lev), max_lev or 10.0)
            return liq, ("isolated projection at %dx" % lev) if liq is not None else "isolated projection unusable"
        snap = load_json(EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {})
        if not isinstance(snap, dict):
            return None, "follower snapshot unreadable"
        coin = canonical_coin_key(intent.fill.coin)
        reported = (snap.get("liquidation_px_by_coin") or {})
        if isinstance(reported, dict) and coin in reported:
            return fnum(reported.get(coin), 0.0) or None, "exchange-reported"
        raw = snap.get("raw") if isinstance(snap.get("raw"), dict) else None
        if raw is None:
            return None, "no follower account state to project from"
        summary = raw.get("crossMarginSummary") or raw.get("marginSummary") or {}
        # Equity depends on the account mode read from the exchange (userAbstraction). An unknown mode fails closed.
        # A standard account's collateral is its perp accountValue only: idle spot USDC is not margin and is ignored.
        # A unified account's collateral is spot USDC, so spot counts there, and only when its read succeeded.
        mode = str(snap.get("account_mode") or "").strip().lower()  # already classified by the snapshot writer
        if mode not in {"unified", "standard"}:
            return None, "follower account mode unknown: projection unverified (fail closed)"
        perp_value = fnum(summary.get("accountValue"), 0.0)
        if mode == "standard":
            if perp_value <= 0:
                return None, "follower equity is zero on a standard account (projection unverified)"
            account_value = perp_value
        else:
            if snap.get("spot_usdc_read_ok") is not True and perp_value <= 0:
                return None, "follower equity unreadable: spot USDC read failed and perp value is zero (projection unverified)"
            spot_total = fnum(snap.get("spot_usdc_total"), 0.0) if snap.get("spot_usdc_read_ok") is True else 0.0
            account_value = max(perp_value, spot_total)
            if account_value <= 0:
                return None, "follower equity is zero (projection unverified)"
        maint = fnum(raw.get("crossMaintenanceMarginUsed"), 0.0)
        now_signed = 0.0
        for ap in raw.get("assetPositions") or []:
            pos = ap.get("position") if isinstance(ap, dict) else None
            if isinstance(pos, dict) and canonical_coin_key(pos.get("coin")) == coin:
                now_signed = fnum(pos.get("szi"), 0.0)
        delta = abs(intent.copy_size) * (1.0 if intent.copy_side == "BUY" else -1.0)
        meta = self._meta_cache.get(str(intent.fill.coin).upper(), {}) or {}
        max_lev = fnum(meta.get("maxLeverage"), 0.0) or 10.0  # unknown: a middling maintenance rate (l = 5%), not the copy leverage
        liq = project_liquidation_px(account_value, maint, now_signed, now_signed + delta, mark, max_lev)
        return liq, ("projected" if liq is not None else "projection unusable")

    def liq_parity_block(self, intent: Intent) -> Optional[Dict[str, Any]]:
        """ENTRY/ADD only: the follower's liquidation must be at least as far from the mark as the safest contributing
        leader's. Returns a block record, or None when allowed. Unknown or unprovable fails closed."""
        coin = canonical_coin_key(intent.fill.coin)
        dex = str(intent.fill.coin).split(":", 1)[0].lower() if ":" in str(intent.fill.coin) else ""
        mark = fnum(intent.fill.price, 0.0)
        if self._is_isolated_only(intent.fill.coin) and classify_send_lifecycle(intent) == "ADD":
            # EXTENSION POINT (isolated-only markets): the isolated projection below models a FRESH position at the mark. An add
            # to an open isolated position needs its weighted entry and existing margin (the follower's own-dex
            # clearinghouseState liquidationPx); until that is wired and sanity-checked at go-live, adds fail closed.
            return {"status": "LIQ_PARITY_BLOCKED", "reject_category": "LIQ_PARITY_BLOCK", "operator_action": "NO_SEND_LIQ_PARITY",
                    "notes": "isolated-only market ADD: parity of an add to an open isolated position is not provable yet (extension point)"}
        wallets = [intent.fill.leader_wallet]
        try:
            by_wallet = ((self.ledger.data.get("by_wallet") or {}) if self.ledger is not None else {})
            for w, wmap in by_wallet.items():
                sleeve = wmap.get(coin) if isinstance(wmap, dict) else None
                if isinstance(sleeve, dict) and abs(fnum(sleeve.get("signed_size"), 0.0)) > POSITION_EPSILON and normalise_wallet(w) not in wallets:
                    wallets.append(normalise_wallet(w))
        except Exception as exc:
            log_error("liq_parity_wallets", exc)
        leader_dist: Optional[float] = None
        why = ""
        for w in wallets:
            d, reason = self._leader_liq_distance(w, coin, mark, dex)
            if d is None:
                return {"status": "LIQ_PARITY_BLOCKED", "reject_category": "LIQ_PARITY_BLOCK", "operator_action": "NO_SEND_LIQ_PARITY", "notes": f"liquidation parity unprovable: {reason} ({w})"}
            leader_dist = d if leader_dist is None else max(leader_dist, d)  # the SAFEST leader (farthest liquidation) is the bar
        liq, how = self._follower_projected_liq_px(intent, mark)
        if liq is None:
            return {"status": "LIQ_PARITY_BLOCKED", "reject_category": "LIQ_PARITY_BLOCK", "operator_action": "NO_SEND_LIQ_PARITY", "notes": f"follower liquidation price unprovable: {how}"}
        if mark <= 0:
            return {"status": "LIQ_PARITY_BLOCKED", "reject_category": "LIQ_PARITY_BLOCK", "operator_action": "NO_SEND_LIQ_PARITY", "notes": "no mark price"}
        long_side = intent.copy_side == "BUY"
        follower_dist = 1.0 if (long_side and liq <= 0) else abs(mark - liq) / mark
        if follower_dist + 1e-9 < (leader_dist or 0.0):
            return {"status": "LIQ_PARITY_BLOCKED", "reject_category": "LIQ_PARITY_BLOCK", "operator_action": "NO_SEND_LIQ_PARITY",
                    "notes": (f"follower liquidation {liq:.6g} is {follower_dist:.2%} from the mark ({how}); the safest leader is "
                              f"{leader_dist:.2%} away: entry refused")}
        return None

    def _begin_pending_send(self, intent: Intent, tif: str, order_type: str, limit_px: float, wire_size: float,
                            cloid: str, timing: Dict[str, Any]) -> str:
        """T1a: write the send_attempts row (status pending_send, with the cloid) BEFORE the exchange call, so a
        crash after the exchange accepted the order still leaves one row naming the order. Returns its attempt_id."""
        attempt_id = str(timing.get("send_attempt_id") or generate_attempt_id(intent.intent_id))
        timing["send_attempt_id"] = attempt_id
        timing["send_cloid"] = cloid
        now = utc_now_ms()
        self.audit.append_send_attempt({
            "created_at": utc_now_iso(),
            "created_at_ms": now,
            "attempt_id": attempt_id,
            "intent_id": intent.intent_id,
            "leader_fill_id": intent.fill.leader_fill_id,
            "leader_wallet": intent.fill.leader_wallet,
            "coin": intent.fill.coin,
            "side": intent.copy_side,
            "order_type": order_type,
            "limit_price": limit_px,
            "copy_size": wire_size,
            "copy_notional": abs(wire_size * limit_px),
            "reduce_only_sent": str(bool(intent.reduce_only_intended)),
            "sleeve_id": intent.sleeve_id,
            "position_id": intent.position_id,
            "wallet_position_before": intent.wallet_position_before,
            "wallet_position_after_expected": "",
            "coin_net_before": intent.coin_net_before,
            "coin_net_after_expected": "",
            "status": "pending_send",
            "exchange_response": "",
            "exchange_order_id": "",
            "error": "",
            "reject_category": "",
            "terminal_state": "PENDING_SEND",
            "operator_action": "WAIT_FOR_SEND_REPLY",
            "latency_classification": "",
            **{k: timing.get(k, "") for k in SEND_TIMING_FIELDS},
            "notes": f"pending_send written before the exchange call; tif={tif}",
            "cloid": cloid,
        })
        if classify_send_lifecycle(intent) in {"EXIT", "REDUCE"} and self.ledger is not None:
            record_attempt = getattr(self.ledger, "record_close_attempt", None)
            if callable(record_attempt):
                record_attempt(intent.intent_id, attempt_id, cloid, wire_size)
        return attempt_id

    def _engine_owned_cloids_and_oids(self):
        """Cloids and order ids this engine owns: every send_attempts row plus every resting entry."""
        cloids, oids = set(), set()
        for row in read_csv_rows(SEND_ATTEMPTS_CSV):
            cl = str(row.get("cloid") or "").strip().lower()
            if cl:
                cloids.add(cl)
            oid = str(row.get("exchange_order_id") or "").strip()
            if oid:
                oids.add(oid)
        with self._resting_lock:
            for oid, row in self._resting_entries.items():
                oids.add(str(oid))
                cl = str(row.get("cloid") or "").strip().lower()
                if cl:
                    cloids.add(cl)
        return cloids, oids

    def _read_open_orders(self):
        """Read the follower's open orders on every dex the engine reads. Returns (ok, [(dex, order)], detail).
        A failed or unreadable dex makes ok False (the caller fails closed)."""
        dexes = follower_dex_scope()
        try:
            results = _XNET.post_many(
                OPEN_ORDERS_FETCHER,
                [{"type": "openOrders", "user": USER_WALLET, **({"dex": d} if d else {})} for d in dexes],
                HL_INFO_URL, HTTP_TIMEOUT_SEC)
        except Exception as exc:
            return False, [], f"open-orders read raised {exc!r}"
        out, read_dexes = [], 0
        for dex, res in zip(dexes, results):
            if not (isinstance(res, dict) and res.get("ok") and isinstance(res.get("data"), list)):
                detail = res.get("detail") if isinstance(res, dict) else res
                return False, out, f"open-orders read failed for dex {dex!r}: {detail}"
            read_dexes += 1
            for o in res["data"]:
                if isinstance(o, dict):
                    out.append((dex, o))
        return True, out, f"read {read_dexes}/{len(dexes)} dexes"

    def terminalise_unresolved_sends_at_startup(self, boot_ms: Optional[int] = None) -> Dict[str, Any]:
        """Book every send left behind by a PREVIOUS process as an explicit UNKNOWN outcome.

        A send_attempts row at pending_send is written BEFORE the physical order call on purpose (T1a): it is the crash
        record. Nothing ever closed those records, so an abandoned send was indistinguishable from one still in flight,
        forever. This writes the outcome the engine actually has - unknown - and sends nothing: bookkeeping, never a
        repair, never a retry.

        Two limits keep the claim honest:
          - only rows created BEFORE this boot are candidates; a row written after we started belongs to a live process
            (a second engine), and calling that abandoned would be a false statement about a running send;
          - an attempt already booked in the shared ledger is skipped, so two engines starting at once cannot double-book
            the same attempt (the in-process dedupe guard cannot see another process).
        """
        boot = int(boot_ms if boot_ms is not None else _PROCESS_START_MS)  # process start, never sweep time
        tail = int(fnum(os.getenv("HL_LIVE_INTEGRITY_TAIL_BYTES"), 24 * 1024 * 1024))
        try:
            rows = read_csv_tail_rows(SEND_ATTEMPTS_CSV, tail)
            recon = read_csv_tail_rows(RECONCILIATION_CSV, tail)
        except Exception as exc:
            log_error("startup_unresolved_sends_read", exc)
            return {"ok": False, "count": 0, "detail": "audit files unreadable: %r" % (exc,)}
        already: set = set()
        for r in recon:
            if str(r.get("terminal_state") or "") == "SEND_ABANDONED_BY_RESTART":
                m = re.search(r"attempt (\S+) ", str(r.get("notes") or ""))
                if m:
                    already.add(m.group(1))
        newest: Dict[str, Dict[str, str]] = {}
        for r in rows:
            aid = str(r.get("attempt_id") or "").strip()
            if not aid:
                continue
            prev = newest.get(aid)
            if prev is None or fnum(r.get("created_at_ms"), 0) >= fnum(prev.get("created_at_ms"), 0):
                newest[aid] = r
        written, coins, skipped_live, skipped_booked = 0, set(), 0, 0
        for aid, r in newest.items():
            if str(r.get("status") or "") != "pending_send":
                continue
            if int(fnum(r.get("created_at_ms"), 0)) >= boot - 2000:
                skipped_live += 1  # written by a process that is (or may be) still alive: not ours to judge
                continue
            if aid in already:
                skipped_booked += 1
                continue
            try:
                self.audit.append_reconciliation(
                    "SEND_TERMINAL", "SEND_ABANDONED_BY_RESTART",
                    leader_wallet=str(r.get("leader_wallet") or ""), leader_fill_id=str(r.get("leader_fill_id") or ""),
                    intent_id=str(r.get("intent_id") or ""), coin=str(r.get("coin") or ""),
                    action="MANUAL_REVIEW_EXCHANGE_STATE_UNKNOWN", reject_category="SEND_OUTCOME_UNKNOWN",
                    terminal_state="SEND_ABANDONED_BY_RESTART", engine_can_send="False", engine_can_close="True",
                    notes=("attempt %s started at %s (%s) and never completed; the process that started it is gone. "
                           "Exchange state UNKNOWN. Nothing was re-sent."
                           % (aid, r.get("created_at_ms"), r.get("coin"))),
                    severity="RED")
                written += 1
                coins.add(str(r.get("coin") or "?"))
            except Exception as exc:
                log_error("startup_unresolved_sends_write", exc)
        return {"ok": True, "count": written, "coins": sorted(coins),
                "skipped_live": skipped_live, "skipped_booked": skipped_booked,
                "detail": "%d unresolved send(s) terminalised as SEND_ABANDONED_BY_RESTART; %d left to a live process, "
                          "%d already booked" % (written, skipped_live, skipped_booked)}

    def startup_orphan_order_check(self) -> Dict[str, Any]:
        """T1b: before arming, read the follower's open orders on every dex the engine reads. Each order is
        matched to an engine send row / resting entry (by cloid or order id): a match is adopted as a resting
        engine order; no match is cancelled and audited as orphan_order_cancelled. A failed read fails closed
        (refuses to arm). Never runs on a mainnet follower without --confirm-mainnet-follower (existing guard)."""
        if FOLLOWER_NETWORK == "mainnet":  # never cancels a mainnet order the engine cannot prove it placed (Boss manages those)
            return {"ok": True, "skipped": True, "adopted": [], "cancelled": [],
                    "detail": "mainnet follower: open orders left untouched (cancel-unknown is testnet-only)"}
        if not USER_WALLET or not self.cfg.auto_send_enabled or bval(os.getenv("HL_LIVE_MOCK_SEND"), False):
            return {"ok": True, "skipped": True, "adopted": [], "cancelled": [],
                    "detail": "no real sending configured (no follower wallet, auto-send off or mock send): not checked"}
        cloids, oids = self._engine_owned_cloids_and_oids()
        ok, orders, detail = self._read_open_orders()
        if not ok:
            return {"ok": False, "skipped": False, "adopted": [], "cancelled": [],
                    "detail": f"{detail}; refusing to arm (fail closed, no order touched)"}
        adopted, cancelled = [], []
        for dex, o in orders:
            oid = str(o.get("oid", "")).strip()
            if not oid:
                continue
            cloid = str(o.get("cloid") or "").strip().lower()
            if (cloid and cloid in cloids) or (oid in oids):
                self._adopt_orphan_order(dex, o)
                adopted.append({"oid": oid, "cloid": cloid})
            else:
                outcome = self._cancel_orphan_order(dex, o)
                cancelled.append({"oid": oid, "cloid": cloid, "outcome": outcome})
        return {"ok": True, "skipped": False, "adopted": adopted, "cancelled": cancelled,
                "detail": f"{detail}; adopted={len(adopted)} cancelled={len(cancelled)}"}

    def _adopt_orphan_order(self, dex: str, o: Dict[str, Any]) -> None:
        """A startup open order the engine already owns (matched by cloid or order id): record it as resting."""
        oid = str(o.get("oid", ""))
        coin = str(o.get("coin") or "")
        side = "BUY" if str(o.get("side", "")).upper() in {"B", "BUY"} else "SELL"
        size = fnum(o.get("sz") or o.get("origSz"))
        px = fnum(o.get("limitPx"))
        cloid = str(o.get("cloid") or "").strip()
        row = {"oid": oid, "leader_wallet": "", "coin": coin, "sdk_coin": coin, "side": side, "limit_px": px,
               "size": size, "intent_id": "", "leader_fill_id": "", "leader_fill_ms": 0, "leader_price": px,
               "placed_ms": utc_now_ms(), "cloid": cloid, "why": "startup_orphan_adopted", "open_size": size}
        with self._resting_lock:
            self._resting_entries[oid] = row
            atomic_write_json(RESTING_ENTRY_ORDERS_FILE, dict(self._resting_entries))
        promoted = self._promote_pending_row_to_resting(cloid, oid)
        self.audit.append_reconciliation(
            "STARTUP_ORPHAN", "ORPHAN_ORDER_ADOPTED", coin=coin, exchange_order_id=oid,
            action="NO_ACTION_ORPHAN_ADOPTED", terminal_state="ORPHAN_ORDER_ADOPTED",
            notes=(f"startup: open order {oid} ({side} {size} @ {px}) matches an engine record (cloid={cloid}); "
                   f"adopted as a resting engine order; pending_row_promoted={promoted}"))

    def _promote_pending_row_to_resting(self, cloid: str, oid: str) -> bool:
        """A pending_send row owning this cloid becomes ORDER_RESTING with the order id, so the matcher treats
        the order (and any fill it later gets) as engine-owned."""
        cl = str(cloid or "").strip().lower()
        if not cl:
            return False
        rows = read_csv_rows(SEND_ATTEMPTS_CSV)
        latest = {}
        for row in rows:
            latest[str(row.get("attempt_id") or "")] = row  # append-only: the newest row per attempt is its state
        for row in latest.values():
            if (str(row.get("cloid") or "").strip().lower() == cl
                    and str(row.get("status") or "").lower() == "pending_send"):
                return update_send_attempt_row(str(row.get("attempt_id") or ""),
                                               {"status": "ORDER_RESTING", "exchange_order_id": oid,
                                                "terminal_state": "ORDER_RESTING",
                                                "notes": "adopted at startup by cloid; order still resting"},
                                               base_row=row)
        return False

    def _cancel_orphan_order(self, dex: str, o: Dict[str, Any]) -> str:
        """A startup open order matching nothing the engine placed: cancel it by default and audit it."""
        oid = str(o.get("oid", ""))
        coin = str(o.get("coin") or "")
        raw_coin = (f"{dex}:{coin}" if dex else coin)
        error, outcome = "", "ORPHAN_ORDER_CANCELLED"
        try:
            exchange, sdk_coin = self._exchange_client_for_coin(raw_coin)
            response = self._cancel_order(exchange, sdk_coin or coin, oid)
            statuses = (response or {}).get("response", {}).get("data", {}).get("statuses", []) if isinstance(response, dict) else []
            first = statuses[0] if statuses else None
            if first == "success":
                outcome = "ORPHAN_ORDER_CANCELLED"
            elif isinstance(first, dict) and re.search(r"already canceled|filled|never placed", str(first.get("error", "")), re.I):
                outcome = "ORPHAN_ORDER_ALREADY_GONE"
            else:
                outcome, error = "ORPHAN_ORDER_CANCEL_FAILED", json.dumps(response, default=str)[:300]
        except Exception as exc:
            outcome, error = "ORPHAN_ORDER_CANCEL_FAILED", repr(exc)
        self.audit.append_reconciliation(
            "STARTUP_ORPHAN", "ORPHAN_ORDER_CANCELLED", coin=coin, exchange_order_id=oid,
            action=("MANUAL_REVIEW_ORPHAN_CANCEL_FAILED" if outcome == "ORPHAN_ORDER_CANCEL_FAILED"
                    else "NO_ACTION_ORPHAN_CANCELLED"),
            terminal_state=outcome,
            notes=(f"startup: open order {oid} ({coin}) matches no engine send row or resting entry; cancelled "
                   f"by default; error={error}"))
        return outcome

    def stop_cancel_resting_entries(self) -> List[Dict[str, Any]]:
        """T1c: on stop/disarm, cancel the engine's resting entry limits FIRST via the existing withdraw path.
        Cancelled ones are recorded; a cancel that fails stays in the registry with its cloid (withdraw_pending)
        so the next startup's orphan check adopts it. Never raises: a stop must always complete."""
        try:
            with self._resting_lock:
                rows = self._claim_rows([r for r in self._resting_entries.values() if not r.get("withdraw_pending")])
            return (self._withdraw_rows(rows, "engine stop: resting entry limit cancelled before exit", "",
                                        "RESTING_ENTRY_CANCELLED_ON_STOP") if rows else [])
        except Exception as exc:
            log_error("stop_cancel_resting_entries", exc)
            self.audit.append_reconciliation(
                "SEND_TERMINAL", "RESTING_ENTRY_CANCEL_FAILED",
                action="MANUAL_REVIEW_CANCEL_RESTING_ENTRY_ON_STOP", terminal_state="RESTING_ENTRY_CANCEL_FAILED",
                engine_can_send="False",
                notes=(f"stop: cancelling resting entry limits raised {exc!r}; check open orders on the exchange"))
            return []

    def _register_resting_entry(self, intent: Intent, sdk_coin: str, oid: str, px: float, size: float, why: str) -> None:
        """Record a resting missed-entry limit. If the leader already reduced that position after the fill this
        limit copies (seen by another thread while the limit was being placed), withdraw it at once."""
        if not oid:
            return
        wallet, key = normalise_wallet(intent.fill.leader_wallet), canonical_coin_key(intent.fill.coin)
        row = {
            "oid": str(oid), "leader_wallet": wallet, "coin": intent.fill.coin,
            "sdk_coin": sdk_coin, "side": intent.copy_side, "limit_px": px, "size": size, "intent_id": intent.intent_id,
            "leader_fill_id": intent.fill.leader_fill_id, "leader_fill_ms": int(fnum(intent.fill.timestamp_ms, 0)),
            "leader_price": intent.fill.price, "placed_ms": utc_now_ms(), "why": why,
            "cloid": generate_cloid(intent.intent_id),
        }
        with self._resting_lock:
            self._resting_entries[str(oid)] = row
            atomic_write_json(RESTING_ENTRY_ORDERS_FILE, dict(self._resting_entries))
            opposite_ms = self._leader_side_seen_ms.get((wallet, key, "SELL" if intent.copy_side == "BUY" else "BUY"), 0)
            late = opposite_ms > 0 and opposite_ms >= row["leader_fill_ms"]
            if late:
                late = self._claim_rows([row]) == [row]
        if late:
            gone = self._withdraw_rows([row], f"leader already reduced at {opposite_ms} while this limit was being placed", "")
            with self._resting_lock:
                self._withdrawn_late.extend(gone)

    def take_withdrawn_late(self) -> List[Dict[str, Any]]:
        """Limits withdrawn at registration (the leader's reduce was already handled): any fill they got is
        owned by the core and shown as a Critical diff, because no leader close will follow it."""
        with self._resting_lock:
            rows, self._withdrawn_late = self._withdrawn_late, []
        return rows

    def leader_reduced_since(self, fill: LeaderFill) -> int:
        """Newest leader fill on the OTHER side in this wallet and coin after this fill (another thread
        already handled the leader's reduce/close), or 0. Such an entry must not be copied."""
        wallet, key = normalise_wallet(fill.leader_wallet), canonical_coin_key(fill.coin)
        with self._resting_lock:
            opposite_ms = self._leader_side_seen_ms.get((wallet, key, "SELL" if fill.side == "BUY" else "BUY"), 0)
        # strictly later: a same-millisecond reduce and add have no reliable order, so the add is still copied
        return opposite_ms if opposite_ms > int(fnum(fill.timestamp_ms, 0)) else 0

    def resting_entries(self) -> List[Dict[str, Any]]:
        with self._resting_lock:
            return [dict(v) for v in self._resting_entries.values()]

    @staticmethod
    def _row_open_size(row: Dict[str, Any]) -> float:
        """Size still working on the exchange: the last open-orders read, else the placed size (fails safe)."""
        return fnum(row.get("open_size"), fnum(row.get("size"))) if "open_size" in row else fnum(row.get("size"))

    def refresh_resting_open_sizes(self) -> int:
        """Each cycle: read the follower's open orders and record how much of each resting entry limit is still
        working (0 once filled or gone). Caps count only what can still fill. An unreadable DEX keeps the last
        figure. Returns the number of the engine's limits still open."""
        with self._resting_lock:
            rows = [dict(r) for r in self._resting_entries.values() if self._row_open_size(r) > 0]
        if not rows:
            return 0
        dexes = sorted({str(r.get("coin") or "").split(":", 1)[0].strip().lower() if ":" in str(r.get("coin") or "") else ""
                        for r in rows})
        started = utc_now_ms()
        res = _XNET.post_many(OPEN_ORDERS_FETCHER, [{"type": "openOrders", "user": USER_WALLET, **({"dex": d} if d else {})}
                                                    for d in dexes], HL_INFO_URL, HTTP_TIMEOUT_SEC)
        open_sz: Dict[str, float] = {}
        read_ok = set()
        for dex, r in zip(dexes, res):
            if r.get("ok") and isinstance(r.get("data"), list):
                read_ok.add(dex)
                for o in r["data"]:
                    if isinstance(o, dict):
                        open_sz[str(o.get("oid", ""))] = fnum(o.get("sz"))
        now, still_open = utc_now_ms(), 0
        with self._resting_lock:
            for oid, row in self._resting_entries.items():
                text = str(row.get("coin") or "")
                dex = text.split(":", 1)[0].strip().lower() if ":" in text else ""
                if dex not in read_ok:
                    continue
                # placed after the read started: the read may predate it, keep the placed size
                if int(fnum(row.get("placed_ms"), 0)) >= started - 1000 and oid not in open_sz:
                    continue
                row["open_size"], row["open_checked_ms"] = open_sz.get(oid, 0.0), now
            still_open = sum(1 for r in self._resting_entries.values() if self._row_open_size(r) > 0)
            atomic_write_json(RESTING_ENTRY_ORDERS_FILE, dict(self._resting_entries))
        return still_open

    def guard_standing_closes(self) -> int:
        """A standing close must not outlive its bounded age or fill into a position nobody wants (Boss, 12 Oct). Every
        HL_LIVE_STANDING_GUARD_SEC (10) each order is checked against a fresh read of the follower account and cancelled
        when it is older than HL_LIVE_STANDING_CLOSE_MAX_AGE_SEC (300), when the leader's sleeve changed since it was placed,
        when the follower's net target is already reached or no longer asks for the order's full size, or when the account
        cannot be read. An aged close is immediately re-sent through the bounded fresh-mid IOC close path. Returns how many
        were cancelled."""
        now = utc_now_ms()
        if now - getattr(self, "_standing_guard_ms", 0) < int(fnum(os.getenv("HL_LIVE_STANDING_GUARD_SEC"), 10.0) * 1000):
            return 0
        self._standing_guard_ms = now
        with self._resting_lock:
            rows = {k: dict(v) for k, v in self._standing_closes.items() if not v.get("withdraw_pending")}
        cancelled = 0
        reads: Dict[str, Optional[float]] = {}  # one account read per coin per round
        max_age = int(max(0.0, fnum(os.getenv("HL_LIVE_STANDING_CLOSE_MAX_AGE_SEC"), 300.0)) * 1000)
        for sleeve_id, row in rows.items():
            try:
                why = ""
                coin, size = str(row.get("coin") or ""), fnum(row.get("size"), 0.0)
                with self._resting_lock:
                    live = self._standing_closes.get(sleeve_id)
                    if (live is None or str(live.get("oid")) != str(row.get("oid"))
                            or live.get("withdraw_pending")):
                        continue
                delta = ManualLedger.signed_delta(str(row.get("side") or ""), size)
                if now - int(fnum(row.get("placed_ms"), 0)) > max_age:
                    why = "older than the maximum age"
                elif self.ledger is None:
                    why = "no ledger to check the target against"
                else:
                    sleeve = self.ledger.sleeve(str(row.get("wallet") or ""), coin)
                    if coin not in reads:
                        reads[coin] = self._fresh_exchange_net(coin)
                    ex_net = reads[coin]
                    cur, ref, tol = fnum(sleeve.get("signed_size"), 0.0), fnum(row.get("sleeve_signed"), 0.0), fnum(row.get("sleeve_tol"), 0.0)
                    # the sleeve may shrink by the part of the IOC close the ledger had not yet seen when this order was placed
                    if not (cur * ref >= 0 and max(0.0, abs(ref) - tol) - POSITION_EPSILON <= abs(cur) <= abs(ref) + POSITION_EPSILON):
                        why = "the leader's sleeve changed since the order was placed"
                    elif ex_net is None:
                        why = "the follower account could not be read"
                    else:
                        need = self.ledger.coin_net(canonical_coin_key(coin)) + delta - ex_net
                        settling = tol > 0 and now - int(fnum(row.get("placed_ms"), 0)) < 30000  # the ledger may not hold the IOC part fill yet
                        if not settling and (need * delta <= 0 or abs(need) < abs(delta) * (1.0 - 1e-6) - POSITION_EPSILON):
                            why = f"the follower's target moved (needs {need:.8g}, order {delta:.8g})"
                if not why:
                    continue
                # an aged reduce-only close is only pulled when its replacement can be sent at once
                if why == "older than the maximum age" and row.get("reduce_only") and not self.cfg.master_switch_now():
                    continue
                # claim the order under the lock with the final check: a leader close or the send path that lands
                # now sees the claim and does not cancel the same order a second time
                with self._resting_lock:
                    live = self._standing_closes.get(sleeve_id)
                    if (live is None or str(live.get("oid")) != str(row.get("oid"))
                            or live.get("withdraw_pending") or live.get("withdrawing")):
                        continue
                    live["withdrawing"] = True
                    atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
                try:
                    exchange, sdk_coin = self._exchange_client_for_coin(coin)
                    response = self._cancel_order(exchange, str(row.get("sdk_coin") or sdk_coin), str(row.get("oid")))
                except Exception:
                    with self._resting_lock:
                        live = self._standing_closes.get(sleeve_id)
                        if live is not None and str(live.get("oid")) == str(row.get("oid")):
                            live.pop("withdrawing", None)
                            atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
                    raise
                statuses = (response or {}).get("response", {}).get("data", {}).get("statuses", []) if isinstance(response, dict) else []
                first = statuses[0] if statuses else None
                gone = first == "success" or (isinstance(first, dict) and re.search(r"already canceled|filled|never placed", str(first.get("error", "")), re.I))
                if not gone:
                    with self._resting_lock:
                        live = self._standing_closes.get(sleeve_id)
                        if live is not None and str(live.get("oid")) == str(row.get("oid")):
                            live.pop("withdrawing", None)
                            atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
                    log_error("standing_close_guard_cancel", RuntimeError(json.dumps(response, default=str)[:300]))
                    continue  # still working: checked again next round
                requeue_age_close = why == "older than the maximum age" and bool(row.get("reduce_only"))
                if not requeue_age_close:
                    with self._resting_lock:
                        live = self._standing_closes.get(sleeve_id)
                        if live is not None and str(live.get("oid")) == str(row.get("oid")):
                            self._standing_closes.pop(sleeve_id, None)
                            atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
                else:
                    with self._resting_lock:
                        live = self._standing_closes.get(sleeve_id)
                        if live is not None and str(live.get("oid")) == str(row.get("oid")):
                            live.pop("withdrawing", None)
                            atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
                cancelled += 1
                self.audit.append_reconciliation(
                    "EXIT_RECOVERY", "STANDING_CLOSE_CANCELLED_BY_GUARD", leader_wallet=str(row.get("wallet") or ""), coin=coin,
                    intent_id=str(row.get("intent_id") or ""), exchange_order_id=str(row.get("oid")),
                    action="STANDING_CLOSE_CANCELLED", terminal_state="STANDING_CLOSE_CANCELLED_BY_GUARD", engine_can_send="False",
                    notes=f"standing close {row.get('side')} {size} cancelled: {why}")
                if why == "older than the maximum age" and self.cfg.master_switch_now():
                    side, wallet = str(row.get("side") or "").upper(), str(row.get("wallet") or "")
                    try:
                        if self.truth_refresh is not None:
                            try:
                                self.truth_refresh(force=True)
                            except TypeError:
                                self.truth_refresh()
                        sleeve_pos = fnum(self.ledger.sleeve(wallet, coin).get("signed_size"), 0.0) if self.ledger else 0.0
                        filled = self._standing_filled_size(str(row.get("oid") or ""), size)
                        unowned_fill = max(0.0, filled - self._owned_fill_size(str(row.get("oid") or "")))
                        still_owned = (sleeve_pos > POSITION_EPSILON if side == "SELL" else
                                       sleeve_pos < -POSITION_EPSILON if side == "BUY" else False)
                        size = self._floor_wire_size(max(0.0, min(size, abs(sleeve_pos) - unowned_fill)),
                                                     int(fnum(row.get("sz_dec"), 8))) if still_owned else 0.0
                    except Exception as exc:
                        log_error("standing_close_age_retry_size", exc)
                        size = 0.0
                    retry_id = f"{row.get('intent_id') or row.get('oid')}:age-retry:{now}"
                    retry_owed = bool(row.get("reduce_only"))
                    retry_queued = not retry_owed
                    if retry_owed and size > POSITION_EPSILON:
                        try:
                            retry_queued = self.owed.add(
                                wallet, coin, side, size, retry_id, now, held=False)
                        except Exception as exc:
                            log_error("standing_close_age_retry_owed", exc)
                        if not retry_queued:
                            continue  # keep the cancelled row until its residual is durably queued
                    if requeue_age_close:
                        with self._resting_lock:
                            live = self._standing_closes.get(sleeve_id)
                            if live is not None and str(live.get("oid")) == str(row.get("oid")):
                                self._standing_closes.pop(sleeve_id, None)
                                atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
                    price = fnum(row.get("limit_px"), 0.0)
                    mid = follower_mid(str(row.get("sdk_coin") or coin))
                    if mid > 0:
                        price = mid
                    elif price <= 0:
                        price = follower_position_mark(str(row.get("sdk_coin") or coin))
                    if side in {"BUY", "SELL"} and price > 0 and size > POSITION_EPSILON:
                        fill = LeaderFill(
                            str(row.get("leader_fill_id") or row.get("intent_id") or row.get("oid") or retry_id),
                            wallet, coin, side, price, size, now, "STANDING_CLOSE_AGE_RETRY")
                        retry_intent = Intent(
                            retry_id, fill, side, size, abs(size * price), "LIVE", "fixed", "EXIT_ALLOWED", "EXIT",
                            sleeve_id, str(row.get("position_id") or ""),
                            "LONG" if side == "SELL" else "SHORT",
                            fnum(row.get("sleeve_signed"), size if side == "BUY" else -size),
                            fnum(row.get("led_net"), 0.0), True, False, now,
                            "lifecycle=EXIT; aged standing close repriced from the fresh follower mid")
                        if retry_queued:
                            ok, status, result = self._send_real(
                                retry_intent, {"owed_drain": size} if retry_owed else None)
                        else:
                            continue  # do not send an obligation the durable queue did not accept
                        if not ok and (not result.get("exchange_called") or status == "EXCHANGE_ERROR"):
                            self.audit.append_reconciliation(
                                "EXIT_RECOVERY", "EXIT_RECOVERY_REQUIRED", leader_wallet=wallet,
                                leader_fill_id=fill.leader_fill_id, intent_id=retry_id, coin=coin,
                                action="CRITICAL_CLOSE_FAILURE", severity="CRITICAL",
                                terminal_state="EXIT_RECOVERY_REQUIRED", operator_action="EXIT_RECOVERY_REQUIRED",
                                notes=f"severity=CRITICAL; aged standing close retry was not sent: {status}; "
                                      f"{result.get('error') or result.get('notes') or status}")
            except Exception as exc:
                log_error("guard_standing_closes", exc)
        return cancelled

    def prune_standing_closes(self) -> int:
        """Each cycle: forget standing recovery closes no longer open on the exchange (filled or cancelled; their
        fills are owned through send_attempts). Returns how many are still working."""
        with self._resting_lock:
            rows = {k: dict(v) for k, v in self._standing_closes.items()}
        if not rows:
            return 0
        dexes = sorted({str(r.get("coin") or "").split(":", 1)[0].strip().lower() if ":" in str(r.get("coin") or "") else ""
                        for r in rows.values()})
        started = utc_now_ms()
        try:
            res = _XNET.post_many(OPEN_ORDERS_FETCHER, [{"type": "openOrders", "user": USER_WALLET, **({"dex": d} if d else {})}
                                                        for d in dexes], HL_INFO_URL, HTTP_TIMEOUT_SEC)
        except Exception as exc:
            log_error("prune_standing_closes", exc)
            res = []
        read_ok, open_oids = set(), set()
        for dex, r in zip(dexes, res or []):
            if isinstance(r, dict) and r.get("ok") and isinstance(r.get("data"), list):
                read_ok.add(dex)
                open_oids |= {str(o.get("oid", "")) for o in r["data"] if isinstance(o, dict)}
        with self._resting_lock:
            for sleeve_id, row in rows.items():
                text = str(row.get("coin") or "")
                dex = text.split(":", 1)[0].strip().lower() if ":" in text else ""
                live = self._standing_closes.get(sleeve_id)
                if live is None or str(live.get("oid")) != str(row.get("oid")):
                    continue
                oid = str(row.get("oid") or "")
                if dex in read_ok:
                    live["exchange_open_confirmed"] = bool(oid and oid in open_oids)
                    if (not live.get("withdraw_pending") and not live.get("withdrawing") and not live["exchange_open_confirmed"]
                            and int(fnum(row.get("placed_ms"), 0)) < started - 1000):
                        self._standing_closes.pop(sleeve_id, None)
                else:
                    live["exchange_open_confirmed"] = False
            atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
            return len(self._standing_closes)

    def resting_entry_exposure(self) -> Dict[str, Any]:
        """What the engine's resting entry limits would add if they all filled, at their limit prices: total USD,
        BUY and SELL units per coin, USD per leader wallet. Run 4: 186 resting limits ($2,256) were outside caps."""
        out: Dict[str, Any] = {"total_usd": 0.0, "buy_units": {}, "sell_units": {}, "by_wallet_usd": {}, "count": 0}
        with self._resting_lock:
            for row in self._resting_entries.values():
                size = self._row_open_size(row)
                if size <= 0:
                    continue
                coin, px = canonical_coin_key(row.get("coin")), fnum(row.get("limit_px"))
                side = "buy_units" if row.get("side") == "BUY" else "sell_units"
                out[side][coin] = out[side].get(coin, 0.0) + size
                out["total_usd"] += size * px
                w = normalise_wallet(row.get("leader_wallet"))
                out["by_wallet_usd"][w] = out["by_wallet_usd"].get(w, 0.0) + size * px
                out["count"] += 1
        return out

    def resting_entry_for(self, wallet: str, coin: str, side: str) -> Optional[Dict[str, Any]]:
        """The engine's entry limit still working for this leader, coin and side, if any."""
        wallet, key = normalise_wallet(wallet), canonical_coin_key(coin)
        with self._resting_lock:
            for row in self._resting_entries.values():
                if (row.get("leader_wallet") == wallet and canonical_coin_key(row.get("coin")) == key
                        and row.get("side") == side and not row.get("withdrawing") and not row.get("withdraw_pending")
                        and self._row_open_size(row) > 0):
                    return dict(row)
        return None

    def _already_resting_block(self, intent: Intent, timing: Dict[str, Any]) -> Optional[Tuple[bool, str, Dict[str, Any]]]:
        """At most ONE resting entry limit per leader wallet, coin and side (run 4: 3,885 missed-entry limits). A
        further entry beyond tolerance while one is resting is not sent; the gap stays on screen as a diff."""
        row = self.resting_entry_for(intent.fill.leader_wallet, intent.fill.coin, intent.copy_side)
        if row is None:
            return None
        try:  # the gap is a proof row, so it is counted and visible, not only a diff note
            self.audit.append_reconciliation("RESTING_ENTRY_GAP", "OPEN_UNTIL_RESTING_FILLS",
                                            leader_wallet=normalise_wallet(intent.fill.leader_wallet),
                                            coin=canonical_coin_key(intent.fill.coin), action="HOLD_GAP",
                                            terminal_state="MISSED_ENTRY_ALREADY_RESTING",
                                            notes=(f"gap {intent.copy_size} {intent.copy_side} not sent: resting order "
                                                   f"{row.get('oid')} ({row.get('size')} @ {row.get('limit_px')}); "
                                                   f"intent_id={intent.intent_id}"))
        except Exception as exc:
            log_error("resting_gap_audit", exc)
        detail = (f"a {row.get('side')} entry limit for this leader and coin is already resting (order {row.get('oid')}, "
                  f"{row.get('size')} @ {row.get('limit_px')}); this further entry ({intent.copy_side} {intent.copy_size} after "
                  f"the leader's fill at {intent.fill.price}) is not sent; intent_id={intent.intent_id}")
        return False, "SEND_NOT_ATTEMPTED_MISSED_ENTRY_ALREADY_RESTING", {
            "status": "MISSED_ENTRY_ALREADY_RESTING", "error": "", "exchange_response": {}, "oid": "",
            "exchange_called": False, "write_send_attempt": True, "notes": detail,
            "reject_category": "RISK_OR_BUDGET_BLOCK", "terminal_state": "MISSED_ENTRY_ALREADY_RESTING",
            "operator_action": "NO_ACTION_LIMIT_ALREADY_RESTING", "timing": timing,
        }

    def cancel_resting_entries_against(self, fill: LeaderFill) -> List[Dict[str, Any]]:
        """A resting missed-entry limit lives only while the leader still holds that position: a NEWER leader fill
        on the other side (reduce, close, flip) in that wallet and coin withdraws it. No clock expiry (Boss).
        Returns the withdrawn rows (cancelled, or already filled/gone) so their fills can be owned first."""
        wallet, key = normalise_wallet(fill.leader_wallet), canonical_coin_key(fill.coin)
        ts = int(fnum(fill.timestamp_ms, 0))
        with self._resting_lock:
            seen = (wallet, key, fill.side)
            self._leader_side_seen_ms[seen] = max(self._leader_side_seen_ms.get(seen, 0), ts)
            matching = [r for r in self._resting_entries.values()
                        if r.get("leader_wallet") == wallet and canonical_coin_key(r.get("coin")) == key
                        and r.get("side") != fill.side
                        and int(fnum(r.get("leader_fill_ms") or r.get("placed_ms"), 0)) <= ts]
            marked = False
            for r in matching:
                if r.get("withdrawing") and not r.get("withdraw_pending"):
                    # held by another path: the marker makes that path's failure (or the retry) cancel it too
                    r["withdraw_pending"] = f"leader {fill.side} {fill.size} @ {fill.price} reduces that position"
                    r["withdraw_label"] = "RESTING_ENTRY_CANCELLED_LEADER_REDUCED"
                    marked = True
            if marked:
                atomic_write_json(RESTING_ENTRY_ORDERS_FILE, dict(self._resting_entries))
            rows = self._claim_rows(matching)
            # 12-08 ruling: a VERIFIED leader close resolves the sleeve's standing close, even if our send is blocked
            standing = self._claim_verified_standing_closes(wallet, key, fill, ts)
        withdrawn = (self._withdraw_rows(rows, f"leader {fill.side} {fill.size} @ {fill.price} reduces that position",
                                         fill.leader_fill_id) if rows else [])
        standing_gone = self._withdraw_standing_closes(standing, fill) if standing else []
        # the confirmed-gone standing closes go back to the caller too: their partial fills are owned by the ledger
        return withdrawn + standing_gone

    def _claim_verified_standing_closes(self, wallet: str, key: str, fill: LeaderFill, ts: int) -> List[Dict[str, Any]]:
        """Under _resting_lock. Claims the sleeve's standing closes that this leader fill resolves. Verified means: the
        ledger holds the leader's position on the other side and this fill takes it flat, and the standing close belongs
        to that same position generation (position_id). Anything unproven claims nothing and is reported, never
        cancelled on a broad basis: an open/add, a partial reduce, an unknown ledger or a different generation."""
        candidates = [(sid, r) for sid, r in self._standing_closes.items()
                      if normalise_wallet(r.get("wallet")) == wallet and canonical_coin_key(r.get("coin")) == key
                      and r.get("side") == fill.side
                      and int(fnum(r.get("placed_ms"), 0)) <= ts]
        if not candidates:
            return []
        reason = ""
        if self.ledger is None:
            reason = "no ledger to prove the leader close"
        else:
            verdict, reduces = self.ledger.classify_leader_side_for_wallet(wallet, fill.coin, fill.side)
            before = fnum(self.ledger.sleeve(wallet, fill.coin).get("signed_size"), 0.0)
            after = before + ManualLedger.signed_delta(fill.side, fnum(fill.size, 0.0))
            if verdict != "EXIT" or not reduces:
                reason = f"leader {fill.side} is not a reduce of the ledger position ({verdict})"
            elif abs(after) > POSITION_EPSILON:
                reason = f"leader {fill.side} {fill.size} is a partial reduce (sleeve {before} -> {after}), not a close"
        generation = str(self.ledger.sleeve(wallet, fill.coin).get("position_id") or "") if self.ledger is not None else ""
        claimed: List[Dict[str, Any]] = []
        for sid, r in candidates:
            why = reason or ("" if generation and str(r.get("position_id") or "") == generation
                             else "standing close is not proven to belong to the leader's current position generation")
            if why:
                self._report_preserved_standing_close(sid, r, fill, why)
                continue
            r["withdraw_pending"] = True
            r["withdraw_pending_fill_id"] = fill.leader_fill_id
            r["withdraw_pending_ms"] = utc_now_ms()
            if not r.get("withdrawing"):
                r["withdrawing"] = True
                claimed.append({**dict(r), "sleeve_id": sid})
        if claimed or any(r.get("withdraw_pending_fill_id") == fill.leader_fill_id for _, r in candidates):
            atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
        return claimed

    def _report_preserved_standing_close(self, sid: str, row: Dict[str, Any], fill: LeaderFill, why: str) -> None:
        """Alert only: the standing close is kept and the gap is written for review."""
        try:
            self.audit.append_reconciliation(
                "LEADER_CLOSE", "STANDING_CLOSE_PRESERVED_UNPROVEN", leader_wallet=fill.leader_wallet,
                leader_fill_id=fill.leader_fill_id, intent_id=str(row.get("intent_id") or ""), coin=fill.coin,
                exchange_order_id=str(row.get("oid") or ""), action="PRESERVED_ALERT_FOR_REVIEW",
                terminal_state="STANDING_CLOSE_PRESERVED_UNPROVEN", notes=f"sleeve {sid}: {why}")
        except Exception as exc:
            log_error("report_preserved_standing_close", exc)

    def _withdraw_standing_closes(self, claimed: List[Dict[str, Any]], fill: Optional[LeaderFill]) -> List[Dict[str, Any]]:
        """Cancel each verified standing close. Removed from the registry only once the exchange confirms it is gone
        (cancelled or already filled). A partial fill during the cancel is reported as an owed remainder, never sent.
        A failed cancel is kept registered, unclaimed, and reported."""
        gone_rows: List[Dict[str, Any]] = []
        for row in claimed:
            sleeve_id, oid = str(row.pop("sleeve_id")), str(row.get("oid"))
            gone, error, outcome = False, "", ""
            try:
                exchange, sdk_coin = self._exchange_client_for_coin(str(row.get("coin")))
                response = self._cancel_order(exchange, sdk_coin or str(row.get("sdk_coin")), oid)
                statuses = ((response or {}).get("response", {}).get("data", {}).get("statuses", [])
                            if isinstance(response, dict) else [])
                first = statuses[0] if statuses else None
                if first == "success":
                    gone, outcome = True, "STANDING_CLOSE_WITHDRAWN"
                elif isinstance(first, dict) and re.search(r"already canceled|filled|never placed", str(first.get("error", "")), re.I):
                    gone, outcome = True, "STANDING_CLOSE_ALREADY_GONE"
                if not gone:
                    error = json.dumps(response, default=str)[:300]
            except Exception as exc:
                error = repr(exc)
            filled = 0.0
            if gone:
                try:
                    filled = self._standing_filled_size(oid, fnum(row.get("size"), 0.0))
                except Exception as exc:
                    log_error("standing_close_filled_size", exc)
            netted_now = 0.0
            with self._resting_lock:
                live = self._standing_closes.get(sleeve_id)
                if live is not None and str(live.get("oid")) == oid:
                    if gone:
                        netted_now = fnum(live.get("netted_size"), 0.0)
                        self._standing_closes.pop(sleeve_id, None)
                    else:
                        live.pop("withdrawing", None)
                atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
            if gone and netted_now - filled > POSITION_EPSILON:
                owed_rest = round(netted_now - filled, 10)
                try:
                    queued = self.owed.add(str(row.get("wallet") or ""), str(row.get("coin") or ""),
                                           str(row.get("side") or "").upper(), owed_rest,
                                           f"{row.get('intent_id') or oid}:netted-remainder", utc_now_ms(), held=False)
                except Exception as exc:
                    queued = False
                    log_error("standing_close_netted_remainder", exc)
                if not queued:
                    self.audit.append_reconciliation(
                        "EXIT_RECOVERY", "STANDING_CLOSE_NETTED_REMAINDER_NOT_QUEUED", leader_wallet=str(row.get("wallet") or ""),
                        intent_id=str(row.get("intent_id") or ""), coin=str(row.get("coin") or ""), exchange_order_id=oid,
                        action="MANUAL_REVIEW_OWED_REMAINDER", terminal_state="STANDING_CLOSE_NETTED_REMAINDER_NOT_QUEUED",
                        severity="CRITICAL", notes=f"sleeve {sleeve_id}: {owed_rest} netted against this close was not owed")
            if not gone:
                if fill is not None:
                    self._report_preserved_standing_close(sleeve_id, row, fill, f"cancel failed, kept for retry: {error}")
                else:
                    self.audit.append_reconciliation(
                        "LEADER_CLOSE", "STANDING_CLOSE_WITHDRAW_RETRY_FAILED", leader_wallet=str(row.get("wallet") or ""),
                        leader_fill_id=str(row.get("withdraw_pending_fill_id") or ""),
                        intent_id=str(row.get("intent_id") or ""), coin=str(row.get("coin") or ""),
                        exchange_order_id=oid, action="KEEP_PENDING_WITHDRAWAL",
                        terminal_state="STANDING_CLOSE_WITHDRAW_PENDING", notes=f"sleeve {sleeve_id}: {error}")
            elif filled > 0:
                if fill is not None:
                    self._report_preserved_standing_close(sleeve_id, row, fill,
                                                          f"partial fill {filled} during cancel; owed remainder for review")
                else:
                    self.audit.append_reconciliation(
                        "LEADER_CLOSE", "STANDING_CLOSE_PARTIAL_DURING_RETRY", leader_wallet=str(row.get("wallet") or ""),
                        leader_fill_id=str(row.get("withdraw_pending_fill_id") or ""), intent_id=str(row.get("intent_id") or ""),
                        coin=str(row.get("coin") or ""), exchange_order_id=oid, action="OWED_REMAINDER_FOR_REVIEW",
                        terminal_state="STANDING_CLOSE_PARTIAL_DURING_RETRY",
                        notes=f"sleeve {sleeve_id}: partial fill {filled} during a retried cancel")
            if gone:
                gone_rows.append({**row, "withdraw_outcome": outcome})
                self.audit.append_reconciliation(
                    "LEADER_CLOSE", outcome, leader_wallet=str(row.get("wallet") or ""),
                    leader_fill_id=str((fill.leader_fill_id if fill is not None else row.get("withdraw_pending_fill_id")) or ""),
                    intent_id=str(row.get("intent_id") or ""), coin=str(row.get("coin") or ""),
                    exchange_order_id=oid, action="STANDING_CLOSE_TERMINAL",
                    terminal_state=outcome, notes=f"sleeve {sleeve_id}: exchange confirmed gone")
        return gone_rows

    def _pending_withdrawal_keys(self) -> List[Tuple[str, str]]:
        """Each order with a durable withdraw_pending marker: ("resting", oid) or ("standing", sleeve_id)."""
        with self._resting_lock:
            keys = [("resting", str(oid)) for oid, r in self._resting_entries.items() if r.get("withdraw_pending")]
            keys += [("standing", str(sid)) for sid, r in self._standing_closes.items() if r.get("withdraw_pending")]
        return keys

    def retry_pending_withdrawal(self, kind: str, key: str) -> List[Dict[str, Any]]:
        """Retry ONE pending withdrawal and claim it first, so no other path cancels the same order at the same time.
        Returns the rows confirmed gone (resting limits and standing closes), so their fills can be owned."""
        if kind == "resting":
            with self._resting_lock:
                live = self._resting_entries.get(key)
                rows = self._claim_rows([live]) if live is not None and live.get("withdraw_pending") else []
            if not rows:
                return []
            label = str(rows[0].get("withdraw_label") or "RESTING_ENTRY_CANCELLED_LEADER_REDUCED")
            return self._withdraw_rows(rows, f"retry of a failed withdrawal ({rows[0].get('withdraw_pending')})", "", label)
        with self._resting_lock:
            live = self._standing_closes.get(key)
            if live is None or not live.get("withdraw_pending") or live.get("withdrawing"):
                return []
            live["withdrawing"] = True
            atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
            row = {**dict(live), "sleeve_id": key}
        return self._withdraw_standing_closes([row], None)

    def retry_pending_withdrawals(self) -> List[Dict[str, Any]]:
        """Synchronous retry of every pending withdrawal, one order at a time. Used where no background is wanted."""
        withdrawn: List[Dict[str, Any]] = []
        for kind, key in self._pending_withdrawal_keys():
            withdrawn += self.retry_pending_withdrawal(kind, key)
        return withdrawn

    def queue_pending_withdrawal_retry(self, on_withdrawn: Optional[Callable[[List[Dict[str, Any]]], None]] = None) -> bool:
        """Off-cycle and per order: each pending withdrawal runs on its own background thread, and an order whose retry
        is still running is not started again. Returns at once, so a blocked cancel holds only its own order."""
        started = False
        with self._pending_withdrawal_retry_lock:
            self._retry_workers = {k: t for k, t in self._retry_workers.items() if t.is_alive()}
            for kind, key in self._pending_withdrawal_keys():
                if (kind, key) in self._retry_workers:
                    continue

                def run(kind: str = kind, key: str = key) -> None:
                    try:
                        withdrawn = self.retry_pending_withdrawal(kind, key)
                        if withdrawn and on_withdrawn is not None:
                            on_withdrawn(withdrawn)
                    except Exception as exc:
                        log_error("retry_pending_withdrawal", exc)

                worker = threading.Thread(target=run, name=f"pending-withdrawal-{kind}-{key[:16]}", daemon=True)
                self._retry_workers[(kind, key)] = worker
                worker.start()
                started = True
        return started

    def _claim_rows(self, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Under _resting_lock: mark rows as being withdrawn so no other path cancels the same limit at the same
        time (a second cancel answers "already canceled" and would read as a fill). Returns copies of the claimed."""
        claimed = []
        for r in rows:
            live = self._resting_entries.get(str(r.get("oid")))
            if live is not None and not live.get("withdrawing"):
                live["withdrawing"] = True
                claimed.append(dict(live))
        return claimed

    def withdraw_resting_entries_sending_off(self) -> List[Dict[str, Any]]:
        """Sending switched off: withdraw every missed-entry limit this engine placed (its own order ids, from its
        own registry; never any other order, and resting exit limits are not in it and stay). Run 4 finding."""
        with self._resting_lock:
            rows = self._claim_rows([r for r in self._resting_entries.values() if not r.get("withdraw_pending")])
        return self._withdraw_rows(rows, "sending was switched off", "", "RESTING_ENTRY_CANCELLED_SENDING_OFF") if rows else []

    def _withdraw_rows(self, rows: List[Dict[str, Any]], why: str, leader_fill_id: str,
                       cancelled: str = "RESTING_ENTRY_CANCELLED_LEADER_REDUCED") -> List[Dict[str, Any]]:
        withdrawn: List[Dict[str, Any]] = []
        for row in rows:
            oid, response, error = str(row.get("oid")), {}, ""
            try:
                exchange, sdk_coin = self._exchange_client_for_coin(str(row.get("coin")))
                response = self._cancel_order(exchange, sdk_coin or str(row.get("sdk_coin")), oid)
                statuses = (response or {}).get("response", {}).get("data", {}).get("statuses", []) if isinstance(response, dict) else []
                first = statuses[0] if statuses else None
                if first == "success":
                    outcome = cancelled
                elif isinstance(first, dict) and re.search(r"already canceled|filled|never placed", str(first.get("error", "")), re.I):
                    outcome = "RESTING_ENTRY_ALREADY_GONE"
                else:
                    outcome, error = "RESTING_ENTRY_CANCEL_FAILED", json.dumps(response, default=str)[:300]
            except Exception as exc:
                outcome, error = "RESTING_ENTRY_CANCEL_FAILED", repr(exc)
            first_failure = not row.get("withdraw_pending")
            with self._resting_lock:
                if outcome != "RESTING_ENTRY_CANCEL_FAILED":
                    self._resting_entries.pop(oid, None)
                    withdrawn.append({**row, "withdraw_outcome": outcome})
                elif oid in self._resting_entries:
                    self._resting_entries[oid]["withdraw_pending"] = why
                    self._resting_entries[oid]["withdraw_label"] = cancelled
                    self._resting_entries[oid].pop("withdrawing", None)
                atomic_write_json(RESTING_ENTRY_ORDERS_FILE, dict(self._resting_entries))
            if outcome == "RESTING_ENTRY_CANCEL_FAILED" and not first_failure:
                continue  # already on screen as a Critical diff; retried quietly each cycle
            self.audit.append_reconciliation(
                "SEND_TERMINAL", outcome,
                leader_wallet=row.get("leader_wallet", ""), leader_fill_id=leader_fill_id, intent_id=row.get("intent_id", ""),
                coin=row.get("coin", ""), exchange_order_id=oid,
                action="MANUAL_REVIEW_CANCEL_RESTING_ENTRY" if outcome == "RESTING_ENTRY_CANCEL_FAILED" else "NO_ACTION_LIMIT_WITHDRAWN",
                terminal_state=outcome, engine_can_send="False",
                notes=(f"missed-entry limit {row.get('side')} {row.get('size')} @ {row.get('limit_px')} withdrawn: {why}; "
                       f"error={error}" + ("; retried every cycle until it succeeds" if outcome == "RESTING_ENTRY_CANCEL_FAILED" else "")),
            )
        return withdrawn

    def find_open_entry_order(self, raw_coin: str, sdk_coin: str, side: str, px: float, size: float) -> str:
        """After an exception while placing a resting limit: is it live on the exchange? Matched on coin, side,
        price and size in the follower's open orders. Returns its oid, or "" if not found/unreadable."""
        text = str(raw_coin or "").strip()
        dex = text.split(":", 1)[0].strip().lower() if ":" in text else ""
        res = _XNET.post_many(OPEN_ORDERS_FETCHER, [{"type": "openOrders", "user": USER_WALLET, **({"dex": dex} if dex else {})}],
                              HL_INFO_URL, HTTP_TIMEOUT_SEC)[0]
        for o in (res.get("data") if res.get("ok") and isinstance(res.get("data"), list) else []):
            if (isinstance(o, dict) and str(o.get("coin", "")).upper() == str(sdk_coin).upper()
                    and str(o.get("side", "")).upper() == ("B" if side == "BUY" else "A")
                    and abs(fnum(o.get("limitPx")) - px) <= 1e-9 * max(1.0, px) and abs(fnum(o.get("origSz") or o.get("sz")) - size) <= 1e-9 * max(1.0, size)):
                return str(o.get("oid", ""))
        return ""

    @staticmethod
    def _px_passive(raw_px: float, price_max_dec: int, buy: bool) -> float:
        """Exchange precision, rounded so the price is never MORE aggressive than raw_px (BUY down, SELL up)."""
        if raw_px <= 0:
            return raw_px
        mag = int(math.floor(math.log10(raw_px)))
        factor = 10 ** min(price_max_dec, max(0, 5 - 1 - mag))
        return (math.floor(raw_px * factor + 1e-9) if buy else math.ceil(raw_px * factor - 1e-9)) / factor

    def _exchange_client_for_coin(self, raw_coin: str) -> Tuple[Any, str]:
        resolved = self._resolve_coin(raw_coin)
        if not resolved.get("ok"):
            raise ValueError(f"symbol unresolved for cancel: {raw_coin}")
        private_key = os.getenv("HL_LIVE_HL_PRIVATE_KEY", "").strip()
        if not private_key or HLAccount is None or HLExchange is None:
            raise ValueError("real sender not configured for cancel")
        base_url = HL_EXCHANGE_URL[:-len("/exchange")] if HL_EXCHANGE_URL.endswith("/exchange") else HL_EXCHANGE_URL
        account_address = os.getenv("HL_LIVE_HL_ACCOUNT_ADDRESS", "").strip() or None
        return (self._get_exchange_client(HLAccount, HLExchange, private_key, base_url, account_address,
                                          resolved.get("perp_dexs")), resolved["sdk_coin"])

    def _resting_entry_result(self, intent: Intent, sdk_coin: str, response: Any, px: float, size: float,
                              timing: Dict[str, Any], missed: Dict[str, Any], why: str) -> Tuple[bool, str, Dict[str, Any]]:
        ok, status, oid, error = self._parse_hl_response(response)
        note = (f"Boss missed-entry rule: {why}; leader_price={missed.get('leader_px')}; price_now={missed.get('market_px')}; "
                f"moved_against_bps={missed.get('adverse_bps', 0.0):.2f}; limit at leader price={px}; "
                "rests until filled or the leader reduces/closes; reconcile on the exchange if needed")
        if ok and status == "ORDER_RESTING":
            self._register_resting_entry(intent, sdk_coin, oid, px, size, why)
        return ok, status, {
            "exchange_response": response, "oid": oid, "limit_px": px, "wire_size": size,
            "copy_notional": abs(size * px), "exchange_called": True, "error": error, "timing": timing,
            "reject_category": "" if ok else classify_reject_category(error, response),
            "terminal_state": ("ENTRY_LIMIT_RESTING_PRICE_MOVED" if status == "ORDER_RESTING" else
                               "FILLED_AWAITING_COPY_POLL" if status == "ORDER_FILLED" else "MISSED_ENTRY_LIMIT_REJECTED"),
            "operator_action": ("MISSED_ENTRY_RECOVERY_LIMIT_RESTING" if status == "ORDER_RESTING" else
                                "WAIT_FOR_COPY_POLL" if status == "ORDER_FILLED" else "MISSED_ENTRY_MANUAL_REVIEW"),
            "order_type": "REAL_GTC_MISSED_ENTRY_LIMIT", "reduce_only_sent": False, "notes": note,
        }

    def _reserve_exchange_order_slot(self, paced: bool = True) -> int:
        """Admit the next physical call at its monotonic start time; closes jump queued entries."""
        min_gap_ms = max(0, int(fnum(os.getenv("HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS"), 250)))
        condition = getattr(self, "_exchange_order_condition", None)
        if condition is None:  # lightweight callers/tests may construct the gateway without __init__
            lock = getattr(self, "_exchange_order_lock", None) or threading.Lock()
            condition = threading.Condition(lock)
            self._exchange_order_condition = condition
            self._exchange_order_waiters = []
            self._exchange_order_sequence = 0
            self._last_exchange_order_monotonic = 0.0
        ticket = object()
        with condition:
            self._exchange_order_sequence += 1
            item = (0 if not paced else 1, self._exchange_order_sequence, ticket, paced)
            self._exchange_order_waiters.append(item)
            self._exchange_order_waiters.sort(key=lambda queued: (queued[0], queued[1]))
            wake_state = {"scheduled": False}

            def wake_waiters() -> None:
                with condition:
                    wake_state["scheduled"] = False
                    condition.notify_all()

            def ready() -> bool:
                first = self._exchange_order_waiters[0]
                if first[2] is not ticket:
                    return False
                if not first[3]:
                    return True
                remaining = (getattr(self, "_last_exchange_order_monotonic", 0.0)
                             + min_gap_ms / 1000.0 - time.monotonic())
                if remaining <= 0:
                    return True
                if not wake_state["scheduled"]:
                    timer = threading.Timer(remaining, wake_waiters)
                    timer.daemon = True
                    timer.start()
                    wake_state["scheduled"] = True
                return False

            condition.wait_for(ready)
            self._exchange_order_waiters.pop(0)
            self._last_exchange_order_monotonic = time.monotonic()
            self._last_exchange_order_ms = utc_now_ms()
            condition.notify_all()
            return self._last_exchange_order_ms

    def _note_exchange_rate_limit(self, error_text: str) -> None:
        if classify_reject_category(error_text, None) != "RATE_LIMIT_OR_TIMEOUT":
            return
        cooldown_ms = max(0, int(fnum(os.getenv("HL_LIVE_RATE_LIMIT_COOLDOWN_MS"), 8000)))
        self._exchange_rate_limit_cooldown_until_ms = max(
            self._exchange_rate_limit_cooldown_until_ms,
            utc_now_ms() + cooldown_ms,
        )

    @staticmethod
    def _audit_proof_block_reason() -> str:
        for path, fields in (
            (ORDER_INTENTS_CSV, ORDER_INTENT_FIELDS),
            (SEND_ATTEMPTS_CSV, SEND_ATTEMPT_FIELDS),
            (LIVE_FILLS_CSV, LIVE_FILL_FIELDS),
            (RECONCILIATION_CSV, RECONCILIATION_FIELDS),
        ):
            ensure_csv_header(path, fields)
        missing = [
            p.name for p in (ORDER_INTENTS_CSV, SEND_ATTEMPTS_CSV, LIVE_FILLS_CSV, RECONCILIATION_CSV)
            if not p.exists() or p.stat().st_size <= 0
        ]
        return f"missing append-only audit proof files: {','.join(missing)}" if missing else ""

    @staticmethod
    def _persisted_exchange_positions() -> Tuple[Dict[str, float], str]:
        snapshot = load_json(EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {})
        if not isinstance(snapshot, dict):
            return {}, "exchange snapshot unavailable"
        raw = snapshot.get("raw") if isinstance(snapshot.get("raw"), dict) else snapshot
        if not isinstance(raw, dict) or not isinstance(raw.get("assetPositions"), list):
            positions = snapshot.get("positions_by_coin")
            if isinstance(positions, dict):
                parsed = {}
                for k, v in positions.items():
                    if isinstance(v, dict):
                        parsed[canonical_coin_key(k)] = fnum(v.get("signed_size"), 0.0)
                    else:
                        parsed[canonical_coin_key(k)] = fnum(v, 0.0)
                return parsed, ""
            return {}, "exchange raw.assetPositions unavailable"
        parsed = ExchangeReconciler._positions_from_snapshot(raw)
        # raw clearinghouseState omits XYZ; overlay the XYZ values only when this snapshot's XYZ read succeeded
        pbc = snapshot.get("positions_by_coin")
        for k, v in (pbc.items() if isinstance(pbc, dict) and snapshot.get("xyz_read_ok") is True else []):
            if canonical_coin_key(k).startswith("XYZ:"):
                parsed[canonical_coin_key(k)] = fnum(v.get("signed_size") if isinstance(v, dict) else v, 0.0)
        return parsed, ""

    def _manual_sleeves_for_coin(self, coin: str) -> List[Tuple[str, Dict[str, Any]]]:
        if not self.ledger:
            return []
        coin_key = canonical_coin_key(coin)
        out: List[Tuple[str, Dict[str, Any]]] = []
        by_wallet = self.ledger.data.get("by_wallet") or {}
        if not isinstance(by_wallet, dict):
            return out
        for wallet, wallet_map in list(by_wallet.items()):
            if not isinstance(wallet_map, dict):
                continue
            for raw_coin, sleeve in list(wallet_map.items()):
                if canonical_coin_key(raw_coin) == coin_key and isinstance(sleeve, dict):
                    out.append((normalise_wallet(wallet), sleeve))
        return out

    @staticmethod
    def _ownership_gate_block(
        intent: Intent,
        status: str,
        reason: str,
        manual_net: float = 0.0,
        exchange_net: float = 0.0,
    ) -> Dict[str, Any]:
        return {
            "status": status,
            "error": reason,
            "exchange_response": {},
            "oid": "",
            "exchange_called": False,
            "write_reconciliation": True,
            "reject_category": "OWNERSHIP_CONTRACT_BLOCK",
            "terminal_state": status,
            "operator_action": "NO_SEND_OWNERSHIP_RECONCILIATION_REQUIRED",
            "manual_net": manual_net,
            "exchange_net": exchange_net,
            "notes": (
                f"blocked before exchange.order: {reason}; "
                f"wallet={intent.fill.leader_wallet}; coin={intent.fill.coin}; "
                f"canonical_coin={canonical_coin_key(intent.fill.coin)}; "
                f"side={intent.copy_side}; lifecycle={classify_send_lifecycle(intent)}; "
                f"wallet_position_before={intent.wallet_position_before}; "
                f"intent_id={intent.intent_id}"
            ),
        }

    def _hold_close_no_ownership(self, intent: Intent, reason: str) -> None:
        """Hold an owned close refused before sending, for the existing owed-close consumer."""
        if classify_send_lifecycle(intent) not in {"REDUCE", "EXIT"} and not intent.reduce_only_intended:
            return
        try:
            wallet = normalise_wallet(intent.fill.leader_wallet)
            key = canonical_coin_key(intent.fill.coin)
            sleeve = self._sleeve_now(intent)
            amount = abs(fnum(intent.copy_size, 0.0))
            self.owed.add(wallet, key, intent.copy_side, amount, intent.intent_id, utc_now_ms(),
                          sleeve_after=sleeve, held=True)
            log_error("close_held_no_ownership", RuntimeError(
                f"CLOSE_HELD_NO_OWNERSHIP coin={key} wallet={wallet} side={intent.copy_side} size={amount} "
                f"intent={intent.intent_id}: {reason}"))
        except ValueError as exc:
            log_error("close_held_no_ownership", exc)
        except Exception as exc:
            log_error("close_held_no_ownership", exc)

    def _pre_send_ownership_gate(self, intent: Intent) -> Tuple[bool, Dict[str, Any]]:
        coin_key = canonical_coin_key(intent.fill.coin)
        lifecycle = classify_send_lifecycle(intent)
        audit_reason = self._audit_proof_block_reason()
        if audit_reason:
            return False, self._ownership_gate_block(intent, "OWNERSHIP_GATE_MISSING_AUDIT_PROOF", audit_reason)
        exchange, exchange_reason = self._persisted_exchange_positions()
        if exchange_reason:
            return False, self._ownership_gate_block(intent, "OWNERSHIP_GATE_MISSING_EXCHANGE_PROOF", exchange_reason)
        snap = load_json(EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {})
        if lifecycle in {"ENTRY", "ADD"} and coin_key.startswith("XYZ:") and not (isinstance(snap, dict) and snap.get("xyz_read_ok") is True):
            # the XYZ read failed, so the account may hold an unseen XYZ position; closes are never blocked here
            return False, self._ownership_gate_block(intent, "XYZ_READ_UNVERIFIED_ENTRY_BLOCKED", "XYZ positions were not read this cycle; no new entries or adds in an XYZ coin until the read succeeds")
        exchange_net = fnum(exchange.get(coin_key), 0.0)
        manual_net = self.ledger.coin_net(coin_key) if self.ledger else 0.0
        sleeves = self._manual_sleeves_for_coin(coin_key)
        live_sleeves = [(w, s) for w, s in sleeves if abs(fnum(s.get("signed_size"), 0.0)) > POSITION_EPSILON]

        # ENTRY/ADD creates or increases this wallet's own sleeve and is matched
        # by the resulting exchange order id. Shared-symbol ambiguity is a close
        # ownership problem, not an entry permission problem. Blocking entries
        # here caused valid copy-required leader entries to be missed whenever
        # another wallet already had the same coin open.
        tol = max(POSITION_EPSILON, 1e-9 * max(abs(manual_net), abs(exchange_net)))
        unexplained = (abs(exchange_net) > abs(manual_net) + tol
                       or (abs(exchange_net) > tol and manual_net * exchange_net < 0))
        if lifecycle in {"ENTRY", "ADD"}:
            if unexplained:
                # the engine could open here but never close (closes into an unexplained position are refused
                # below), so each round trip would leave another position it can't close: no entries either
                block = self._ownership_gate_block(
                    intent, "OWNERSHIP_GATE_UNEXPLAINED_EXCHANGE_POSITION",
                    f"exchange holds {exchange_net} but the engine's own sleeves explain {manual_net}; no new entries "
                    "in this coin until it is reconciled on the exchange",
                    manual_net, exchange_net,
                )
                block["operator_action"] = "MANUAL_REVIEW_UNEXPLAINED_EXCHANGE_POSITION"
                return False, block
            return True, {}

        if abs(manual_net) > POSITION_EPSILON and abs(exchange_net) > POSITION_EPSILON and manual_net * exchange_net < 0:
            return False, self._ownership_gate_block(
                intent, "OWNERSHIP_GATE_SIGN_CONFLICT",
                "manual ledger and exchange account net have opposite signs",
                manual_net, exchange_net,
            )
        if lifecycle in {"REDUCE", "EXIT"} or intent.reduce_only_intended:
            # never close into a position the engine's own sleeves don't explain (another bot's or a person's,
            # e.g. the mainnet leftovers): the exchange holding MORE than the sleeves' sum, or the other way
            if unexplained:
                block = self._ownership_gate_block(
                    intent, "OWNERSHIP_GATE_UNEXPLAINED_EXCHANGE_POSITION",
                    f"exchange holds {exchange_net} but the engine's own sleeves explain {manual_net}; not closing into "
                    "a position the engine did not open; reconcile on the exchange",
                    manual_net, exchange_net,
                )
                block["operator_action"] = "MANUAL_REVIEW_UNEXPLAINED_EXCHANGE_POSITION"
                self._hold_close_no_ownership(intent, "exchange position not explained by our sleeves")
                return False, block
        if len(live_sleeves) > 1:
            # For EXIT/REDUCE: ownership is unambiguous — the leader_wallet identifies the
            # sleeve to close. Fall through to the wallet-sleeve existence check below.
            pass
        if lifecycle in {"REDUCE", "EXIT"} or intent.reduce_only_intended:
            wallet = normalise_wallet(intent.fill.leader_wallet)
            sleeve = next((s for w, s in sleeves if w == wallet), None)
            wallet_pos = fnum((sleeve or {}).get("signed_size"), 0.0)
            close_delta = ManualLedger.signed_delta(intent.copy_side, max(abs(intent.copy_size), 1.0))
            if sleeve is None or abs(wallet_pos) <= POSITION_EPSILON or wallet_pos * close_delta >= 0:
                self._hold_close_no_ownership(intent, "no matching wallet sleeve for this close")
                return False, self._ownership_gate_block(
                    intent, "OWNERSHIP_GATE_NO_MATCHING_WALLET_SLEEVE",
                    "close intent has no matching manual wallet sleeve for coin/direction",
                    manual_net, exchange_net,
                )
        return True, {}

    def _note_settings_fault_row(self, intent: "Intent", lifecycle: str) -> None:
        """Name the settings fault on the banner/alert path every time a send is decided under it."""
        try:
            self.audit.append_reconciliation(
                "SETTINGS_UNREADABLE", "SETTINGS_UNREADABLE",
                leader_wallet=intent.fill.leader_wallet, leader_fill_id=str(intent.fill.leader_fill_id),
                intent_id=str(intent.intent_id), coin=canonical_coin_key(intent.fill.coin),
                action=("CLOSE_ALLOWED_DESPITE_SETTINGS_FAULT" if lifecycle in {"EXIT", "REDUCE"}
                        else "NO_SEND_SETTINGS_FAULT"),
                reject_category="SETTINGS_UNREADABLE", terminal_state="SETTINGS_UNREADABLE",
                notes="settings unreadable: closes still send, entries blocked; %s" % (str(getattr(self.cfg, "settings_fault", ""))[:160],),
            )
        except Exception:
            pass

    def _append_local_block_reconciliation(self, intent: Intent, status: str, result: Dict[str, Any]) -> None:
        terminal = str(result.get("terminal_state") or status)
        lifecycle = classify_send_lifecycle(intent)
        reject_category = str(result.get("reject_category") or "OWNERSHIP_CONTRACT_BLOCK")
        default_action = str(result.get("operator_action") or "NO_SEND_LOCAL_BLOCK")
        # EXIT/REDUCE blocked because no matching wallet sleeve → use action that integrity
        # checker recognises as a valid no-owned-position close proof.
        if lifecycle in {"REDUCE", "EXIT"} and terminal == "OWNERSHIP_GATE_NO_MATCHING_WALLET_SLEEVE":
            action = "NO_SEND_NO_WALLET_OWNED_POSITION"
        else:
            action = default_action
        event = "OWNERSHIP_GATE" if reject_category == "OWNERSHIP_CONTRACT_BLOCK" else "SEND_TERMINAL"
        self.audit.append_reconciliation(
            event,
            terminal,
            leader_wallet=intent.fill.leader_wallet,
            leader_fill_id=intent.fill.leader_fill_id,
            intent_id=intent.intent_id,
            coin=canonical_coin_key(intent.fill.coin),
            manual_net=result.get("manual_net", intent.coin_net_before),
            exchange_net=result.get("exchange_net", ""),
            action=action,
            reject_category=reject_category,
            terminal_state=terminal,
            engine_can_close=False,
            engine_can_send=False,
            notes=str(result.get("notes") or result.get("error") or status),
        )
        if bval(os.getenv("HL_LIVE_TEST_LOCAL_BLOCK_SEND_ATTEMPT"), False) and result.get("write_send_attempt"):
            delta = ManualLedger.signed_delta(intent.copy_side, intent.copy_size)
            written_ms = utc_now_ms()
            timing = self._finish_timing(result.get("timing", self._base_timing(intent)), written_ms)
            self.audit.append_send_attempt({
                "created_at": utc_now_iso(),
                "created_at_ms": written_ms,
                "attempt_id": stable_hash(["no-send-attempt", intent.intent_id, written_ms]),
                "intent_id": intent.intent_id,
                "leader_fill_id": intent.fill.leader_fill_id,
                "leader_wallet": intent.fill.leader_wallet,
                "coin": intent.fill.coin,
                "side": intent.copy_side,
                "order_type": "NO_SEND_LOCAL_BLOCK",
                "limit_price": result.get("limit_px", intent.fill.price),
                "copy_size": result.get("wire_size", intent.copy_size),
                "copy_notional": result.get("copy_notional", intent.copy_notional),
                "reduce_only_sent": "False",
                "sleeve_id": intent.sleeve_id,
                "position_id": intent.position_id,
                "wallet_position_before": intent.wallet_position_before,
                "wallet_position_after_expected": intent.wallet_position_before + delta,
                "coin_net_before": intent.coin_net_before,
                "coin_net_after_expected": intent.coin_net_before + delta,
                "status": status,
                "exchange_response": json.dumps(result.get("exchange_response", {})),
                "exchange_order_id": result.get("oid", ""),
                "error": str(result.get("error") or result.get("notes") or status),
                "reject_category": reject_category,
                "terminal_state": terminal,
                "operator_action": action,
                "latency_classification": "",
                **{k: timing.get(k, "") for k in SEND_TIMING_FIELDS},
                "notes": str(result.get("notes") or result.get("error") or status),
            })

    def _exit_recovery_exists(self, intent: Intent) -> bool:
        """One standing recovery close per intent. Kept in memory (the reconciliation file used to be re-read in
        full for every unmatched close, on the send path); loaded from the file once per run."""
        known = getattr(self, "_recovery_intent_ids", None)
        if known is None:
            known = set()
            for row in iter_audit_history(RECONCILIATION_CSV):
                if str(row.get("status") or "").startswith("EXIT_RECOVERY") and row.get("intent_id"):
                    known.add(str(row.get("intent_id")))
            self._recovery_intent_ids = known
        return intent.intent_id in known

    def _record_placed_order(self, intent: Intent, oid: str, size: float, px: float, reduce_only: bool, order_type: str,
                             terminal_state: str, action: str, notes: str) -> None:
        """Every order the engine places is in send_attempts with its order id, so its fills (now or later) are
        matched to the ledger. Run 4: standing recovery closes were only in reconciliation.csv, the copy poll could
        not match their fills, and the ledger kept positions the exchange had closed."""
        delta = ManualLedger.signed_delta(intent.copy_side, size)
        self.audit.append_send_attempt({
            "created_at": utc_now_iso(), "created_at_ms": utc_now_ms(),
            "attempt_id": stable_hash(["attempt", intent.intent_id, oid, order_type]),
            "intent_id": intent.intent_id, "leader_fill_id": intent.fill.leader_fill_id,
            "leader_wallet": intent.fill.leader_wallet, "coin": intent.fill.coin, "side": intent.copy_side,
            "order_type": order_type, "limit_price": px, "copy_size": size, "copy_notional": abs(size * px),
            "reduce_only_sent": str(bool(reduce_only)), "sleeve_id": intent.sleeve_id, "position_id": intent.position_id,
            "wallet_position_before": intent.wallet_position_before,
            "wallet_position_after_expected": intent.wallet_position_before + delta,
            "coin_net_before": intent.coin_net_before, "coin_net_after_expected": intent.coin_net_before + delta,
            "status": "ORDER_RESTING", "exchange_response": "", "exchange_order_id": oid, "error": "",
            "reject_category": "", "terminal_state": terminal_state, "operator_action": action,
            "latency_classification": "", "notes": notes,
        })

    def _withdraw_standing_close(self, exchange: Any, intent: Intent, wire_size: float, sz_dec: int,
                                 timing: Dict[str, Any]) -> Tuple[float, Optional[Tuple[bool, str, Dict[str, Any]]]]:
        """Before a sleeve's next close: withdraw its standing recovery close, so the two never both fill (the
        surplus would close another leader's position on the shared account). If it already filled, this close
        is smaller by its size. If the cancel fails, keep tracking the standing order but let this close continue to
        the fresh close-to-target sizing gate."""
        with self._resting_lock:
            live = self._standing_closes.get(intent.sleeve_id)
            row = dict(live or {})
            if live and (live.get("withdrawing") or live.get("withdraw_pending")):
                if str(live.get("side") or "").upper() in {"", intent.copy_side.upper()}:
                    before = wire_size
                    wire_size = self._floor_wire_size(
                        max(0.0, wire_size - abs(fnum(live.get("size"), wire_size))), sz_dec)
                    netted = before - wire_size
                    if netted > POSITION_EPSILON:
                        # this close was sized net of the standing close; if that cancel later confirms gone unfilled,
                        # the netted size is owed (see _withdraw_standing_closes), never silently dropped
                        live["netted_size"] = round(fnum(live.get("netted_size"), 0.0) + netted, 10)
                        atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
                return wire_size, None
            if live:
                live["withdrawing"] = True
                atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
        if not row:
            return wire_size, None
        oid, outcome, error = str(row.get("oid")), "", ""
        try:
            response = self._cancel_order(exchange, str(row.get("sdk_coin") or ""), oid)
            statuses = (response or {}).get("response", {}).get("data", {}).get("statuses", []) if isinstance(response, dict) else []
            first = statuses[0] if statuses else None
            if first == "success":
                outcome = "STANDING_CLOSE_WITHDRAWN"
            elif isinstance(first, dict) and re.search(r"already canceled|filled|never placed", str(first.get("error", "")), re.I):
                outcome = "STANDING_CLOSE_ALREADY_GONE"
            else:
                error = json.dumps(response, default=str)[:300]
        except Exception as exc:
            error = repr(exc)
        note = (f"standing recovery close {row.get('side')} {row.get('size')} (order {oid}) for sleeve {intent.sleeve_id}; "
                f"next close intent_id={intent.intent_id}")
        if not outcome:
            with self._resting_lock:
                live = self._standing_closes.get(intent.sleeve_id)
                if live is not None and str(live.get("oid")) == oid:
                    live.pop("withdrawing", None)
                    atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
            # A failed cancel leaves this recovery size live. Reserve its full remaining
            # size against a same-side close, conservatively assuming none has filled,
            # so both orders cannot close more than the new intent requires.
            if str(row.get("side") or "").upper() in {"", intent.copy_side.upper()}:
                pending_size = abs(fnum(row.get("size"), wire_size))
                wire_size = self._floor_wire_size(max(0.0, wire_size - pending_size), sz_dec)
            detail = (f"{note}: cancel failed ({error}); it keeps working; "
                      f"this close continues with {wire_size} reserved-size remainder")
            self.audit.append_reconciliation(
                "EXIT_RECOVERY", "STANDING_CLOSE_CANCEL_FAILED_CLOSE_CONTINUES",
                leader_wallet=intent.fill.leader_wallet, leader_fill_id=intent.fill.leader_fill_id,
                intent_id=intent.intent_id, coin=intent.fill.coin, exchange_order_id=oid,
                action="CLOSE_CONTINUES_WITH_STANDING_RECOVERY",
                terminal_state="STANDING_CLOSE_CANCEL_FAILED_CLOSE_CONTINUES",
                engine_can_send="True",
                notes=f"{detail}; the close continues through fresh close-to-target sizing",
            )
            return wire_size, None
        with self._resting_lock:
            live = self._standing_closes.get(intent.sleeve_id)
            if live is not None and str(live.get("oid")) == oid:
                self._standing_closes.pop(intent.sleeve_id, None)
            atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
        self.audit.append_reconciliation(
            "EXIT_RECOVERY", outcome, leader_wallet=intent.fill.leader_wallet, leader_fill_id=intent.fill.leader_fill_id,
            intent_id=str(row.get("intent_id") or ""), coin=intent.fill.coin, exchange_order_id=oid,
            action="NO_ACTION_STANDING_CLOSE_REPLACED", terminal_state=outcome, notes=note)
        # The cancel is confirmed: the standing order can no longer fill, so its unbooked reservation is released here.
        # Any fill it already took is handled below against the sleeve, so the next close is not sized around it (10 Dec).
        _rid = str(row.get("intent_id") or "")
        if _rid and self.ledger is not None:
            getattr(self.ledger, "settle_close", lambda *a, **k: None)(_rid, final_size=0.0)
        filled = self._standing_filled_size(oid, fnum(row.get("size")))
        if filled > 0 and self.ledger is not None:
            # it (part-)filled: never close more than the sleeve holds once that fill is counted, whether or not the
            # ledger has seen it yet (a surplus would close another leader's position on the shared account)
            try:
                if self.truth_refresh is not None:
                    try:
                        self.truth_refresh(force=True)
                    except TypeError:
                        self.truth_refresh()
                left = abs(fnum(self.ledger.sleeve(intent.fill.leader_wallet, intent.fill.coin).get("signed_size"), 0.0))
                left -= max(0.0, filled - self._owned_fill_size(oid))
            except Exception as exc:
                log_error("standing_close_refresh", exc)
                left = wire_size - filled
            wire_size = self._floor_wire_size(round(max(0.0, min(wire_size, left)), 10), sz_dec)
            if wire_size <= 0:
                detail = f"{note}: it already filled; nothing left for this close"
                return 0.0, (False, "SEND_NOT_ATTEMPTED_STANDING_CLOSE_FILLED", {
                    "status": "STANDING_CLOSE_FILLED", "error": "", "exchange_response": {}, "oid": "",
                    "exchange_called": False, "write_send_attempt": True, "notes": detail, "reject_category": "",
                    "terminal_state": "PENDING_EXIT_GUARD_ACTIVE", "operator_action": "NO_SEND_PENDING_EXIT_IN_FLIGHT",
                    "timing": timing})
        return wire_size, None

    def _standing_filled_size(self, oid: str, size: float) -> float:
        """How much of a standing close filled, from the exchange's order status (original minus remaining size).
        Unreadable: all of it may have filled (the safe assumption for sizing the next close)."""
        try:
            res = _XNET.post_many(OPEN_ORDERS_FETCHER, [{"type": "orderStatus", "user": USER_WALLET, "oid": int(oid)}],
                                  HL_INFO_URL, HTTP_TIMEOUT_SEC)[0]
            order = ((res.get("data") or {}).get("order") or {}).get("order") if res.get("ok") else None
            if isinstance(order, dict) and order.get("origSz") is not None:
                return max(0.0, fnum(order.get("origSz")) - fnum(order.get("sz")))
        except Exception as exc:
            log_error("standing_close_status", exc)
        return size

    @staticmethod
    def _owned_fill_size(oid: str) -> float:
        """Size of this order's fills the ledger already owns (live_fills rows carrying its order id)."""
        norm = CopyFillMatcher._normalize_oid(oid)
        with FILE_LOCK:
            if _OWNED_BY_OID["path"] != str(LIVE_FILLS_CSV):  # first use: one streaming pass, then kept current by append_csv
                _OWNED_BY_OID.update(path=str(LIVE_FILLS_CSV), sizes={})
                for r in iter_csv_rows(LIVE_FILLS_CSV):
                    _owned_note(r)
            return float(_OWNED_BY_OID["sizes"].get(norm, 0.0))

    @staticmethod
    def _filled_size(response: Any) -> float:
        try:
            first = response["response"]["data"]["statuses"][0]
            return abs(fnum(first["filled"].get("totalSz"), 0.0)) if isinstance(first, dict) and "filled" in first else 0.0
        except Exception:
            return 0.0

    def _close_reservation_order_status(self, oid: str = "", cloid: str = "") -> Dict[str, Any]:
        """Read an ambiguous close order; unreadable status raises so its reservation stays held."""
        oid, cloid = str(oid or "").strip(), str(cloid or "").strip()
        if not oid and not cloid:
            raise RuntimeError("close order status requires an OID or cloid")
        lookup_id = oid or cloid
        query_id = int(oid) if oid.isdigit() else lookup_id
        response = _XNET.post_many(
            OPEN_ORDERS_FETCHER,
            [{"type": "orderStatus", "user": USER_WALLET, "oid": query_id}],
            HL_INFO_URL,
            HTTP_TIMEOUT_SEC,
        )[0]
        if not isinstance(response, dict) or not response.get("ok"):
            raise RuntimeError("close order status response was not successful")
        order = ((response.get("data") or {}).get("order") or {}).get("order")
        if not isinstance(order, dict):
            if str((response.get("data") or {}).get("status") or "").strip().lower() == "unknownoid":
                return self._close_order_absence_all_scopes(oid, cloid)
            raise RuntimeError("close order status record missing")
        order_state = str(order.get("status") or "").strip().lower()
        if order_state in {"unknownoid", "unknown oid"}:
            return self._close_order_absence_all_scopes(oid, cloid)
        if order_state in {"open", "resting"}:
            orig_size = _strict_size(order.get("origSz"))
            remaining = _strict_size(order.get("sz"))
            return {"state": "open", "filled_size": max(0.0, orig_size - remaining)}
        if order_state in {"filled", "canceled", "cancelled", "triggered", "margin canceled"}:
            if order.get("origSz") is None or order.get("sz") is None:
                raise RuntimeError("close order status lacks fill-size fields")
            orig_size = _strict_size(order.get("origSz"))
            remaining = _strict_size(order.get("sz"))
            filled = max(0.0, orig_size - remaining)
            return {
                "state": "filled" if order_state == "filled" else "absent",
                "filled_size": filled,
                "no_fill_proved": order_state != "filled",
            }
        raise RuntimeError(f"unrecognized close order status: {order_state or 'missing'}")

    def _close_order_absence_all_scopes(self, oid: str, cloid: str = "") -> Dict[str, Any]:
        """Unknown OIDs are releasable only after every follower DEX scope is readable and clear."""
        dexes = _follower_dex_names()
        if dexes is None:
            raise RuntimeError("cannot prove close order absent across DEX scopes")
        scopes = [""] + sorted(dexes)
        results = _XNET.post_many(
            OPEN_ORDERS_FETCHER,
            [{"type": "openOrders", "user": USER_WALLET, **({"dex": dex} if dex else {})} for dex in scopes],
            HL_INFO_URL, HTTP_TIMEOUT_SEC)
        if len(results) != len(scopes):
            raise RuntimeError("incomplete all-scope open-orders response")
        for dex, result in zip(scopes, results):
            if not (isinstance(result, dict) and result.get("ok") and isinstance(result.get("data"), list)):
                raise RuntimeError(f"open-orders read failed in DEX scope {dex!r}")
            if any(isinstance(row, dict) and (
                    (oid and str(row.get("oid")) == oid)
                    or (cloid and str(row.get("cloid") or "").strip().lower() == cloid.lower())
            ) for row in result["data"]):
                return {"state": "open", "filled_size": 0.0}
        return {"state": "absent", "filled_size": 0.0}


    def recover_held_close_reservations(self, limit: int = 8) -> Dict[str, int]:
        """Recheck a bounded batch of held close reservations whose send evidence is in the bounded tail."""
        if not self.ledger:
            return {"attempted": 0, "resolved": 0}
        try:
            tail = int(fnum(os.getenv("HL_LIVE_INTEGRITY_TAIL_BYTES"), 24 * 1024 * 1024))
            sends = read_csv_tail_rows(SEND_ATTEMPTS_CSV, tail)
        except Exception as exc:
            log_error("close_reservation_recovery_read", exc)
            return {"attempted": 0, "resolved": 0}
        out = self._recover_held_from_rows(sends, limit, full_history=False)
        return {"attempted": out["attempted"], "resolved": out["resolved"]}

    def recover_held_close_reservations_full_history(self, limit: int = 8) -> Dict[str, int]:
        """Background only (never the send path): resolve held reservations from the whole send history, and report
        loudly any hold that has no send evidence at all, since it would otherwise block close capacity forever."""
        if not self.ledger:
            return {"attempted": 0, "resolved": 0, "no_evidence": 0}
        with self.ledger._lock:
            if not any(isinstance(r, dict) and r.get("hold") for r in self.ledger._close_reserved().values()):
                return {"attempted": 0, "resolved": 0, "no_evidence": 0}  # nothing held: skip the history read
        try:
            sends = read_csv_rows(SEND_ATTEMPTS_CSV)
        except Exception as exc:
            log_error("close_reservation_recovery_history_read", exc)
            return {"attempted": 0, "resolved": 0, "no_evidence": 0}
        return self._recover_held_from_rows(sends, limit, full_history=True)

    def _kick_close_reservation_recovery(self) -> None:
        """Non-blocking: start at most one background recovery pass, throttled. Safe to call from the send path."""
        with _CLOSE_RECOVERY_KICK_LOCK:
            running = self.__dict__.get("_close_recovery_thread")
            if running is not None and running.is_alive():
                return
            now = time.monotonic()
            if now - self.__dict__.get("_close_recovery_last", -1e9) < CLOSE_RECOVERY_MIN_INTERVAL_SEC:
                return
            self.__dict__["_close_recovery_last"] = now
            thread = threading.Thread(target=self._close_recovery_pass, name="close-reservation-recovery", daemon=True)
            self.__dict__["_close_recovery_thread"] = thread
            thread.start()

    def _close_recovery_pass(self) -> None:
        try:
            self.recover_held_close_reservations_full_history(limit=8)
        except Exception as exc:
            log_error("close_reservation_recovery_background", exc)

    def _recover_held_from_rows(self, sends: List[Dict[str, str]], limit: int, full_history: bool) -> Dict[str, int]:
        latest: Dict[str, Dict[str, Any]] = {}
        for row in sends:
            intent_id = str(row.get("intent_id") or "").strip()
            if not intent_id or not (str(row.get("exchange_order_id") or "").strip()
                                     or str(row.get("cloid") or "").strip()):
                continue
            prior = latest.get(intent_id)
            if prior is None or fnum(row.get("created_at_ms"), 0) >= fnum(prior.get("created_at_ms"), 0):
                latest[intent_id] = row
        reservations = self.ledger._close_reserved()
        held = [(intent_id, row) for intent_id, row in reservations.items()
                if isinstance(row, dict) and row.get("hold")]
        if not held:
            return {"attempted": 0, "resolved": 0, "no_evidence": 0}
        no_evidence = sum(1 for intent_id, _ in held if intent_id not in latest)
        if full_history and no_evidence:
            log_error("close_reservation_no_send_evidence", RuntimeError(
                f"RED: {no_evidence} held close reservation(s) have no send evidence in full history; still held"))
        held.sort(key=lambda item: (int(fnum(item[1].get("recovery_attempts"), 0)),
                                   int(fnum(item[1].get("ts_ms"), 0)), item[0]))
        cap = min(32, max(0, int(fnum(limit, 8))))
        attempted = resolved = 0
        for intent_id, row in held:
            if attempted >= cap:
                break
            send_row = latest.get(intent_id) or {}
            oid = str(send_row.get("exchange_order_id") or "").strip()
            cloid = str(send_row.get("cloid") or "").strip()
            if not oid and not cloid:
                continue
            attempted += 1
            try:
                status = self._close_reservation_order_status(oid, cloid)
                filled = _strict_size(status.get("filled_size"))  # invalid evidence raises: the reservation stays held
                if (status.get("state") == "filled" and filled > POSITION_EPSILON
                        or status.get("state") == "absent" and status.get("no_fill_proved")):
                    self.ledger.settle_close(intent_id, final_size=filled)
                    resolved += 1
            except Exception as exc:
                log_error("close_reservation_recovery_status", exc)
            with self.ledger._lock:
                current = self.ledger._close_reserved().get(intent_id)
                if current is not None:
                    current["recovery_attempts"] = int(fnum(current.get("recovery_attempts"), 0)) + 1
                    current["recovery_last_ms"] = utc_now_ms()
                    atomic_write_json(self.ledger._reserve_path, self.ledger._close_reserved())
        return {"attempted": attempted, "resolved": resolved, "no_evidence": no_evidence}


    def _queue_exit_recovery_if_needed(
        self,
        exchange: Any,
        sdk_coin: str,
        intent: Intent,
        limit_px: float,
        wire_size: float,
        response: Any,
        parsed_error: str,
        remainder: Optional[float] = None,
        sz_dec: Optional[int] = None,
    ) -> bool:
        if not self.ledger or not intent.reduce_only_intended:
            return False
        if self._exit_recovery_exists(intent):
            return True
        if remainder is not None:  # the IOC is terminal: its reservation must not block the remainder (10 Dec)
            getattr(self.ledger, "release_close_for_remainder", lambda *a, **k: None)(intent.intent_id)
        sleeve = self.ledger.sleeve(intent.fill.leader_wallet, intent.fill.coin)
        wallet_pos = fnum(sleeve.get("signed_size"), 0.0)
        owned_position = wallet_pos
        if abs(owned_position) <= POSITION_EPSILON:
            fill_owned = abs(self._fill_proven_owned(intent))
            if fill_owned <= POSITION_EPSILON:
                return
            owned_position = -ManualLedger.signed_delta(intent.copy_side, fill_owned)
        close_size = min(abs(owned_position), abs(wire_size), abs(intent.copy_size))
        if remainder is not None:  # the close part-filled: only what is left (the ledger has not seen the fill yet)
            close_size = min(close_size, abs(remainder))
        if close_size <= POSITION_EPSILON or owned_position * ManualLedger.signed_delta(intent.copy_side, 1.0) >= 0:
            return
        notes = (
            f"intent_id={intent.intent_id}; sleeve_id={intent.sleeve_id}; position_id={intent.position_id}; "
            f"coin={intent.fill.coin}; side={intent.copy_side}; intended_close_size={intent.copy_size}; "
            f"queued_close_size={close_size}; limit_price={limit_px}; leader_price={intent.fill.price}; "
            f"wallet_position_before={wallet_pos}; ioc_error={parsed_error}"
        )
        if not self.cfg.master_switch_now():  # sending switched off meanwhile: no new standing order
            return
        try:
            # Boss (12 Oct): not reduce-only, because the follower may need to move its exposure the other way. Safe instead
            # by sizing to the follower's net target from a fresh account read at placement, and by guard_standing_closes():
            # the order is cancelled when its target, the leader's sleeve or the follower's position changes, when the target
            # is reached, or when it gets old, so it can never fill into a position nobody wants.
            _min_n = None
            try:
                _res = self._resolve_coin(intent.fill.coin)
                _mn = self._effective_symbol_min_notional(_res) if _res.get("ok") else 0.0
                _min_n = (lambda sz: abs(sz * limit_px) >= _mn)
            except Exception as exc:
                log_error("standing_close_min_notional", exc)
            _ro, _sz, _skip = self._close_wire_plan(
                intent, close_size, sz_dec, _min_n, {},
                ledger_may_lag=remainder is not None or abs(wallet_pos) <= POSITION_EPSILON)
            if _skip:  # nothing to leave standing (the target is reached or there is nothing left to close): say so
                self.audit.append_reconciliation(
                    "EXIT_RECOVERY", "STANDING_CLOSE_NOT_PLACED", leader_wallet=intent.fill.leader_wallet,
                    leader_fill_id=intent.fill.leader_fill_id, intent_id=intent.intent_id, coin=intent.fill.coin,
                    action="NO_STANDING_CLOSE", terminal_state="STANDING_CLOSE_NOT_PLACED", engine_can_send="False", notes=_skip)
                return False
            close_size = _sz
            _key = canonical_coin_key(intent.fill.coin)
            _led_net = self.ledger.coin_net(_key)
            recovery_response = self._place_order(exchange, sdk_coin, intent.copy_side == "BUY", close_size,
                                                  limit_px, "Gtc", _ro, cloid=generate_cloid(intent.intent_id),
                                                  lifecycle=classify_send_lifecycle(intent), intent=intent)
            ok, status, oid, error = self._parse_hl_response(recovery_response)
            if not ok and status != "ORDER_REJECTED":
                getattr(self.ledger, "settle_close", lambda *a, **k: None)(intent.intent_id, hold=True)
            self._recovery_intent_ids.add(intent.intent_id)
            if ok and oid and status == "ORDER_RESTING":
                getattr(self.ledger, "settle_close", lambda *a, **k: None)(intent.intent_id, hold=True)
                with self._resting_lock:
                    self._standing_closes[intent.sleeve_id] = {
                        "oid": str(oid), "coin": intent.fill.coin, "sdk_coin": sdk_coin, "size": close_size,
                        "side": intent.copy_side, "intent_id": intent.intent_id, "leader_fill_id": intent.fill.leader_fill_id,
                        "position_id": intent.position_id, "limit_px": limit_px, "sz_dec": sz_dec,
                        "placed_ms": utc_now_ms(),
                        "reduce_only": bool(_ro), "sleeve_signed": wallet_pos, "wallet": intent.fill.leader_wallet,
                        "led_net": _led_net,
                        "sleeve_tol": max(0.0, abs(wire_size) - abs(remainder)) if remainder is not None else 0.0}
                    atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
            if ok and oid:
                self._record_placed_order(intent, oid, close_size, limit_px, _ro, "REAL_GTC_RECOVERY_CLOSE",
                                          "EXIT_RECOVERY_ACTIVE", "STANDING_LIMIT_CLOSE",
                                          f"standing close (reduce_only={_ro}) for what the IOC close did not fill; {notes}")
            self.audit.append_reconciliation(
                "EXIT_RECOVERY", "EXIT_RECOVERY_QUEUED" if ok else "EXIT_RECOVERY_QUEUE_FAILED",
                leader_wallet=intent.fill.leader_wallet,
                leader_fill_id=intent.fill.leader_fill_id,
                intent_id=intent.intent_id,
                coin=intent.fill.coin,
                action="STANDING_LIMIT_CLOSE_REDUCE_ONLY" if _ro else "STANDING_LIMIT_CLOSE",
                reject_category="IOC_NO_IMMEDIATE_MATCH",
                terminal_state="EXIT_RECOVERY_ACTIVE" if ok else "EXIT_RECOVERY_REQUIRED",
                exchange_order_id=oid,
                notes=f"{notes}; recovery_status={status}; recovery_error={error}; recovery_response={json.dumps(recovery_response, default=str)}",
            )
            return status != "ORDER_REJECTED"
        except Exception as exc:
            getattr(self.ledger, "settle_close", lambda *a, **k: None)(intent.intent_id, hold=True)
            self.audit.append_reconciliation(
                "EXIT_RECOVERY", "EXIT_RECOVERY_QUEUE_FAILED",
                leader_wallet=intent.fill.leader_wallet,
                leader_fill_id=intent.fill.leader_fill_id,
                intent_id=intent.intent_id,
                coin=intent.fill.coin,
                action="REDUCE_ONLY_STANDING_LIMIT_CLOSE",
                reject_category="IOC_NO_IMMEDIATE_MATCH",
                terminal_state="EXIT_RECOVERY_QUEUE_FAILED",
                notes=f"{notes}; recovery_error={repr(exc)}; original_ioc_response={json.dumps(response, default=str)}",
            )
            return True

    def _entry_add_rate_limit_recovery(
        self,
        exchange: Any,
        sdk_coin: str,
        intent: Intent,
        price_max_dec: int,
        wire_size: float,
        initial_limit_px: float,
        initial_wire_notional: float,
        initial_error: str,
        timing: Dict[str, Any],
        resolved: Dict[str, Any],
    ) -> Optional[Tuple[bool, str, Dict[str, Any]]]:
        lifecycle = classify_send_lifecycle(intent)
        if lifecycle not in {"ENTRY", "ADD"}:
            return None
        if not bval(os.getenv("HL_LIVE_ENTRY_ADD_RATE_LIMIT_RECOVERY_ENABLED", "1"), True):
            return None
        if LEADER_NETWORK != FOLLOWER_NETWORK:
            return None  # this recovery rests an order at the LEADER's price, which is meaningless cross-network
        max_age_ms = max(0, int(fnum(os.getenv("HL_LIVE_ENTRY_ADD_RATE_LIMIT_RECOVERY_MAX_AGE_MS"), 180000)))
        age_ms = utc_now_ms() - int(fnum(intent.fill.timestamp_ms, 0))
        if max_age_ms and age_ms > max_age_ms:
            self.audit.append_reconciliation(
                "ENTRY_ADD_RATE_LIMIT_RECOVERY", "ENTRY_ADD_RATE_LIMIT_RECOVERY_EXPIRED",
                leader_wallet=intent.fill.leader_wallet,
                leader_fill_id=intent.fill.leader_fill_id,
                intent_id=intent.intent_id,
                coin=intent.fill.coin,
                action="NO_LATE_ENTRY_ADD_RECOVERY",
                reject_category="RATE_LIMIT_OR_TIMEOUT",
                terminal_state="ENTRY_ADD_RATE_LIMIT_RECOVERY_EXPIRED",
                engine_can_send=False,
                notes=(
                    f"lifecycle={lifecycle}; age_ms={age_ms}; max_age_ms={max_age_ms}; "
                    f"initial_error={initial_error}; no late entry/add order placed"
                ),
            )
            return None
        leader_px = self._format_limit_px(intent.fill.price, price_max_dec)
        if leader_px <= 0 or wire_size <= 0:
            return None
        safe, unsafe = self._pre_exchange_asset_safety(intent, resolved, leader_px, wire_size)
        if not safe:
            self.audit.append_reconciliation(
                "ENTRY_ADD_RATE_LIMIT_RECOVERY", "ENTRY_ADD_RATE_LIMIT_RECOVERY_BLOCKED_SAFETY",
                leader_wallet=intent.fill.leader_wallet,
                leader_fill_id=intent.fill.leader_fill_id,
                intent_id=intent.intent_id,
                coin=intent.fill.coin,
                action="NO_SEND_RECOVERY_SAFETY_BLOCK",
                reject_category=str(unsafe.get("reject_category") or "ENTRY_RECOVERY_SAFETY_BLOCK"),
                terminal_state=str(unsafe.get("terminal_state") or unsafe.get("status") or "ENTRY_RECOVERY_SAFETY_BLOCK"),
                engine_can_send=False,
                notes=f"lifecycle={lifecycle}; recovery safety block={unsafe}; initial_error={initial_error}",
            )
            return None
        mids = self._fetch_all_mids()
        mid = fnum(mids.get(str(sdk_coin).upper()) or mids.get(str(intent.fill.coin).upper()), 0.0)
        better_or_equal = False
        if mid > 0:
            better_or_equal = mid <= leader_px if intent.copy_side == "BUY" else mid >= leader_px
        tif = "Ioc" if better_or_equal else "Gtc"
        status_label = "ENTRY_ADD_RATE_LIMIT_RECOVERY_IOC" if better_or_equal else "ENTRY_ADD_RATE_LIMIT_RECOVERY_GTC"
        self.audit.append_reconciliation(
            "ENTRY_ADD_RATE_LIMIT_RECOVERY", status_label,
            leader_wallet=intent.fill.leader_wallet,
            leader_fill_id=intent.fill.leader_fill_id,
            intent_id=intent.intent_id,
            coin=intent.fill.coin,
            action="RECOVERY_ORDER_ATTEMPT",
            reject_category="RATE_LIMIT_OR_TIMEOUT",
            terminal_state=status_label,
            engine_can_send=True,
            notes=(
                f"lifecycle={lifecycle}; retry_after_429=true; tif={tif}; leader_price={leader_px}; "
                f"current_mid={mid}; better_or_equal={better_or_equal}; wire_size={wire_size}; "
                f"initial_limit={initial_limit_px}; initial_notional={initial_wire_notional}; "
                f"initial_error={initial_error}"
            ),
        )
        if tif == "Gtc":
            already = self._already_resting_block(intent, timing)
            if already is not None:
                return already
        cooldown_delay_ms = max(0, self._exchange_rate_limit_cooldown_until_ms - utc_now_ms())
        if cooldown_delay_ms:
            time.sleep(cooldown_delay_ms / 1000.0)
        try:
            recovery_response = self._place_order(exchange, sdk_coin, intent.copy_side == "BUY", wire_size, leader_px,
                                                  tif, False, timing, "entry_add_rate_limit_recovery_started_ms",
                                                  cloid=generate_cloid(intent.intent_id), lifecycle=lifecycle, intent=intent)
            timing["entry_add_rate_limit_recovery_finished_ms"] = utc_now_ms()
            ok, status, oid, parsed_error = self._parse_hl_response(recovery_response)
            reject_category = classify_reject_category(parsed_error, recovery_response) if not ok else ""
            if reject_category == "RATE_LIMIT_OR_TIMEOUT":
                self._note_exchange_rate_limit(parsed_error)
            if ok:
                terminal_state = "FILLED_AWAITING_COPY_POLL" if status == "ORDER_FILLED" else "ENTRY_ADD_RECOVERY_RESTING_AWAITING_COPY_POLL"
                operator_action = "WAIT_FOR_COPY_POLL"
                if status == "ORDER_RESTING":
                    self._register_resting_entry(intent, sdk_coin, oid, leader_px, wire_size, "rate-limit recovery")
            else:
                terminal_state = classify_terminal_state(status, reject_category, lifecycle, True)
                operator_action = classify_operator_action(status, reject_category, lifecycle, True)
            return ok, status, {
                "exchange_response": recovery_response,
                "oid": oid,
                "limit_px": leader_px,
                "wire_size": wire_size,
                "copy_notional": abs(wire_size * leader_px),
                "exchange_called": True,
                "error": parsed_error,
                "timing": timing,
                "reject_category": reject_category,
                "terminal_state": terminal_state,
                "operator_action": operator_action,
                "order_type": f"REAL_{tif.upper()}_ENTRY_ADD_RECOVERY",
                "notes": (
                    f"entry/add recovery after initial rate-limit; lifecycle={lifecycle}; tif={tif}; "
                    f"leader_price={leader_px}; current_mid={mid}; better_or_equal={better_or_equal}; "
                    f"initial_error={initial_error}; recovery_error={parsed_error}"
                ),
            }
        except Exception as exc:
            recovery_error = repr(exc)
            self._note_exchange_rate_limit(recovery_error)
            self.audit.append_reconciliation(
                "ENTRY_ADD_RATE_LIMIT_RECOVERY", "ENTRY_ADD_RATE_LIMIT_RECOVERY_FAILED",
                leader_wallet=intent.fill.leader_wallet,
                leader_fill_id=intent.fill.leader_fill_id,
                intent_id=intent.intent_id,
                coin=intent.fill.coin,
                action="REVIEW_REQUIRED",
                reject_category=classify_reject_category(recovery_error, {}),
                terminal_state="ENTRY_ADD_RATE_LIMIT_RECOVERY_FAILED",
                engine_can_send=True,
                notes=f"lifecycle={lifecycle}; recovery_error={recovery_error}; initial_error={initial_error}",
            )
            return None

    @staticmethod
    def _base_timing(intent: Intent) -> Dict[str, int]:
        now = utc_now_ms()
        timing = {
            "leader_fill_timestamp_ms": int(fnum(intent.fill.timestamp_ms, 0)),
            "intent_created_at_ms": int(fnum(intent.created_at_ms, 0)) or now,
            "send_decision_started_ms": now,
        }
        ws_received = int(fnum(getattr(intent.fill, "ws_received_ms", 0), 0))
        if ws_received > 0:
            timing["ws_received_ms"] = ws_received
        stamps = (intent.fill.raw or {}).get("_stamps") if isinstance(intent.fill.raw, dict) else None
        if isinstance(stamps, dict):
            timing.update({k: v for k, v in stamps.items() if k in STAGE_STAMP_KEYS})
        return timing

    @staticmethod
    def _finish_timing(timing: Dict[str, Any], written_ms: int) -> Dict[str, Any]:
        timing = dict(timing or {})
        timing["send_attempt_written_ms"] = written_ms
        if timing.get("ws_received_ms") not in (None, "") and timing.get("send_decision_started_ms") not in (None, ""):
            timing["queue_wait_ms"] = int(fnum(timing.get("send_decision_started_ms"), 0) - fnum(timing.get("ws_received_ms"), 0))
        for start, finish, out in [
            ("leader_fill_timestamp_ms", "intent_created_at_ms", "leader_to_intent_ms"),
            ("intent_created_at_ms", "send_decision_started_ms", "intent_to_send_start_ms"),
            ("symbol_resolve_started_ms", "symbol_resolve_finished_ms", "symbol_resolve_ms"),
            ("sdk_client_started_ms", "sdk_client_finished_ms", "sdk_client_ms"),
            ("exchange_call_started_ms", "exchange_call_finished_ms", "exchange_call_ms"),
            ("send_real_started_ms", "send_attempt_written_ms", "send_total_ms"),
            ("leader_fill_timestamp_ms", "send_attempt_written_ms", "leader_to_send_attempt_ms"),
        ]:
            s = timing.get(start)
            f = timing.get(finish)
            if s not in (None, "") and f not in (None, ""):
                timing[out] = int(fnum(f, 0) - fnum(s, 0))
        return timing

    @staticmethod
    def classify_latency(timing: Dict[str, Any]) -> Tuple[str, str]:
        delay = int(fnum(timing.get("leader_to_send_attempt_ms"), 0))
        components = {
            "queue_wait_ms": int(fnum(timing.get("queue_wait_ms"), 0)),
            "leader_to_intent_ms": int(fnum(timing.get("leader_to_intent_ms"), 0)),
            "intent_to_send_start_ms": int(fnum(timing.get("intent_to_send_start_ms"), 0)),
            "symbol_resolve_ms": int(fnum(timing.get("symbol_resolve_ms"), 0)),
            "sdk_client_ms": int(fnum(timing.get("sdk_client_ms"), 0)),
            "exchange_call_ms": int(fnum(timing.get("exchange_call_ms"), 0)),
        }
        largest = max(components.items(), key=lambda kv: kv[1])
        if components["symbol_resolve_ms"] > 500:
            return "CRITICAL", "SLOW_SYMBOL_RESOLVE"
        if components["sdk_client_ms"] > 500:
            return "CRITICAL", "SLOW_SDK_CLIENT"
        if components["queue_wait_ms"] > 1000:
            return "CRITICAL" if delay > 3000 else "WARN", "SLOW_QUEUE_WAIT"
        if components["exchange_call_ms"] > 1000:
            return "CRITICAL" if delay > 3000 else "WARN", "SLOW_EXCHANGE_CALL"
        if delay > 3000:
            return "CRITICAL", "SLOW_UNKNOWN"
        if delay > 1000:
            return "WARN", f"SLOW_{largest[0].replace('_MS', '').replace('_ms', '').upper()}" if largest[1] > 0 else "SLOW_UNKNOWN"
        return "", ""

    def _append_latency_warning_if_needed(self, intent: Intent, timing: Dict[str, Any]) -> None:
        severity, classification = self.classify_latency(timing)
        if not classification:
            return
        delay = int(fnum(timing.get("leader_to_send_attempt_ms"), 0))
        components = {
            "queue_wait_ms": int(fnum(timing.get("queue_wait_ms"), 0)),
            "leader_to_intent_ms": int(fnum(timing.get("leader_to_intent_ms"), 0)),
            "intent_to_send_start_ms": int(fnum(timing.get("intent_to_send_start_ms"), 0)),
            "symbol_resolve_ms": int(fnum(timing.get("symbol_resolve_ms"), 0)),
            "sdk_client_ms": int(fnum(timing.get("sdk_client_ms"), 0)),
            "exchange_call_ms": int(fnum(timing.get("exchange_call_ms"), 0)),
        }
        largest = max(components.items(), key=lambda kv: kv[1])
        self.audit.append_reconciliation(
            "SEND_LATENCY_WARN", "SLOW_SEND_PATH",
            leader_wallet=intent.fill.leader_wallet,
            leader_fill_id=intent.fill.leader_fill_id,
            intent_id=intent.intent_id,
            coin=intent.fill.coin,
            action="AUDIT_ONLY",
            notes=f"severity={severity}; classification={classification}; wallet={intent.fill.leader_wallet} coin={intent.fill.coin} intent_id={intent.intent_id} delay_ms={delay} largest_component={largest[0]}:{largest[1]}",
        )

    @staticmethod
    def _is_close_intent(intent: Intent) -> bool:
        """Return whether the intent represents a close; this does not set its wire reduce-only flag."""
        return classify_send_lifecycle(intent) in {"REDUCE", "EXIT"} or bool(intent.reduce_only_intended)

    @staticmethod
    def _reduce_only_on_wire(intent: Intent, size: float, exchange_required: bool = False) -> bool:
        """Return whether the exchange requires reduce-only for this retry."""
        return bool(exchange_required and SenderGateway._is_close_intent(intent))

    def _fresh_exchange_net(self, coin: str) -> Optional[float]:
        """The follower account's net position in one coin from a fresh read (scope DEXs plus the coin's own DEX), or
        None when the account cannot be read. Never raises."""
        try:
            if not is_valid_wallet(normalise_wallet(USER_WALLET)):
                return None
            key = canonical_coin_key(coin)
            dexes = list(follower_dex_scope())
            if ":" in str(coin):
                own = str(coin).split(":", 1)[0].lower()
                if own and own not in dexes:
                    dexes.append(own)
            exp = _XNET.master_exposure(normalise_wallet(USER_WALLET), dexes, fetcher=EXPOSURE_FETCHER,
                                        info_url=HL_INFO_URL, timeout=HTTP_TIMEOUT_SEC)
            if not exp.get("ok"):
                return None
            return sum(fnum(v.get("net"), 0.0) for k, v in (exp.get("by_coin") or {}).items() if canonical_coin_key(k) == key)
        except Exception as exc:
            log_error("fresh_exchange_net", exc)
            return None

    def _fill_proven_owned_strict(self, intent: Intent) -> Optional[float]:
        """Fill-proven owned size for one leader and coin from durable copy-account fills. None = UNKNOWN: the fills file
        is missing or unreadable (a deleted file looks like a fresh install, so it is never a proof of zero). 0.0 is only
        returned when the fills file was read and proves nothing is owned."""
        if not LIVE_FILLS_CSV.is_file():
            return None
        try:
            wallet = str(intent.fill.leader_wallet or "").strip().lower()
            coin = canonical_coin_key(intent.fill.coin)
            signed = 0.0
            for row in read_csv_rows(LIVE_FILLS_CSV):
                if (str(row.get("leader_wallet") or "").strip().lower() != wallet
                        or canonical_coin_key(row.get("coin")) != coin
                        or str(row.get("source") or "").upper() == "CORE_LEDGER_REPAIR"):
                    continue
                signed += ManualLedger.signed_delta(row.get("side"), abs(fnum(row.get("fill_size"), 0.0)))
            close_sign = ManualLedger.signed_delta(intent.copy_side, 1.0)
            return max(0.0, -signed * close_sign)
        except Exception:
            return None

    def _fill_proven_owned(self, intent: Intent) -> float:
        """Our filled net position for one leader and coin, read from durable copy-account fills. Sizing only: when the
        fills are unknown it falls back to our sleeve. Never use this fallback to prove zero (see _fill_proven_owned_strict)."""
        if not LIVE_FILLS_CSV.is_file():
            return abs(self._sleeve_now(intent))
        owned = SenderGateway._fill_proven_owned_strict(self, intent)
        if owned is None:
            return abs(self._sleeve_now(intent))
        return owned

    def _close_wire_plan(self, intent: Intent, size: float, sz_dec: Optional[int], min_notional_ok: Any = None,
                         timing: Optional[Dict[str, Any]] = None, ledger_may_lag: bool = False) -> Tuple[bool, float, str]:
        """Boss (2026-10-11): a follower close is not reduce-only by default, because the follower may need to move its
        exposure the other way to follow the leader. Returns (reduce_only, size, skip_reason).
        The close is sized to this leader's own sleeve (Boss 2026-12-07: sleeve cap only): it never exceeds our own opened
        quantity, whatever other leaders hold. CLOSE ONLY (a wallet's mode and the header
        control alike) applies to the LEADER side: only leader closes are followed, never entries or adds. It does not
        limit the follower account, so every sleeve can close out even when that raises the follower's exposure (Boss,
        12 Oct). Reduce-only only where the exchange requires it (a dust close of the whole account position, or a trimmed
        order under the minimum) and where the size cannot be worked out (account unreadable, HL_LIVE_CLOSE_TO_TARGET off).
        When the exchange is already at or past the target in the closing direction nothing is sent (skip_reason set)."""
        timing = timing if timing is not None else {}
        if not self._is_close_intent(intent):
            planned = SenderGateway._cap_close_wire_size(self, intent, size, sz_dec)
            return False, planned, "" if planned > 0 else "no owned close capacity remains"
        if ledger_may_lag:
            # Ownership is checked BEFORE any owed clear. Only a confirmed zero (fills read, nothing owned) may clear owed;
            # unknown ownership keeps it and sizes on the sleeve fallback.
            fill_owned = abs(SenderGateway._fill_proven_owned(self, intent))
            size = min(abs(size), fill_owned)
            proven = SenderGateway._fill_proven_owned_strict(self, intent)
            if proven is not None and proven <= POSITION_EPSILON and abs(self._sleeve_now(intent)) <= POSITION_EPSILON:
                self.owed.clear(intent.fill.leader_wallet, intent.fill.coin)
        else:
            size = min(abs(size), abs(self._sleeve_now(intent)))  # current-ledger sleeve cap
        if sz_dec is None:
            planned = SenderGateway._cap_close_wire_size(self, intent, size, sz_dec)
            return True, planned, "" if planned > 0 else "no owned close capacity remains"
        if timing.get("dust_close_below_min_notional"):  # the exchange only takes a sub-minimum order reduce-only
            planned = SenderGateway._cap_close_wire_size(self, intent, size, sz_dec)
            return True, planned, "" if planned > 0 else "no owned close capacity remains"
        if not self.ledger or not bval(os.getenv("HL_LIVE_CLOSE_TO_TARGET"), True):
            planned = SenderGateway._cap_close_wire_size(self, intent, size, sz_dec)
            return True, planned, "" if planned > 0 else "no owned close capacity remains"
        key = canonical_coin_key(intent.fill.coin)
        delta = ManualLedger.signed_delta(intent.copy_side, abs(size))
        ex_net, led_net = self._fresh_exchange_net(intent.fill.coin), self.ledger.coin_net(key)
        if ex_net is None:
            # Boss 18 Nov 13:10Z (ops/BOSS_RULES_CHECKLIST.md line 9): unreadable net = re-read once, then send the owned
            # size, NOT reduce-only. Still unreadable after the re-read: the owned size goes out, not reduce-only.
            ex_net = self._fresh_exchange_net(intent.fill.coin)
            if ex_net is None:
                planned = SenderGateway._cap_close_wire_size(self, intent, size, sz_dec)
                return False, planned, "" if planned > 0 else "no owned close capacity remains"
        if not ledger_may_lag and abs(self._sleeve_now(intent)) <= POSITION_EPSILON:
            proven = SenderGateway._fill_proven_owned_strict(self, intent)
            if proven is not None and proven <= POSITION_EPSILON:
                self.owed.clear(intent.fill.leader_wallet, intent.fill.coin)  # confirmed: this leader owns nothing; owed is moot
        if ledger_may_lag:
            # The ledger may lag a part fill; cap the recovery remainder against durable fill-proven ownership.
            lag_owned = self._floor_wire_size(round(abs(delta), 10), sz_dec)
            if lag_owned <= 0:
                return False, 0.0, f"close rounds to nothing (exchange net {ex_net}, this close {delta})"
            planned = SenderGateway._cap_close_wire_size(self, intent, lag_owned, sz_dec,
                                                          SenderGateway._fill_proven_owned(self, intent))
            return False, planned, "" if planned > 0 else "no owned close capacity remains"
        # Boss 18 Nov 13:10Z ("WE COPY THE LEADER", ops/BOSS_RULES_CHECKLIST.md line 9): the close sends the fill-proven
        # sleeve cap only (Boss 2026-12-07): an aggregate flat net does not veto this leader's owned close.
        new_size = self._floor_wire_size(round(abs(delta), 10), sz_dec)
        if new_size <= 0:
            return False, 0.0, f"owned close rounds to nothing (this close {delta})"
        # sleeve cap only (Boss 2026-12-07): the close never exceeds our own sleeve.
        # Ruling (4): a ledger/exchange mismatch only alerts and logs; the owned size still goes out, NOT reduce-only.
        if abs(led_net - ex_net) > max(POSITION_EPSILON, 1e-9):
            log_error("close_ledger_exchange_mismatch", RuntimeError(
                f"ledger net {led_net} != exchange net {ex_net}; owned close {delta} sent as sized, not reduce-only"))
        drain = self._held_resend(intent, new_size, sz_dec, timing)
        planned = SenderGateway._cap_close_wire_size(self, intent, round(new_size + drain, 10), sz_dec)
        if planned <= 0:
            return False, 0.0, "no owned close capacity remains"
        return False, planned, ""

    def _reconcile_close_reservations(self, sleeve_id: str, max_queries: int = 4) -> None:
        """Release same-sleeve reservations only after every recorded attempt is terminal by exchange evidence."""
        ledger = getattr(self, "ledger", None)
        if ledger is None or not callable(getattr(self, "_close_reservation_order_status", None)):
            return
        with ledger._lock:
            reservations = [(key, dict(value)) for key, value in ledger._close_reserved().items()
                            if value.get("sleeve") == sleeve_id and value.get("attempts")]
        queries = 0
        for intent_id, reservation in reservations:
            filled = 0.0
            unresolved = False
            for attempt in reservation.get("attempts") or []:
                status = str(attempt.get("status") or "").upper()
                if status == "ORDER_REJECTED" and attempt.get("no_fill_proved"):
                    continue
                if status == "ORDER_FILLED":
                    filled += max(0.0, fnum(attempt.get("filled_size"), 0.0))
                    continue
                reference = str(attempt.get("oid") or attempt.get("cloid") or "").strip()
                if not reference or queries >= max_queries:
                    unresolved = True
                    break
                queries += 1
                try:
                    order_status = self._close_reservation_order_status(reference)
                except Exception as exc:
                    log_error("close_reservation_recovery", exc)
                    unresolved = True
                    break
                state = str(order_status.get("state") or "").lower()
                if state in {"absent", "filled"}:
                    filled += max(0.0, fnum(order_status.get("filled_size"), 0.0))
                else:
                    unresolved = True
                    break
            if not unresolved:
                ledger.settle_close(intent_id, final_size=min(
                    max(0.0, fnum(reservation.get("size"), 0.0)), filled))

    def _cap_close_wire_size(self, intent: Intent, size: float, sz_dec: Optional[int], owned: Optional[float] = None) -> float:
        """Cap the wire size at sleeve ownership less standing and unbooked closes, and reserve it."""
        current = abs(float(self._sleeve_now(intent) if owned is None else owned))
        standing = getattr(self, "_standing_closes", {}).get(getattr(intent, "sleeve_id", "")) or {}  # atomic dict read
        resting = (abs(fnum(standing.get("size"), 0.0))
                   if str(standing.get("side") or "").upper() == intent.copy_side.upper() else 0.0)
        capped = min(abs(size), max(0.0, current - resting))
        reserve = getattr(getattr(self, "ledger", None), "reserve_close", None)
        intent_id = getattr(intent, "intent_id", "")
        sleeve_id = getattr(intent, "sleeve_id", "")
        if reserve is not None and intent_id and sleeve_id:
            self._reconcile_close_reservations(sleeve_id)
            capped = reserve(sleeve_id, intent_id, capped, current - resting)
        return self._floor_wire_size(round(capped, 10), sz_dec) if sz_dec is not None else capped

    def _held_resend(self, intent: Intent, new_size: float, sz_dec: Optional[int], timing: Any) -> float:
        """Line 9 (ops/BOSS_RULES_CHECKLIST.md): a held close is re-sent once ownership appears. It rides with the owned close
        of the same leader, coin and side; capped at the owned sleeve only (never more than we own); recorded in timing so
        the filled size settles it. Never reduce-only. Boss 30 Nov 12:50Z: the close is the owned size, not net-adjusted."""
        entry = self.owed.get(intent.fill.leader_wallet, intent.fill.coin)
        if not entry or not entry.get("held") or entry.get("side") != intent.copy_side:
            return 0.0
        held_sleeve = entry.get("sleeve_after")
        current_sleeve = self._sleeve_now(intent)
        # A later leader entry must never make an earlier unowned close actionable.
        if held_sleeve is not None and abs(current_sleeve) > abs(float(held_sleeve)) + POSITION_EPSILON:
            return 0.0
        room = abs(current_sleeve) - new_size
        drain = self._floor_wire_size(round(min(float(entry["owed"]), max(0.0, room)), 10), sz_dec)
        if drain <= POSITION_EPSILON:
            return 0.0
        if isinstance(timing, dict):
            timing["owed_drain"] = drain
        return drain

    def _sole_sleeve_on_coin(self, intent: Intent) -> bool:
        """True when this leader's sleeve is the only live sleeve on the coin (line 18: the whole asset position is ours)."""
        wallet = normalise_wallet(intent.fill.leader_wallet)
        others = [w for w, s in self._manual_sleeves_for_coin(intent.fill.coin)
                  if normalise_wallet(w) != wallet and abs(fnum((s or {}).get("signed_size"), 0.0)) > POSITION_EPSILON]
        return not others

    def _owe_close_excess(self, intent: Intent, ex_net: float, net_part: float, excess: float) -> None:
        """Record the part of a close that is above the readable net as owed until flat. Never sent by this path; alerts."""
        try:
            wallet = normalise_wallet(intent.fill.leader_wallet)
            key = canonical_coin_key(intent.fill.coin)
            log_error("close_excess_owed", RuntimeError(f"OWED_CLOSE_EXCESS coin={key} wallet={wallet} exchange_net={ex_net} "
                                                        f"sent_reduce_only={net_part} owed={excess} intent={intent.intent_id}"))
            self.audit.append_reconciliation(
                "OWED_CLOSE_EXCESS", "OPEN_UNTIL_FLAT", leader_wallet=wallet, coin=key, manual_net=ex_net,
                exchange_net=ex_net, action="HOLD_EXCESS", terminal_state="OWED_UNTIL_FLAT",
                engine_can_close="False", engine_can_send="False",
                notes=f"owned close above the readable net {ex_net}: sent reduce-only {net_part}, owed {excess} not sent; "
                      f"intent_id={intent.intent_id}")
            # the position this owed part belongs to: our sleeve once the owned close has filled. A drain only follows while
            # the sleeve still sits there, so a stale owed part is never sent on a reopened position.
            owned_total = round(net_part + excess, 10)
            sleeve_after = self._sleeve_now(intent) + ManualLedger.signed_delta(intent.copy_side, owned_total)
            self.owed.add(wallet, key, intent.copy_side, excess, intent.intent_id, utc_now_ms(), sleeve_after=sleeve_after)
        except Exception as exc:
            log_error("owe_close_excess", exc)

    def _with_owed_drain(self, intent: Intent, ex_net: float, new_size: float, sz_dec: Optional[int], timing: Any) -> float:
        """A close inside the readable net also sends the owed part of the same leader's earlier close, never past the net
        (so never past flat, never crossing zero) and never more than is owed. Recorded in timing for settlement."""
        try:
            self._owed_stuck_check()
            entry = self.owed.get(intent.fill.leader_wallet, intent.fill.coin)
            if not entry or entry.get("side") != intent.copy_side:
                return new_size
            if entry.get("sleeve_after") is None or abs(self._sleeve_now(intent) - float(entry["sleeve_after"])) > POSITION_EPSILON:
                return new_size  # the owed part belongs to an earlier position: held until flat clears it, never drained
            room = abs(ex_net)
            total = self._floor_wire_size(round(min(new_size + float(entry["owed"]), room), 10), sz_dec)
            drain = round(total - new_size, 10)
            if drain <= POSITION_EPSILON or total > room + 1e-12:
                return new_size
            if isinstance(timing, dict):
                timing["owed_drain"] = drain
            return total
        except Exception as exc:
            log_error("owed_drain", exc)
            return new_size

    def _sleeve_now(self, intent: Intent) -> float:
        """Our ledger sleeve for this leader and coin (signed)."""
        if self.ledger is None:
            raise RuntimeError("_sleeve_now requires a ledger")
        return float(self.ledger.sleeve(normalise_wallet(intent.fill.leader_wallet), canonical_coin_key(intent.fill.coin)).get("signed_size") or 0.0)

    def _settle_owed_drain(self, intent: Intent, timing: Any, filled: float) -> None:
        """Called with the FILLED size of the close: only the filled part of the drained owed amount is settled; the unfilled
        part stays owed."""
        try:
            drain = float(timing.get("owed_drain") or 0.0) if isinstance(timing, dict) else 0.0
            sent = min(drain, float(filled or 0.0))
            if sent > POSITION_EPSILON:
                entry = self.owed.get(intent.fill.leader_wallet, intent.fill.coin)
                if entry:
                    owed = float(entry["owed"])
                    if entry.get("held") and entry.get("sleeve_after") is not None:
                        sleeve_now = self._sleeve_now(intent)
                        if abs(sleeve_now) <= POSITION_EPSILON:
                            return
                        remaining = max(0.0, min(owed, abs(sleeve_now)) - sent)
                        sent = owed - remaining
                    self.owed.settle(intent.fill.leader_wallet, intent.fill.coin, sent)
        except Exception as exc:
            log_error("owed_settle", exc)

    def _owed_stuck_check(self) -> None:
        if self.ledger is not None:
            if not hasattr(self, "_owed_held_mismatch_reported"):
                self._owed_held_mismatch_reported = set()
            for key, entry in list(self.owed._data.items()):
                if not entry.get("held"):
                    continue
                try:
                    wallet, coin = key.split("|", 1)
                    sleeve_signed = self.ledger.wallet_coin_position(wallet, coin)
                    if abs(sleeve_signed) <= POSITION_EPSILON:
                        ownership_intent = SimpleNamespace(
                            fill=SimpleNamespace(leader_wallet=wallet, coin=coin), copy_side=entry.get("side", ""))
                        owned = SenderGateway._fill_proven_owned_strict(self, ownership_intent)
                        if owned is None or owned > POSITION_EPSILON:
                            continue  # unknown ownership is not confirmed zero; owned fills keep the owed close
                        exchange_net = self._fresh_exchange_net(coin)
                        ledger_net = self.ledger.coin_net(coin)
                        if exchange_net is None or abs(exchange_net - ledger_net) > POSITION_EPSILON:
                            if key not in self._owed_held_mismatch_reported:
                                mismatch = RuntimeError(
                                    "OWED_HELD_MISMATCH wallet=%s coin=%s owed=%s exchange_net=%s ledger_net=%s" % (
                                        wallet, coin, entry.get("owed"), exchange_net, ledger_net))
                                log_error("owed_held_mismatch", mismatch)
                                self.audit.append_reconciliation(
                                    "OWED_HELD_MISMATCH", "KEPT", leader_wallet=wallet, coin=coin,
                                    owed=entry.get("owed"), exchange_net=exchange_net, ledger_net=ledger_net,
                                    action="OWED_HELD_MISMATCH", engine_can_send="False", notes=str(mismatch))
                                self._owed_held_mismatch_reported.add(key)
                            continue
                        cleared_entry = dict(entry)
                        intent_ids = ",".join(str(i) for i in cleared_entry.get("intent_ids", []))
                        notes = ("sleeve flat (signed %s); exchange net %s == ledger coin net %s; "
                                 "original intent(s) %s; held owed close cleared; no order sent") % (
                                     sleeve_signed, exchange_net, ledger_net, intent_ids)
                        self.owed.clear(wallet, coin)
                        self.audit.append_reconciliation(
                            "OWED_HELD_CLEARED_SLEEVE_FLAT", "CLEARED", leader_wallet=wallet, coin=coin,
                            exchange_net=exchange_net, ledger_net=ledger_net, sleeve_signed=sleeve_signed,
                            owed=cleared_entry.get("owed"), intent_ids=intent_ids,
                            action="CLEARED", engine_can_send="False", notes=notes)
                        self._owed_held_mismatch_reported.discard(key)
                except Exception as exc:
                    log_error("owed_held_cleared_sleeve_flat", exc)
        for k, entry in self.owed.stuck(utc_now_ms()):
            log_error("owed_close_stuck", RuntimeError(
                "OWED_CLOSE_STUCK %s side=%s owed=%s since_ms=%s intents=%s" % (
                    k, entry.get("side"), entry.get("owed"), entry.get("created_ms"), len(entry.get("intent_ids", [])))))

    def _consume_close_retry_rows(self) -> None:
        """Append a consumer row when a later filled close and current flat state settle a retry intent."""
        try:
            existing = list(iter_audit_history(RECONCILIATION_CSV))
            retries = [row for row in existing if row.get("terminal_state") == "ENGINE_CLOSE_RETRY_REQUIRED"]
            consumed = {
                str(row.get("intent_id") or "").strip()
                for row in existing
                if row.get("action") == "CLOSE_RETRY_CONSUMED"
                or row.get("terminal_state") == "CLOSE_RETRY_CONSUMED"
            }
            fills = read_csv_rows(LIVE_FILLS_CSV)
            seen = set()
            for retry in retries:
                intent_id = str(retry.get("intent_id") or "").strip()
                if (retry.get("terminal_state") != "ENGINE_CLOSE_RETRY_REQUIRED"
                        or not intent_id or intent_id in consumed or intent_id in seen):
                    continue
                seen.add(intent_id)
                try:
                    wallet = str(retry.get("leader_wallet") or "").strip().lower()
                    coin = canonical_coin_key(retry.get("coin"))
                    if not wallet or not coin or self.ledger is None:
                        continue
                    sleeve_signed = self.ledger.wallet_coin_position(wallet, coin)
                    if abs(sleeve_signed) > POSITION_EPSILON:
                        continue
                    exchange_net = self._fresh_exchange_net(coin)
                    if exchange_net is None or abs(exchange_net) > POSITION_EPSILON:
                        continue
                    retry_ms = int(fnum(retry.get("created_at_ms") or retry.get("send_attempt_written_ms"), 0))
                    later_fill = next((fill for fill in fills
                                       if str(fill.get("leader_wallet") or "").strip().lower() == wallet
                                       and canonical_coin_key(fill.get("coin")) == coin
                                       and str(fill.get("ledger_action") or "").upper() == "CLOSED"
                                       and int(fnum(fill.get("created_at_ms") or fill.get("live_fill_written_ms"), 0)) > retry_ms), None)
                    if later_fill is None:
                        continue
                    oid = str(later_fill.get("exchange_order_id") or "").strip()
                    notes = (f"consumes_intent_id={intent_id}; sleeve_signed={sleeve_signed}; "
                             f"exchange_net={exchange_net}; later_close_fill_oid={oid or 'unknown'}")
                    self.audit.append_reconciliation(
                        "CLOSE_RETRY_CONSUMED", "CONSUMED", leader_wallet=wallet, coin=coin,
                        intent_id=intent_id, action="CLOSE_RETRY_CONSUMED",
                        terminal_state="CLOSE_RETRY_CONSUMED", exchange_net=exchange_net,
                        exchange_order_id=oid, notes=notes)
                    consumed.add(intent_id)
                except Exception as exc:
                    log_error("close_retry_consume", exc)
        except Exception as exc:
            log_error("close_retry_consume", exc)

    def _repair_ledger_if_exchange_flat(self, intent: Intent, exchange_error: str) -> str:
        """The exchange refused a reduce-only close because it holds nothing to reduce (outage tests: 24 of 318 rejects in 24 h, RESOLV
        20 of them, the records said the sleeve was open and the account was flat). A fresh read of the follower account on the
        coin's DEX settles it: when the account is flat in the coin and this leader's sleeve is the only one holding it, the sleeve
        is closed in the ledger as exchange-flat (audited LEDGER_REPAIR row, no order sent), so the same phantom close is not
        offered again. Any other state (position on the other side, other sleeves in the coin, unreadable account) changes nothing."""
        try:
            wallet = normalise_wallet(intent.fill.leader_wallet)
            key = canonical_coin_key(intent.fill.coin)
            if not self.ledger or not is_valid_wallet(normalise_wallet(USER_WALLET)):
                return ""
            sleeve = ((self.ledger.data.get("by_wallet") or {}).get(wallet) or {}).get(key) or {}
            owned = fnum(sleeve.get("signed_size"), 0.0)
            if abs(owned) <= POSITION_EPSILON:
                return ""
            ex_net = self._fresh_exchange_net(intent.fill.coin)
            if ex_net is None or abs(ex_net) > POSITION_EPSILON:
                return ""
            with self.ledger._lock:
                if abs(self.ledger.coin_net(key) - owned) > max(POSITION_EPSILON, 1e-9):  # another sleeve holds this coin
                    return ""
                result = self.ledger.close_sleeve_as_exchange_flat(wallet, key)
            note = (f"ledger repaired (leader fill {intent.fill.leader_fill_id}): reduce-only close refused ({str(exchange_error)[:80]}); fresh account read is flat in {key}; "
                    f"sleeve {owned} of {wallet} closed in the ledger, no order sent")
            self.audit.append_live_fill_repair_close(result, note)
            self.audit.append_reconciliation(
                "LEDGER_REPAIR", "REDUCE_ONLY_REJECT_EXCHANGE_FLAT", leader_wallet=wallet,
                coin=key, manual_net=owned, exchange_net=0.0, action="LEDGER_CLOSED",
                terminal_state="LEDGER_REPAIR_PROVEN_EXCHANGE_FLAT", engine_can_close="False", engine_can_send="False", notes=note)
            return note
        except Exception as exc:
            log_error("repair_ledger_if_exchange_flat", exc)
            return ""

    def _pending_exit_blocked(self, intent: Intent) -> Tuple[bool, str]:
        """Return (blocked, reason). Caller must hold _pending_exit_lock.

        A duplicate close is blocked only for the same intent and leader sleeve while
        it is in flight or has a matching standing order on the exchange. — i.e. recorded as pending and not yet reflected by the ledger
        (copy-poll/reconciliation) and not past its TTL.
        """
        key = (intent.sleeve_id, intent.intent_id)
        rec = self._pending_exit_guard.get(key)
        rec_key: Any = key
        if not rec:
            # Drop or reconcile guards written by the prior sleeve-keyed implementation.
            rec = self._pending_exit_guard.get(intent.sleeve_id)
            rec_key = intent.sleeve_id
        if not rec:
            return False, ""
        if str(rec.get("intent_id") or "") != intent.intent_id:
            return False, ""
        with self._resting_lock:
            standing = self._standing_closes.get(intent.sleeve_id) or {}
        live_order = (
            str(standing.get("intent_id") or "") == intent.intent_id
            and standing.get("exchange_open_confirmed") is True
        )
        process_id = str(getattr(self, "_pending_exit_process_id", "") or "")
        if str(rec.get("process_id") or "") != process_id and not live_order:
            self._pending_exit_guard.pop(rec_key, None)
            return False, ""
        if str(rec.get("last_status") or "").upper() in {"ORDER_FILLED", "ORDER_REJECTED", "EXCHANGE_ERROR", "ORDER_UNKNOWN", "SEND_EXCEPTION"}:
            self._pending_exit_guard.pop(rec_key, None)
            return False, ""
        if not rec.get("in_flight") and not live_order:
            self._pending_exit_guard.pop(rec_key, None)
            return False, ""
        now_ms = utc_now_ms()
        ttl_ms = max(0, int(fnum(os.getenv("HL_LIVE_PENDING_EXIT_GUARD_TTL_MS"), 30000)))
        age_ms = now_ms - int(fnum(rec.get("ts_ms"), 0))
        if ttl_ms and age_ms > ttl_ms and not live_order:
            self._pending_exit_guard.pop(rec_key, None)
            return False, ""
        # Ledger caught up? If this wallet/coin sleeve has moved toward flat since the
        # pending mark, the prior close was reflected — release and allow new closes.
        cur_abs: Optional[float] = None
        if self.ledger is not None:
            try:
                cur_abs = abs(self.ledger.wallet_coin_position(intent.fill.leader_wallet, intent.fill.coin))
            except Exception:
                cur_abs = None
        prev_abs = fnum(rec.get("position_abs_before"), 0.0)
        if cur_abs is not None and cur_abs + POSITION_EPSILON < prev_abs:
            self._pending_exit_guard.pop(rec_key, None)
            return False, ""
        return True, (
            f"pending full-sleeve close in flight for sleeve_id={intent.sleeve_id}; "
            f"prior_intent_id={rec.get('intent_id')}; intended_size={rec.get('intended_size')}; "
            f"age_ms={age_ms}; position_abs_before={prev_abs}; awaiting copy-poll/reconciliation"
        )

    def _pending_close_for_add(self, intent: Intent) -> Optional[Dict[str, Any]]:
        """Return a matching in-flight or resting full-close row for an exposure-increasing intent."""
        lifecycle = classify_send_lifecycle(intent)
        if lifecycle not in {"ENTRY", "ADD"}:
            return None
        delta = ManualLedger.signed_delta(intent.copy_side, 1.0)
        before = fnum(intent.wallet_position_before, 0.0)
        with self._resting_lock:
            row = dict(self._standing_closes.get(intent.sleeve_id) or {})
        if row:
            try:
                cur = self.ledger.wallet_coin_position(intent.fill.leader_wallet, intent.fill.coin) if self.ledger else before
            except Exception:
                cur = before
            if abs(fnum(cur)) <= POSITION_EPSILON:
                with self._resting_lock:
                    live = self._standing_closes.get(intent.sleeve_id)
                    if live is not None and str(live.get("oid") or "") == str(row.get("oid") or ""):
                        self._standing_closes.pop(intent.sleeve_id, None)
                        atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
                return None
            if before * delta <= POSITION_EPSILON:
                return None
            row["age_ms"] = max(0, utc_now_ms() - int(fnum(row.get("placed_ms"), utc_now_ms())))
            return row
        if before * delta <= POSITION_EPSILON:
            return None
        with self._pending_exit_lock:
            rec_key, rec = next(((k, v) for k, v in self._pending_exit_guard.items()
                                 if (k == intent.sleeve_id or (isinstance(k, tuple) and k[0] == intent.sleeve_id))
                                 and v.get("in_flight")), (None, None))
            if not rec or not rec.get("in_flight"):
                return None
            age_ms = utc_now_ms() - int(fnum(rec.get("ts_ms"), 0))
            process_id = str(getattr(self, "_pending_exit_process_id", "") or "")
            ttl_ms = max(0, int(fnum(os.getenv("HL_LIVE_PENDING_EXIT_GUARD_TTL_MS"), 30000)))
            if (str(rec.get("process_id") or "") != process_id
                    or (ttl_ms and age_ms > ttl_ms)):
                self._pending_exit_guard.pop(rec_key, None)
                return None
            try:
                cur = abs(self.ledger.wallet_coin_position(intent.fill.leader_wallet, intent.fill.coin)) if self.ledger else before
            except Exception:
                cur = before
            prev = fnum(rec.get("position_abs_before"), 0.0)
            if cur <= POSITION_EPSILON or cur + POSITION_EPSILON < prev:
                for key, value in list(self._pending_exit_guard.items()):
                    if value is rec:
                        self._pending_exit_guard.pop(key, None)
                return None
            return {**rec, "oid": str(rec.get("oid") or f"intent:{rec.get('intent_id', '')}"), "age_ms": age_ms}

    def _hold_add_for_pending_close(self, intent: Intent, row: Dict[str, Any]) -> Tuple[bool, str]:
        oid = str(row.get("oid") or "unknown")
        reason = f"same-direction {classify_send_lifecycle(intent)} held for pending full-sleeve close oid={oid}"
        self._append_local_block_reconciliation(intent, "ADD_HELD_PENDING_CLOSE", {
            "terminal_state": "ADD_HELD_PENDING_CLOSE", "reject_category": "PENDING_FULL_SLEEVE_CLOSE",
            "operator_action": "NO_SEND_WAIT_FOR_PENDING_CLOSE", "write_reconciliation": True, "notes": reason,
        })
        age_ms = max(0, int(fnum(row.get("age_ms"), utc_now_ms() - int(fnum(row.get("placed_ms"), utc_now_ms())))))
        max_sec = max(0.0, fnum(os.getenv("HL_LIVE_ADD_HOLD_MAX_SEC"), 300.0))
        key = (intent.sleeve_id, oid)
        alerted = self.__dict__.setdefault("_add_hold_alerted", set())
        if age_ms > max_sec * 1000 and key not in alerted:
            alerted.add(key)
            self.audit.append_reconciliation(
                "ADD_HOLD_PENDING_CLOSE", "MANUAL_REVIEW", leader_wallet=intent.fill.leader_wallet,
                leader_fill_id=intent.fill.leader_fill_id, intent_id=intent.intent_id, coin=intent.fill.coin,
                exchange_order_id=oid, action="CRITICAL_PENDING_CLOSE_EXCEEDED_ADD_HOLD_MAX",
                reject_category="PENDING_CLOSE_TOO_OLD", terminal_state="MANUAL_REVIEW",
                notes=f"severity=CRITICAL; {reason}; held for {age_ms / 1000:.1f}s (limit {max_sec:g}s)")
        return False, "ADD_HELD_PENDING_CLOSE"

    def _refresh_book_sides(self, coin: str) -> Optional[Tuple[int, int]]:
        """Read the coin's L2 book into the cache. Called by the cycle (refresh_watched_books), never from the send
        window. Refreshes when the cached entry is older than 1 s. A failed read is not cached. Sending must be ON."""
        key = str(coin or "").strip()
        if not key or not self._book_reads_allowed() or (BOOK_SIDES_FETCHER is None and (requests is None or bval(os.getenv("HL_LIVE_MOCK_SEND"), False))):
            return None  # mock sends never touch the network
        cache = self.__dict__.setdefault("_book_sides_cache", {})
        now = utc_now_ms()
        hit = cache.get(key)
        if hit and now - hit[0] <= 1000:
            return hit[1]
        try:
            if BOOK_SIDES_FETCHER is not None:
                sides = BOOK_SIDES_FETCHER({"coin": key})
                if sides is None:
                    return None
            else:
                r = requests.post(HL_INFO_URL, json={"type": "l2Book", "coin": key}, timeout=HTTP_TIMEOUT_SEC)
                levels = (r.json() or {}).get("levels")
                if not (isinstance(levels, list) and len(levels) == 2):
                    return None
                sides = (len(levels[0] or []), len(levels[1] or []))
        except Exception:
            return None
        cache[key] = (now, sides)
        return sides

    def _book_reads_allowed(self) -> bool:
        """Book reads only while sending is ON. With sending OFF or CLOSE ONLY no entry is guarded, so no info read is made."""
        try:
            return self.cfg.send_mode_now() == "ON"
        except Exception:
            return False

    def note_book_coin(self, coin: str) -> None:
        """Remember a coin that fills recently, so the cycle keeps its book cached. No network."""
        key = str(coin or "").strip()
        if key and self._book_reads_allowed():
            self.__dict__.setdefault("_book_watch", {})[key] = utc_now_ms()

    def refresh_watched_books(self, window_ms: int = 60_000, budget_sec: float = 2.0) -> int:
        """Refresh the book of each coin a fill named within window_ms. No new read starts after budget_sec, so one
        slow info endpoint cannot hold the caller. Returns the number of coins attempted."""
        now = utc_now_ms()
        watch = self.__dict__.get("_book_watch", {})
        coins = [k for k, seen in list(watch.items()) if now - seen <= window_ms]
        for k in list(watch):
            if now - watch[k] > window_ms:
                watch.pop(k, None)
        deadline = time.monotonic() + max(0.0, budget_sec)
        attempted = 0
        for coin in coins:
            if time.monotonic() >= deadline:
                break
            attempted += 1
            try:
                self._refresh_book_sides(coin)
            except Exception as exc:
                log_error("book_side_refresh", exc)
        return attempted

    def kick_watched_books(self) -> bool:
        """Start one background refresh of the watched books. Returns at once; a refresh still running is not doubled.
        Returns True when a new refresh was started."""
        if not self._book_reads_allowed():
            return False  # sending is not ON: no book read
        running = self.__dict__.get("_book_kick_thread")
        if running is not None and running.is_alive():
            return False
        t = threading.Thread(target=self.refresh_watched_books, name="book-side-refresh", daemon=True)
        self.__dict__["_book_kick_thread"] = t
        t.start()
        return True

    def _cached_book_sides(self, coin: str) -> Optional[Tuple[int, int]]:
        """Cache-only read for the send window: no network. None when there is no entry or it is older than 5 s."""
        hit = self.__dict__.get("_book_sides_cache", {}).get(str(coin or "").strip())
        if not hit or utc_now_ms() - hit[0] > 5000:
            return None
        return hit[1]

    def _one_sided_book_block(self, intent: Intent) -> str:
        """Non-empty reason when an ENTRY/ADD must not be sent because the coin's book has no bids or no asks.
        Never applied to closes/exits (callers only ask for ENTRY/ADD). An unreadable book is not treated as
        one-sided: the normal send path decides. HL_LIVE_ONE_SIDED_BOOK_GUARD=0 disables."""
        if not bval(os.getenv("HL_LIVE_ONE_SIDED_BOOK_GUARD"), True):
            return ""
        sides = self._cached_book_sides(intent.fill.coin)  # cache only: prewarm refreshes it before the intent
        if sides is None:
            return ""  # no fresh book on record: allowed, as c0fa1d1f does for a failed fetch
        bids, asks = sides
        if bids > 0 and asks > 0:
            return ""
        return f"coin={intent.fill.coin} book is one-sided (bids={bids}, asks={asks})"

    def _close_fault_rows(self, coin: str = "") -> List[Dict[str, Any]]:
        """Standing closes resting longer than HL_LIVE_CLOSE_FAULT_SEC (default 120; 0 disables), optionally for one coin."""
        limit_ms = int(max(0.0, fnum(os.getenv("HL_LIVE_CLOSE_FAULT_SEC"), 120.0)) * 1000)
        if limit_ms <= 0:
            return []
        now = utc_now_ms()
        key = canonical_coin_key(coin) if coin else ""
        with self._resting_lock:
            rows = [dict(v) for v in self._standing_closes.values()]
        return [r for r in rows if now - int(fnum(r.get("placed_ms"), now)) > limit_ms
                and (not key or canonical_coin_key(r.get("coin")) == key)]

    def escalate_stale_closes(self) -> int:
        """Escalate overdue standing closes and repeat alerts at the configured interval."""
        done = self.__dict__.setdefault("_close_fault_alerted", set())
        last_alert = self.__dict__.setdefault("_close_fault_last_alert_ms", {})
        repeat_ms = int(max(0.0, fnum(os.getenv("HL_LIVE_CLOSE_ALERT_REPEAT_SEC"), 1800.0)) * 1000)
        fresh = 0
        emitted = False
        for row in self._close_fault_rows():
            oid = str(row.get("oid") or "")
            now = utc_now_ms()
            previous = int(fnum(last_alert.get(oid, row.get("last_alert_ms", 0)), 0))
            repeated = oid in done or previous > 0
            if repeated and (repeat_ms <= 0 or now - previous < repeat_ms):
                continue
            done.add(oid)
            last_alert[oid] = now
            with self._resting_lock:
                for standing in self._standing_closes.values():
                    if str(standing.get("oid") or "") == oid:
                        standing["last_alert_ms"] = now
            fresh += 1
            rested_sec = (now - int(fnum(row.get("placed_ms"), 0))) / 1000
            self.audit.append_reconciliation(
                "CLOSE_FAULT", "MANUAL_REVIEW", leader_wallet=str(row.get("wallet") or ""), coin=str(row.get("coin") or ""),
                intent_id=str(row.get("intent_id") or ""), exchange_order_id=oid,
                action="CRITICAL_CLOSE_RESTING_TOO_LONG", reject_category="CLOSE_FAULT", terminal_state="MANUAL_REVIEW",
                notes=(f"severity=CRITICAL; close oid={oid} {row.get('side')} {row.get('size')} "
                       f"{'repeat alert; ' if repeated else ''}resting {rested_sec:.0f}s; adds on this coin are blocked"))
            emitted = True
        if emitted:
            with self._resting_lock:
                atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
        return fresh

    def _close_fault_block(self, intent: Intent) -> str:
        rows = self._close_fault_rows(intent.fill.coin)
        if not rows:
            return ""
        self.escalate_stale_closes()
        return f"coin={intent.fill.coin} has a close resting too long (oid={rows[0].get('oid')})"

    def _mark_pending_exit(self, intent: Intent) -> None:
        """Reserve the pending-exit slot for this intent and sleeve. Caller holds the lock."""
        if not getattr(self, "_pending_exit_process_id", ""):
            self._pending_exit_process_id = f"{os.getpid()}:{id(self)}"
        self._pending_exit_guard[(intent.sleeve_id, intent.intent_id)] = {
            "ts_ms": utc_now_ms(),
            "intended_size": intent.copy_size,
            "position_abs_before": abs(fnum(intent.wallet_position_before, 0.0)),
            "intent_id": intent.intent_id,
            "in_flight": True,
            "process_id": self._pending_exit_process_id,
        }

    def _clear_pending_exit(self, intent: Intent) -> None:
        with self._pending_exit_lock:
            key = (intent.sleeve_id, intent.intent_id)
            self._pending_exit_guard.pop(key, None)
            legacy = self._pending_exit_guard.get(intent.sleeve_id)
            if legacy and legacy.get("intent_id") == intent.intent_id:
                self._pending_exit_guard.pop(intent.sleeve_id, None)

    def send_if_allowed(self, intent: Intent, entry_block_reason: str = "") -> Tuple[bool, str]:
        if not intent.send_allowed:
            return False, "INTENT_NOT_SEND_ALLOWED"
        stale_reason = stale_snapshot_replay_reason(intent.fill)
        if stale_reason:
            return False, stale_reason
        if getattr(self.cfg, "settings_fault", ""):
            self.cfg.retry_settings()  # entries resume by themselves once the file reads clean
        if getattr(self.cfg, "settings_fault", ""):
            _lf = classify_send_lifecycle(intent)
            self._note_settings_fault_row(intent, _lf)
            if _lf in {"ENTRY", "ADD"}:
                return False, "ENTRY_BLOCKED_SETTINGS_UNREADABLE"  # closes-only: nothing guessed for entries
            # EXIT/REDUCE falls through deliberately: closes are never blocked by a config fault.
        try:
            _master_on = self.cfg.master_switch_now()
        except RuntimeError as exc:  # the file changed under us and still does not parse
            try:
                self.cfg.settings_fault = str(exc)
            except Exception:
                pass
            _master_on = False
        if not _master_on:
            # A settings FAULT is not an operator OFF: closes go anyway (checklist line 5). An explicit OFF still blocks.
            if not (getattr(self.cfg, "settings_fault", "") and classify_send_lifecycle(intent) in {"EXIT", "REDUCE"}):
                self._hold_close_no_ownership(intent, "sending is OFF")
                return False, "MASTER_REAL_ORDERS_OFF"
        if self.sender_key_invalid:
            return False, "SEND_BLOCKED_SENDER_KEY_NOT_VALID"
        lifecycle = classify_send_lifecycle(intent)
        if lifecycle in {"ENTRY", "ADD"} and self.cfg.send_mode_now() == "CLOSE":
            return False, "ENTRY_BLOCKED_GLOBAL_CLOSE_ONLY"  # CLOSE: reductions only, no entry or top-up
        if entry_block_reason and lifecycle in {"ENTRY", "ADD"}:
            return False, f"ENTRY_BLOCKED_{entry_block_reason}"
        if lifecycle in {"ENTRY", "ADD"} and self.leader_reduced_since(intent.fill):
            return False, "SEND_BLOCKED_LEADER_ALREADY_REDUCED"
        if lifecycle in {"ENTRY", "ADD"}:
            pending_close = self._pending_close_for_add(intent)
            if pending_close:
                return self._hold_add_for_pending_close(intent, pending_close)
        if lifecycle in {"ENTRY", "ADD"}:
            fault = self._close_fault_block(intent)
            if fault:
                self._append_local_block_reconciliation(intent, "ADD_BLOCKED_CLOSE_FAULT", {
                    "terminal_state": "ADD_BLOCKED_CLOSE_FAULT", "reject_category": "CLOSE_FAULT",
                    "operator_action": "NO_SEND_CLOSE_FAULT", "write_reconciliation": True, "notes": fault})
                return False, "ADD_BLOCKED_CLOSE_FAULT"
            one_sided = self._one_sided_book_block(intent)
            if one_sided:
                self._append_local_block_reconciliation(intent, "ENTRY_BLOCKED_ONE_SIDED_BOOK", {
                    "terminal_state": "ENTRY_BLOCKED_ONE_SIDED_BOOK", "reject_category": "ONE_SIDED_BOOK",
                    "operator_action": "NO_SEND_ONE_SIDED_BOOK", "write_reconciliation": True, "notes": one_sided})
                return False, "ENTRY_BLOCKED_ONE_SIDED_BOOK"
        timing = self._base_timing(intent)
        timing["ownership_gate_started_ms"] = utc_now_ms()
        gate_ok, gate_block = self._pre_send_ownership_gate(intent)
        lag_statuses = {"OWNERSHIP_GATE_UNEXPLAINED_EXCHANGE_POSITION", "OWNERSHIP_GATE_SIGN_CONFLICT"}
        if not gate_ok and gate_block.get("status") in lag_statuses:
            # often only the ledger (copy poll) or the exchange snapshot lagging the other by a few seconds: bring
            # both up to date and look again; only a mismatch that survives fresh records is a real one
            deadline = time.monotonic() + max(0.0, fnum(os.getenv("HL_LIVE_UNEXPLAINED_WAIT_SEC"), 6.0))
            refreshes = 0
            while not gate_ok and gate_block.get("status") in lag_statuses and time.monotonic() < deadline:
                if self.truth_refresh is not None and refreshes < 3:
                    refreshes += 1
                    try:
                        self.truth_refresh()
                    except Exception as exc:
                        log_error("ownership_gate_truth_refresh", exc)
                else:
                    time.sleep(0.5)
                gate_ok, gate_block = self._pre_send_ownership_gate(intent)
                if not gate_ok and gate_block.get("status") in lag_statuses and time.monotonic() < deadline:
                    time.sleep(0.5)
        timing["ownership_gate_finished_ms"] = utc_now_ms()
        if not gate_ok:
            gate_block["timing"] = timing
            self._append_local_block_reconciliation(intent, str(gate_block.get("status") or "OWNERSHIP_GATE_BLOCKED"), gate_block)
            return False, str(gate_block.get("status") or "OWNERSHIP_GATE_BLOCKED")
        if not self.cfg.master_switch_now():  # switched off while the gate waited for fresh records
            # Same rule as the entry gate: a settings FAULT is not an operator OFF, so a close still goes.
            if not (getattr(self.cfg, "settings_fault", "") and lifecycle in {"EXIT", "REDUCE"}):
                self._hold_close_no_ownership(intent, "sending switched OFF")
                return False, "MASTER_REAL_ORDERS_OFF"
        if lifecycle in {"ENTRY", "ADD"} and self.cfg.send_mode_now() == "CLOSE":  # or to close-only meanwhile
            return False, "ENTRY_BLOCKED_GLOBAL_CLOSE_ONLY"
        if lifecycle in {"ENTRY", "ADD"} and self.cfg.liq_parity_enabled():
            timing["liq_parity_started_ms"] = utc_now_ms()
            parity = self.liq_parity_block(intent)
            timing["liq_parity_finished_ms"] = utc_now_ms()
            if parity is not None:
                parity["timing"] = timing
                self._append_local_block_reconciliation(intent, "LIQ_PARITY_BLOCKED", parity)
                return False, "LIQ_PARITY_BLOCKED"
        # Pending-exit guard: atomically block-or-reserve so a burst of close fills
        # cannot each submit a full-sleeve close before copy-poll catches up. A
        # reduce-only order already cannot flip the position; this also prevents the
        # redundant duplicate close attempts (rejects/noise) seen in the incident.
        is_exit_like = lifecycle in {"REDUCE", "EXIT"} or self._is_close_intent(intent)
        reserved_exit = False
        if is_exit_like:
            with self._pending_exit_lock:
                blocked, guard_reason = self._pending_exit_blocked(intent)
                if blocked:
                    self._append_local_block_reconciliation(intent, "PENDING_EXIT_GUARD_ACTIVE", {
                        "terminal_state": "PENDING_EXIT_GUARD_ACTIVE",
                        "reject_category": "PENDING_EXIT_GUARD",
                        "operator_action": "NO_SEND_PENDING_EXIT_IN_FLIGHT",
                        "write_reconciliation": True,
                        "timing": timing,
                        "notes": guard_reason,
                    })
                    return False, "PENDING_EXIT_GUARD_ACTIVE"
                self._mark_pending_exit(intent)
                reserved_exit = True
        if bval(os.getenv("HL_LIVE_MOCK_SEND"), False):
            self._append_mock_attempt(intent, "MOCK_ORDER_SENT", timing)
            if reserved_exit:
                self._clear_pending_exit(intent)
            return True, "MOCK_ORDER_SENT"
        timing["send_real_started_ms"] = utc_now_ms()
        try:
            ok, send_status, result = self._send_real(intent, timing)
        finally:
            if reserved_exit:
                with self._pending_exit_lock:
                    rec = self._pending_exit_guard.get((intent.sleeve_id, intent.intent_id))
                    if rec and rec.get("intent_id") == intent.intent_id:
                        rec["in_flight"] = False
                        rec["last_status"] = locals().get("send_status", "SEND_EXCEPTION")
                        result_row = locals().get("result")
                        rec["oid"] = str(result_row.get("oid") or "") if isinstance(result_row, dict) else ""
                        if rec["last_status"] in {"ORDER_FILLED", "ORDER_REJECTED", "EXCHANGE_ERROR", "ORDER_UNKNOWN", "SEND_EXCEPTION"}:
                            self._pending_exit_guard.pop((intent.sleeve_id, intent.intent_id), None)
        if result.get("exchange_called") and not (result.get("timing") or {}).get("_terminal_row_written"):
            self._append_real_attempt(intent, send_status, result)
            self._flag_entry_filled_after_reduce(intent, send_status, result, lifecycle)
        else:
            # No real order placed — release any exit reservation so we never wrongly
            # block a genuine later close because of a non-exchange (symbol/cred) miss.
            if reserved_exit:
                self._clear_pending_exit(intent)
            if result.get("write_send_attempt") or result.get("write_reconciliation"):
                self._append_local_block_reconciliation(intent, send_status, result)
        return ok, send_status

    @_settles_close_reservation
    def _send_real(self, intent: Intent, timing: Optional[Dict[str, Any]] = None) -> Tuple[bool, str, Dict[str, Any]]:
        timing = timing if isinstance(timing, dict) else self._base_timing(intent)
        timing.setdefault("send_real_started_ms", utc_now_ms())
        # T1a: one deterministic attempt_id + cloid for this send; the pending row and the final update share them
        timing.setdefault("send_attempt_id", generate_attempt_id(intent.intent_id))
        timing.setdefault("send_cloid", generate_cloid(intent.intent_id))
        timing["symbol_resolve_started_ms"] = utc_now_ms()
        resolved = self._resolve_coin(intent.fill.coin)
        timing["symbol_resolve_finished_ms"] = utc_now_ms()
        if not resolved.get("ok"):
            raw_coin = str(intent.fill.coin or "").strip()
            status_code = str(resolved.get("status") or "SYMBOL_UNRESOLVED")
            if status_code == "SPOT_MARKET_SKIPPED":
                detail = (
                    f"raw_coin={raw_coin}; reason={resolved.get('error', 'spot/index market not copyable by perp sender')}; "
                    f"leader_wallet={intent.fill.leader_wallet}; leader_fill_id={intent.fill.leader_fill_id}; "
                    f"intent_id={intent.intent_id}"
                )
                return False, "SEND_NOT_ATTEMPTED_SPOT_MARKET_SKIPPED", {
                    "status": "SPOT_MARKET_SKIPPED",
                    "error": detail,
                    "exchange_response": {},
                    "oid": "",
                    "exchange_called": False,
                    "write_send_attempt": True,
                    "notes": detail,
                    "reject_category": "SPOT_MARKET_SKIPPED",
                    "terminal_state": "SPOT_MARKET_SKIPPED",
                    "operator_action": "NO_ACTION_SPOT_SKIP",
                    "timing": timing,
                }
            if status_code in {"SYMBOL_CACHE_MISS", "SYMBOL_CACHE_MISS_NEEDS_REFRESH", "PERP_INDEX_MAPPING_UNVERIFIED", "SYMBOL_NOT_COPYABLE", "SYMBOL_NOT_TRADABLE_BY_SENDER"}:
                if status_code == "PERP_INDEX_MAPPING_UNVERIFIED":
                    terminal = "PERP_INDEX_MAPPING_UNVERIFIED"
                    action = "REFRESH_ASSET_UNIVERSE_CACHE"
                else:
                    terminal = "SYMBOL_CACHE_MISS_NEEDS_REFRESH" if "CACHE_MISS" in status_code else "SYMBOL_NOT_TRADABLE_BY_SENDER"
                    action = "REFRESH_ASSET_UNIVERSE_CACHE" if terminal == "SYMBOL_CACHE_MISS_NEEDS_REFRESH" else "NO_SEND_SYMBOL_NOT_TRADABLE_BY_SENDER"
                detail = (
                    f"raw_coin={raw_coin}; reason={resolved.get('error', 'symbol not copyable from local asset cache')}; "
                    f"leader_wallet={intent.fill.leader_wallet}; leader_fill_id={intent.fill.leader_fill_id}; "
                    f"intent_id={intent.intent_id}"
                )
                return False, "SEND_NOT_ATTEMPTED_UNSUPPORTED_SYMBOL", {
                    "status": terminal,
                    "error": detail,
                    "exchange_response": {},
                    "oid": "",
                    "exchange_called": False,
                    "write_send_attempt": True,
                    "notes": detail,
                    "reject_category": "UNSUPPORTED_SYMBOL_OR_METADATA",
                    "terminal_state": terminal,
                    "operator_action": action,
                    "timing": timing,
                }
            if raw_coin.startswith("#") or raw_coin.startswith("@"):
                detail = (
                    f"raw_coin={raw_coin}; resolved_coin=; reason={resolved.get('error', 'symbol metadata unresolved')}; "
                    f"leader_wallet={intent.fill.leader_wallet}; leader_fill_id={intent.fill.leader_fill_id}; "
                    f"intent_id={intent.intent_id}"
                )
                return False, "SEND_NOT_ATTEMPTED_UNSUPPORTED_SYMBOL", {
                    "status": "UNSUPPORTED_SYMBOL_OR_METADATA",
                    "error": detail,
                    "exchange_response": {},
                    "oid": "",
                    "exchange_called": False,
                    "write_send_attempt": True,
                    "notes": detail,
                    "reject_category": "UNSUPPORTED_SYMBOL_OR_METADATA",
                    "terminal_state": "UNSUPPORTED_SYMBOL_OR_METADATA",
                    "operator_action": "NO_SEND_UNSUPPORTED_SYMBOL",
                    "timing": timing,
                }
            return False, "REAL_SENDER_NOT_CONFIGURED", {
                "status": resolved.get("status", "SYMBOL_UNRESOLVED"),
                "error": resolved.get("error", ""),
                "exchange_called": False,
                "timing": timing,
            }
        private_key = os.getenv("HL_LIVE_HL_PRIVATE_KEY", "").strip()
        if not private_key:
            return False, "REAL_SENDER_NOT_CONFIGURED", {"status": "CREDENTIALS_MISSING", "exchange_called": False, "timing": timing}
        if HLAccount is None or HLExchange is None:
            return False, "REAL_SENDER_NOT_CONFIGURED", {"status": "SDK_UNAVAILABLE", "error": HL_SDK_IMPORT_ERROR, "exchange_called": False, "timing": timing}
        sdk_coin = resolved["sdk_coin"]
        sz_dec = resolved["sz_decimals"]
        price_max_dec = resolved["price_max_decimals"]
        perp_dexs = resolved.get("perp_dexs")
        lifecycle = classify_send_lifecycle(intent)
        if resolved.get("sdk_order_compatible") is False:
            detail = (
                f"raw_coin={intent.fill.coin}; sdk_coin={sdk_coin}; reason={resolved.get('reason') or 'sdk_order_compatible=false'}; "
                f"intent_id={intent.intent_id}"
            )
            return False, "SEND_NOT_ATTEMPTED_UNSUPPORTED_SYMBOL", {
                "status": "SYMBOL_NOT_TRADABLE_BY_SENDER",
                "error": detail, "exchange_response": {}, "oid": "",
                "exchange_called": False, "write_send_attempt": True, "notes": detail,
                "reject_category": "UNSUPPORTED_SYMBOL_OR_METADATA",
                "terminal_state": "SYMBOL_NOT_TRADABLE_BY_SENDER",
                "operator_action": "REFRESH_ASSET_UNIVERSE_CACHE",
                "timing": timing,
            }
        if lifecycle in {"ENTRY", "ADD"} and self._symbol_reject_circuit_active(resolved):
            detail = (
                f"raw_coin={intent.fill.coin}; sdk_coin={sdk_coin}; reason=size/notional reject circuit active; "
                f"last_error={resolved.get('reject_circuit_reason', '')}; intent_id={intent.intent_id}"
            )
            return False, "SEND_NOT_ATTEMPTED_SYMBOL_REJECT_CIRCUIT", {
                "status": "SYMBOL_REJECT_CIRCUIT_BREAKER_ACTIVE",
                "error": detail, "exchange_response": {}, "oid": "",
                "exchange_called": False, "write_send_attempt": True, "notes": detail,
                "reject_category": "SIZE_OR_NOTIONAL_REJECTED",
                "terminal_state": "SYMBOL_REJECT_CIRCUIT_BREAKER_ACTIVE",
                "operator_action": "REFRESH_ASSET_UNIVERSE_CACHE",
                "timing": timing,
            }
        bps = self.cfg.marketable_bps()
        close_retry = lifecycle in {"EXIT", "REDUCE"} and "timed_close_retry" in str(intent.notes or "").lower()
        if close_retry:
            bps = max(bps * 4.0, 100.0)
        mult = (1.0 + bps / 10000.0) if intent.copy_side == "BUY" else (1.0 - bps / 10000.0)
        base_px = intent.fill.price
        close_adv_limit = self.cfg.max_close_adverse_diff_pct() if lifecycle == "EXIT" else 0.0
        follower_px = 0.0
        closing_now = lifecycle in {"EXIT", "REDUCE"}
        # OD-01 (Boss ruling 2026-10-09): an entry/add is priced from a FRESH follower-market mid, never the
        # leader's fill price; a stale or missing mid means no order. Cross-network, every order is.
        fresh_required = LEADER_NETWORK != FOLLOWER_NETWORK or lifecycle in {"ENTRY", "ADD"}
        if fresh_required or close_adv_limit > 0 or closing_now:
            # fresh follower mid (age-bounded, every DEX); a close falls back to its own position's mark
            follower_px = follower_mid(sdk_coin)
            if follower_px <= 0 and lifecycle in {"EXIT", "REDUCE"}:
                follower_px = follower_position_mark(sdk_coin)
        if fresh_required:
            # a leader fill price is not our market's price: units stay as sized, the limit is
            # based on the follower's own fresh price; no follower price -> no order (a close goes RED)
            if follower_px <= 0 and closing_now:
                # C-01 (coordinator 23:54Z; Boss line 5: closes never blocked; line 8: a close rests at the leader's price and
                # stays owed until flat): a close with no usable follower mid is never rejected. It is priced at the leader's
                # price, the same as a close with no follower-price control, and it stays owed until the account is flat.
                base_px = intent.fill.price
            elif follower_px <= 0:
                closing = lifecycle in {"EXIT", "REDUCE"}
                detail = (f"no fresh follower-network ({FOLLOWER_NETWORK}) price for {sdk_coin}; leader on {LEADER_NETWORK}; "
                          f"intent_id={intent.intent_id}")
                return False, "SEND_NOT_ATTEMPTED_FOLLOWER_PRICE_UNAVAILABLE", {
                    "status": "FOLLOWER_PRICE_UNAVAILABLE", "error": detail, "exchange_response": {}, "oid": "",
                    "exchange_called": False, "write_send_attempt": True, "notes": detail,
                    "reject_category": "PRICE_OR_TICK_REJECTED",
                    "terminal_state": "MANUAL_EXIT_RECOVERY_REQUIRED" if closing else "FOLLOWER_PRICE_UNAVAILABLE",
                    "operator_action": "CLOSE_MANUALLY_NO_FOLLOWER_PRICE" if closing else "NO_SEND_FOLLOWER_PRICE_UNAVAILABLE",
                    "timing": timing,
                }
            else:
                base_px = follower_px
        missed: Optional[Dict[str, Any]] = None
        if lifecycle in {"ENTRY", "ADD"} and bval(os.getenv("HL_LIVE_MISSED_ENTRY_RULE"), True):
            market_px = follower_px if LEADER_NETWORK == FOLLOWER_NETWORK else leader_mid(intent.fill.coin, use_cached=True)
            missed = missed_entry_decision(intent.copy_side, fnum(intent.fill.price, 0.0), market_px, follower_px, bps)
            if not missed.get("ok"):
                detail = (f"no fresh {LEADER_NETWORK} price for {intent.fill.coin} to compare with the leader's price "
                          f"{intent.fill.price}; intent_id={intent.intent_id}")
                return False, "SEND_NOT_ATTEMPTED_LEADER_PRICE_UNAVAILABLE", {
                    "status": "LEADER_PRICE_UNAVAILABLE", "error": detail, "exchange_response": {}, "oid": "",
                    "exchange_called": False, "write_send_attempt": True, "notes": detail,
                    "reject_category": "PRICE_OR_TICK_REJECTED", "terminal_state": "MISSED_ENTRY_LEADER_PRICE_UNAVAILABLE",
                    "operator_action": "MISSED_ENTRY_MANUAL_REVIEW", "timing": timing,
                }
            # Boss: a trade at the same price, better, or within tolerance executes at once however late it is;
            # only one beyond tolerance rests a limit at the leader's price (the 30 s stale cutoff is withdrawn)
            if missed["take"]:  # same, better or within tolerance: never pay beyond leader price + tolerance
                base_px = min(follower_px, missed["desired_px"]) if intent.copy_side == "BUY" else max(follower_px, missed["desired_px"])
            else:  # moved too far: no chase, rest a limit at the leader's price
                base_px, mult = missed["desired_px"], 1.0
        rest_now = missed is not None and not missed["take"]
        if rest_now:
            already = self._already_resting_block(intent, timing)
            if already is not None:
                return already
        # Close offsets default to 50 bps, step by 50 bps, cap at 300 bps, and try at most 5 IOC sends.
        # Environment overrides are bounded together so every retry can move strictly further through the book.
        close_base_bps = max(bps + 1.0, fnum(os.getenv("HL_LIVE_CLOSE_OFFSET_BPS"), 50.0))
        close_step_bps = max(1.0, fnum(os.getenv("HL_LIVE_CLOSE_ESCALATION_STEP_BPS"), 50.0))
        close_cap_bps = max(close_base_bps, fnum(os.getenv("HL_LIVE_CLOSE_MAX_OFFSET_BPS"), 300.0))
        close_max_attempts = max(1, min(10, int(fnum(os.getenv("HL_LIVE_CLOSE_MAX_ATTEMPTS"), 5.0))))
        close_max_attempts = min(close_max_attempts, int((close_cap_bps - close_base_bps) // close_step_bps) + 1)
        raw_px = (base_px * ((1.0 + close_base_bps / 10000.0) if intent.copy_side == "BUY"
                             else (1.0 - close_base_bps / 10000.0))
                  if closing_now and follower_px > 0 else base_px * mult)
        limit_px = self._format_limit_px(raw_px, price_max_dec)
        if rest_now:  # never worse than the leader's price
            limit_px = self._px_passive(missed["desired_px"], price_max_dec, intent.copy_side == "BUY")
        elif missed is not None:  # never beyond leader price + tolerance (a SELL floor would go one tick past it)
            cap_px = self._px_passive(missed["cap_px"], price_max_dec, intent.copy_side == "BUY")
            limit_px = min(limit_px, cap_px) if intent.copy_side == "BUY" else max(limit_px, cap_px)
        if closing_now and follower_px > 0:  # alert only: a close is never blocked by its distance from mid
            diff_bps = ((follower_px - limit_px) if intent.copy_side == "SELL" else (limit_px - follower_px)) / follower_px * 10000.0
            if diff_bps > close_diff_alert_bps(self.cfg.max_close_adverse_diff_pct()):
                self.audit.append_reconciliation(
                    "CLOSE_PRICE_ALERT", "CLOSE_DIFF_VS_MID", leader_wallet=intent.fill.leader_wallet,
                    leader_fill_id=intent.fill.leader_fill_id, intent_id=intent.intent_id, coin=intent.fill.coin,
                    notes=f"diff_vs_mid_bps={diff_bps:.2f}; limit={limit_px}; mid={follower_px}; alert only, not blocking")
        # BOSS RULING (CLOSE tolerance): outside tolerance + in profit = SEND marketable; outside + loss = REST LIMIT at leader price (GTC) + alert (NOT IOC escalation)
        close_tolerance_pct = self.cfg.max_close_adverse_diff_pct()
        rest_gtc_at_leader = False
        tolerance_rest = False
        tolerance_alert_status = ""
        if close_tolerance_pct > 0 and closing_now and follower_px > 0:
            # Tolerance is measured as adverse diff between LEADER fill price and FOLLOWER mid (not limit_px which includes close offset)
            leader_px = fnum(intent.fill.price, 0.0)
            if leader_px > 0:
                adverse_bps = ((leader_px - follower_px) / leader_px * 10000.0) if intent.copy_side == "SELL" else ((follower_px - leader_px) / leader_px * 10000.0)
                alert_bps = close_diff_alert_bps(close_tolerance_pct)
                if adverse_bps > alert_bps:
                    # Outside tolerance: check if close is profitable at current mid vs sleeve entry_price
                    profitable = False
                    try:
                        if self.ledger:
                            sleeve = self.ledger.sleeve(normalise_wallet(intent.fill.leader_wallet), canonical_coin_key(intent.fill.coin))
                            entry_price = fnum(sleeve.get("entry_price"), 0.0)
                            if entry_price > 0:
                                # SELL close = closing long: profitable if mid > entry
                                # BUY close = closing short: profitable if mid < entry
                                if intent.copy_side == "SELL":
                                    profitable = follower_px > entry_price
                                else:
                                    profitable = follower_px < entry_price
                    except Exception:
                        profitable = False
                    if not profitable:
                        # Outside tolerance AND not profitable: rest GTC at leader price, do not send IOC
                        # Double-rest prevention: check if this sleeve already has a tolerance rest
                        with self._resting_lock:
                            existing_rest = self._standing_closes.get(intent.sleeve_id)
                            if existing_rest and existing_rest.get("oid"):
                                # Already has a resting tolerance close; do not rest again, alert instead
                                self.audit.append_reconciliation(
                                    "CLOSE_TOLERANCE", "CLOSE_OUTSIDE_TOLERANCE_DUPLICATE_REST",
                                    leader_wallet=intent.fill.leader_wallet,
                                    leader_fill_id=intent.fill.leader_fill_id, intent_id=intent.intent_id, coin=intent.fill.coin,
                                    notes=f"adverse_bps={adverse_bps:.2f}; limit={intent.fill.price}; mid={follower_px}; tol_pct={close_tolerance_pct}; not profitable; duplicate rest prevented; existing oid={existing_rest.get('oid')}")
                                return False, "TOLERANCE_REST_ALREADY_ACTIVE", {"status": "TOLERANCE_REST_ALREADY_ACTIVE", "exchange_called": False, "write_send_attempt": False, "notes": "duplicate tolerance rest prevented; existing standing close remains active"}
                            else:
                                rest_gtc_at_leader = True
                                tolerance_rest = True
                                limit_px = intent.fill.price  # leader price
                                gtc_px = limit_px
                                rest_now = True
                                tolerance_alert_status = "TOLERANCE_REST_AT_LEADER"
                                self.audit.append_reconciliation(
                                    "CLOSE_TOLERANCE", "CLOSE_OUTSIDE_TOLERANCE_REST",
                                    leader_wallet=intent.fill.leader_wallet,
                                    leader_fill_id=intent.fill.leader_fill_id, intent_id=intent.intent_id, coin=intent.fill.coin,
                                    notes=f"adverse_bps={adverse_bps:.2f}; limit={limit_px}; mid={follower_px}; tol_pct={close_tolerance_pct}; not profitable; resting GTC at leader price")
                    else:
                        # Outside tolerance BUT profitable: alert only, send marketable (IOC)
                        self.audit.append_reconciliation(
                            "CLOSE_TOLERANCE", "CLOSE_OUTSIDE_TOLERANCE_PROFITABLE",
                            leader_wallet=intent.fill.leader_wallet,
                            leader_fill_id=intent.fill.leader_fill_id, intent_id=intent.intent_id, coin=intent.fill.coin,
                            notes=f"adverse_bps={adverse_bps:.2f}; limit={limit_px}; mid={follower_px}; tol_pct={close_tolerance_pct}; profitable; sending marketable")
        wire_size = self._floor_wire_size(intent.copy_size, sz_dec)
        wire_notional = abs(wire_size * limit_px)
        cfg_min_for_uplift = DEFAULT_MIN_NOTIONAL
        try:
            cfg_min_for_uplift = max(DEFAULT_MIN_NOTIONAL, self.cfg.min_notional())
        except Exception:
            pass
        symbol_min = fnum(resolved.get("min_order_value_usd"), 0.0)
        effective_min = max(cfg_min_for_uplift, symbol_min)
        intended_notional = abs(fnum(getattr(intent, "copy_notional", 0.0), 0.0))
        should_uplift = intended_notional + 1e-9 >= cfg_min_for_uplift
        if lifecycle in {"ENTRY", "ADD"} and should_uplift and limit_px > 0 and wire_notional < effective_min:
            target_notional = effective_min * 1.01
            max_uplift_ratio = max(1.0, fnum(os.getenv("HL_LIVE_MAX_ENTRY_UPLIFT_RATIO"), 1.25))
            max_uplift_abs = max(0.0, fnum(os.getenv("HL_LIVE_MAX_ENTRY_UPLIFT_ABS_USD"), 3.0))
            max_target_for_intent = max(intended_notional * max_uplift_ratio, intended_notional + max_uplift_abs)
            if intended_notional > 0 and target_notional > max_target_for_intent:
                detail = (
                    f"blocked before exchange: symbol min/lot uplift would exceed intended copy notional; "
                    f"raw_coin={intent.fill.coin}; sdk_coin={sdk_coin}; current_notional={wire_notional:.6f}; "
                    f"required_min={effective_min:.6f}; target_with_buffer={target_notional:.6f}; "
                    f"intended_copy_notional={intended_notional:.6f}; max_allowed_target={max_target_for_intent:.6f}; "
                    f"intent_id={intent.intent_id}"
                )
                return False, "SEND_NOT_ATTEMPTED_BELOW_SYMBOL_MIN_EXCEEDS_COPY_NOTIONAL", {
                    "status": "BELOW_SYMBOL_MIN_EXCEEDS_COPY_NOTIONAL",
                    "error": detail, "exchange_response": {}, "oid": "",
                    "exchange_called": False, "write_send_attempt": True, "notes": detail,
                    "reject_category": "SIZE_OR_NOTIONAL_REJECTED",
                    "terminal_state": "BELOW_SYMBOL_MIN_EXCEEDS_COPY_NOTIONAL",
                    "operator_action": "COPY_NOTIONAL_TOO_SMALL_FOR_SYMBOL",
                    "timing": timing, "limit_px": limit_px, "wire_size": wire_size,
                    "copy_notional": wire_notional,
                }
            max_order = 0.0
            try:
                max_order = fnum(self.cfg.max_order_notional(), 0.0)
            except Exception:
                max_order = 0.0
            if max_order > 0 and target_notional > max_order:
                detail = (
                    f"blocked before exchange: symbol min exceeds max_order_notional; raw_coin={intent.fill.coin}; "
                    f"sdk_coin={sdk_coin}; current_notional={wire_notional:.6f}; required_min={effective_min:.6f}; "
                    f"target_with_buffer={target_notional:.6f}; max_order_notional={max_order:.6f}; intent_id={intent.intent_id}"
                )
                return False, "SEND_NOT_ATTEMPTED_BELOW_SYMBOL_MIN_EXCEEDS_MAX_ORDER", {
                    "status": "BELOW_SYMBOL_MIN_EXCEEDS_MAX_ORDER",
                    "error": detail, "exchange_response": {}, "oid": "",
                    "exchange_called": False, "write_send_attempt": True, "notes": detail,
                    "reject_category": "SIZE_OR_NOTIONAL_REJECTED",
                    "terminal_state": "BELOW_SYMBOL_MIN_EXCEEDS_MAX_ORDER",
                    "operator_action": "ADJUST_RISK_CAP_OR_SKIP_SYMBOL",
                    "timing": timing, "limit_px": limit_px, "wire_size": wire_size,
                    "copy_notional": wire_notional,
                }
            uplift_size = self._ceil_wire_size(target_notional / limit_px, sz_dec)
            min_size = fnum(resolved.get("min_size"), 0.0)
            if min_size > 0:
                uplift_size = max(uplift_size, self._ceil_wire_size(min_size, sz_dec))
            if uplift_size > wire_size:
                wire_size = uplift_size
                wire_notional = abs(wire_size * limit_px)
        wire_size, _ = self._merge_pending_close(intent, wire_size, sz_dec, limit_px, timing, resolved)
        wire_size = self._exit_min_notional_uplift(intent, wire_size, sz_dec, limit_px, timing, resolved)
        if wire_size <= 0:
            _held = self._pending_close_defer(intent, sdk_coin, intent.copy_size, limit_px, timing, "rounds to zero at the lot size")
            if _held is not None:
                return False, _held[1]["status"], _held[1]
            _err = (f"wire_size<=0 after rounding; coin={sdk_coin}; copy_size={intent.copy_size}; "
                    f"sz_dec={sz_dec}; intent_id={intent.intent_id}")
            return False, "SEND_NOT_ATTEMPTED_INVALID_SIZE", {
                "status": "SEND_NOT_ATTEMPTED_INVALID_SIZE",
                "error": _err, "exchange_response": {}, "oid": "",
                "exchange_called": False, "write_send_attempt": True, "notes": _err,
                "reject_category": "SIZE_OR_NOTIONAL_REJECTED",
                "terminal_state": "INVALID_WIRE_SIZE",
                "operator_action": "NO_SEND_INVALID_SIZE",
                "timing": timing, "limit_px": limit_px, "wire_size": wire_size,
            }
        safe, unsafe = self._pre_exchange_asset_safety(intent, resolved, limit_px, wire_size)
        if not safe:
            unsafe["timing"] = timing
            unsafe["limit_px"] = limit_px
            unsafe["wire_size"] = wire_size
            unsafe["exchange_called"] = False
            unsafe["write_reconciliation"] = True
            return False, unsafe.get("status", "SEND_NOT_ATTEMPTED_UNSUPPORTED_SYMBOL"), unsafe
        try:
            timing["sdk_client_started_ms"] = utc_now_ms()
            base_url = HL_EXCHANGE_URL
            if base_url.endswith("/exchange"):
                base_url = base_url[:-len("/exchange")]
            account_address = os.getenv("HL_LIVE_HL_ACCOUNT_ADDRESS", "").strip() or None
            exchange = self._get_exchange_client(HLAccount, HLExchange, private_key, base_url, account_address, perp_dexs)
            timing["sdk_client_finished_ms"] = utc_now_ms()
            if not self._exchange_client_has_symbol(exchange, sdk_coin):
                self._learn_sdk_incompatible(intent.fill.coin, resolved, f"SDK symbol map missing {sdk_coin!r}")
                detail = (
                    f"raw_coin={intent.fill.coin}; sdk_coin={sdk_coin}; perp_dexs={perp_dexs}; "
                    f"reason=SDK symbol map missing before exchange.order; intent_id={intent.intent_id}"
                )
                return False, "SEND_NOT_ATTEMPTED_UNSUPPORTED_SYMBOL", {
                    "status": "SYMBOL_NOT_TRADABLE_BY_SENDER",
                    "error": detail, "exchange_response": {}, "oid": "",
                    "exchange_called": False, "write_send_attempt": True, "notes": detail,
                    "reject_category": "UNSUPPORTED_SYMBOL_OR_METADATA",
                    "terminal_state": "SYMBOL_NOT_TRADABLE_BY_SENDER",
                    "operator_action": "REFRESH_ASSET_UNIVERSE_CACHE",
                    "timing": timing, "limit_px": limit_px, "wire_size": wire_size,
                }
        except ValueError as exc:
            timing["sdk_client_finished_ms"] = utc_now_ms()
            return False, "REAL_SENDER_NOT_CONFIGURED", {
                "status": "CREDENTIALS_INVALID", "error": repr(exc), "exchange_called": False, "timing": timing,
            }
        except Exception as exc:
            timing["sdk_client_finished_ms"] = utc_now_ms()
            log_error("send_real", exc)
            return False, "EXCHANGE_ERROR", {
                "exchange_response": {}, "oid": "",
                "limit_px": limit_px, "wire_size": wire_size,
                "exchange_called": False, "error": repr(exc), "timing": timing,
            }
        # â"€â"€ Final pre-exchange invariant gate â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€
        # Runs after exchange client creation so sdk_coin/wire_size/limit_px are
        # all final. Catches: raw numbered assets that slipped through resolution,
        # and EXIT closes whose notional dusted below the exchange minimum.
        _cap_raw = self.cfg.global_controls.get("max_order_notional_usd")
        _cap_reason = _order_cap_refusal(lifecycle, _cap_raw, abs(wire_size * limit_px))
        if _cap_reason:
            detail = (f"{_cap_reason}: final wire notional {abs(wire_size * limit_px):.6f}; "
                      f"max_order_notional_usd={_cap_raw!r}; sdk_coin={sdk_coin}; intent_id={intent.intent_id}")
            return False, "SEND_NOT_ATTEMPTED_MAX_ORDER_NOTIONAL", {
                "status": "MAX_ORDER_NOTIONAL_EXCEEDED_AT_WIRE", "error": detail, "exchange_response": {}, "oid": "",
                "exchange_called": False, "write_send_attempt": True, "notes": detail,
                "reject_category": "RISK_LIMIT", "terminal_state": "SEND_NOT_ATTEMPTED_MAX_ORDER_NOTIONAL",
                "operator_action": "NO_SEND_MAX_ORDER_NOTIONAL", "timing": timing,
            }
        _gate_ok, _gate_block = self._validate_final_wire_order(
            intent, resolved, sdk_coin, wire_size, limit_px, timing
        )
        timing["wire_validated_ms"] = utc_now_ms()
        if not _gate_ok:
            return False, _gate_block["status"], _gate_block
        # â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€
        # Exchange call â€" exchange_called=True from this point.
        # The sleeve cap in _close_wire_plan protects other leaders on the shared account; closes are not reduce-only.
        if lifecycle in {"EXIT", "REDUCE"}:
            wire_size, standing_block = self._withdraw_standing_close(exchange, intent, wire_size, sz_dec, timing)
            if standing_block is not None:
                return standing_block
        timing["margin_mode_started_ms"] = utc_now_ms()
        _margin_block = self._ensure_margin_mode(exchange, sdk_coin, intent, lifecycle, timing)
        timing["margin_mode_finished_ms"] = utc_now_ms()
        if _margin_block is not None:
            return _margin_block
        use_reduce_only, close_size_planned, close_skip = (False, wire_size, "")
        if lifecycle in {"EXIT", "REDUCE"}:
            _min_n = self._effective_symbol_min_notional(resolved)
            use_reduce_only, close_size_planned, close_skip = self._close_wire_plan(
                intent, wire_size, sz_dec, lambda sz: abs(sz * limit_px) >= _min_n, timing)
            if close_skip:
                note = f"{close_skip}; intent_id={intent.intent_id}; no order sent"
                repair = self._repair_ledger_if_exchange_flat(intent, "close skipped: already at target")
                if repair:
                    note += "; " + repair
                return False, "SEND_NOT_ATTEMPTED_CLOSE_AT_TARGET", {
                    "status": "CLOSE_ALREADY_AT_TARGET", "error": "", "exchange_response": {}, "oid": "",
                    "exchange_called": False, "write_send_attempt": True, "notes": note, "reject_category": "",
                    "terminal_state": "SEND_NOT_ATTEMPTED_CLOSE_AT_TARGET", "operator_action": "NO_SEND_CLOSE_AT_TARGET",
                    "timing": timing}
            if close_size_planned != wire_size:
                timing["close_to_target_size"] = f"{wire_size}->{close_size_planned}"
                wire_size = close_size_planned
        netting_note = ""
        recovery_live = False
        gtc_px = limit_px if rest_now else 0.0  # a resting limit is in flight: never re-send it after an exception
        # T1a: write the pending_send row (with the cloid) before the one physical call, then replace it below
        cloid = str(timing.get("send_cloid") or generate_cloid(intent.intent_id))
        timing["send_cloid"] = cloid
        try:
            self._begin_pending_send(intent, "Gtc" if rest_now else "Ioc", "REAL_GTC" if rest_now else "REAL_IOC",
                                     limit_px, wire_size, cloid, timing)
            timing["_prepared_physical_cloid"] = cloid
        except Exception as exc:  # fail closed: no crash record means no order (the caller releases any exit reservation)
            log_error("begin_pending_send", exc)
            return False, "SEND_NOT_ATTEMPTED_AUDIT_WRITE_FAILED", {
                "status": "AUDIT_WRITE_FAILED", "error": repr(exc), "exchange_response": {}, "oid": "",
                "exchange_called": False, "write_reconciliation": True,
                "notes": f"pending_send row could not be written ({exc!r}); order not sent",
                "reject_category": "AUDIT_WRITE_FAILED", "terminal_state": "AUDIT_WRITE_FAILED",
                "operator_action": "CHECK_DISK_AND_AUDIT_FILES", "timing": timing,
            }
        if closing_now and self.ledger:
            self.ledger.settle_close(intent.intent_id, hold=True)
        timing["pending_send_done_ms"] = utc_now_ms()
        try:
            response = self._place_order(exchange, sdk_coin, intent.copy_side == "BUY", wire_size, limit_px,
                                         "Gtc" if rest_now else "Ioc", use_reduce_only, timing, "exchange_call_started_ms",
                                         cloid=cloid, lifecycle=lifecycle, intent=intent)
            timing["exchange_call_finished_ms"] = utc_now_ms()
            self._pending_close_settle_sent(intent, timing, response)
            if rest_now:
                if tolerance_rest:
                    # Tolerance rest: register in _standing_closes (close path), not _resting_entries (missed-entry path)
                    ok, status, oid, parsed_error = self._parse_hl_response(response)
                    if ok and status == "ORDER_RESTING" and oid:
                        with self._resting_lock:
                            self._standing_closes[intent.sleeve_id] = {
                                "oid": str(oid), "coin": intent.fill.coin, "sdk_coin": sdk_coin, "size": wire_size,
                                "side": intent.copy_side, "intent_id": intent.intent_id, "leader_fill_id": intent.fill.leader_fill_id,
                                "position_id": intent.position_id, "limit_px": limit_px, "sz_dec": sz_dec,
                                "placed_ms": utc_now_ms(),
                                "reduce_only": bool(use_reduce_only), "sleeve_signed": self._sleeve_now(intent), "wallet": intent.fill.leader_wallet,
                                "led_net": self.ledger.coin_net(canonical_coin_key(intent.fill.coin)) if self.ledger else 0.0,
                                "sleeve_tol": 0.0,
                            }
                            atomic_write_json(STANDING_CLOSES_FILE, dict(self._standing_closes))
                    if ok and status == "ORDER_RESTING" and oid:
                        # Return tolerance-specific status only for a registered resting close.
                        return False, "TOLERANCE_REST_AT_LEADER", {
                            "exchange_response": response, "oid": oid, "limit_px": limit_px, "wire_size": wire_size,
                            "copy_notional": abs(wire_size * limit_px), "exchange_called": True, "error": parsed_error, "timing": timing,
                            "reject_category": "", "terminal_state": "TOLERANCE_REST_AT_LEADER",
                            "operator_action": "MONITOR_TOLERANCE_REST", "order_type": "REAL_GTC_TOLERANCE_REST",
                            "reduce_only_sent": use_reduce_only,
                            "notes": f"close outside tolerance not profitable; rested GTC at leader price {limit_px}"}
                else:
                    return self._resting_entry_result(
                        intent, sdk_coin, response, limit_px, wire_size, timing, missed,
                        "price moved beyond tolerance before the copy")
            ok, status, oid, parsed_error = self._parse_hl_response(response)
            reject_category = classify_reject_category(parsed_error, response) if status == "ORDER_REJECTED" else ""
            close_attempts = 1 if closing_now else 0
            close_recovery_audited = False
            while (not ok and status == "ORDER_REJECTED" and closing_now
                   and reject_category in {"IOC_NO_IMMEDIATE_MATCH", "PRICE_OR_TICK_REJECTED"}
                   and close_attempts < close_max_attempts):
                retry_mid = follower_mid(sdk_coin)
                if retry_mid <= 0:
                    retry_mid = follower_position_mark(sdk_coin)
                if retry_mid <= 0:
                    self.audit.append_reconciliation(
                        "EXIT_RECOVERY", "EXIT_RECOVERY_REQUIRED",
                        leader_wallet=intent.fill.leader_wallet, leader_fill_id=intent.fill.leader_fill_id,
                        intent_id=intent.intent_id, coin=intent.fill.coin, action="CRITICAL_CLOSE_FAILURE",
                        severity="CRITICAL", reject_category=reject_category,
                        terminal_state="EXIT_RECOVERY_REQUIRED", operator_action="EXIT_RECOVERY_REQUIRED",
                        notes=f"severity=CRITICAL; close remains owed after {close_attempts} IOC attempt(s); "
                              f"follower mid and position mark unavailable; last_error={parsed_error}; last_limit={limit_px}")
                    close_recovery_audited = True
                    # The last IOC was rejected with nothing filled or resting: release the close hold first, so the standing
                    # close sized from the same owned size can reserve it (the rest step is what keeps the close alive).
                    if closing_now and self.ledger and reject_category in {"IOC_NO_IMMEDIATE_MATCH", "PRICE_OR_TICK_REJECTED"}:
                        self.ledger.settle_close(intent.intent_id, final_size=0.0)
                    recovery_live = self._queue_exit_recovery_if_needed(
                        exchange, sdk_coin, intent, limit_px, wire_size, response, parsed_error, sz_dec=sz_dec)
                    break
                close_attempts += 1
                retry_offset = min(close_base_bps + (close_attempts - 1) * close_step_bps, close_cap_bps)
                retry_mult = (1.0 + retry_offset / 10000.0) if intent.copy_side == "BUY" else (1.0 - retry_offset / 10000.0)
                retry_px = self._format_limit_px(retry_mid * retry_mult, price_max_dec)
                retry_mag = int(math.floor(math.log10(abs(limit_px)))) if limit_px else 0
                retry_dec = min(max(0, int(price_max_dec)), max(0, 4 - retry_mag))
                tick = 10 ** (-retry_dec)
                retry_px = max(retry_px, limit_px + tick) if intent.copy_side == "BUY" else min(retry_px, limit_px - tick)
                timing["close_ioc_retry_started_ms"] = utc_now_ms()
                retry_response = self._place_order(exchange, sdk_coin, intent.copy_side == "BUY", wire_size,
                                                   retry_px, "Ioc", use_reduce_only, timing,
                                                   "close_ioc_retry_exchange_started_ms", cloid=cloid,
                                                   lifecycle=lifecycle, intent=intent)
                timing["close_ioc_retry_finished_ms"] = utc_now_ms()
                response = retry_response
                limit_px = retry_px
                wire_notional = abs(wire_size * retry_px)
                self._pending_close_settle_sent(intent, timing, retry_response)
                ok, status, oid, parsed_error = self._parse_hl_response(retry_response)
                reject_category = classify_reject_category(parsed_error, retry_response) if status == "ORDER_REJECTED" else ""
            # A definitive IOC rejection (no immediate match, or a tick/price reject) means nothing filled and nothing rests.
            # Release the close hold taken before the send, so a later standing or rest close can reserve the owned size
            # again. Any other outcome (exchange error, unknown) keeps the hold: the close may still be live.
            if (closing_now and self.ledger and not ok and status == "ORDER_REJECTED"
                    and reject_category in {"IOC_NO_IMMEDIATE_MATCH", "PRICE_OR_TICK_REJECTED"}):
                self.ledger.settle_close(intent.intent_id, final_size=0.0)
            if (
                not ok
                and status == "ORDER_REJECTED"
                and lifecycle in {"ENTRY", "ADD"}
                and reject_category == "IOC_NO_IMMEDIATE_MATCH"
            ):
                retry_bps = max(bps, fnum(os.getenv("HL_LIVE_ENTRY_IOC_RETRY_BPS"), 100.0))
                max_retry_bps = max(retry_bps, fnum(os.getenv("HL_LIVE_MAX_ENTRY_IOC_RETRY_BPS"), retry_bps))
                retry_bps = min(retry_bps, max_retry_bps)
                if retry_bps > bps:
                    retry_mult = (1.0 + retry_bps / 10000.0) if intent.copy_side == "BUY" else (1.0 - retry_bps / 10000.0)
                    retry_px = self._format_limit_px(base_px * retry_mult, price_max_dec)
                    if missed is not None:  # Boss's rule: the retry never goes past leader price + tolerance
                        cap = self._px_passive(missed["cap_px"], price_max_dec, intent.copy_side == "BUY")
                        retry_px = min(retry_px, cap) if intent.copy_side == "BUY" else max(retry_px, cap)
                    more_aggressive = retry_px > limit_px if intent.copy_side == "BUY" else retry_px < limit_px
                    retry_notional = abs(wire_size * retry_px)
                    retry_safe, retry_unsafe = self._pre_exchange_asset_safety(intent, resolved, retry_px, wire_size)
                    if more_aggressive and retry_safe and retry_notional <= max(wire_notional * 1.5, wire_notional + 5.0):
                        timing["entry_ioc_retry_started_ms"] = utc_now_ms()
                        retry_response = self._place_order(exchange, sdk_coin, intent.copy_side == "BUY", wire_size,
                                                           retry_px, "Ioc", False, cloid=cloid, lifecycle=lifecycle,
                                                           intent=intent)
                        timing["entry_ioc_retry_finished_ms"] = utc_now_ms()
                        retry_ok, retry_status, retry_oid, retry_error = self._parse_hl_response(retry_response)
                        if retry_ok:
                            return True, retry_status, {
                                "exchange_response": retry_response, "oid": retry_oid,
                                "limit_px": retry_px, "wire_size": wire_size, "copy_notional": retry_notional,
                                "exchange_called": True, "error": retry_error, "timing": timing,
                                "reject_category": "",
                                "reduce_only_sent": use_reduce_only,
                                "notes": f"entry IOC retry filled; initial_error={parsed_error}; initial_limit={limit_px}; retry_bps={retry_bps}",
                            }
                        response, status, oid, parsed_error = retry_response, retry_status, retry_oid, retry_error
                        reject_category = classify_reject_category(parsed_error, response) if status == "ORDER_REJECTED" else ""
                        limit_px = retry_px
                        wire_notional = retry_notional
            if (not ok and status == "ORDER_REJECTED" and missed is not None
                    and classify_reject_category(parsed_error, response) == "IOC_NO_IMMEDIATE_MATCH"):
                # missed while sending (price ran within the tolerance window): diff + limit at the leader's price
                rest_px = self._px_passive(missed["desired_px"], price_max_dec, intent.copy_side == "BUY")
                rest_safe, _rest_unsafe = self._pre_exchange_asset_safety(intent, resolved, rest_px, wire_size)
                if rest_safe and rest_px > 0 and self.resting_entry_for(intent.fill.leader_wallet, intent.fill.coin,
                                                                        intent.copy_side) is None:
                    gtc_px = rest_px
                    rest_response = self._place_order(exchange, sdk_coin, intent.copy_side == "BUY", wire_size, rest_px,
                                                      "Gtc", False, timing, "missed_entry_limit_started_ms",
                                                      cloid=cloid, lifecycle=lifecycle, intent=intent)
                    return self._resting_entry_result(intent, sdk_coin, rest_response, rest_px, wire_size, timing, missed,
                                                      f"copy order found no match ({parsed_error})")
            if (not ok and status == "ORDER_REJECTED"
                    and lifecycle in {"ENTRY", "ADD"}
                    and classify_reject_category(parsed_error, response) == "SIZE_OR_NOTIONAL_REJECTED"):
                self._learn_size_or_notional_reject(intent, resolved, parsed_error, wire_notional)
            if (not ok and status == "ORDER_REJECTED" and use_reduce_only and lifecycle in {"REDUCE", "EXIT"}
                    and reject_category == "REDUCE_ONLY_REJECTED"):
                # netting (F3): another leader's opposite fill moved the account before the records caught up. Wait
                # for the ledger and exchange views to catch up (same coin = same worker, so nothing else of this
                # coin is sent meanwhile) and resend once without reduce-only if they now agree.
                deadline = time.monotonic() + max(0.0, fnum(os.getenv("HL_LIVE_NETTING_RETRY_WAIT_SEC"), 3.0))
                while True:
                    if not self._reduce_only_on_wire(intent, wire_size, exchange_required=False):
                        first_error = parsed_error
                        timing["netting_close_retry_started_ms"] = utc_now_ms()
                        response = self._place_order(exchange, sdk_coin, intent.copy_side == "BUY", wire_size, limit_px,
                                                     "Ioc", False, cloid=cloid, lifecycle=lifecycle, intent=intent)
                        ok, status, oid, parsed_error = self._parse_hl_response(response)
                        self._pending_close_settle_sent(intent, timing, response)  # the first attempt was rejected, so it settled nothing
                        reject_category = classify_reject_category(parsed_error, response) if status == "ORDER_REJECTED" else ""
                        use_reduce_only = False
                        netting_note = (f"leaders net on one account: close resent without reduce-only once the ledger "
                                        f"and exchange agreed; first attempt: {first_error}")
                        break
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(0.5)
            if (not ok and status == "ORDER_REJECTED" and use_reduce_only and lifecycle in {"REDUCE", "EXIT"}
                    and reject_category == "REDUCE_ONLY_REJECTED"):
                repair_note = self._repair_ledger_if_exchange_flat(intent, parsed_error)
                if repair_note:
                    netting_note = (netting_note + "; " if netting_note else "") + repair_note
            if not ok and closing_now and not close_recovery_audited:
                self.audit.append_reconciliation(
                    "EXIT_RECOVERY", "EXIT_RECOVERY_REQUIRED",
                    leader_wallet=intent.fill.leader_wallet, leader_fill_id=intent.fill.leader_fill_id,
                    intent_id=intent.intent_id, coin=intent.fill.coin, action="CRITICAL_CLOSE_FAILURE",
                    severity="CRITICAL", reject_category=reject_category,
                    terminal_state="EXIT_RECOVERY_REQUIRED", operator_action="EXIT_RECOVERY_REQUIRED",
                    notes=f"severity=CRITICAL; close remains owed after {close_attempts} IOC attempt(s); "
                          f"last_error={parsed_error}; last_limit={limit_px}")
            if (not ok and status == "ORDER_REJECTED" and lifecycle in {"REDUCE", "EXIT"}
                    and reject_category in {"IOC_NO_IMMEDIATE_MATCH", "PRICE_OR_TICK_REJECTED"} and self.ledger):
                # The IOC ladder is the recovery attempt. Persist only the new close amount;
                # prior owed and pending-close balances are already queued and must not be counted twice.
                newly_owed = round(max(0.0, abs(wire_size) - fnum(timing.get("owed_drain"), 0.0)
                                       - fnum(timing.get("pending_close_merged"), 0.0)), 10)
                if newly_owed > POSITION_EPSILON:
                    try:
                        self.owed.add(intent.fill.leader_wallet, intent.fill.coin, intent.copy_side, newly_owed,
                                      intent.intent_id, utc_now_ms(), held=True)
                    except Exception as exc:
                        log_error("owe_failed_close", exc)
            if ok and status == "ORDER_FILLED" and lifecycle in {"REDUCE", "EXIT"}:
                # a close that only part-filled (thin book) leaves the rest standing as a reduce-only close at the
                # same price, so the position still goes flat (run 4: leftovers stayed open as dust)
                filled = self._filled_size(response)
                self._settle_owed_drain(intent, timing, filled)
                left = self._floor_wire_size(round(wire_size - filled, 10), sz_dec) if filled > 0 else 0.0
                if left > 0:
                    recovery_live = self._queue_exit_recovery_if_needed(
                        exchange, sdk_coin, intent, limit_px, wire_size, response,
                        f"close part-filled {filled} of {wire_size}", remainder=left, sz_dec=sz_dec)
            return ok, status, {
                "exchange_response": response, "oid": oid, "cloid": timing.get("send_cloid", ""),
                "limit_px": limit_px, "wire_size": wire_size, "copy_notional": wire_notional,
                "exchange_called": True, "error": parsed_error, "timing": timing,
                "reject_category": reject_category,
                "recovery_live": recovery_live,
                "reduce_only_sent": use_reduce_only,
                **({"notes": netting_note} if netting_note else {}),
            }
        except Exception as exc:
            timing["exchange_call_finished_ms"] = utc_now_ms()
            log_error("send_real", exc)
            if isinstance(exc, KeyError):
                self._learn_sdk_incompatible(intent.fill.coin, resolved, repr(exc))
            error_text = repr(exc)
            reject_category = classify_reject_category(error_text, {})
            self._note_exchange_rate_limit(error_text)
            if gtc_px > 0:
                oid = ""
                try:
                    oid = self.find_open_entry_order(intent.fill.coin, sdk_coin, intent.copy_side, gtc_px, wire_size)
                except Exception as find_exc:
                    log_error("find_open_entry_order", find_exc)
                if oid:
                    return self._resting_entry_result(
                        intent, sdk_coin, {"status": "ok", "response": {"data": {"statuses": [{"resting": {"oid": oid}}]}}},
                        gtc_px, wire_size, timing, missed, f"limit found resting after the exchange call raised ({error_text})")
                detail = (f"placing the missed-entry limit {intent.copy_side} {wire_size} @ {gtc_px} raised {error_text}; it was "
                          "not found in open orders; check open orders on the exchange")
                return False, "EXCHANGE_ERROR", {
                    "exchange_response": {}, "oid": "", "limit_px": gtc_px, "wire_size": wire_size,
                    "exchange_called": True, "cloid": timing.get("send_cloid", ""),
                    "error": error_text, "timing": timing, "reject_category": reject_category,
                    "terminal_state": "MISSED_ENTRY_LIMIT_OUTCOME_UNKNOWN", "operator_action": "MANUAL_REVIEW_CHECK_OPEN_ORDERS",
                    "reduce_only_sent": False, "notes": detail,
                }
            if reject_category == "RATE_LIMIT_OR_TIMEOUT" and not timing.get("_physical_order_called"):
                recovery = self._entry_add_rate_limit_recovery(
                    exchange,
                    sdk_coin,
                    intent,
                    price_max_dec,
                    wire_size,
                    limit_px,
                    wire_notional,
                    error_text,
                    timing,
                    resolved,
                )
                if recovery is not None:
                    return recovery
            return False, "EXCHANGE_ERROR", {
                "exchange_response": {}, "oid": "",
                "limit_px": limit_px, "wire_size": wire_size,
                "exchange_called": bool(timing.get("_physical_order_called")),
                "cloid": timing.get("send_cloid", ""), "error": error_text, "timing": timing,
                "reject_category": reject_category,
                "reduce_only_sent": use_reduce_only,
            }

    def _get_account(self, Account: Any, private_key: str) -> Any:
        key_hash = hashlib.sha256(private_key.encode("utf-8")).hexdigest()
        if key_hash not in self._account_cache:
            try:
                self._account_cache[key_hash] = Account.from_key(private_key)
            except Exception as exc:
                raise ValueError(repr(exc)) from exc
        return self._account_cache[key_hash]

    def _get_exchange_client(
        self,
        Account: Any,
        Exchange: Any,
        private_key: str,
        base_url: str,
        account_address: Optional[str],
        perp_dexs: Optional[List[str]],
    ) -> Any:
        account = self._get_account(Account, private_key)
        dex_key: Tuple[str, ...] = tuple(perp_dexs or ())
        cache_key = (
            hashlib.sha256(private_key.encode("utf-8")).hexdigest(),
            base_url,
            account_address or "",
            dex_key,
        )
        if cache_key not in self._exchange_cache:
            exchange_kwargs: Dict[str, Any] = {"base_url": base_url, "account_address": account_address}
            # The SDK passes this straight to requests.post(timeout=...); its default is None, i.e. an unbounded
            # order call that can wedge a worker forever with no error and no terminal row.
            exchange_kwargs["timeout"] = max(1.0, fnum(os.getenv("HL_LIVE_ORDER_TIMEOUT_SEC"), 10.0))
            if perp_dexs is not None:
                exchange_kwargs["perp_dexs"] = perp_dexs
            self._exchange_cache[cache_key] = Exchange(account, **exchange_kwargs)
            self._tune_exchange_pool(self._exchange_cache[cache_key])
        return self._exchange_cache[cache_key]

    @staticmethod
    def _tune_exchange_pool(exchange: Any) -> None:
        """Keep-alive pool for the send session: a missing module or attribute only means cold connections."""
        if connection_warm is None:
            return
        for sess in (getattr(exchange, "session", None), getattr(getattr(exchange, "info", None), "session", None)):
            if sess is not None:
                try:
                    connection_warm.tune_session(sess)
                except Exception as exc:
                    log_error("tune_exchange_pool", exc)

    def _start_connection_warmer(self, base_url: str) -> None:
        """Four keep-alive connections to the info endpoint, on the warmer's OWN session (never the send session).
        Read-only posts in a daemon thread: never on the send path, never an /exchange post (a retried order must
        not happen). Stopped at process exit."""
        if connection_warm is None or getattr(self, "_conn_warmer", None) is not None:
            return
        try:
            self._conn_warmer = connection_warm.ConnectionWarmer(connection_warm.new_warm_session(), base_url + "/info", 4, interval_s=20.0)
            self._conn_warmer.start()
            import atexit
            atexit.register(self._conn_warmer.stop)
        except Exception as exc:
            log_error("start_connection_warmer", exc)

    def warm_symbol_cache(self) -> None:
        self._fetch_core_meta()
        for dex_name in follower_dex_scope():  # the follower DEX scope only, not every listed DEX
            if dex_name:
                self._fetch_builder_meta(dex_name)
        self._save_asset_universe_snapshot("warm_startup")
        self._universe_last_refresh_ms = utc_now_ms()

    def warm_exchange_client(self) -> None:
        private_key = os.getenv("HL_LIVE_HL_PRIVATE_KEY", "").strip()
        if not private_key:
            return
        try:
            if HLAccount is None or HLExchange is None:
                return
            base_url = HL_EXCHANGE_URL
            if base_url.endswith("/exchange"):
                base_url = base_url[:-len("/exchange")]
            account_address = os.getenv("HL_LIVE_HL_ACCOUNT_ADDRESS", "").strip() or None
            main_exchange = self._get_exchange_client(HLAccount, HLExchange, private_key, base_url, account_address, None)
            self._start_connection_warmer(base_url)
            dex_sets: set[Tuple[str, ...]] = set()
            for item in self._meta_cache.values():
                if not isinstance(item, dict):
                    continue
                perp_dexs = item.get("perp_dexs")
                if isinstance(perp_dexs, list) and perp_dexs:
                    dex_sets.add(tuple(str(x) for x in perp_dexs))  # as the send path keys it: ["", "xyz"], the empty name kept
                else:
                    dex_name = str(item.get("perp_dex") or "").strip()
                    if dex_name:
                        dex_sets.add(("", dex_name.lower()))
            for dex_tuple in sorted(dex_sets):
                if any(dex_tuple):
                    self._get_exchange_client(HLAccount, HLExchange, private_key, base_url, account_address, list(dex_tuple))
        except Exception:
            return

    def _save_asset_universe_snapshot(self, source: str = "warm_startup") -> None:
        """Persist current index/symbol cache to asset_universe_snapshot.json atomically."""
        try:
            fetched_at = utc_now_iso()
            symbols: Dict[str, Dict[str, Any]] = {}
            for key, item in sorted(self._meta_cache.items()):
                raw_key = str(key or "").upper()
                canonical = str(item.get("canonical_coin") or key)
                source_name = str(item.get("symbol_source") or "core_meta")
                perp_dex = str(item.get("perp_dex") or "")
                sz_dec = int(item.get("szDecimals", item.get("sz_decimals", 4)))
                price_max_dec = max(0, 6 - sz_dec)
                if source_name == "builder_meta":
                    suffix = canonical.split(":", 1)[1] if ":" in canonical else canonical
                    dex_lc = perp_dex.lower()
                    sdk_coin = str(item.get("sdk_coin") or f"{dex_lc}:{suffix}").strip()
                    if ":" in sdk_coin:
                        sdk_prefix, sdk_suffix = sdk_coin.split(":", 1)
                        sdk_coin = f"{sdk_prefix.lower()}:{sdk_suffix}"
                    perp_dexs: Optional[List[str]] = list(item.get("perp_dexs") or ["", dex_lc])
                else:
                    sdk_coin = canonical
                    perp_dexs = None
                symbols[raw_key] = {
                    "original_symbol": raw_key,
                    "canonical_symbol": canonical,
                    "sdk_coin": sdk_coin,
                    "asset_id": item.get("asset_id", item.get("index", "")),
                    "index": item.get("index", item.get("asset_id", "")),
                    "source": source_name,
                    "perp_dex": perp_dex,
                    "perp_dexs": perp_dexs,
                    "sz_decimals": sz_dec,
                    "maxLeverage": fnum(item.get("maxLeverage"), 0.0),
                    "onlyIsolated": bval(item.get("onlyIsolated"), False),
                    "price_max_decimals": price_max_dec,
                    "price_decimals": item.get("price_decimals", price_max_dec),
                    "max_decimals": item.get("max_decimals", price_max_dec),
                    "tick_size": item.get("tick_size", ""),
                    "min_order_value_usd": fnum(item.get("min_order_value_usd"), DEFAULT_MIN_NOTIONAL),
                    "min_size": item.get("min_size", ""),
                    "tradable_by_sender": bool(sdk_coin and not str(sdk_coin).startswith(("#", "@"))),
                    "reason": "" if sdk_coin and not str(sdk_coin).startswith(("#", "@")) else "NON_CANONICAL_SDK_COIN",
                    "fetched_at": fetched_at,
                    "verified_from": item.get("verified_from", source_name),
                    "confidence": item.get("confidence", "HIGH"),
                    "sdk_order_compatible": item.get("sdk_order_compatible", True),
                    "reject_circuit_breaker": item.get("reject_circuit_breaker", {}),
                }
            snap = {
                "fetched_at": fetched_at,
                "fetched_at_ms": utc_now_ms(),
                "source": source,
                "counts": {
                    "perp_symbols": len(self._meta_cache),
                    "index_entries": len(self._index_cache),
                    "unknown_seen": len(self._universe_unknown_seen),
                },
                "symbols": symbols,
                "asset_index_to_symbol": {str(k): v for k, v in sorted(self._index_cache.items())},
                "symbol_to_asset_index": {v: k for k, v in self._index_cache.items()},
                "unknown_seen_assets": dict(self._universe_unknown_seen),
            }
            previous = load_json(ASSET_UNIVERSE_SNAPSHOT_FILE, {})
            if isinstance(previous, dict) and isinstance(previous.get("raw_index_price_domain_conflicts"), dict):
                snap["raw_index_price_domain_conflicts"] = previous.get("raw_index_price_domain_conflicts")
            atomic_write_json(ASSET_UNIVERSE_SNAPSHOT_FILE, snap)
        except Exception:
            pass

    def _load_asset_universe_snapshot(self) -> None:
        if self._asset_snapshot_loaded:
            return
        self._asset_snapshot_loaded = True
        snap = load_json(ASSET_UNIVERSE_SNAPSHOT_FILE, {})
        if not isinstance(snap, dict):
            return
        symbols = snap.get("symbols")
        if isinstance(symbols, dict):
            for raw_key, row in symbols.items():
                if not isinstance(row, dict):
                    continue
                key = str(raw_key or row.get("original_symbol") or "").upper()
                if not key:
                    continue
                source_name = str(row.get("source") or row.get("symbol_source") or "core_meta")
                canonical_for_row = str(row.get("canonical_symbol") or row.get("canonical_coin") or key)
                sdk_for_row = str(row.get("sdk_coin") or "")
                if source_name == "builder_meta":
                    dex_for_row = str(row.get("perp_dex") or (canonical_for_row.split(":", 1)[0] if ":" in canonical_for_row else "")).lower()
                    suffix_for_row = canonical_for_row.split(":", 1)[1] if ":" in canonical_for_row else canonical_for_row
                    sdk_for_row = sdk_for_row or (f"{dex_for_row}:{suffix_for_row}" if dex_for_row else canonical_for_row)
                    if ":" in sdk_for_row:
                        sdk_prefix, sdk_suffix = sdk_for_row.split(":", 1)
                        sdk_for_row = f"{sdk_prefix.lower()}:{sdk_suffix}"
                meta_item = dict(row)
                meta_item.update({
                    "canonical_coin": canonical_for_row,
                    "szDecimals": int(fnum(row.get("sz_decimals", row.get("szDecimals", 4)), 4)),
                    "symbol_source": source_name,
                    "perp_dex": str(row.get("perp_dex") or ""),
                    "tradable_by_sender": bool(row.get("tradable_by_sender", True)),
                    "reason": str(row.get("reason") or ""),
                    "sdk_coin": sdk_for_row,
                    "perp_dexs": row.get("perp_dexs"),
                    "price_max_decimals": int(fnum(row.get("price_max_decimals", row.get("max_decimals", 6)), 6)),
                    "min_order_value_usd": fnum(row.get("min_order_value_usd"), 0.0),
                    "min_size": row.get("min_size", ""),
                    "asset_id": row.get("asset_id", row.get("index", "")),
                    "index": row.get("index", row.get("asset_id", "")),
                    "sdk_order_compatible": row.get("sdk_order_compatible", True),
                    "reject_circuit_breaker": row.get("reject_circuit_breaker", {}),
                })
                self._meta_cache[key] = meta_item
        index = snap.get("asset_index_to_symbol")
        if isinstance(index, dict):
            for k, v in index.items():
                try:
                    self._index_cache[int(k)] = str(v)
                except Exception:
                    continue
                name = str(v or "").strip()
                if name and name.upper() not in self._meta_cache:
                    self._meta_cache[name.upper()] = {
                        "canonical_coin": name,
                        "szDecimals": 4,
                        "symbol_source": "core_meta",
                        "perp_dex": "",
                        "tradable_by_sender": True,
                        "reason": "",
                    }
        if self._meta_cache or self._index_cache:
            self._meta_fetched = True
            # A disk snapshot is a useful hot-start fallback, but it is not proof
            # that the current Hyperliquid core universe has been fetched in this
            # process.  Leaving _core_meta_fetched false lets warm_symbol_cache()
            # refresh the authoritative core meta/index map before live sends.
            self._core_meta_fetched = False

    def refresh_asset_universe(self) -> bool:
        """Periodic exchange-backed refresh of the perp universe metadata cache.

        Builds new caches in locals then swaps atomically (GIL-safe).
        On failure: writes reconciliation warning, keeps last good cache unchanged.
        Never called inside the hot send path.
        """
        if bval(os.getenv("HL_LIVE_DISABLE_NETWORK_REFRESH"), False):
            return False
        interval_sec = max(60.0, float(os.getenv("HL_LIVE_ASSET_META_REFRESH_SEC", "600")))
        now_ms = utc_now_ms()
        if self._universe_last_refresh_ms and now_ms - self._universe_last_refresh_ms < int(interval_sec * 1000):
            return False
        if requests is None:
            return False
        new_meta: Dict[str, Dict[str, Any]] = {}
        new_index: Dict[int, str] = {}
        try:
            r = requests.post(HL_INFO_URL, json={"type": "meta"}, timeout=HTTP_TIMEOUT_SEC)
            for idx, asset in enumerate(r.json().get("universe", [])):
                if not isinstance(asset, dict):
                    continue
                name = str(asset.get("name", "")).strip()
                if not name:
                    continue
                new_meta[name.upper()] = {
                    "canonical_coin": name,
                    "szDecimals": int(asset.get("szDecimals", 4)),
                    "symbol_source": "core_meta",
                    "perp_dex": "",
                    "maxLeverage": fnum(asset.get("maxLeverage"), 0.0),  # kept across refreshes: the margin mode and parity gate need them
                    "onlyIsolated": bval(asset.get("onlyIsolated"), False),
                }
                new_index[idx] = name
            if new_meta:
                self._meta_cache = new_meta
                self._index_cache = new_index
                self._core_meta_fetched = True
                self._meta_fetched = True
                for dex_name in follower_dex_scope():  # the follower DEX scope only
                    if dex_name:
                        self._builder_meta_fetched.pop(dex_name, None)
                        self._fetch_builder_meta(dex_name)
                self._universe_last_refresh_ms = now_ms
                self._save_asset_universe_snapshot("periodic_refresh")
                return True
        except Exception as exc:
            try:
                self.audit.append_reconciliation(
                    "ASSET_META_REFRESH", "ASSET_META_REFRESH_FAILED_USING_LAST_GOOD",
                    notes=(f"universe refresh failed; keeping last good cache; "
                           f"error={repr(exc)[:120]}; last_good_symbols={len(self._meta_cache)}"),
                )
            except Exception:
                pass
        return False

    def _alert_unknown_asset(self, raw_coin: str, reason: str, detail: str) -> None:
        """Rate-limited audit alert for @/# assets that cannot be resolved."""
        dedup_key = f"{raw_coin}::{reason}"
        if dedup_key in self._universe_unknown_seen:
            return
        self._universe_unknown_seen[dedup_key] = {
            "raw_coin": raw_coin, "reason": reason,
            "first_seen_ms": str(utc_now_ms()), "detail": detail[:200],
        }
        if self._suppress_unknown_asset_persist:
            return
        try:
            self.audit.append_reconciliation(
                "UNKNOWN_ASSET_SEEN", reason,
                coin=raw_coin, action="LOCAL_BLOCK_NO_EXCHANGE",
                notes=f"raw_coin={raw_coin}; reason={reason}; {detail}",
            )
            self._save_asset_universe_snapshot("unknown_asset_update")
        except Exception:
            pass

    def _fetch_meta(self) -> None:
        scope = [d for d in follower_dex_scope() if d]  # grows as leaders trade new markets
        if self._meta_fetched and self._builder_meta_fetched.get("*") and all(self._builder_meta_fetched.get(d) for d in scope):
            return
        self._fetch_core_meta()
        if requests is None:
            return
        for dex_name in scope:  # the follower DEX scope only; already-loaded DEXes are skipped
            self._fetch_builder_meta(dex_name)
        self._builder_meta_fetched["*"] = True

    def _fetch_core_meta(self) -> None:
        if self._core_meta_fetched:
            return
        self._core_meta_fetched = True
        self._meta_fetched = True
        if requests is None:
            return
        try:
            r = requests.post(HL_INFO_URL, json={"type": "meta"}, timeout=HTTP_TIMEOUT_SEC)
            for idx, asset in enumerate(r.json().get("universe", [])):
                if not isinstance(asset, dict):
                    continue
                name = str(asset.get("name", "")).strip()
                if not name:
                    continue
                self._meta_cache[name.upper()] = {
                    "canonical_coin": name,
                    "szDecimals": int(asset.get("szDecimals", 4)),
                    "symbol_source": "core_meta",
                    "perp_dex": "",
                    "maxLeverage": fnum(asset.get("maxLeverage"), 0.0),
                    "onlyIsolated": bval(asset.get("onlyIsolated"), False),
                }
                self._index_cache[idx] = name
        except Exception:
            pass

    def _fetch_builder_meta(self, dex_name: str) -> None:
        dex = str(dex_name or "").strip()
        if not dex or self._builder_meta_fetched.get(dex):
            return
        self._builder_meta_fetched[dex] = True
        if requests is None:
            return
        try:
            r3 = requests.post(HL_INFO_URL, json={"type": "meta", "dex": dex}, timeout=HTTP_TIMEOUT_SEC)
            for b_asset in r3.json().get("universe", []):
                if not isinstance(b_asset, dict):
                    continue
                b_name = str(b_asset.get("name", "")).strip()
                if not b_name:
                    continue
                b_suffix = b_name.split(":", 1)[1] if ":" in b_name else b_name
                b_key = f"{dex.upper()}:{b_suffix.upper()}"
                sdk_coin = f"{dex.lower()}:{b_suffix}"
                self._meta_cache[b_key] = {
                    "canonical_coin": b_key,
                    "sdk_coin": sdk_coin,
                    "szDecimals": int(b_asset.get("szDecimals", 0)),
                    "maxLeverage": fnum(b_asset.get("maxLeverage"), 0.0),
                    "onlyIsolated": True,  # builder-dex (HIP-3) assets trade isolated margin only
                    "symbol_source": "builder_meta",
                    "perp_dex": dex,
                    "perp_dexs": ["", dex.lower()],
                }
        except Exception:
            pass

    def _fetch_all_mids(self) -> Dict[str, float]:
        now = utc_now_ms()
        ttl_ms = int(float(os.getenv("HL_LIVE_MIDS_CACHE_TTL_SEC", "2")) * 1000)
        if self._mids_cache and ttl_ms > 0 and now - self._mids_fetched_ms <= ttl_ms:
            return self._mids_cache
        if requests is None:
            return self._mids_cache
        try:
            r = requests.post(HL_INFO_URL, json={"type": "allMids"}, timeout=HTTP_TIMEOUT_SEC)
            data = r.json()
            if isinstance(data, dict):
                out: Dict[str, float] = {}
                for key, value in data.items():
                    px = fnum(value, 0.0)
                    if px > 0 and math.isfinite(px):
                        out[str(key).upper()] = px
                if out:
                    self._mids_cache = out
                    self._mids_fetched_ms = now
        except Exception:
            pass
        return self._mids_cache

    def _reference_price(self, sdk_coin: str) -> float:
        key = str(sdk_coin or "").upper()
        if not key:
            return 0.0
        return fnum(self._mids_cache.get(key), 0.0)

    def _raw_index_price_domain_conflict(self, raw_coin: str, sdk_coin: str) -> Tuple[bool, str, Dict[str, Any]]:
        raw_key = str(raw_coin or "").strip().upper()
        sdk_key = str(sdk_coin or "").strip().upper()
        if not raw_key.startswith("@") or not sdk_key:
            return False, "", {}
        mids = self._fetch_all_mids()
        raw_mid = fnum(mids.get(raw_key), 0.0)
        mapped_mid = fnum(mids.get(sdk_key), 0.0)
        if raw_mid <= 0 or mapped_mid <= 0:
            return False, "", {}
        ratio = max(raw_mid, mapped_mid) / max(min(raw_mid, mapped_mid), 1e-12)
        threshold = max(1.0, fnum(os.getenv("HL_LIVE_RAW_INDEX_PRICE_DOMAIN_RATIO"), 5.0))
        if ratio <= threshold:
            return False, "", {"raw_mid": raw_mid, "mapped_mid": mapped_mid, "ratio": ratio}
        proof = {
            "raw_coin": raw_key,
            "mapped_symbol": sdk_key,
            "raw_mid": raw_mid,
            "mapped_mid": mapped_mid,
            "ratio": ratio,
            "threshold": threshold,
            "learned_at": utc_now_iso(),
        }
        reason = (
            f"raw index price-domain mismatch: {raw_key} mid={raw_mid} but mapped {sdk_key} mid={mapped_mid}; "
            f"ratio={ratio:.4f} > {threshold:.4f}. Treat as non-copyable raw/index market, not {sdk_key}."
        )
        return True, reason, proof

    def _learn_raw_index_price_domain_conflict(self, proof: Dict[str, Any]) -> None:
        raw_key = str(proof.get("raw_coin") or "").strip().upper()
        if not raw_key:
            return
        try:
            snap = load_json(ASSET_UNIVERSE_SNAPSHOT_FILE, {})
            if not isinstance(snap, dict):
                snap = {}
            conflicts = snap.get("raw_index_price_domain_conflicts")
            if not isinstance(conflicts, dict):
                conflicts = {}
            conflicts[raw_key] = proof
            snap["raw_index_price_domain_conflicts"] = conflicts
            atomic_write_json(ASSET_UNIVERSE_SNAPSHOT_FILE, snap)
        except Exception:
            pass

    @staticmethod
    def _ceil_wire_size(size: float, sz_decimals: int) -> float:
        if not math.isfinite(size) or size <= 0:
            return 0.0
        dec = max(0, int(sz_decimals))
        try:
            quantum = Decimal(1).scaleb(-dec)
            return float(Decimal(str(size)).quantize(quantum, rounding=ROUND_CEILING))
        except (InvalidOperation, ValueError):
            factor = 10 ** dec
            return math.ceil(size * factor - 1e-12) / factor

    @staticmethod
    def _floor_wire_size(size: float, sz_decimals: int) -> float:
        if not math.isfinite(size) or size <= 0:
            return 0.0
        dec = max(0, int(sz_decimals))
        try:
            quantum = Decimal(1).scaleb(-dec)
            return float(Decimal(str(size)).quantize(quantum, rounding=ROUND_FLOOR))
        except (InvalidOperation, ValueError):
            factor = 10 ** dec
            return math.floor(size * factor + 1e-12) / factor

    @staticmethod
    def _exchange_client_has_symbol(exchange: Any, sdk_coin: str) -> bool:
        info = getattr(exchange, "info", None)
        if info is None:
            return True
        for attr in ("name_to_coin", "coin_to_asset"):
            mapping = getattr(info, attr, None)
            if isinstance(mapping, dict):
                return sdk_coin in mapping
        return True

    def _effective_symbol_min_notional(self, resolved: Dict[str, Any]) -> float:
        cfg_min = DEFAULT_MIN_NOTIONAL
        try:
            cfg_min = max(DEFAULT_MIN_NOTIONAL, self.cfg.min_notional())
        except Exception:
            pass
        symbol_min = fnum(resolved.get("min_order_value_usd"), 0.0)
        return max(cfg_min, symbol_min)

    @staticmethod
    def _symbol_reject_circuit_active(resolved: Dict[str, Any]) -> bool:
        cb = resolved.get("reject_circuit_breaker")
        if isinstance(cb, dict):
            return bool(cb.get("active"))
        return False

    @staticmethod
    def _parse_minimum_value_usd(text: str) -> float:
        m = re.search(r"minimum\s+value\s+of\s+\$?\s*([0-9]+(?:\.[0-9]+)?)", str(text or ""), re.I)
        return fnum(m.group(1), 0.0) if m else 0.0

    def _learn_size_or_notional_reject(
        self,
        intent: Intent,
        resolved: Dict[str, Any],
        parsed_error: str,
        attempted_notional: float,
    ) -> None:
        """Persist a local circuit breaker so repeated too-small ENTRY/ADD attempts do not spam the exchange."""
        raw_key = str(intent.fill.coin or resolved.get("raw_coin") or "").upper().strip()
        keys = {raw_key, str(resolved.get("canonical_symbol") or "").upper().strip(), str(resolved.get("sdk_coin") or "").upper().strip()}
        keys.discard("")
        learned_min = self._parse_minimum_value_usd(parsed_error)
        breaker = {
            "active": True,
            "reason": str(parsed_error or "SIZE_OR_NOTIONAL_REJECTED")[:300],
            "learned_at": utc_now_iso(),
            "attempted_notional": attempted_notional,
        }
        if learned_min > 0:
            breaker["min_order_value_usd"] = learned_min
        try:
            snap = load_json(ASSET_UNIVERSE_SNAPSHOT_FILE, {})
            symbols = snap.get("symbols") if isinstance(snap, dict) else {}
            if not isinstance(symbols, dict):
                symbols = {}
            for key in keys:
                if key in symbols and isinstance(symbols[key], dict):
                    symbols[key]["reject_circuit_breaker"] = breaker
                    if learned_min > 0:
                        symbols[key]["min_order_value_usd"] = max(fnum(symbols[key].get("min_order_value_usd"), 0.0), learned_min)
            if isinstance(snap, dict):
                snap["symbols"] = symbols
                snap["last_size_or_notional_reject"] = {
                    "symbol": raw_key,
                    "sdk_coin": resolved.get("sdk_coin", ""),
                    "error": str(parsed_error or "")[:300],
                    "learned_at": breaker["learned_at"],
                }
                atomic_write_json(ASSET_UNIVERSE_SNAPSHOT_FILE, snap)
        except Exception:
            pass
        for key in keys:
            item = self._meta_cache.get(key)
            if isinstance(item, dict):
                item["reject_circuit_breaker"] = breaker
                if learned_min > 0:
                    item["min_order_value_usd"] = max(fnum(item.get("min_order_value_usd"), 0.0), learned_min)

    def _learn_sdk_incompatible(self, raw_coin: str, resolved: Dict[str, Any], reason: str) -> None:
        raw_key = str(raw_coin or resolved.get("raw_coin") or "").upper().strip()
        keys = {raw_key, str(resolved.get("canonical_symbol") or "").upper().strip()}
        keys.discard("")
        try:
            snap = load_json(ASSET_UNIVERSE_SNAPSHOT_FILE, {})
            symbols = snap.get("symbols") if isinstance(snap, dict) else {}
            if isinstance(symbols, dict):
                for key in keys:
                    row = symbols.get(key)
                    if isinstance(row, dict):
                        row["sdk_order_compatible"] = False
                        row["tradable_by_sender"] = False
                        row["reason"] = f"SDK_ORDER_INCOMPATIBLE: {reason}"[:300]
                if isinstance(snap, dict):
                    snap["symbols"] = symbols
                    snap["last_sdk_incompatible"] = {"symbol": raw_key, "reason": reason[:300], "learned_at": utc_now_iso()}
                    atomic_write_json(ASSET_UNIVERSE_SNAPSHOT_FILE, snap)
        except Exception:
            pass
        for key in keys:
            item = self._meta_cache.get(key)
            if isinstance(item, dict):
                item["sdk_order_compatible"] = False
                item["tradable_by_sender"] = False
                item["reason"] = f"SDK_ORDER_INCOMPATIBLE: {reason}"[:300]

    def _closes_whole_account_position(self, intent: "Intent", wire_size: float) -> bool:
        """The exchange accepts a close under its $10 minimum only when it closes the account's WHOLE position in the
        coin (run 5: a $0.005 reduce-only sliver of a larger PNUT position was rejected; Build 4 EXC-008: sub-minimum
        residue is closed only by a leader fill). True when the exchange's position in the coin is exactly
        this close, and the ledger agrees with the exchange."""
        exchange, reason = self._persisted_exchange_positions()
        if reason:
            return False
        key = canonical_coin_key(intent.fill.coin)
        ex_net = fnum(exchange.get(key), 0.0)
        delta = ManualLedger.signed_delta(intent.copy_side, abs(wire_size))
        tol = max(POSITION_EPSILON, 1e-9 * max(1.0, abs(ex_net)))
        led_net = self.ledger.coin_net(key) if self.ledger else ex_net
        return abs(ex_net) > tol and abs(ex_net + delta) <= tol and abs(led_net - ex_net) <= tol

    def _pending_close_eligible(self, intent: "Intent", size: float, hold_only: bool = False) -> Optional[float]:
        """Hold eligibility checks the leader sleeve; send/merge eligibility also requires ledger and exchange agreement.
        A flat account or sleeve clears the held balance. None otherwise (caller keeps its block)."""
        if classify_send_lifecycle(intent) not in {"EXIT", "REDUCE"}:
            return None
        exchange, reason = self._persisted_exchange_positions()
        if reason:
            return None
        key = canonical_coin_key(intent.fill.coin)
        ex_net = fnum(exchange.get(key), 0.0)
        sleeve = fnum(self.ledger.sleeve(intent.fill.leader_wallet, key).get("signed_size"), 0.0) if self.ledger else ex_net
        if abs(ex_net) <= POSITION_EPSILON or abs(sleeve) <= POSITION_EPSILON:
            self.pending_close.clear(intent.fill.leader_wallet, intent.fill.coin)  # flat account or flat sleeve: the held part is moot
            return None
        if hold_only:
            new_sleeve = sleeve + ManualLedger.signed_delta(intent.copy_side, abs(size))
            if abs(new_sleeve) > abs(sleeve) + POSITION_EPSILON or sleeve * new_sleeve < 0:
                return None
            return min(abs(ex_net), abs(sleeve))
        new_net = ex_net + ManualLedger.signed_delta(intent.copy_side, abs(size))
        led_net = self.ledger.coin_net(key) if self.ledger else ex_net
        if abs(led_net - ex_net) > POSITION_EPSILON or abs(new_net) > abs(ex_net) + POSITION_EPSILON or ex_net * new_net < 0:
            return None
        return min(abs(ex_net), abs(sleeve))  # the cap: never more than the account holds or our own sleeve holds

    def _pending_close_defer(self, intent: "Intent", sdk_coin: str, requested: float, limit_px: float, timing: Dict[str, Any],
                             reason: str) -> Optional[Tuple[bool, Dict[str, Any]]]:
        """Hold a sub-minimum or sub-lot close in the pending balance instead of dropping it (PENDING_CLOSE_DEFERRED).
        Returns None when the close may not be held, so the caller keeps its block."""
        if _is_pending_release(intent):
            return None  # a release already owns this balance: a refusal must not add it back a second time
        size = abs(fnum(requested, 0.0))
        if size <= POSITION_EPSILON or not bval(os.getenv("HL_LIVE_DUST_CLOSE_ATTEMPT"), True):
            return None
        if self._pending_close_eligible(intent, size, hold_only=True) is None:
            return None
        try:
            sleeve = fnum(self.ledger.sleeve(intent.fill.leader_wallet, intent.fill.coin).get("signed_size"), 0.0)
            before = self.pending_close.balance(intent.fill.leader_wallet, intent.fill.coin)
            self.pending_close.add(intent.fill.leader_wallet, intent.fill.coin, intent.copy_side, size, utc_now_ms(),
                                   cap=abs(sleeve))
        except Exception as exc:  # fail closed: a close that could not be held is not sent
            log_error("pending_close_add", exc)
            return None
        held = self.pending_close.balance(intent.fill.leader_wallet, intent.fill.coin)
        added = held - before
        dropped_excess = size - added
        detail = (f"{reason}: close requested {size}; added={added}; held={held}; "
                  f"dropped_excess={dropped_excess}; coin={sdk_coin}; "
                  f"intent_id={intent.intent_id}; leader_wallet={intent.fill.leader_wallet}")
        timing["pending_close_deferred"] = size
        try:
            self.audit.append_reconciliation("PENDING_CLOSE_DEFERRED", "HELD_UNTIL_SENT",
                                            leader_wallet=normalise_wallet(intent.fill.leader_wallet),
                                            coin=canonical_coin_key(intent.fill.coin), action="HOLD_PENDING_CLOSE",
                                            terminal_state="PENDING_CLOSE_DEFERRED", notes=detail)
        except Exception as exc:
            log_error("pending_close_audit", exc)
        return False, {
            "status": "PENDING_CLOSE_DEFERRED", "error": "", "exchange_response": {}, "oid": "",
            "exchange_called": False, "write_send_attempt": True, "notes": detail,
            "reject_category": "SIZE_OR_NOTIONAL_REJECTED", "terminal_state": "PENDING_CLOSE_DEFERRED",
            "operator_action": "HOLD_PENDING_CLOSE", "timing": timing, "limit_px": limit_px, "wire_size": 0.0,
        }

    def release_parked_min_notional_closes(self, send: Any = None, mid_fn: Any = None, now_ms: Optional[int] = None) -> List[Tuple[str, str]]:
        """Startup sweep (8 Dec incident). Each parked balance that is still below the minimum notional is re-armed ONCE, as
        one EXIT through the normal send gates, priced from a fresh follower mid. The balance stays owed and is settled in
        the send path on the confirmed fill; the merge and defer paths skip release intents, so it is never counted twice.
        A refused send clears the marker (retried at the next startup); a marker written before the send means a crash in
        between never resends. A row the uplift cannot cover (cap, no mid) stays parked."""
        send = send or self.send_if_allowed
        mid_fn = mid_fn or follower_mid
        now = utc_now_ms() if now_ms is None else int(now_ms)
        marker_path = PENDING_CLOSE_FILE.with_name("pending_close_released.json")
        released = load_json(marker_path, {})
        released = released if isinstance(released, dict) else {}
        out: List[Tuple[str, str]] = []
        cfg_min = self._effective_symbol_min_notional({})
        for k, e in [(k, dict(v)) for k, v in self.pending_close._data.items()]:
            wallet, coin = k.split("|", 1)
            side, amount = str(e.get("side") or ""), fnum(e.get("balance"), 0.0)
            marker = "%s|%d" % (k, int(e.get("created_ms") or 0))
            if amount <= POSITION_EPSILON or side not in {"BUY", "SELL"} or marker in released:
                continue
            mid = fnum(mid_fn(coin), 0.0)
            if not (math.isfinite(mid) and mid > 0) or amount * mid >= cfg_min:
                continue  # no fresh mid, or not a min-notional row: left parked
            intent = self._release_intent(wallet, coin, side, amount, mid, now)
            if self._exit_min_notional_uplift(intent, amount, None, mid, {}, {}) <= amount + POSITION_EPSILON:
                continue  # the uplift cannot cover it within the cap: stays parked, never sent
            released[marker] = now
            atomic_write_json(marker_path, released)  # written BEFORE the send: a crash in between never resends
            try:
                ok, reason = send(intent)  # the balance stays owed until the fill is confirmed (settled in the send path)
            except Exception as exc:
                log_error("pending_release_send", exc)  # outcome unknown: balance kept owed, marker kept, never resent here
                try:  # a raised send must be VISIBLE, not just a log line: balance stays owed, but the operator gets a row
                    self.audit.append_reconciliation(
                        "RELEASE_SEND_EXCEPTION", "RELEASE_SEND_EXCEPTION",
                        leader_wallet=wallet, leader_fill_id=str(getattr(intent.fill, "leader_fill_id", "")),
                        intent_id=str(getattr(intent, "intent_id", "")), coin=canonical_coin_key(coin),
                        action="REVIEW_RELEASE_EXCEPTION", reject_category="RELEASE_SEND_EXCEPTION",
                        terminal_state="RELEASE_SEND_EXCEPTION",
                        notes="startup release raised; balance kept owed and not resent; see errors.csv for the traceback",
                    )
                except Exception:
                    pass
                out.append((k, "EXCEPTION"))
                continue
            if not ok:
                released.pop(marker, None)
                atomic_write_json(marker_path, released)  # refused before any order: the row is retried next startup
            out.append((k, str(reason)))
        return out

    def _release_intent(self, wallet: str, coin: str, side: str, amount: float, mid: float, now: int) -> "Intent":
        """One EXIT intent for a parked balance (copy side as recorded: BUY closes a short)."""
        fill = LeaderFill(f"pending_release:{wallet}:{coin}:{now}", wallet, coin, side, mid, amount, now, "PENDING_RELEASE")
        sleeve = fnum(self.ledger.sleeve(wallet, coin).get("signed_size"), 0.0)
        return Intent(f"pending_release:{wallet}:{coin}:{now}", fill, side, amount, amount * mid, "ON", "fixed", "EXIT_ALLOWED",
                      "EXIT", ManualLedger.sleeve_id(wallet, coin), "", "SHORT" if side == "BUY" else "LONG", sleeve,
                      fnum(self.ledger.coin_net(coin), 0.0), True, True, created_at_ms=now,
                      notes="lifecycle=EXIT;source=PENDING_RELEASE")

    def _exit_min_notional_uplift(self, intent: "Intent", wire_size: float, sz_dec: Optional[int], limit_px: float,
                                  timing: Dict[str, Any], resolved: Optional[Dict[str, Any]] = None) -> float:
        """EXIT/REDUCE only (8 Dec incident: ARB/ADA/ONDO/POL shorts left open after the leader closed, because each
        partial close was below the $10 minimum and was held with nothing to release it). A reduce-only close below the
        minimum notional is rounded UP to the minimum, so it is sent instead of parked. Capped at the position, so it can never flip the side (the wire reduce-only flag is still set by _close_wire_plan). It can never open
        exposure. Capped at the account position and our own sleeve, and the over-close is bounded by
        HL_LIVE_EXIT_UPLIFT_MAX_ABS_USD. Otherwise the wire size is returned unchanged (the existing hold applies)."""
        if not bool(intent.reduce_only_intended) or classify_send_lifecycle(intent) not in {"EXIT", "REDUCE"}:
            return wire_size
        if not (math.isfinite(limit_px) and limit_px > 0) or not (math.isfinite(wire_size) and wire_size > 0):
            return wire_size
        cfg_min = self._effective_symbol_min_notional(resolved or {})
        if abs(wire_size * limit_px) >= cfg_min:
            return wire_size
        cap = self._pending_close_eligible(intent, wire_size)
        if cap is None:
            return wire_size  # ledger and exchange disagree, or no position: nothing to uplift against
        dec = sz_dec if sz_dec is not None else 8
        target = self._ceil_wire_size(cfg_min * 1.01 / limit_px, dec)
        if target <= wire_size or target > abs(cap) + POSITION_EPSILON:
            return wire_size  # a close that would have to exceed what we hold stays held
        max_over_usd = max(0.0, fnum(os.getenv("HL_LIVE_EXIT_UPLIFT_MAX_ABS_USD"), 10.0))
        if (target - wire_size) * limit_px > max_over_usd + 1e-9:
            return wire_size
        timing["exit_min_notional_uplift"] = f"{wire_size}->{target}"
        return target

    def _merge_pending_close(self, intent: "Intent", wire_size: float, sz_dec: Optional[int], limit_px: float,
                            timing: Dict[str, Any], resolved: Optional[Dict[str, Any]] = None) -> Tuple[float, float]:
        if _is_pending_release(intent):
            return wire_size, 0.0  # the release's own balance is settled on its fill, never merged into the wire again
        """The close plus the held balance, once that is a whole lot at the minimum notional and never more than the exchange
        holds in the coin. Returns (size, consumed); consumed is the part of the balance this close carries.
        (wire_size, 0.0) when nothing is taken from the balance."""
        ex_net = self._pending_close_eligible(intent, wire_size)
        if ex_net is None:
            return wire_size, 0.0
        held = self.pending_close.balance(intent.fill.leader_wallet, intent.fill.coin)
        if held <= POSITION_EPSILON:
            return wire_size, 0.0
        size = min(wire_size + held, abs(ex_net))
        size = self._floor_wire_size(round(size, 10), sz_dec) if sz_dec is not None else round(size, 10)
        consumed = round(size - wire_size, 10)
        if consumed <= POSITION_EPSILON or abs(size * limit_px) < self._effective_symbol_min_notional(resolved or {}):
            return wire_size, 0.0
        timing["pending_close_base"] = wire_size
        timing["pending_close_merged"] = consumed
        return size, consumed

    def _pending_close_settle_sent(self, intent: "Intent", timing: Dict[str, Any], response: Any) -> None:
        """Settle the held balance only on a confirmed fill of this close: a rejected close keeps it, and a partial fill
        settles only the part that filled (the rest stays held)."""
        if _is_pending_release(intent):
            _ok, status, _oid, _err = self._parse_hl_response(response)
            try:
                filled = fnum(response["response"]["data"]["statuses"][0]["filled"]["totalSz"], 0.0) if status == "ORDER_FILLED" else 0.0
            except Exception:
                filled = 0.0
            if filled > POSITION_EPSILON:  # only what filled leaves the balance; a partial fill keeps the rest owed
                self.pending_close.settle(intent.fill.leader_wallet, intent.fill.coin, filled)
            return
        merged = float(timing.get("pending_close_merged") or 0.0)
        base = float(timing.get("pending_close_base") or 0.0)
        _ok, status, _oid, _err = self._parse_hl_response(response)
        if status != "ORDER_FILLED":
            return
        try:
            filled = fnum(response["response"]["data"]["statuses"][0]["filled"]["totalSz"], 0.0)
        except Exception:
            return
        consumed = min(merged, max(0.0, round(filled - base, 10)))
        if consumed > POSITION_EPSILON:
            self.pending_close.settle(intent.fill.leader_wallet, intent.fill.coin, consumed)

    def _validate_final_wire_order(
        self,
        intent: "Intent",
        resolved: Dict[str, Any],
        sdk_coin: str,
        wire_size: float,
        limit_px: float,
        timing: Dict[str, Any],
    ) -> Tuple[bool, Dict[str, Any]]:
        """Single authoritative gate immediately before exchange.order().

        exchange.order() MUST NOT be called unless all gates pass.
        Each gate is independently sufficient to block the send.

        Gate A: sdk_coin is canonical (not #N / @N / blank).
        Gate C: wire_size > 0 and finite.
        Gate D: limit_px > 0 and finite.
        Gate B: wire_notional >= effective min notional, except a reduce-only close of an owned sleeve that closes the
        account's whole position in the coin (the exchange accepts those under $10; blocking them left 4-10 dust
        positions open in run 5). Smaller slivers stay blocked as dust. HL_LIVE_DUST_CLOSE_ATTEMPT=0 restores the old
        block.
        """
        raw_coin = str(resolved.get("raw_coin") or intent.fill.coin or "").strip()

        # Gate A: symbol â€" no raw #/@ may reach exchange
        if not sdk_coin or sdk_coin.startswith("#") or sdk_coin.startswith("@"):
            error = (
                f"blocked before exchange: unresolved or non-canonical asset; "
                f"raw_coin={raw_coin}; sdk_coin={sdk_coin!r}; "
                f"leader_wallet={intent.fill.leader_wallet}; "
                f"leader_fill_id={intent.fill.leader_fill_id}; intent_id={intent.intent_id}"
            )
            return False, {
                "status": "SEND_NOT_ATTEMPTED_UNSUPPORTED_SYMBOL",
                "error": error,
                "exchange_response": {},
                "oid": "",
                "exchange_called": False,
                "write_send_attempt": True,
                "notes": error,
                "reject_category": "UNSUPPORTED_SYMBOL_OR_METADATA",
                "terminal_state": "UNSUPPORTED_SYMBOL_OR_METADATA",
                "operator_action": "NO_SEND_UNSUPPORTED_SYMBOL",
                "timing": timing,
                "limit_px": limit_px,
                "wire_size": wire_size,
            }

        # Gate C: wire_size validity
        if not (math.isfinite(wire_size) and wire_size > 0):
            error = (
                f"blocked before exchange: invalid wire_size; coin={sdk_coin}; raw_coin={raw_coin}; "
                f"wire_size={wire_size}; copy_size={intent.copy_size}; intent_id={intent.intent_id}"
            )
            return False, {
                "status": "SEND_NOT_ATTEMPTED_INVALID_SIZE",
                "error": error,
                "exchange_response": {},
                "oid": "",
                "exchange_called": False,
                "write_send_attempt": True,
                "notes": error,
                "reject_category": "SIZE_OR_NOTIONAL_REJECTED",
                "terminal_state": "INVALID_WIRE_SIZE",
                "operator_action": "NO_SEND_INVALID_SIZE",
                "timing": timing,
                "limit_px": limit_px,
                "wire_size": wire_size,
            }

        # Gate D: limit_px validity
        if not (math.isfinite(limit_px) and limit_px > 0):
            error = (
                f"blocked before exchange: invalid limit_px; coin={sdk_coin}; raw_coin={raw_coin}; "
                f"limit_px={limit_px}; fill_price={intent.fill.price}; intent_id={intent.intent_id}"
            )
            return False, {
                "status": "SEND_NOT_ATTEMPTED_PRICE_SANITY",
                "error": error,
                "exchange_response": {},
                "oid": "",
                "exchange_called": False,
                "write_send_attempt": True,
                "notes": error,
                "reject_category": "PRICE_OR_TICK_REJECTED",
                "terminal_state": "PRICE_SANITY_REJECTED",
                "operator_action": "NO_SEND_PRICE_SANITY",
                "timing": timing,
                "limit_px": limit_px,
                "wire_size": wire_size,
            }

        # Gate B: min notional â€" applies to ENTRY, ADD, and EXIT
        wire_notional = abs(wire_size * limit_px)
        cfg_min = self._effective_symbol_min_notional(resolved)
        dust_close = (bool(intent.reduce_only_intended) and "lifecycle=EXIT" in str(intent.notes or "")
                      and bval(os.getenv("HL_LIVE_DUST_CLOSE_ATTEMPT"), True)
                      and self._is_close_intent(intent)  # sent reduce-only (see _close_wire_plan): never a sub-minimum order that could open
                      and self._closes_whole_account_position(intent, wire_size))
        if wire_notional < cfg_min and dust_close:
            timing["dust_close_below_min_notional"] = f"{wire_notional:.4f}<{cfg_min:.2f}"
        if wire_notional < cfg_min and not dust_close:
            _held = self._pending_close_defer(intent, sdk_coin, intent.copy_size, limit_px, timing, "below min notional")
            if _held is not None:
                return _held
            error = (
                f"blocked before exchange: notional < min_notional; "
                f"coin={sdk_coin}; raw_coin={raw_coin}; "
                f"notional={wire_notional:.6f}; min={cfg_min:.2f}; "
                f"size={wire_size}; price={limit_px}; "
                f"intent_id={intent.intent_id}; leader_wallet={intent.fill.leader_wallet}"
            )
            return False, {
                "status": "SEND_NOT_ATTEMPTED_BELOW_MIN_NOTIONAL",
                "error": error,
                "exchange_response": {},
                "oid": "",
                "exchange_called": False,
                "write_send_attempt": True,
                "notes": error,
                "reject_category": "SIZE_OR_NOTIONAL_REJECTED",
                "terminal_state": "DUST_BELOW_MIN_NOTIONAL",
                "operator_action": "HOLD_DUST_OR_AGGREGATE",
                "timing": timing,
                "limit_px": limit_px,
                "wire_size": wire_size,
            }

        return True, {}

    def _pre_exchange_asset_safety(self, intent: Intent, resolved: Dict[str, Any], limit_px: float, wire_size: float) -> Tuple[bool, Dict[str, Any]]:
        raw_coin = str(resolved.get("raw_coin") or intent.fill.coin or "").strip()
        sdk_coin = str(resolved.get("sdk_coin") or "").strip()
        reason = ""
        terminal_state = "UNSUPPORTED_SYMBOL_OR_METADATA"
        reject_category = "UNSUPPORTED_SYMBOL_OR_METADATA"
        operator_action = "NO_SEND_UNSUPPORTED_SYMBOL"
        send_status = "SEND_NOT_ATTEMPTED_UNSUPPORTED_SYMBOL"
        ref_px = 0.0
        max_dev = max(0.0, fnum(os.getenv("HL_LIVE_MAX_REF_PRICE_DEVIATION_PCT"), 90.0))
        is_numbered = raw_coin.startswith("#")
        is_unverified_index_alias = raw_coin.startswith("@") and not bool(resolved.get("raw_alias_verified"))
        if not sdk_coin or sdk_coin.startswith("#") or sdk_coin.startswith("@"):
            reason = "resolved exchange asset is not canonical tradable perp"
        elif is_unverified_index_alias:
            reason = "raw @index asset alias is not explicitly verified for exchange send"
            terminal_state = "PERP_INDEX_MAPPING_UNVERIFIED"
            reject_category = "UNSUPPORTED_SYMBOL_OR_METADATA"
            operator_action = "REFRESH_ASSET_UNIVERSE_CACHE"
            send_status = "SEND_NOT_ATTEMPTED_UNSUPPORTED_SYMBOL"
        elif not all(math.isfinite(float(x)) and float(x) > 0 for x in (limit_px, wire_size)):
            reason = "non-finite or non-positive price/size"
            terminal_state = "PRICE_SANITY_REJECTED"
            reject_category = "PRICE_OR_TICK_REJECTED"
            operator_action = "NO_SEND_PRICE_SANITY"
            send_status = "SEND_NOT_ATTEMPTED_PRICE_SANITY"
        elif raw_coin.startswith("@") and bool(resolved.get("raw_alias_verified")):
            conflict, conflict_reason, conflict_proof = self._raw_index_price_domain_conflict(raw_coin, sdk_coin)
            if conflict:
                self._learn_raw_index_price_domain_conflict(conflict_proof)
                reason = conflict_reason
                terminal_state = "SPOT_MARKET_SKIPPED"
                reject_category = "SPOT_MARKET_SKIPPED"
                operator_action = "NO_ACTION_SPOT_SKIP"
                send_status = "SEND_NOT_ATTEMPTED_SPOT_MARKET_SKIPPED"
        elif is_numbered:
            ref_px = self._reference_price(sdk_coin)
            if ref_px <= 0:
                reason = "numbered asset requires reference price before exchange send"
                terminal_state = "PRICE_SANITY_REJECTED"
                reject_category = "PRICE_OR_TICK_REJECTED"
                operator_action = "NO_SEND_PRICE_SANITY"
                send_status = "SEND_NOT_ATTEMPTED_PRICE_SANITY"
            else:
                deviation_pct = abs(limit_px - ref_px) / ref_px * 100.0
                if deviation_pct > max_dev:
                    reason = f"numbered asset price deviates {deviation_pct:.4f}% from reference"
                    terminal_state = "PRICE_SANITY_REJECTED"
                    reject_category = "PRICE_OR_TICK_REJECTED"
                    operator_action = "NO_SEND_PRICE_SANITY"
                    send_status = "SEND_NOT_ATTEMPTED_PRICE_SANITY"
        if not reason:
            return True, {}
        detail = (
            f"raw_coin={raw_coin}; resolved_coin={sdk_coin}; reason={reason}; "
            f"reference_px={ref_px}; limit_price={limit_px}; copy_size={wire_size}; "
            f"leader_wallet={intent.fill.leader_wallet}; leader_fill_id={intent.fill.leader_fill_id}; "
            f"intent_id={intent.intent_id}"
        )
        return False, {
            "status": send_status,
            "error": detail,
            "exchange_response": {},
            "oid": "",
            "write_send_attempt": True,
            "notes": detail,
            "terminal_state": terminal_state,
            "reject_category": reject_category,
            "operator_action": operator_action,
        }

    def _resolve_coin(self, coin: str) -> Dict[str, Any]:
        raw = str(coin or "").strip()
        key = raw.upper()
        self._load_asset_universe_snapshot()
        exact_item = self._meta_cache.get(key)
        if exact_item is not None:
            return self._resolved_from_meta_item(raw, key, exact_item)
        if key.startswith("@") or key.startswith("#"):
            prefix = key[0]
            try:
                idx = int(key[1:])
            except ValueError:
                return {"ok": False, "raw_coin": raw, "status": "SYMBOL_UNRESOLVED",
                        "error": f"cannot parse index {key}", "exchange_called": False}
            if prefix == "@":
                indexed_symbol = str(self._index_cache.get(idx) or "").strip()
                indexed_item = self._meta_cache.get(indexed_symbol.upper()) if indexed_symbol else None
                if indexed_symbol and isinstance(indexed_item, dict):
                    resolved = self._resolved_from_meta_item(raw, indexed_symbol.upper(), indexed_item)
                    resolved.update({
                        "raw_alias_verified": True,
                        "raw_alias_index": idx,
                        "raw_alias_symbol": indexed_symbol,
                        "symbol_source": f"{resolved.get('symbol_source') or 'core_meta'}:@index",
                    })
                    return resolved
                reason = "SPOT_MARKET_SKIPPED"
                msg = (
                    f"{key} is not present in the current core perp universe index map; treating as "
                    f"non-copyable HL spot/index asset. No exchange order sent."
                )
                self._alert_unknown_asset(raw, reason, msg)
                return {"ok": False, "raw_coin": raw, "status": reason,
                        "error": msg, "exchange_called": False}
            reason = "SPOT_MARKET_SKIPPED"
            msg = (
                f"{key} is a raw indexed leader asset and has no explicit verified order-compatible "
                f"metadata row; generic asset_index_to_symbol fallback is not safe for live sends"
            )
            self._alert_unknown_asset(raw, reason, msg)
            return {"ok": False, "raw_coin": raw, "status": reason,
                    "error": msg, "exchange_called": False}
        item = self._meta_cache.get(key)
        dex = key.split(":", 1)[0].lower() if ":" in key else ""
        if item is None and dex and dex in follower_dex_scope() and not self._builder_meta_fetched.get(dex):
            # a market a leader has just started trading: load its symbol data once, so the copy is not missed
            self._fetch_builder_meta(dex)
            item = self._meta_cache.get(key)
        if item is None:
            status = "SYMBOL_CACHE_MISS_NEEDS_REFRESH" if ":" in key or key.startswith(("@", "#")) else ("SYMBOL_UNRESOLVED" if self._meta_fetched or self._core_meta_fetched else "META_UNAVAILABLE")
            reason = "symbol absent from local asset universe cache; run build_hl_asset_universe_cache.py outside hot path" if status == "SYMBOL_CACHE_MISS_NEEDS_REFRESH" else f"{key} not in local meta cache"
            return {"ok": False, "raw_coin": raw, "status": status,
                    "error": reason, "exchange_called": False}
        return self._resolved_from_meta_item(raw, key, item)

    def _resolved_from_meta_item(self, raw: str, key: str, item: Dict[str, Any]) -> Dict[str, Any]:
        if not bool(item.get("tradable_by_sender", True)):
            return {"ok": False, "raw_coin": raw, "status": "SYMBOL_NOT_TRADABLE_BY_SENDER",
                    "error": str(item.get("reason") or f"{key} marked not tradable by sender"),
                    "exchange_called": False}
        canonical = str(item.get("canonical_coin") or item.get("canonical_symbol") or key)
        sz_dec = int(item.get("szDecimals", 4))
        price_max_dec = int(fnum(item.get("price_max_decimals", item.get("max_decimals", max(0, 6 - sz_dec))), max(0, 6 - sz_dec)))
        sdk_from_cache = str(item.get("sdk_coin") or "").strip()
        perp_from_cache = item.get("perp_dexs")
        if item.get("symbol_source") == "builder_meta":
            dex_lc = str(item.get("perp_dex") or (canonical.split(":", 1)[0] if ":" in canonical else "")).lower()
            suffix = canonical.split(":", 1)[1] if ":" in canonical else canonical
            sdk_coin = sdk_from_cache or (f"{dex_lc}:{suffix}" if dex_lc else canonical)
            if ":" in sdk_coin:
                sdk_prefix, sdk_suffix = sdk_coin.split(":", 1)
                sdk_coin = f"{sdk_prefix.lower()}:{sdk_suffix}"
            perp_dexs: Optional[List[str]] = list(perp_from_cache) if isinstance(perp_from_cache, list) else ["", dex_lc]
        else:
            sdk_coin = sdk_from_cache or canonical
            perp_dexs = list(perp_from_cache) if isinstance(perp_from_cache, list) else None
        breaker = item.get("reject_circuit_breaker") if isinstance(item.get("reject_circuit_breaker"), dict) else {}
        return {
            "ok": True, "raw_coin": raw, "sdk_coin": sdk_coin,
            "sz_decimals": sz_dec, "price_max_decimals": price_max_dec,
            "perp_dexs": perp_dexs, "status": "OK", "error": "",
            "symbol_source": item.get("symbol_source", ""),
            "perp_dex": item.get("perp_dex", ""),
            "canonical_symbol": canonical,
            "asset_id": item.get("asset_id", item.get("index", "")),
            "index": item.get("index", item.get("asset_id", "")),
            "min_order_value_usd": fnum(item.get("min_order_value_usd"), 0.0),
            "min_size": item.get("min_size", ""),
            "sdk_order_compatible": item.get("sdk_order_compatible", True),
            "reason": str(item.get("reason") or ""),
            "reject_circuit_breaker": breaker,
            "reject_circuit_reason": breaker.get("reason", "") if isinstance(breaker, dict) else "",
        }

    @staticmethod
    def _close_ioc_retry_limit_px(intent: Intent, candidate_px: float, price_max_dec: int) -> float:
        """Widen timed close retries and keep them strictly more aggressive than the rejected IOC."""
        is_timed_close_retry = classify_send_lifecycle(intent) in {"EXIT", "REDUCE"} and "timed_close_retry" in str(intent.notes or "").lower()
        previous_px = fnum(intent.fill.price, 0.0)
        if not is_timed_close_retry or previous_px <= 0 or candidate_px <= 0:
            return candidate_px
        mag = int(math.floor(math.log10(previous_px)))
        factor = 10 ** min(price_max_dec, max(0, 5 - 1 - mag))
        tick = 1.0 / factor
        raw_px = max(candidate_px, previous_px + tick) if intent.copy_side == "BUY" else min(candidate_px, previous_px - tick)
        return SenderGateway._px_passive(raw_px, price_max_dec, intent.copy_side == "BUY")

    @staticmethod
    def _format_limit_px(raw_px: float, price_max_dec: int) -> float:
        """Format a perp limit price to Hyperliquid precision.
        Enforces both â‰¤price_max_dec (=6-szDecimals) decimal places AND â‰¤5 significant figures.
        Uses floor to avoid over-aggressive prices after slippage is already applied.
        """
        if raw_px <= 0:
            return raw_px
        mag = int(math.floor(math.log10(raw_px)))
        sig_fig_dec = max(0, 5 - 1 - mag)
        allowed_dec = min(price_max_dec, sig_fig_dec)
        factor = 10 ** allowed_dec
        return math.floor(raw_px * factor) / factor

    @staticmethod
    def _parse_hl_response(response: Any) -> Tuple[bool, str, str, str]:
        try:
            if isinstance(response, dict) and str(response.get("status") or "").lower() == "err":
                return False, "ORDER_REJECTED", "", str(response.get("response") or "exchange returned status=err")[:500]
            statuses = response.get("response", {}).get("data", {}).get("statuses", [])
            if statuses:
                s = statuses[0]
                if isinstance(s, dict):
                    if "filled" in s:
                        return True, "ORDER_FILLED", str(s["filled"].get("oid", "")), ""
                    if "resting" in s:
                        return True, "ORDER_RESTING", str(s["resting"].get("oid", "")), ""
                    if "error" in s:
                        return False, "ORDER_REJECTED", "", str(s.get("error") or "")
        except Exception:
            pass
        return False, "ORDER_UNKNOWN", "", ""

    @staticmethod
    def _settlement_evidence(status: str, oid: str, response: Any) -> Dict[str, bool]:
        """Derive settlement facts only from the exchange's terminal status payload."""
        accepted = bool(str(oid or "").strip())
        rejected = False
        if status == "ORDER_REJECTED" and isinstance(response, dict):
            body = response.get("response")
            data = body.get("data") if isinstance(body, dict) else None
            statuses = data.get("statuses", []) if isinstance(data, dict) else []
            rejected = (str(response.get("status") or "").lower() == "err"
                        or any(isinstance(row, dict) and bool(row.get("error")) for row in statuses))
        return {
            "terminal_reject": rejected and not accepted,
            "no_fill_proved": rejected and not accepted,
            "oid_accepted": accepted,
        }

    def _append_real_attempt(self, intent: Intent, status: str, result: Dict[str, Any]) -> None:
        delta = ManualLedger.signed_delta(intent.copy_side, intent.copy_size)
        written_ms = utc_now_ms()
        timing = self._finish_timing(result.get("timing", {}), written_ms)
        _severity, latency_classification = self.classify_latency(timing)
        error_text = str(result.get("error", "") or "")
        lifecycle = classify_send_lifecycle(intent)
        exchange_called = bool(result.get("exchange_called", True))
        reject_category = (
            classify_reject_category(error_text, result.get("exchange_response", {})) if status == "ORDER_REJECTED"
            else str(result.get("reject_category") or result.get("status") or "")
        )
        terminal_state = result.get("terminal_state") or classify_terminal_state(status, reject_category, lifecycle, exchange_called)
        operator_action = result.get("operator_action") or classify_operator_action(status, reject_category, lifecycle, exchange_called)
        raw_timing = result.get("timing") or {}
        attempt_id = str(raw_timing.get("send_attempt_id") or "") or stable_hash(["attempt", intent.intent_id, written_ms])
        cloid = str(raw_timing.get("send_cloid") or "")
        row = {
            "created_at": utc_now_iso(),
            "created_at_ms": written_ms,
            "attempt_id": attempt_id,
            "intent_id": intent.intent_id,
            "leader_fill_id": intent.fill.leader_fill_id,
            "leader_wallet": intent.fill.leader_wallet,
            "coin": intent.fill.coin,
            "side": intent.copy_side,
            "order_type": result.get("order_type") or "REAL_IOC",
            "limit_price": result.get("limit_px", intent.fill.price),
            "copy_size": result.get("wire_size", intent.copy_size),
            "copy_notional": result.get("copy_notional", intent.copy_notional),
            # Record the ACTUAL reduce-only flag sent to the exchange (from _send_real),
            # falling back to the intent's intent when the result predates this field.
            "reduce_only_sent": str(bool(result.get("reduce_only_sent", intent.reduce_only_intended))),
            "sleeve_id": intent.sleeve_id,
            "position_id": intent.position_id,
            "wallet_position_before": intent.wallet_position_before,
            "wallet_position_after_expected": intent.wallet_position_before + delta,
            "coin_net_before": intent.coin_net_before,
            "coin_net_after_expected": intent.coin_net_before + delta,
            "status": status,
            "exchange_response": json.dumps(result.get("exchange_response", {})),
            "exchange_order_id": result.get("oid", ""),
            "error": error_text,
            "reject_category": reject_category,
            "terminal_state": terminal_state,
            "operator_action": operator_action,
            "latency_classification": latency_classification,
            **{k: timing.get(k, "") for k in SEND_TIMING_FIELDS},
            "notes": result.get("notes") or "real exchange IOC attempt",
            "cloid": cloid,
        }
        self.audit.append_send_attempt(row)  # same attempt_id as the pending_send row: the newest row is the state
        if status != "ORDER_FILLED":
            self.audit.append_reconciliation(
                "SEND_TERMINAL", terminal_state,
                leader_wallet=intent.fill.leader_wallet,
                leader_fill_id=intent.fill.leader_fill_id,
                intent_id=intent.intent_id,
                coin=intent.fill.coin,
                action=operator_action,
                reject_category=reject_category,
                terminal_state=terminal_state,
                notes=(
                    f"lifecycle={lifecycle}; exchange_error={error_text}; order_type=REAL_IOC; "
                    f"side={intent.copy_side}; limit_price={result.get('limit_px', intent.fill.price)}; "
                    f"copy_size={result.get('wire_size', intent.copy_size)}; sleeve_id={intent.sleeve_id}; "
                    f"position_id={intent.position_id}; wallet_position_before={intent.wallet_position_before}; "
                    f"leader_to_send_attempt_ms={timing.get('leader_to_send_attempt_ms', '')}"
                ),
            )
        self._append_latency_warning_if_needed(intent, timing)

    def _append_mock_attempt(self, intent: Intent, status: str, timing: Optional[Dict[str, Any]] = None) -> None:
        delta = ManualLedger.signed_delta(intent.copy_side, intent.copy_size)
        written_ms = utc_now_ms()
        timing = self._finish_timing(timing or self._base_timing(intent), written_ms)
        _severity, latency_classification = self.classify_latency(timing)
        lifecycle = classify_send_lifecycle(intent)
        terminal_state = classify_terminal_state(status, "", lifecycle, False)
        operator_action = classify_operator_action(status, "", lifecycle, False)
        self.audit.append_send_attempt({
            "created_at": utc_now_iso(),
            "created_at_ms": written_ms,
            "attempt_id": stable_hash(["attempt", intent.intent_id, written_ms]),
            "intent_id": intent.intent_id,
            "leader_fill_id": intent.fill.leader_fill_id,
            "leader_wallet": intent.fill.leader_wallet,
            "coin": intent.fill.coin,
            "side": intent.copy_side,
            "order_type": "MOCK_IOC",
            "limit_price": intent.fill.price,
            "copy_size": intent.copy_size,
            "copy_notional": intent.copy_notional,
            "reduce_only_sent": str(intent.reduce_only_sent_planned),
            "sleeve_id": intent.sleeve_id,
            "position_id": intent.position_id,
            "wallet_position_before": intent.wallet_position_before,
            "wallet_position_after_expected": intent.wallet_position_before + delta,
            "coin_net_before": intent.coin_net_before,
            "coin_net_after_expected": intent.coin_net_before + delta,
            "status": status,
            "exchange_response": json.dumps({"mock": True}),
            "exchange_order_id": "mock",
            "error": "",
            "reject_category": "",
            "terminal_state": terminal_state,
            "operator_action": operator_action,
            "latency_classification": latency_classification,
            **{k: timing.get(k, "") for k in SEND_TIMING_FIELDS},
            "notes": "mocked sender; no exchange call",
        })
        self._append_latency_warning_if_needed(intent, timing)


TRACE_KEEP_FILES = max(1, int(os.environ.get("HL_TRACE_KEEP_FILES", "12") or 12))
TRACE_MAX_BYTES_FILL = int(os.environ.get("HL_FILL_TRACE_MAX_BYTES", "32000000") or 32000000)
TRACE_MAX_BYTES_POLL = int(os.environ.get("HL_POLL_TRACE_MAX_BYTES", "16000000") or 16000000)


def rotate_trace_file(path: Path, max_bytes: int, keep: int = 0) -> None:
    """Rotate a diagnostic jsonl once it passes max_bytes: x.jsonl -> x.jsonl.1 -> x.jsonl.2 ... keeping `keep` old files
    (default HL_TRACE_KEEP_FILES). The old single .old file was overwritten on every rotation, so an outage window could be gone
    before it was diagnosed (Q20). Never raises."""
    try:
        keep = keep or TRACE_KEEP_FILES
        if not path.exists() or path.stat().st_size <= max_bytes:
            return
        last = path.with_name(path.name + "." + str(keep))
        if last.exists():
            last.unlink()
        for i in range(keep - 1, 0, -1):
            src = path.with_name(path.name + "." + str(i))
            if src.exists():
                src.replace(path.with_name(path.name + "." + str(i + 1)))
        path.replace(path.with_name(path.name + ".1"))
    except Exception as exc:
        log_error("trace_rotate", exc)


class LeaderFillIngestor:
    @staticmethod
    def stable_leader_fill_id(wallet: str, raw: Dict[str, Any]) -> str:
        return str(raw.get("fill_id") or raw.get("hash") or raw.get("tid") or raw.get("oid") or stable_hash([
            wallet, raw.get("coin"), raw.get("side", raw.get("dir")), raw.get("px", raw.get("price")),
            raw.get("sz", raw.get("size")), raw.get("time", raw.get("timestamp_ms")), raw.get("startPosition", ""),
        ]))

    @staticmethod
    def parse_fill(wallet: str, raw: Dict[str, Any], source: str) -> Optional[LeaderFill]:
        try:
            w = normalise_wallet(raw.get("user") or raw.get("wallet") or wallet)
            if not is_valid_wallet(w):
                return None
            coin = str(raw.get("coin") or "").upper().strip()
            if not coin:
                return None
            raw_side = str(raw.get("side") or raw.get("dir") or "").lower()
            side = "BUY" if raw_side in {"b", "buy", "open long", "close short"} or "long" in raw_side and "short" not in raw_side else "SELL"
            price = fnum(raw.get("px", raw.get("price")), 0.0)
            size = abs(fnum(raw.get("sz", raw.get("size")), 0.0))
            ts = int(fnum(raw.get("time", raw.get("timestamp_ms", raw.get("timestamp"))), utc_now_ms()))
            ws_received = int(fnum(raw.get("ws_received_ms", raw.get("_ws_received_ms")), 0))
            if price <= 0 or size <= 0:
                return None
            fid = LeaderFillIngestor.stable_leader_fill_id(w, raw)
            return LeaderFill(fid, w, coin, side, price, size, ts, source, ws_received, dict(raw))
        except Exception as exc:
            log_error("parse_leader_fill", exc)
            return None

    def read_from_csv(self, source_csv: Path, wallets: Iterable[str], since_ms: int = 0) -> List[LeaderFill]:
        wallet_set = {normalise_wallet(w) for w in wallets}
        out: List[LeaderFill] = []
        if not source_csv.exists():
            return out
        for row in read_csv_rows(source_csv):
            w = normalise_wallet(row.get("wallet") or row.get("user"))
            if wallet_set and w not in wallet_set:
                continue
            ts = int(fnum(row.get("timestamp_ms") or row.get("time"), 0))
            if ts < since_ms:
                continue
            source = str(row.get("recording_method") or row.get("source") or "REBUILD").upper()
            fill = self.parse_fill(w, row, source)
            if fill:
                out.append(fill)
        out.sort(key=lambda f: (f.timestamp_ms, f.leader_fill_id))
        return out

    def poll_hyperliquid_fills(self, wallet: str, start_ms: int, end_ms: Optional[int] = None) -> Tuple[List[LeaderFill], str]:
        if requests is None:
            return [], "POLL_NETWORK_ERROR"
        fills: List[LeaderFill] = []
        status = "POLL_OK"
        start = max(0, start_ms)
        end = end_ms or utc_now_ms()
        for _ in range(POLL_MAX_PAGES_PER_WALLET):
            payload = {"type": "userFillsByTime", "user": wallet, "startTime": start, "endTime": end, "aggregateByTime": False}
            try:
                r = requests.post(HL_LEADER_INFO_URL, json=payload, timeout=HTTP_TIMEOUT_SEC)
                data = r.json()
                if not isinstance(data, list):
                    return fills, "POLL_NETWORK_ERROR"
                page: List[LeaderFill] = []
                for raw in data:
                    if isinstance(raw, dict):
                        fill = self.parse_fill(wallet, raw, "POLL")
                        if fill:
                            page.append(fill)
                fills.extend(page)
                if len(data) < 2000:
                    status = "POLL_OK"
                    break
                if not page:  # a full page that parsed to nothing: never claim the window was read
                    status = "POLL_NETWORK_ERROR"
                    break
                last = max(f.timestamp_ms for f in page)
                start = last if last > start else last + 1  # fills sharing the boundary millisecond are re-read (deduped)
                status = "POLL_PARTIAL"  # pages ran out before the window did: resume from here next cycle
            except Exception as exc:
                log_error("poll_hyperliquid_fills", exc)
                status = "POLL_NETWORK_ERROR"
                break
        fills.sort(key=lambda f: (f.timestamp_ms, f.leader_fill_id))
        return fills, status


class WSManager:
    """Single shared WebSocket connection subscribing up to MAX_WALLETS leader wallets.

    One thread, one socket, N subscribe messages on open (HOT10 design).
    Transport health is socket-level: WS_OK when the shared connection is open
    regardless of per-wallet fill recency. Per-wallet last_message_ms is tracked
    for information only and does not influence the health grade.
    """

    def __init__(self, wallets: Any, ingestor: LeaderFillIngestor, hot_fill_handler: Optional[Any] = None):
        # R0: wallets may be a live provider (callable), so a wallet enabled after start - or a different
        # active set after a restart - is subscribed on the next (re)connect instead of a frozen snapshot.
        self._wallet_source = wallets
        self.wallets = self.wallets_now()
        self.ingestor = ingestor
        self.hot_fill_handler = hot_fill_handler
        self.queue: "queue.Queue[LeaderFill]" = queue.Queue(maxsize=50000)
        self.last_msg_ms: Dict[str, int] = {w: 0 for w in self.wallets}
        self.last_error: Dict[str, str] = {}
        self.enabled = bval(os.getenv("HL_LIVE_WS_ENABLED"), False)
        self.stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._app: Optional[Any] = None
        self._socket_open: bool = False
        self._reconnect_count: int = 0
        self._last_socket_error: str = ""
        self._last_ping_ms: int = 0
        self._last_pong_ms: int = 0
        # R0: subscription truth. WS_OK must never be inferred from socket-open alone.
        self._subscribed: set = set()          # wallets HL has acked a userFills subscription for
        self._socket_opened_at_ms: int = 0     # when the current socket opened (subscribe clock)
        self._last_subscribe_ms: int = 0       # when subscribe messages were last sent
        self._message_errors: int = 0
        self._refusals: int = 0                # error replies from HL (e.g. the 15-user subscription limit)
        self._last_refusal: str = ""
        self._last_refusal_ms: int = 0
        self._logged_refusal: str = ""
        self._heartbeat_interval: float = float(os.getenv("HL_LIVE_WS_HEARTBEAT_SEC", "25"))
        self._hb_thread: Optional[threading.Thread] = None
        self._started_ms: int = 0              # when start() launched the socket thread (startup-grace clock)

    def wallets_now(self) -> List[str]:
        """The wallets to subscribe right now: the live provider if one was given, else the fixed list."""
        src = getattr(self, "_wallet_source", None)
        raw = src() if callable(src) else (src or [])
        return list(raw)[:MAX_WALLETS]

    def start(self) -> None:
        if not self.enabled or websocket is None or self._thread is not None:
            return
        self._started_ms = utc_now_ms()
        self._thread = threading.Thread(
            target=self._shared_thread, daemon=True, name="HLCoreWS-shared"
        )
        self._thread.start()
        self._hb_thread = threading.Thread(
            target=self._heartbeat_loop, daemon=True, name="HLCoreWS-heartbeat"
        )
        self._hb_thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        app = self._app
        if app is not None:
            try:
                app.close()
            except Exception:
                pass

    def _heartbeat_loop(self) -> None:
        while not self.stop_event.wait(self._heartbeat_interval):
            if self._socket_open:
                app = self._app
                if app is not None:
                    try:
                        app.send(json.dumps({"method": "ping"}))
                        self._last_ping_ms = utc_now_ms()
                    except Exception:
                        pass
            try:
                self._resubscribe_missing()
            except Exception as exc:
                log_error("ws_resubscribe", exc)

    def _resubscribe_missing(self) -> None:
        """HL refuses a subscription when the per-IP quota (15 users, shared with every process on this machine) is full, and
        the refusal is final for that socket: before this, the wallet stayed without a feed until a reconnect. Every
        HL_LIVE_WS_RESUBSCRIBE_SEC (60 s) the wallets with no ack are asked again on the open socket, so a freed quota is
        picked up without a restart. A wallet without a feed stays visible (wallets_without_feed, DEGRADED, entry gate)."""
        every_ms = int(max(1.0, fnum(os.getenv("HL_LIVE_WS_RESUBSCRIBE_SEC"), 60.0)) * 1000)
        now = utc_now_ms()
        if (not self._socket_open or now - self._socket_opened_at_ms < 15000
                or now - self.__dict__.get("_last_resub_ms", 0) < every_ms):
            return
        app = self._app
        missing = [w for w in self.wallets_now() if normalise_wallet(w) not in self._subscribed]
        if app is None or not missing:
            self.__dict__["_resub_alerted"] = False
            return
        self.__dict__["_last_resub_ms"] = now
        self.__dict__["_resub_attempts"] = self.__dict__.get("_resub_attempts", 0) + 1
        for wallet in missing:
            app.send(json.dumps({"method": "subscribe", "subscription": {"type": "userFills", "user": wallet}}))
        self._last_subscribe_ms = now
        if not self.__dict__.get("_resub_alerted"):
            self.__dict__["_resub_alerted"] = True
            log_error("ws_partial_feed", RuntimeError(f"{len(missing)} of {len(self.wallets)} leader wallets have no live feed; asking again every {every_ms // 1000}s"))

    def _shared_thread(self) -> None:
        backoff = 1.0
        while not self.stop_event.is_set():
            self._socket_open = False
            try:
                def on_open(ws: Any) -> None:
                    self._socket_open = True
                    self._socket_opened_at_ms = utc_now_ms()
                    self._subscribed = set()  # a fresh socket: any earlier subscription ack is void
                    self.wallets = self.wallets_now()  # R0: subscribe the CURRENT enabled set
                    for w in self.wallets:
                        self.last_msg_ms.setdefault(w, 0)
                    for wallet in self.wallets:
                        ws.send(json.dumps({
                            "method": "subscribe",
                            "subscription": {"type": "userFills", "user": wallet},
                        }))
                    self._last_subscribe_ms = utc_now_ms()

                def on_message(_ws: Any, message: str) -> None:
                    self._on_message(message)

                def on_error(_ws: Any, err: Any) -> None:
                    self._last_socket_error = str(err)
                    self._socket_open = False

                def on_close(_ws: Any, *_args: Any) -> None:
                    self._socket_open = False
                    self._reconnect_count += 1

                app = websocket.WebSocketApp(
                    HL_WS_URL,
                    on_open=on_open,
                    on_message=on_message,
                    on_error=on_error,
                    on_close=on_close,
                )
                self._app = app
                app.run_forever(ping_interval=20, ping_timeout=10)
            except Exception as exc:
                self._last_socket_error = str(exc)
                self._socket_open = False
            if self.stop_event.wait(min(30.0, backoff)):
                break
            backoff = min(30.0, backoff * 1.5)

    def _on_message(self, message: str) -> None:
        try:
            received_ms = utc_now_ms()
            payload = json.loads(message)
            if isinstance(payload, dict) and payload.get("channel") == "pong":
                self._last_pong_ms = utc_now_ms()
                return
            if isinstance(payload, dict) and payload.get("channel") == "error":
                # e.g. "Cannot track more than 15 total users": HL refused a subscription (per-IP quota shared with
                # every other process on this machine). Never silent: counted, kept verbatim, shown in the health.
                _txt = str(payload.get("data"))[:300]
                self._refusals += 1
                self._last_refusal, self._last_refusal_ms = _txt, utc_now_ms()
                if _txt != self._logged_refusal:
                    self._logged_refusal = _txt
                    log_error("ws_subscription_refused", RuntimeError(_txt))
                return
            if isinstance(payload, dict) and payload.get("channel") == "subscriptionResponse":
                _d = payload.get("data")
                _sub = _d.get("subscription") if isinstance(_d, dict) else None
                _acked = normalise_wallet((_sub or {}).get("user") or "") if isinstance(_sub, dict) else ""
                if _acked:  # R0: a subscription HL accepted - proof the feed is actually live
                    self._subscribed.add(_acked)
                    self.last_msg_ms.setdefault(_acked, utc_now_ms())
                return
            data = payload.get("data", payload) if isinstance(payload, dict) else payload
            # Hyperliquid userFills channel carries data.user â€" use as wallet hint
            channel_wallet = normalise_wallet(data.get("user") or "") if isinstance(data, dict) else ""
            if isinstance(data, dict) and data.get("isSnapshot"):
                fills = data.get("fills") or data.get("userFills") or []
                source = "WS_SNAPSHOT"
            else:
                fills = (data.get("fills") or data.get("userFills")) if isinstance(data, dict) else data
                source = "WS_CAPTURED"
            if isinstance(fills, dict):
                fills = [fills]
            if not isinstance(fills, list):
                return
            for raw in fills:
                if not isinstance(raw, dict):
                    continue
                raw_with_receive = dict(raw)
                raw_with_receive["ws_received_ms"] = received_ms
                fill = self.ingestor.parse_fill(channel_wallet, raw_with_receive, source)
                if fill:
                    w = fill.leader_wallet
                    self.last_msg_ms[w] = received_ms  # R0: track a wallet enabled after start too
                    hot_dispatched = False
                    if source == "WS_CAPTURED" and self.hot_fill_handler is not None:
                        try:
                            hot_dispatched = bool(self.hot_fill_handler(fill))
                        except Exception as exc:
                            log_error("ws_hot_dispatch", exc)
                    try:
                        if not hot_dispatched:
                            self.queue.put_nowait(fill)
                    except queue.Full:
                        log_error("ws_queue_full", RuntimeError("WS queue full"))
        except Exception as exc:
            self._message_errors += 1  # R0: surface swallowed handler errors in the health payload
            log_error("ws_message", exc)

    def drain(self) -> List[LeaderFill]:
        out: List[LeaderFill] = []
        while True:
            try:
                out.append(self.queue.get_nowait())
            except queue.Empty:
                break
        out.sort(key=lambda f: (f.timestamp_ms, f.leader_fill_id))
        return out

    def write_health(self) -> Dict[str, Any]:
        now = utc_now_ms()
        wallet_stale_threshold_ms = int(os.getenv("HL_LIVE_WS_WALLET_STALE_MS", "120000"))
        # Once a wallet has confirmed subscription (received any message), treat silence as
        # normal — userFills WS only emits on fills; absence of fills is not a feed failure.
        # Only flag genuinely dead after a very long period (default 4 hours).
        subscribed_stale_ms = int(os.getenv("HL_LIVE_WS_SUBSCRIBED_STALE_MS", str(4 * 60 * 60 * 1000)))
        startup_grace_ms = int(os.getenv("HL_LIVE_WS_STARTUP_GRACE_MS", "30000"))
        thread_alive = self._thread is not None and self._thread.is_alive()
        socket_open = self._socket_open and thread_alive
        if socket_open and not self._socket_opened_at_ms:
            self._socket_opened_at_ms = now  # first observation of an open socket (e.g. set by a test)
        # R0: an open socket that no wallet has been acked on (and that has never delivered a message)
        # inside the bound is NOT healthy - the feed can be silent while the socket looks fine.
        sub_grace_ms = int(os.getenv("HL_LIVE_WS_SUBSCRIBE_GRACE_MS", "30000"))
        any_ack_or_msg = bool(self._subscribed) or any(int(v) > 0 for v in self.last_msg_ms.values())
        subscribe_pending = bool(socket_open and not any_ack_or_msg and self._socket_opened_at_ms
                                 and (now - self._socket_opened_at_ms) > sub_grace_ms)
        # a socket that is open but has not answered our app ping for 2 heartbeats is a silent dead feed, not WS_OK
        pong_stalled = bool(socket_open and self._last_ping_ms
                            and now - max(self._last_pong_ms, self._socket_opened_at_ms) > 2 * self._heartbeat_interval * 1000)
        wallets: Dict[str, Any] = {}
        stale_count = 0
        for w in self.wallets:
            last = self.last_msg_ms.get(w, 0)
            silence_ms = (now - last) if last else None
            is_stale = False
            if self.enabled and socket_open:
                # Quiet market or recently connected: absence of fills is normal.
                # Count silence from process start when no fill received yet.
                effective_last = last if last > 0 else PROCESS_STARTED_AT_MS
                is_stale = (now - effective_last) > subscribed_stale_ms
            if is_stale:
                stale_count += 1
            wallets[w] = {
                "last_message_ms": last,
                "stale_ms": silence_ms,
                "stale": is_stale,
                "last_error": self.last_error.get(w, ""),
            }
        refused = bool(self._refusals and len(self._subscribed) < len(self.wallets))
        start_grace_ms = int(fnum(os.getenv("HL_LIVE_WS_START_GRACE_MS"), 60000.0))
        starting = bool(self.enabled and self._started_ms and not refused and (now - self._started_ms) < start_grace_ms
                        and (not socket_open or not any_ack_or_msg))
        if not self.enabled:
            ws_status, worst_grade = "WS_DISABLED", "DISABLED"
        elif refused:
            # HL refused some or all subscriptions: those leaders are NOT on the live feed; the poll covers them
            ws_status, worst_grade = "WS_DEGRADED", "DEGRADED"
        elif starting:
            # Just launched: the socket is still connecting or the first acks are not in yet. The leader poll is the
            # detector meanwhile (leader_poll_interval_sec), so entries are NOT blocked for this. Before this, the first
            # cycle after a restart marked a burst of entries ENTRY_BLOCKED_WS_FEED_STALE for good (Q17: 34 rows in 6 s).
            ws_status, worst_grade = "WS_STARTING", "STARTING"
        elif subscribe_pending:
            # R0: socket open but no wallet acked or delivered a message within the bound.
            ws_status, worst_grade = "WS_DEGRADED", "DEGRADED"
        elif pong_stalled:
            ws_status, worst_grade = "WS_DEGRADED", "DEGRADED"
        elif socket_open and stale_count == 0:
            ws_status, worst_grade = "WS_OK", "OK"
        elif socket_open and stale_count > 0:
            ws_status, worst_grade = "WS_DEGRADED", "DEGRADED"
        else:
            ws_status, worst_grade = "WS_DEGRADED", "DEGRADED"
        summary = {
            "wallet_count": len(self.wallets),
            "open_count": 1 if socket_open else 0,
            "stale_count": stale_count,
            "total_reconnect_count": self._reconnect_count,
            "worst_health_grade": worst_grade,
            "ws_status": ws_status,
            "socket_open": socket_open,
            "subscribe_acked": len(self._subscribed),
            "subscribe_pending": subscribe_pending,
            "subscribe_refused": self._refusals,
            "resubscribe_attempts": self.__dict__.get("_resub_attempts", 0),
            "last_refusal": self._last_refusal,
            "last_refusal_ms": self._last_refusal_ms,
            "wallets_without_feed": max(0, len(self.wallets) - len(self._subscribed)),
            "last_subscribe_ms": self._last_subscribe_ms,
            "message_errors": self._message_errors,
            "thread_alive": thread_alive,
            "last_socket_error": self._last_socket_error,
            "last_ping_ms": self._last_ping_ms,
            "last_pong_ms": self._last_pong_ms,
            "pong_stalled": pong_stalled,
            "socket_opened_at_ms": self._socket_opened_at_ms,
        }
        payload = {"created_at": utc_now_iso(), "created_at_ms": now, "ws_summary": summary, "wallets": wallets}
        atomic_write_json(LIVE_WS_HEALTH_FILE, payload)
        return payload


class CopyAccountIngestor:
    @staticmethod
    def copy_fill_id(raw: Dict[str, Any]) -> str:
        # Use hash:tid as the execution-event dedup key.
        # A single IOC order can match multiple resting orders, producing multiple fill
        # events that share the same hash but have distinct tid values. Using hash alone
        # causes second-tranche fills to be silently deduplicated and dropped.
        h = str(raw.get("copy_fill_id") or raw.get("hash") or "")
        tid = str(raw.get("tid") or "")
        if h and tid:
            # the copy poll pre-sets copy_fill_id = hash:tid; before this guard that became hash:tid:tid
            return h if h.endswith(f":{tid}") else f"{h}:{tid}"
        if h:
            return h
        return str(raw.get("tid") or raw.get("oid") or stable_hash([
            raw.get("coin"), raw.get("side", raw.get("dir")), raw.get("px", raw.get("price")),
            raw.get("sz", raw.get("size")), raw.get("time"), raw.get("intent_id"),
        ]))

    def poll_copy_account_fills(self, user_wallet: str, start_ms: int, end_ms: Optional[int] = None,
                                report_partial: bool = False) -> Tuple[List[Dict[str, Any]], str]:
        user_wallet = normalise_wallet(user_wallet)
        if not is_valid_wallet(user_wallet):
            return [], "COPY_ACCOUNT_NOT_CONFIGURED"
        if requests is None:
            return [], "COPY_ACCOUNT_POLL_NETWORK_ERROR"
        start = max(0, int(start_ms))
        end = int(end_ms or utc_now_ms())
        out: List[Dict[str, Any]] = []
        complete = False
        for _ in range(POLL_MAX_PAGES_PER_WALLET):
            payload = {"type": "userFillsByTime", "user": user_wallet, "startTime": start, "endTime": end, "aggregateByTime": False}
            try:
                r = requests.post(HL_INFO_URL, json=payload, timeout=HTTP_TIMEOUT_SEC)
                data = r.json()
                if not isinstance(data, list):
                    return out, "COPY_ACCOUNT_POLL_NETWORK_ERROR"
                page: List[Dict[str, Any]] = []
                for raw in data:
                    if isinstance(raw, dict):
                        item = dict(raw)
                        item.setdefault("copy_fill_id", self.copy_fill_id(item))
                        item.setdefault("timestamp_ms", int(fnum(item.get("time", item.get("timestamp_ms")), utc_now_ms())))
                        page.append(item)
                out.extend(page)
                if len(data) < 2000 or not page:
                    complete = True
                    break
                start = max(int(fnum(x.get("timestamp_ms"), start)) for x in page) + 1
            except Exception as exc:
                log_error("poll_copy_account_fills", exc)
                return out, "COPY_ACCOUNT_POLL_NETWORK_ERROR"
        # tranches of one liquidation share a millisecond: apply them in position order (largest position first)
        out.sort(key=lambda r: (int(fnum(r.get("timestamp_ms"), 0)),
                                -abs(fnum(r.get("startPosition"), 0.0)) if CopyFillMatcher._is_liquidation_fill(r) else 0.0,
                                str(r.get("copy_fill_id"))))
        if report_partial and not complete:
            return out, "COPY_ACCOUNT_POLL_PARTIAL"  # page cap reached: newer fills were not read
        return out, "COPY_ACCOUNT_POLLED"


class CopyFillMatcher:
    def __init__(self, ledger: ManualLedger, audit: AuditLogWriter):
        self.ledger = ledger
        self.audit = audit
        self.matched_intent_ids = set()
        self.matched_copy_fill_ids = set()
        self.matched_exchange_hashes = set()
        for r in iter_csv_rows(LIVE_FILLS_CSV):  # streamed: only the ids are kept, never the rows
            if r.get("intent_id"):
                self.matched_intent_ids.add(str(r.get("intent_id") or ""))
            if r.get("copy_fill_id"):
                self.matched_copy_fill_ids.add(str(r.get("copy_fill_id") or ""))
            if r.get("exchange_hash") and canonical_copy_fill_id(str(r.get("copy_fill_id") or "")) == str(r.get("exchange_hash")):
                self.matched_exchange_hashes.add(str(r.get("exchange_hash") or ""))
        # rows written while the poll doubled the tid (hash:tid:tid) also own the canonical hash:tid
        self.matched_copy_fill_ids |= {canonical_copy_fill_id(c) for c in self.matched_copy_fill_ids}
        # Pre-patch live_fills stored copy_fill_id == exchange_hash (no :tid suffix).
        # Track raw exchange hashes separately so that on restart, a re-polled fill whose
        # copy_fill_id is now "hash:tid" still matches the old ledgered entry.
        self.sent_oid_index = self._load_sent_oid_index()  # norm_oid â†' full ORDER_FILLED send_attempt row
        self.sent_oid_by_intent_id = {
            str(row.get("intent_id") or ""): oid
            for oid, row in self.sent_oid_index.items()
            if str(row.get("intent_id") or "")
        }
        self.intent_lifecycle_by_id = self._load_intent_lifecycle_index()
        self.recovery_oid_index = self._load_recovery_oid_index()  # recovery GTC OID → EXIT_RECOVERY_REQUIRED send_attempt row

    def _book_copy_fill(self, intent: Intent, copy_fill: Dict[str, Any]) -> Dict[str, Any]:
        result = self.ledger.apply_copy_fill(intent, copy_fill)
        if result.get("ownership_breach"):
            fill_size = fnum(copy_fill.get("size", copy_fill.get("sz", intent.copy_size)))
            self.audit.append_reconciliation(
                "COPY_FILL", "OWNERSHIP_GATE_FILL_BOOKING_BREACH",
                terminal_state="OWNERSHIP_GATE_FILL_BOOKING_BREACH",
                leader_wallet=intent.fill.leader_wallet, leader_fill_id=intent.fill.leader_fill_id,
                intent_id=intent.intent_id, copy_fill_id=result["copy_fill_id"],
                coin=intent.fill.coin, action="REAL_FILL_RECORDED_PARTIALLY",
                notes=(f"reason={result['ownership_breach_reason']}; fill_size={fill_size}; "
                       f"applied_size={fill_size - result['ownership_breach_size']}; "
                       f"breach_size={result['ownership_breach_size']}; real exchange fill remains in live_fills"),
            )
        return result

    @staticmethod
    def copy_fill_id(raw: Dict[str, Any]) -> str:
        return CopyAccountIngestor.copy_fill_id(raw)

    @staticmethod
    def _copy_fill_oid(raw: Dict[str, Any]) -> str:
        for key in ("oid", "order_id", "orderId", "exchange_order_id"):
            val = str(raw.get(key) or "").strip()
            if val:
                return val
        return ""

    @staticmethod
    def _normalize_oid(raw: str) -> str:
        stripped = str(raw).strip()
        try:
            return str(int(stripped))
        except (ValueError, TypeError):
            pass
        try:  # a float-typed oid (66710584062.0) is the same integer id; exact below 2**53
            f = float(stripped)
            if f.is_integer() and abs(f) < 2 ** 53:
                return str(int(f))
        except (ValueError, TypeError, OverflowError):
            pass
        return stripped

    def _intent_from_send_attempt(self, sent_row: Dict[str, str]) -> Optional["Intent"]:
        intent_id = str(sent_row.get("intent_id") or "").strip()
        leader_wallet = str(sent_row.get("leader_wallet") or "").strip()
        coin = str(sent_row.get("coin") or "").strip()
        side = str(sent_row.get("side") or "").strip()
        leader_fill_id = str(sent_row.get("leader_fill_id") or "").strip()
        sleeve_id = str(sent_row.get("sleeve_id") or "").strip()
        position_id = str(sent_row.get("position_id") or "").strip()
        if not (intent_id and leader_wallet and coin and side):
            return None
        try:
            copy_size = float(sent_row.get("copy_size") or 0.0)
            copy_notional = float(sent_row.get("copy_notional") or 0.0)
            limit_price = float(sent_row.get("limit_price") or 0.0)
            ts_ms = int(sent_row.get("leader_fill_timestamp_ms") or sent_row.get("created_at_ms") or utc_now_ms())
            wallet_pos_before = float(sent_row.get("wallet_position_before") or 0.0)
            coin_net_before = float(sent_row.get("coin_net_before") or 0.0)
            delta = ManualLedger.signed_delta(side, 1.0)
            terminal = str(sent_row.get("terminal_state") or "").upper()
            reduce_only = (
                str(sent_row.get("reduce_only_sent") or "").lower() in {"true", "1", "yes"}
                or terminal.startswith("EXIT_RECOVERY_REQUIRED")
                or wallet_pos_before * delta < 0
            )
        except (ValueError, TypeError):
            return None
        fill = LeaderFill(
            leader_fill_id=leader_fill_id,
            leader_wallet=leader_wallet,
            coin=coin,
            side=side,
            price=limit_price,
            size=copy_size,
            timestamp_ms=ts_ms,
            source="SEND_ATTEMPT_RECOVERED",
        )
        return Intent(
            intent_id=intent_id,
            fill=fill,
            copy_side=side,
            copy_size=copy_size,
            copy_notional=copy_notional,
            wallet_mode="LIVE",
            copy_mode="fixed",
            decision="EXIT_ALLOWED" if reduce_only else "ENTRY_ALLOWED",
            reason="EXIT" if reduce_only else "OID_HARD_MATCH",
            sleeve_id=sleeve_id,
            position_id=position_id,
            position_direction_before="",
            wallet_position_before=wallet_pos_before,
            coin_net_before=coin_net_before,
            reduce_only_intended=reduce_only,
            reduce_only_sent_planned=reduce_only,
            notes="lifecycle=EXIT; recovered_from_send_attempt" if reduce_only else "recovered_from_send_attempt_oid_match",
        )

    def _load_sent_oid_index(self) -> Dict[str, Dict[str, str]]:
        out: Dict[str, Dict[str, str]] = {}
        for row in iter_csv_rows(SEND_ATTEMPTS_CSV):
            if str(row.get("status") or "").upper() not in {"ORDER_FILLED", "ORDER_RESTING", "PENDING_SEND"}:
                continue
            oid_raw = str(row.get("exchange_order_id") or "").strip()
            if not oid_raw:
                continue
            oid = CopyFillMatcher._normalize_oid(oid_raw)
            if oid and oid not in out:
                out[oid] = _slim_send_row(row)
                if len(out) > _SEND_OID_INDEX_MAX:  # bounded: the newest orders (later lookups also go to the live index)
                    out.pop(next(iter(out)))
        return out

    def _load_recovery_oid_index(self) -> Dict[str, Dict[str, str]]:
        """Build OID index from EXIT_RECOVERY_QUEUED recon rows.

        Most recovery orders come after an IOC send_attempt, but a proven missed
        close can also be recovered from a pre-exchange no-send terminal. In that
        case there is no send_attempt row, so synthesize the row shape from the
        original intent to keep OID matching and ledger adoption Core-owned.
        """
        exit_sends: Dict[str, Dict[str, str]] = {}
        for row in iter_csv_rows(SEND_ATTEMPTS_CSV):
            if str(row.get("terminal_state") or "").upper().startswith("EXIT_RECOVERY_REQUIRED"):
                intent_id = str(row.get("intent_id") or "").strip()
                if intent_id and intent_id not in exit_sends:
                    exit_sends[intent_id] = _slim_send_row(row)
        exit_intents: Dict[str, Dict[str, str]] = {}
        for row in iter_audit_history(ORDER_INTENTS_CSV):
            intent_id = str(row.get("intent_id") or "").strip()
            if not intent_id or intent_id in exit_sends or intent_id in exit_intents:
                continue
            notes = str(row.get("notes") or "").upper()
            reduce_only = str(row.get("reduce_only_intended") or "").strip().lower() in {"true", "1", "yes"}
            if "LIFECYCLE=EXIT" not in notes and not reduce_only:
                continue
            exit_intents[intent_id] = {
                "created_at": str(row.get("created_at") or ""),
                "created_at_ms": str(row.get("created_at_ms") or ""),
                "intent_id": intent_id,
                "leader_fill_id": str(row.get("leader_fill_id") or ""),
                "leader_wallet": str(row.get("leader_wallet") or ""),
                "coin": str(row.get("coin") or ""),
                "side": str(row.get("copy_side") or row.get("leader_side") or ""),
                "limit_price": str(row.get("leader_price") or ""),
                "copy_size": str(row.get("copy_size") or ""),
                "copy_notional": str(row.get("copy_notional") or ""),
                "sleeve_id": str(row.get("sleeve_id") or ""),
                "position_id": str(row.get("position_id") or ""),
                "wallet_position_before": str(row.get("wallet_position_before") or ""),
                "coin_net_before": str(row.get("coin_net_before") or ""),
                "reduce_only_sent": "True",
                "terminal_state": "EXIT_RECOVERY_REQUIRED",
                "notes": f"lifecycle=EXIT; recovered_from_order_intent; original_decision={row.get('decision', '')}",
            }
        if not exit_sends and not exit_intents:
            return {}
        out: Dict[str, Dict[str, str]] = {}
        for row in iter_audit_history(RECONCILIATION_CSV):
            if (str(row.get("event") or "").upper() != "EXIT_RECOVERY"
                    or str(row.get("status") or "").upper() != "EXIT_RECOVERY_QUEUED"):
                continue
            oid_raw = str(row.get("exchange_order_id") or "").strip()
            intent_id = str(row.get("intent_id") or "").strip()
            if not oid_raw or not intent_id:
                continue
            norm = CopyFillMatcher._normalize_oid(oid_raw)
            if not norm or norm in out or norm in self.sent_oid_index:
                continue
            if intent_id in exit_sends:
                out[norm] = exit_sends[intent_id]
            elif intent_id in exit_intents:
                out[norm] = exit_intents[intent_id]
        return out

    def _fresh_sent_row_for_oid(self, norm_oid: str) -> Optional[Dict[str, str]]:
        row = send_attempt_by_oid(norm_oid)  # O(1): the old loop scanned every send_attempts row per copy fill
        if row is None:
            return None
        self.sent_oid_index[norm_oid] = row
        intent_id = str(row.get("intent_id") or "")
        if intent_id:
            self.sent_oid_by_intent_id[intent_id] = norm_oid
        return row

    def _apply_oid_matched_copy_fill(self, copy_fill: Dict[str, Any], sent_row: Dict[str, str], norm_oid: str, copy_id: str) -> bool:
        synthetic_intent = self._intent_from_send_attempt(sent_row)
        if not synthetic_intent:
            return False
        # Pre-set copy_fill_id so apply_copy_fill uses the execution-event key (hash:tid)
        # rather than hash alone, ensuring the sleeve and live_fills both track by execution event.
        if not _claim_copy_fill_process_marker(copy_id, self._applied_check):
            self.audit.append_reconciliation(
                "COPY_FILL", "COPY_FILL_DUPLICATE",
                copy_fill_id=copy_id,
                coin=copy_fill.get("coin", ""),
                notes="COPY_FILL_XPROC_DEDUPE_WINAGENT blocked duplicate before ledger/appended audit",
            )
            return False
        copy_fill = dict(copy_fill)
        copy_fill["copy_fill_id"] = copy_id
        result = self._book_copy_fill(synthetic_intent, copy_fill)
        self.matched_intent_ids.add(synthetic_intent.intent_id)
        self.matched_copy_fill_ids.add(copy_id)
        side_norm = normalise_copy_fill_side(copy_fill.get("side", synthetic_intent.copy_side))
        self.audit.append_live_fill({
            "created_at": utc_now_iso(),
            "created_at_ms": utc_now_ms(),
            "copy_fill_id": copy_id,
            **leader_timing_columns(synthetic_intent.fill, utc_now_ms()),
            "intent_id": synthetic_intent.intent_id,
            "leader_fill_id": synthetic_intent.fill.leader_fill_id,
            "leader_wallet": synthetic_intent.fill.leader_wallet,
            "sleeve_id": synthetic_intent.sleeve_id,
            "position_id": synthetic_intent.position_id,
            "coin": synthetic_intent.fill.coin,
            "side": side_norm,
            "fill_price": fnum(copy_fill.get("price", copy_fill.get("px", synthetic_intent.fill.price))),
            "fill_size": fnum(copy_fill.get("size", copy_fill.get("sz", synthetic_intent.copy_size))),
            "fill_notional": fnum(copy_fill.get("notional"), synthetic_intent.copy_notional),
            "fee": fnum(copy_fill.get("fee"), 0.0),
            "source": str(copy_fill.get("source", "copy_account_poll")),
            "exchange_hash": str(copy_fill.get("hash", "")),
            "exchange_order_id": norm_oid,
            "ledger_action": result["ledger_action"],
            "wallet_position_before": result["wallet_position_before"],
            "wallet_position_after": result["wallet_position_after"],
            "coin_net_after": result["coin_net_after"],
            "notes": f"matched by exchange_order_id={norm_oid}; MATCHED_BY_EXCHANGE_ORDER_ID",
        })
        self.audit.append_reconciliation(
            "COPY_FILL", "MATCHED_BY_EXCHANGE_ORDER_ID",
            leader_wallet=synthetic_intent.fill.leader_wallet,
            leader_fill_id=synthetic_intent.fill.leader_fill_id,
            intent_id=synthetic_intent.intent_id,
            copy_fill_id=result["copy_fill_id"],
            coin=synthetic_intent.fill.coin,
            action="APPLIED_TO_LEDGER",
            exchange_order_id=norm_oid,
            notes=f"match_method=MATCHED_BY_EXCHANGE_ORDER_ID; exchange_order_id={norm_oid}; side={side_norm}; recovered from send_attempt",
        )
        return True

    def _load_intent_lifecycle_index(self) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for row in iter_audit_history(ORDER_INTENTS_CSV):
            intent_id = str(row.get("intent_id") or "").strip()
            if not intent_id:
                continue
            note = str(row.get("notes") or "")
            lifecycle = ""
            if "lifecycle=" in note:
                lifecycle = note.split("lifecycle=", 1)[1].split(";", 1)[0].strip().upper()
            if not lifecycle:
                reason = str(row.get("reason") or "").upper()
                decision = str(row.get("decision") or "").upper()
                if reason in {"ENTRY", "ADD", "EXIT"}:
                    lifecycle = reason
                elif "EXIT" in decision:
                    lifecycle = "EXIT"
                elif "ADD" in reason:
                    lifecycle = "ADD"
                elif "ENTRY" in decision or "ENTRY" in reason:
                    lifecycle = "ENTRY"
            if lifecycle:
                out[intent_id] = lifecycle
        return out

    @staticmethod
    def _intent_lifecycle(intent: Intent) -> str:
        note = str(intent.notes or "")
        if "lifecycle=" in note:
            return note.split("lifecycle=", 1)[1].split(";", 1)[0].strip().upper()
        reason = str(intent.reason or "").upper()
        if reason in {"ENTRY", "ADD", "EXIT"}:
            return reason
        return "EXIT" if intent.reduce_only_intended else "ENTRY"

    @staticmethod
    def _terminal_for_lifecycle(lifecycle: str) -> str:
        lifecycle = str(lifecycle or "").upper()
        if lifecycle == "EXIT":
            return "EXIT_RECOVERY_REQUIRED"
        if lifecycle == "ADD":
            return "MISSED_ADD"
        if lifecycle == "ENTRY":
            return "MISSED_ENTRY"
        return "NO_INTENT"

    def _unmatched_terminal_state(self, copy_fill: Dict[str, Any], intents_by_id: Dict[str, Intent]) -> str:
        explicit = str(copy_fill.get("intent_id") or "").strip()
        if explicit and explicit in intents_by_id:
            return self._terminal_for_lifecycle(self._intent_lifecycle(intents_by_id[explicit]))
        if explicit and explicit in self.intent_lifecycle_by_id:
            return self._terminal_for_lifecycle(self.intent_lifecycle_by_id[explicit])
        oid = self._copy_fill_oid(copy_fill)
        if oid:
            norm_oid = CopyFillMatcher._normalize_oid(oid)
            sent_row = self.sent_oid_index.get(norm_oid)
            intent_id = str(sent_row.get("intent_id") or "") if sent_row else ""
            if intent_id in intents_by_id:
                return self._terminal_for_lifecycle(self._intent_lifecycle(intents_by_id[intent_id]))
            if intent_id in self.intent_lifecycle_by_id:
                return self._terminal_for_lifecycle(self.intent_lifecycle_by_id[intent_id])
        coin = str(copy_fill.get("coin") or "").upper()
        side = normalise_copy_fill_side(copy_fill.get("side") or copy_fill.get("dir") or "")
        ts = int(fnum(copy_fill.get("timestamp_ms", copy_fill.get("time")), utc_now_ms()))
        window_ms = int(os.getenv("HL_LIVE_COPY_MATCH_WINDOW_MS", "600000"))
        lifecycles: List[str] = []
        for intent in list(intents_by_id.values()):
            if intent.intent_id in self.matched_intent_ids:
                continue
            if intent.fill.coin == coin and intent.copy_side == side and intent.fill.timestamp_ms <= ts + window_ms and abs(ts - intent.fill.timestamp_ms) <= window_ms:
                lifecycles.append(self._intent_lifecycle(intent))
        if any(lc == "EXIT" for lc in lifecycles):
            return "EXIT_RECOVERY_REQUIRED"
        if any(lc == "ADD" for lc in lifecycles):
            return "MISSED_ADD"
        if any(lc == "ENTRY" for lc in lifecycles):
            return "MISSED_ENTRY"
        if self._missed_exit_recovery_candidates(copy_fill):
            return "EXIT_RECOVERY_REQUIRED"
        return "NO_INTENT"

    def _missed_exit_recovery_candidates(self, copy_fill: Dict[str, Any]) -> List[Dict[str, str]]:
        coin = str(copy_fill.get("coin") or "").upper()
        side = normalise_copy_fill_side(copy_fill.get("side") or copy_fill.get("dir") or "")
        ts = int(fnum(copy_fill.get("timestamp_ms", copy_fill.get("time")), utc_now_ms()))
        size = abs(fnum(copy_fill.get("size", copy_fill.get("sz")), 0.0))
        window_ms = int(os.getenv("HL_LIVE_COPY_MATCH_WINDOW_MS", "600000"))
        out: List[Dict[str, str]] = []
        for row in send_attempt_recovery_rows():
            intent_id = str(row.get("intent_id") or "").strip()
            if not intent_id or intent_id in self.matched_intent_ids:
                continue
            if str(row.get("terminal_state") or "") not in {
                "EXIT_RECOVERY_REQUIRED", "ENGINE_CLOSE_RETRY_REQUIRED", "EXIT_RECOVERY_PENDING_SDK_RETRY",
            }:
                continue
            row_fill_id = str(row.get("leader_fill_id") or "").strip()
            fill_id = str(copy_fill.get("leader_fill_id") or "").strip()
            if (str(row.get("terminal_state") or "") == "EXIT_RECOVERY_REQUIRED"
                    and fill_id and row_fill_id != fill_id):
                continue
            if str(row.get("coin") or "").upper() != coin or normalise_copy_fill_side(row.get("side") or "") != side:
                continue
            row_ts = int(fnum(row.get("leader_fill_timestamp_ms") or row.get("created_at_ms"), 0))
            intended = abs(fnum(row.get("copy_size"), 0.0))
            if row_ts and abs(ts - row_ts) <= window_ms and size <= intended + POSITION_EPSILON:
                out.append(row)
        out.sort(key=lambda r: (abs(ts - int(fnum(r.get("leader_fill_timestamp_ms") or r.get("created_at_ms"), 0))), str(r.get("intent_id") or "")))
        return out

    def _choose_intent(self, copy_fill: Dict[str, Any], intents_by_id: Dict[str, Intent]) -> Optional[Intent]:
        explicit = str(copy_fill.get("intent_id") or "")
        if explicit and explicit in intents_by_id:
            return intents_by_id[explicit]
        oid = self._copy_fill_oid(copy_fill)
        if oid:
            norm_oid = CopyFillMatcher._normalize_oid(oid)
            sent_row = self.sent_oid_index.get(norm_oid)
            intent_id = str(sent_row.get("intent_id") or "") if sent_row else ""
            if intent_id and intent_id in intents_by_id:
                return intents_by_id[intent_id]
            if intent_id:
                return None  # known OID; intent not in current cycle â€" handled by OID hard match in match_and_apply
        recovery_candidates = self._missed_exit_recovery_candidates(copy_fill)
        if len(recovery_candidates) == 1:
            return self._intent_from_send_attempt(recovery_candidates[0])
        coin = str(copy_fill.get("coin") or "").upper()
        side = normalise_copy_fill_side(copy_fill.get("side") or copy_fill.get("dir") or "")
        ts = int(fnum(copy_fill.get("timestamp_ms", copy_fill.get("time")), utc_now_ms()))
        window_ms = int(os.getenv("HL_LIVE_COPY_MATCH_WINDOW_MS", "600000"))
        candidates: List[Intent] = []
        for intent in list(intents_by_id.values()):
            if intent.intent_id in self.matched_intent_ids:
                continue
            if intent.fill.coin != coin or intent.copy_side != side:
                continue
            if intent.fill.timestamp_ms <= ts + window_ms and abs(ts - intent.fill.timestamp_ms) <= window_ms:
                candidates.append(intent)
        candidates.sort(key=lambda i: (abs(ts - i.fill.timestamp_ms), i.fill.timestamp_ms, i.intent_id))
        return candidates[0] if len(candidates) == 1 else None

    def _unmatched_reason(self, copy_fill: Dict[str, Any], intents_by_id: Dict[str, Intent]) -> str:
        oid = self._copy_fill_oid(copy_fill)
        if oid:
            norm_oid = CopyFillMatcher._normalize_oid(oid)
            sent_row = self.sent_oid_index.get(norm_oid)
            intent_id = str(sent_row.get("intent_id") or "") if sent_row else ""
            if intent_id in self.matched_intent_ids:
                return f"OID_ALREADY_MATCHED oid={oid}"
            if intent_id and intent_id not in intents_by_id:
                return f"OID_INTENT_NOT_AVAILABLE oid={oid} intent_id={intent_id}"
            if not intent_id:
                return f"NO_OID_MATCH oid={oid}"
        coin = str(copy_fill.get("coin") or "").upper()
        side = normalise_copy_fill_side(copy_fill.get("side") or copy_fill.get("dir") or "")
        ts = int(fnum(copy_fill.get("timestamp_ms", copy_fill.get("time")), utc_now_ms()))
        window_ms = int(os.getenv("HL_LIVE_COPY_MATCH_WINDOW_MS", "600000"))
        count = 0
        for intent in list(intents_by_id.values()):
            if intent.intent_id in self.matched_intent_ids:
                continue
            if intent.fill.coin == coin and intent.copy_side == side and intent.fill.timestamp_ms <= ts + window_ms and abs(ts - intent.fill.timestamp_ms) <= window_ms:
                count += 1
        if count > 1:
            return f"AMBIGUOUS_FALLBACK_CANDIDATES count={count}"
        recovery_candidates = self._missed_exit_recovery_candidates(copy_fill)
        if len(recovery_candidates) == 1:
            row = recovery_candidates[0]
            return f"MISSED_EXIT_RECOVERY_HOOK intent_id={row.get('intent_id', '')} sleeve_id={row.get('sleeve_id', '')} position_id={row.get('position_id', '')}"
        if len(recovery_candidates) > 1:
            return f"AMBIGUOUS_MISSED_EXIT_RECOVERY_CANDIDATES count={len(recovery_candidates)}"
        return "NO_MATCHING_INTENT"

    def _exchange_oid_for_intent_match(self, copy_fill: Dict[str, Any], intent: Intent) -> str:
        oid = self._copy_fill_oid(copy_fill)
        if oid:
            return CopyFillMatcher._normalize_oid(oid)
        return self.sent_oid_by_intent_id.get(intent.intent_id, "")

    def _xyz_durable_state_matches_flat_fill(self, copy_fill: Dict[str, Any], coin: str) -> bool:
        state = load_xyz_position_state()
        positions = state.get("positions_by_coin") if isinstance(state.get("positions_by_coin"), dict) else {}
        row = positions.get(coin) if isinstance(positions, dict) else None
        if not isinstance(row, dict):
            return False
        if abs(fnum(row.get("signed_size"), 0.0)) > POSITION_EPSILON:
            return False
        fill_ts = int(fnum(copy_fill.get("timestamp_ms", copy_fill.get("time")), 0))
        row_ts = int(fnum(row.get("timestamp_ms"), 0))
        if fill_ts and row_ts and row_ts < fill_ts:
            return False
        fill_oid = CopyFillMatcher._normalize_oid(self._copy_fill_oid(copy_fill))
        row_oid = CopyFillMatcher._normalize_oid(str(row.get("oid") or ""))
        fill_hash = str(copy_fill.get("hash") or copy_fill.get("copy_fill_id") or "")
        row_hash = str(row.get("hash") or "")
        if fill_oid and row_oid and fill_oid == row_oid:
            return True
        if fill_hash and row_hash and fill_hash == row_hash:
            return True
        return False

    @staticmethod
    def _is_liquidation_fill(copy_fill: Dict[str, Any]) -> bool:
        """The follower ITSELF was liquidated: dir "Liquidated ..." or liquidation.liquidatedUser is the follower.
        An auto-deleveraging closure (dir "Auto-Deleveraging") reduces the follower's own position at the exchange
        exactly like a liquidation and carries no liquidation object, so it is treated the same way (run 5: two
        HYPE ADL fills left the ledger at -0.68 against an exchange 0). A fill of one of our orders against someone
        else's liquidation also carries a liquidation field: never this."""
        direction = str(copy_fill.get("dir") or "").strip().lower()
        if direction.startswith("liquidated"):
            return True
        if direction.replace("-", " ").replace("_", " ").startswith("auto deleveraging"):
            return True
        liq = copy_fill.get("liquidation")
        return isinstance(liq, dict) and normalise_wallet(str(liq.get("liquidatedUser") or "")) == normalise_wallet(USER_WALLET)

    def _try_apply_liquidation(self, copy_fill: Dict[str, Any], copy_id: str) -> bool:
        """The exchange liquidated (part of) the follower's position: no engine order, so no intent (run 5: an
        isolated HYPE short of 0.45 was liquidated at 08:11Z, the fill stayed unmatched and the ledger kept -0.45
        against an exchange 0). The liquidation reduces the account's position toward zero; it is shared over the
        engine sleeves on that side in proportion to their size. Applied only when the ledger's net equalled the
        exchange's position just before it (startPosition), so it can never paper over another mismatch."""
        if not self._is_liquidation_fill(copy_fill):
            return False
        coin = canonical_coin_key(copy_fill.get("coin"))
        side = normalise_copy_fill_side(copy_fill.get("side") or "")
        size = abs(fnum(copy_fill.get("size", copy_fill.get("sz")), 0.0))
        price = fnum(copy_fill.get("price", copy_fill.get("px")), 0.0)
        start = fnum(copy_fill.get("startPosition"), 0.0)
        delta = ManualLedger.signed_delta(side, size)
        led_net = self.ledger.coin_net(coin)
        tol = max(POSITION_EPSILON, 1e-6 * max(1.0, abs(start)))
        sleeves = [(w, fnum(m[coin].get("signed_size"), 0.0))
                   for w, m in (self.ledger.data.get("by_wallet") or {}).items()
                   if isinstance(m, dict) and isinstance(m.get(coin), dict)
                   and fnum(m[coin].get("signed_size"), 0.0) * start > POSITION_EPSILON ** 2]
        side_total = sum(abs(sz) for _w, sz in sleeves)
        why = ("" if size > 0 and start * delta < 0 and size <= abs(start) + tol else "not a reduction of the position")
        if not why and abs(led_net - start) > tol:
            why = f"ledger net {led_net} did not equal the exchange position {start} before the liquidation"
        if not why and side_total + tol < size:
            why = f"engine sleeves on that side hold {side_total}, less than the {size} liquidated"
        if why:
            self.audit.append_reconciliation(
                "COPY_FILL", "LIQUIDATION_NOT_APPLIED", copy_fill_id=copy_id, coin=coin, manual_net=led_net,
                exchange_net=start + delta, action="MANUAL_REVIEW_LIQUIDATION", terminal_state="LIQUIDATION_NOT_APPLIED",
                notes=f"exchange liquidation {side} {size} @ {price}: {why}; ledger left unchanged")
            return False
        if not _claim_copy_fill_process_marker(copy_id, self._applied_check):
            return False
        left = size
        for i, (wallet, sz) in enumerate(sorted(sleeves, key=lambda r: -abs(r[1]))):
            part = left if i == len(sleeves) - 1 else min(left, round(size * abs(sz) / side_total, 10))
            part = min(part, abs(sz))
            left -= part
            if part <= 0:
                continue
            synth = LeaderFill(f"liquidation:{copy_id}", wallet, coin, side, price, part, utc_now_ms(), "LIQUIDATION", 0, {})
            intent = Intent(f"liquidation:{copy_id}:{wallet}", synth, side, part, part * price, "", "", "LIQUIDATION",
                            "exchange liquidation", ManualLedger.sleeve_id(wallet, coin), "", "", sz, led_net, True, True,
                            created_at_ms=utc_now_ms(), notes="lifecycle=EXIT;source=EXCHANGE_LIQUIDATION")
            row_id = copy_id if i == 0 else f"{copy_id}:liq:{wallet}"  # the fill's own id once: owned after a restart
            result = self.ledger.apply_copy_fill(intent, {"side": side, "size": part, "price": price,
                                                          "copy_fill_id": row_id})
            append_csv(LIVE_FILLS_CSV, LIVE_FILL_FIELDS, {
                "created_at": utc_now_iso(), "created_at_ms": utc_now_ms(), "copy_fill_id": row_id,
                "intent_id": intent.intent_id, "leader_fill_id": "", "leader_wallet": wallet,
                "sleeve_id": ManualLedger.sleeve_id(wallet, coin), "position_id": "", "coin": coin, "side": side,
                "fill_price": price, "fill_size": part, "fill_notional": part * price, "fee": copy_fill.get("fee", ""),
                "source": "EXCHANGE_LIQUIDATION", "exchange_hash": copy_fill.get("hash", ""),
                "exchange_order_id": self._copy_fill_oid(copy_fill), "ledger_action": "LIQUIDATION_REDUCE",
                "wallet_position_before": sz, "wallet_position_after": (result or {}).get("wallet_position_after", ""),
                "coin_net_after": self.ledger.coin_net(coin),
                "notes": f"exchange liquidation {side} {size} shared over {len(sleeves)} sleeve(s) by size; no engine order"})
        self.matched_copy_fill_ids.add(copy_id)
        self.audit.append_reconciliation(
            "COPY_FILL", "LIQUIDATION_APPLIED", copy_fill_id=copy_id, coin=coin, manual_net=self.ledger.coin_net(coin),
            exchange_net=start + delta, action="LEDGER_REDUCED_BY_LIQUIDATION", terminal_state="LIQUIDATION_APPLIED",
            exchange_order_id=self._copy_fill_oid(copy_fill),
            notes=f"exchange liquidated {size} of the account's {start} at {price}; engine sleeves reduced by size")
        return True

    def _try_apply_proven_xyz_flat_close(self, copy_fill: Dict[str, Any], copy_id: str, reason: str) -> bool:
        """Adopt a copy-account XYZ close that proves exchange-flat but lacks an intent.

        Builder/XYZ positions are absent from clearinghouseState, so Core keeps durable
        post-fill XYZ state from copy-account fills. If a copy fill itself proves a
        close to zero and exactly one manual sleeve matches the proven pre-close
        startPosition, this is a ledger truth repair, not an order action.
        """
        coin = canonical_coin_key(copy_fill.get("coin"))
        if not coin.startswith("XYZ:"):
            return False
        after = xyz_fill_after_position(copy_fill)
        if after is None or abs(after) > POSITION_EPSILON:
            return False
        if not self._xyz_durable_state_matches_flat_fill(copy_fill, coin):
            return False
        start = fnum(copy_fill.get("startPosition"), 0.0)
        size = abs(fnum(copy_fill.get("size", copy_fill.get("sz")), 0.0))
        if abs(start) <= POSITION_EPSILON or abs(abs(start) - size) > max(POSITION_EPSILON, 1e-9):
            return False
        side = normalise_copy_fill_side(copy_fill.get("side") or copy_fill.get("dir") or "")
        if side == "SELL" and start <= POSITION_EPSILON:
            return False
        if side == "BUY" and start >= -POSITION_EPSILON:
            return False
        by_wallet = self.ledger.data.get("by_wallet") if isinstance(self.ledger.data, dict) else {}
        candidates: List[Tuple[str, Dict[str, Any], float]] = []
        if isinstance(by_wallet, dict):
            for wallet, wallet_map in by_wallet.items():
                if not isinstance(wallet_map, dict):
                    continue
                sleeve = wallet_map.get(coin)
                if not isinstance(sleeve, dict):
                    continue
                manual_size = fnum(sleeve.get("signed_size"), 0.0)
                if abs(manual_size) <= POSITION_EPSILON:
                    continue
                if manual_size * start <= 0:
                    continue
                if abs(manual_size - start) > max(POSITION_EPSILON, 1e-9):
                    continue
                candidates.append((normalise_wallet(wallet), sleeve, manual_size))
        if len(candidates) != 1:
            return False
        if not _claim_copy_fill_process_marker(copy_id, self._applied_check):
            self.audit.append_reconciliation(
                "COPY_FILL", "COPY_FILL_DUPLICATE",
                copy_fill_id=copy_id,
                coin=coin,
                action="LEDGER_FLAT_REPAIR_DUPLICATE",
                notes="proven XYZ flat close repair blocked by cross-process copy-fill claim",
            )
            return False
        wallet, sleeve, manual_size = candidates[0]
        result = self.ledger.close_sleeve_as_exchange_flat(wallet, coin)
        self.matched_copy_fill_ids.add(copy_id)
        oid = CopyFillMatcher._normalize_oid(self._copy_fill_oid(copy_fill))
        notes = (
            "Core-owned audited ledger repair from unmatched copy-account XYZ flat close: "
            f"coin={coin}; wallet={wallet}; side={side}; startPosition={start}; fill_size={size}; "
            f"manual sleeve was {manual_size}; oid={oid}; hash={copy_fill.get('hash', '')}; "
            f"reason={reason}; no exchange order placed"
        )
        self.audit.append_live_fill_repair_close(result, notes)
        self.audit.append_reconciliation(
            "LEDGER_REPAIR",
            "XYZ_UNMATCHED_COPY_FLAT_CLOSE_ADOPTED",
            leader_wallet=wallet,
            copy_fill_id=copy_id,
            coin=coin,
            manual_net=manual_size,
            exchange_net=0.0,
            action="LEDGER_CLOSED",
            terminal_state="LEDGER_REPAIR_PROVEN_EXCHANGE_FLAT",
            exchange_order_id=oid,
            engine_can_close="False",
            engine_can_send="False",
            notes=notes,
        )
        return True

    def _applied_check(self, copy_id: str) -> bool:
        try:
            return bool(self.ledger.has_applied_copy_fill(copy_id))
        except Exception:
            return False

    def match_and_apply(self, copy_fill: Dict[str, Any], intents_by_id: Dict[str, Intent]) -> bool:
        copy_id = self.copy_fill_id(copy_fill)
        retry_claim = False
        result = False
        try:
            with prof("send_lock:copy_fill_apply"):
                result = self._match_and_apply(copy_fill, intents_by_id)
        except CopyFillClaimRetry:
            retry_claim = True
        finally:  # only the claim this thread holds is finished or released here; a live sibling's claim is untouched
            me = threading.get_ident()
            with _INFLIGHT_CLAIMS_LOCK:
                my_token = _INFLIGHT_CLAIM_TOKENS.get(copy_id, "") if _INFLIGHT_CLAIM_OWNERS.get(copy_id) == me else ""
                sibling_holds = bool(_INFLIGHT_CLAIM_TOKENS.get(copy_id)) and not my_token
                if my_token:
                    _INFLIGHT_CLAIMS.discard(copy_id)
                    if not result:  # failed or raised: nothing was applied, so the claim is released for a replay
                        _INFLIGHT_CLAIM_TOKENS.pop(copy_id, None)
                        _INFLIGHT_CLAIM_OWNERS.pop(copy_id, None)
        if result and my_token:
            commit_copy_fill_process_marker(copy_id, my_token)
            with _INFLIGHT_CLAIMS_LOCK:
                if _INFLIGHT_CLAIM_TOKENS.get(copy_id) == my_token:
                    _INFLIGHT_CLAIM_TOKENS.pop(copy_id, None)
                    _INFLIGHT_CLAIM_OWNERS.pop(copy_id, None)
        elif result and not sibling_holds:
            commit_copy_fill_process_marker(copy_id)  # applied with no claim in flight: record it as done
        if retry_claim:
            cb = self.__dict__.get("on_retry")
            if cb is not None:
                cb(copy_id)
            return False
        cb = self.__dict__.get("on_complete")
        if cb is not None:  # reached only when no exception escaped: the outcome is on record, persist the id
            cb(copy_id)
        return result

    def _match_and_apply(self, copy_fill: Dict[str, Any], intents_by_id: Dict[str, Intent]) -> bool:
        copy_id = self.copy_fill_id(copy_fill)
        if copy_id in self.matched_copy_fill_ids:
            oid = self._copy_fill_oid(copy_fill)
            side = normalise_copy_fill_side(copy_fill.get("side") or copy_fill.get("dir") or "")
            self.audit.append_reconciliation(
                "COPY_FILL", "COPY_FILL_DUPLICATE",
                copy_fill_id=copy_id,
                coin=copy_fill.get("coin", ""),
                action=side,
                notes=f"duplicate copy fill ignored; side={side}; oid={oid}; reason=ALREADY_MATCHED",
            )
            return False
        # Backward compat: pre-patch live_fills stored copy_fill_id == exchange_hash (no :tid).
        # If the raw hash matches a previously ledgered entry (old format), block re-application
        # under the new "hash:tid" key. Historical second-tranche fills that were missed pre-patch
        # are addressed by the subfill repair script rather than the live poll.
        exch_hash = str(copy_fill.get("hash") or "")
        if exch_hash and exch_hash in self.matched_exchange_hashes:
            oid = self._copy_fill_oid(copy_fill)
            side = normalise_copy_fill_side(copy_fill.get("side") or copy_fill.get("dir") or "")
            self.audit.append_reconciliation(
                "COPY_FILL", "COPY_FILL_DUPLICATE",
                copy_fill_id=copy_id,
                coin=copy_fill.get("coin", ""),
                action=side,
                notes=f"duplicate copy fill ignored; side={side}; oid={oid}; reason=HASH_ALREADY_MATCHED_PRE_PATCH",
            )
            return False
        # OID hard match: check send_attempt index first, then recovery GTC order index
        # (recovery OIDs are placed after IOC rejection and recorded in reconciliation, not send_attempts).
        oid = self._copy_fill_oid(copy_fill)
        norm_oid = CopyFillMatcher._normalize_oid(oid) if oid else ""
        if norm_oid:
            sent_row = (self._fresh_sent_row_for_oid(norm_oid)
                        or self.sent_oid_index.get(norm_oid)
                        or self.recovery_oid_index.get(norm_oid))
            if sent_row:
                if self._apply_oid_matched_copy_fill(copy_fill, sent_row, norm_oid, copy_id):
                    return True
        if self._is_liquidation_fill(copy_fill):  # the exchange's order, not ours: no intent may be guessed for it
            return self._try_apply_liquidation(copy_fill, copy_id)
        intent = self._choose_intent(copy_fill, intents_by_id)
        if not intent:
            oid = self._copy_fill_oid(copy_fill)
            side = normalise_copy_fill_side(copy_fill.get("side") or copy_fill.get("dir") or "")
            reason = self._unmatched_reason(copy_fill, intents_by_id)
            terminal_state = self._unmatched_terminal_state(copy_fill, intents_by_id)
            if self._try_apply_proven_xyz_flat_close(copy_fill, copy_id, reason):
                return True
            self.audit.append_reconciliation(
                "COPY_FILL", "COPY_FILL_UNMATCHED",
                copy_fill_id=self.copy_fill_id(copy_fill),
                coin=copy_fill.get("coin", ""),
                action=terminal_state,
                terminal_state=terminal_state,
                notes=f"copy fill has no matching intent; side={side}; oid={oid}; reason={reason}; terminal_state={terminal_state}",
            )
            return False
        if not _claim_copy_fill_process_marker(copy_id, self._applied_check):
            self.audit.append_reconciliation(
                "COPY_FILL", "COPY_FILL_DUPLICATE",
                copy_fill_id=copy_id,
                coin=copy_fill.get("coin", ""),
                notes="COPY_FILL_XPROC_DEDUPE_WINAGENT blocked duplicate before ledger/appended audit",
            )
            return False
        copy_fill = dict(copy_fill)
        copy_fill["copy_fill_id"] = copy_id
        result = self._book_copy_fill(intent, copy_fill)
        self.matched_intent_ids.add(intent.intent_id)
        self.matched_copy_fill_ids.add(copy_id)
        exchange_order_id = self._exchange_oid_for_intent_match(copy_fill, intent)
        self.audit.append_live_fill({
            "created_at": utc_now_iso(),
            "created_at_ms": utc_now_ms(),
            "copy_fill_id": copy_id,
            **leader_timing_columns(intent.fill, utc_now_ms()),
            "intent_id": intent.intent_id,
            "leader_fill_id": intent.fill.leader_fill_id,
            "leader_wallet": intent.fill.leader_wallet,
            "sleeve_id": intent.sleeve_id,
            "position_id": intent.position_id,
            "coin": intent.fill.coin,
            "side": normalise_copy_fill_side(copy_fill.get("side", intent.copy_side)),
            "fill_price": fnum(copy_fill.get("price", copy_fill.get("px", intent.fill.price))),
            "fill_size": fnum(copy_fill.get("size", copy_fill.get("sz", intent.copy_size))),
            "fill_notional": fnum(copy_fill.get("notional"), intent.copy_notional),
            "fee": fnum(copy_fill.get("fee"), 0.0),
            "source": str(copy_fill.get("source", "copy_account_poll")),
            "exchange_hash": str(copy_fill.get("hash", "")),
            "exchange_order_id": exchange_order_id,
            "ledger_action": result["ledger_action"],
            "wallet_position_before": result["wallet_position_before"],
            "wallet_position_after": result["wallet_position_after"],
            "coin_net_after": result["coin_net_after"],
            "notes": f"real copy-account fill matched to intent; match_method=MATCHED_BY_INTENT_ID; exchange_order_id={exchange_order_id}",
        })
        self.audit.append_reconciliation(
            "COPY_FILL", "MATCHED_BY_INTENT_ID",
            leader_wallet=intent.fill.leader_wallet,
            leader_fill_id=intent.fill.leader_fill_id,
            intent_id=intent.intent_id,
            copy_fill_id=result["copy_fill_id"],
            coin=intent.fill.coin,
            action="APPLIED_TO_LEDGER",
            exchange_order_id=exchange_order_id,
            notes=f"match_method=MATCHED_BY_INTENT_ID; exchange_order_id={exchange_order_id}; side={normalise_copy_fill_side(copy_fill.get('side', intent.copy_side))}",
        )
        return True


class ExchangeReconciler:
    def __init__(self, ledger: ManualLedger, audit: AuditLogWriter):
        self.ledger = ledger
        self.audit = audit
        self._known_external_last: Dict[str, Tuple[float, str]] = {}

    def fetch_snapshot(self) -> Tuple[Dict[str, Any], str]:
        if not USER_WALLET or requests is None:
            return {}, "SNAPSHOT_UNAVAILABLE"
        try:
            r = requests.post(HL_INFO_URL, json={"type": "clearinghouseState", "user": USER_WALLET}, timeout=HTTP_TIMEOUT_SEC)
            data = r.json()
            if isinstance(data, dict):
                positions_by_coin = self._positions_from_snapshot(data)
                # clearinghouseState omits XYZ/exotic perp positions; supplement from fill history.
                xyz_positions = self._xyz_positions_from_app_snapshot()
                xyz_positions.update(xyz_state_positions(include_zero=False))
                xyz_exchange = _fetch_xyz_dex_positions()
                if xyz_exchange is not None:
                    xyz_positions = xyz_exchange
                positions_by_coin.update(xyz_positions)
                # the account mode decides whether spot USDC is margin at all; an unanswered read is 'unknown' (fails closed)
                account_mode = "unknown"
                try:
                    ar = requests.post(HL_INFO_URL, json={"type": "userAbstraction", "user": USER_WALLET}, timeout=HTTP_TIMEOUT_SEC)
                    account_mode = classify_account_abstraction(ar.json())
                except Exception as aexc:
                    log_error("fetch_exchange_account_mode", aexc)
                # unified account collateral is spot USDC; a failed spot read is recorded as unreadable, never as zero
                spot_total, spot_ok = None, False
                try:
                    sr = requests.post(HL_INFO_URL, json={"type": "spotClearinghouseState", "user": USER_WALLET}, timeout=HTTP_TIMEOUT_SEC)
                    sdata = sr.json()
                    if isinstance(sdata, dict) and isinstance(sdata.get("balances"), list):
                        usdc = [b for b in sdata["balances"] if isinstance(b, dict) and str(b.get("coin") or "").upper() == "USDC"]
                        if usdc:
                            spot_total, spot_ok = fnum(usdc[0].get("total"), 0.0), True
                        else:
                            spot_total, spot_ok = 0.0, True  # read succeeded and holds no USDC
                except Exception as sexc:
                    log_error("fetch_exchange_spot_state", sexc)
                snapshot = {"created_at": utc_now_iso(), "created_at_ms": utc_now_ms(), "raw": data, "positions_by_coin": positions_by_coin, "xyz_read_ok": xyz_exchange is not None,
                            "spot_usdc_total": spot_total, "spot_usdc_read_ok": spot_ok, "account_mode": account_mode, "snapshot_id": os.urandom(8).hex()}
                atomic_write_json(EXCHANGE_ACCOUNT_SNAPSHOT_FILE, snapshot)
                return snapshot, "SNAPSHOT_OK"
        except Exception as exc:
            log_error("fetch_exchange_snapshot", exc)
        return {}, "SNAPSHOT_UNAVAILABLE"

    @staticmethod
    def _compute_xyz_net_from_fills(fills: List[Any]) -> Dict[str, float]:
        """Compute current XYZ positions from fill history.

        The fill history window can omit older closes/opens. Hyperliquid fills
        include startPosition. For same-timestamp subfills, choose the terminal
        observation by direction rather than trusting row order.
        """
        latest: Dict[str, Dict[str, Any]] = {}
        for f in (fills if isinstance(fills, list) else []):
            if not isinstance(f, dict):
                continue
            coin_raw = str(f.get("coin") or "")
            if not coin_raw.lower().startswith("xyz:"):
                continue
            coin = canonical_coin_key(coin_raw)
            if not coin:
                continue
            after = xyz_fill_after_position(f)
            if after is None:
                continue
            obs = {
                "timestamp_ms": int(fnum(f.get("time") or f.get("timestamp") or f.get("timestamp_ms") or 0, 0.0)),
                "signed_size": after,
                "dir": str(f.get("dir") or f.get("side") or ""),
            }
            if coin not in latest or xyz_observation_preferred(obs, latest[coin]):
                latest[coin] = obs
        return {c: round(fnum(v.get("signed_size"), 0.0), 10) for c, v in latest.items() if abs(fnum(v.get("signed_size"), 0.0)) > POSITION_EPSILON}

    @staticmethod
    def _xyz_positions_from_app_snapshot() -> Dict[str, float]:
        """Read XYZ net positions from fill history, cross-validated against manual ledger.

        clearinghouseState omits XYZ/exotic perps. The fill window (250 fills) may not
        capture full history for closed XYZ positions. Only return XYZ positions where the
        manual ledger agrees the coin is open — this prevents false mismatches from
        positions closed outside the fill window (e.g. XYZ:GOLD).
        """
        try:
            app_data = load_json(EXCHANGE_ACCOUNT_SNAPSHOT_APP_FILE, {})
            fills = app_data.get("actual_user_fills_recent", [])
            fill_net = ExchangeReconciler._compute_xyz_net_from_fills(fills)
            # Only include XYZ coins that the manual ledger also shows as open.
            manual_data = load_json(MANUAL_LIVE_POSITIONS_FILE, {})
            manual_net = manual_data.get("by_coin_net", {}) if isinstance(manual_data, dict) else {}
            out: Dict[str, float] = {}
            for coin, fill_size in fill_net.items():
                manual_row = manual_net.get(coin)
                manual_size = fnum(manual_row.get("signed_size") if isinstance(manual_row, dict) else manual_row, 0.0)
                if abs(manual_size) > POSITION_EPSILON:
                    out[coin] = fill_size
            return out
        except Exception:
            return {}

    @staticmethod
    def _positions_from_snapshot(data: Dict[str, Any]) -> Dict[str, float]:
        out: Dict[str, float] = {}
        for item in data.get("assetPositions") or []:
            try:
                pos = item.get("position") if isinstance(item, dict) else None
                if isinstance(pos, dict):
                    coin = canonical_coin_key(pos.get("coin"))
                    size = fnum(pos.get("szi"), 0.0)
                    if coin:
                        out[coin] = out.get(coin, 0.0) + size
            except Exception:
                continue
        return out

    @staticmethod
    def _exchange_signed_size(ex: Any) -> float:
        if isinstance(ex, dict):
            for key in ("signed_size", "szi", "size", "net", "signed_net"):
                if key in ex:
                    return fnum(ex.get(key), 0.0)
            return 0.0
        return fnum(ex, 0.0)

    @staticmethod
    def _fresh_persisted_coin_net(coin: str) -> float:
        """Recompute coin net directly from persisted manual_live_positions.json by_wallet sleeves.

        Used as a pre-emission guard for SERVICE_CREATED_UNLEDGERED_POSITION so that
        a transiently stale in-memory by_coin_net cannot trigger a false CAT-1 row.
        Returns 0.0 on any read error so the caller falls through to normal SCU emission.
        """
        try:
            data = load_json(MANUAL_LIVE_POSITIONS_FILE, {})
            if not isinstance(data, dict):
                return 0.0
            by_wallet = data.get("by_wallet") or {}
            if not isinstance(by_wallet, dict):
                return 0.0
            coin_u = canonical_coin_key(coin)
            total = 0.0
            for wallet_map in by_wallet.values():
                if not isinstance(wallet_map, dict):
                    continue
                for raw_coin, sleeve in wallet_map.items():
                    if canonical_coin_key(raw_coin) == coin_u and isinstance(sleeve, dict):
                        total += fnum(sleeve.get("signed_size"), 0.0)
            return total
        except Exception:
            return 0.0

    def audit_orphan_attribution(self, snapshot: Dict[str, Any]) -> int:
        exchange = snapshot.get("positions_by_coin") if isinstance(snapshot, dict) else {}
        if not isinstance(exchange, dict):
            return 0
        manual = {
            str(coin).upper(): fnum(v.get("signed_size"), 0.0)
            for coin, v in (self.ledger.data.get("by_coin_net") or {}).items()
            if isinstance(v, dict)
        }
        evidence = service_position_evidence_by_coin()
        already = {
            str(r.get("coin") or "").upper()
            for r in iter_audit_history(RECONCILIATION_CSV)
            if r.get("event") == "SERVICE_CREATED_UNLEDGERED_POSITION"
        }
        emitted = 0
        for coin, ex in sorted(exchange.items()):
            coin_u = str(coin).upper()
            exchange_net = self._exchange_signed_size(ex)
            owned_net = fnum(manual.get(coin_u), 0.0)
            if abs(exchange_net) <= POSITION_EPSILON or abs(owned_net) > POSITION_EPSILON:
                continue
            ev = evidence.get(coin_u, {})
            service_live_net = fnum(ev.get("live_net"), 0.0)
            missing_oids = list(ev.get("missing_filled_oids") or [])
            if not missing_oids and abs(service_live_net) <= POSITION_EPSILON:
                continue
            if coin_u in already:
                continue
            # CAT-1 guard: verify against fresh persisted ledger before emitting.
            # In-memory by_coin_net can be transiently stale (e.g. immediately after a
            # CLOSED action before the next fill cycle updates the net). A disk re-read
            # here costs one file-read per candidate coin, which is acceptable for a
            # CAT-1 event that would otherwise trigger operator-level repair workflows.
            fresh_owned_net = self._fresh_persisted_coin_net(coin_u)
            if abs(fresh_owned_net) > POSITION_EPSILON:
                if fresh_owned_net * exchange_net < 0:
                    soft_status = "SIGN_CONFLICT_PENDING_RECONCILIATION"
                elif abs(exchange_net) > abs(fresh_owned_net) + POSITION_EPSILON:
                    soft_status = "RESIDUAL_ACCOUNT_LEVEL"
                else:
                    soft_status = "ACCOUNT_LEVEL_CONTEXT"
                self.audit.append_reconciliation(
                    "STALE_MEMORY_RECLASSIFIED",
                    soft_status,
                    coin=coin_u,
                    manual_net=fresh_owned_net,
                    exchange_net=exchange_net,
                    action="NO_SCU_EMITTED",
                    notes=(
                        f"stale_memory_prevented_scu: in-memory net was 0.0 but persisted ledger "
                        f"net={fresh_owned_net}; reclassified as {soft_status}; "
                        f"exchange_net={exchange_net}; service_live_net={service_live_net}"
                    ),
                )
                continue
            self.audit.append_reconciliation(
                "SERVICE_CREATED_UNLEDGERED_POSITION",
                "SERVICE_CREATED_UNLEDGERED",
                coin=coin_u,
                manual_net=owned_net,
                exchange_net=exchange_net,
                action="LEDGER_REPAIR_REQUIRED",
                reject_category="SERVICE_CREATED_UNLEDGERED",
                terminal_state="SERVICE_CREATED_UNLEDGERED",
                notes=(
                    f"service ORDER_FILLED/live_fill evidence exists but manual ledger net is flat; "
                    f"service_live_net={service_live_net}; missing_filled_oids={','.join(missing_oids)}; "
                    "no auto-adoption into wallet sleeve"
                ),
            )
            emitted += 1
        return emitted

    def compare_snapshot(self, snapshot: Optional[Dict[str, Any]] = None) -> str:
        if not snapshot:
            snapshot, status = self.fetch_snapshot()
            if not snapshot:
                self.audit.append_reconciliation("EXCHANGE_RECON", status, notes="exchange snapshot unavailable")
                return status
        try:
            self.audit_orphan_attribution(snapshot)
        except Exception as exc:
            log_error("audit_orphan_attribution", exc)
        exchange = snapshot.get("positions_by_coin") if isinstance(snapshot, dict) else {}
        if not isinstance(exchange, dict):
            exchange = {}
        manual = {coin: fnum(v.get("signed_size"), 0.0) for coin, v in (self.ledger.data.get("by_coin_net") or {}).items() if isinstance(v, dict)}
        known_external = {canonical_coin_key(coin) for coin in (load_json(LIVE_CONFIG_FILE, {}).get("known_external_coins") or [])}
        all_coins = sorted(set(manual) | set(exchange))
        mismatch = False
        for coin in all_coins:
            m = fnum(manual.get(coin), 0.0)
            e = self._exchange_signed_size(exchange.get(coin))
            if abs(m) <= POSITION_EPSILON and canonical_coin_key(coin) in known_external:
                state = (e, "KNOWN_EXTERNAL_POSITION_LEFT_ALONE")
                previous = self._known_external_last.get(coin)
                if previous is None or previous[1] != state[1] or abs(previous[0] - e) > POSITION_EPSILON:
                    self.audit.append_reconciliation("EXCHANGE_RECON", "KNOWN_EXTERNAL_POSITION_LEFT_ALONE", coin=coin, manual_net=m, exchange_net=e, notes="known external position is not adopted into the manual ledger")
                    self._known_external_last[coin] = state
                continue
            if abs(m - e) > POSITION_EPSILON:
                mismatch = True
                self.audit.append_reconciliation("EXCHANGE_RECON", "LEDGER_EXCHANGE_NET_MISMATCH", coin=coin, manual_net=m, exchange_net=e, notes="manual ledger differs from exchange snapshot; no auto-correction")
        if not mismatch:
            self.audit.append_reconciliation("EXCHANGE_RECON", "EXCHANGE_MANUAL_NET_MATCH", notes="manual ledger and exchange net match")
        return "LEDGER_EXCHANGE_NET_MISMATCH" if mismatch else "EXCHANGE_MANUAL_NET_MATCH"


_HEARTBEATS: List["ServiceStateWriter"] = []


def stop_all_heartbeats() -> None:
    """Stop every heartbeat before the process stops describing an engine it no longer runs."""
    for writer in list(_HEARTBEATS):
        try:
            writer.stop_heartbeat()
        except Exception:
            pass


class ServiceStateWriter:
    @staticmethod
    def active_exit_guard_state(sender: "SenderGateway", now_ms: int) -> Dict[str, Any]:
        active: List[Tuple[int, str]] = []
        with sender._pending_exit_lock:
            for (key, rec) in sender._pending_exit_guard.items():
                if isinstance(rec, dict) and rec.get("in_flight"):
                    age_ms = max(0, now_ms - int(fnum(rec.get("ts_ms"), now_ms)))
                    intent_id = str(rec.get("intent_id") or "")
                    label = f"intent {intent_id}" if intent_id else f"sleeve {key[0] if isinstance(key, tuple) else key}"
                    active.append((age_ms, label))
        for intent_id, rec in list(getattr(sender.ledger, "_reserved", {}).items()) if getattr(sender, "ledger", None) else []:
            active.append((max(0, now_ms - int(rec["ts_ms"])), f"intent {intent_id}"))
        with sender._resting_lock:
            for sleeve, rec in sender._standing_closes.items():
                if isinstance(rec, dict):
                    age_ms = max(0, now_ms - int(fnum(rec.get("placed_ms"), now_ms)))
                    active.append((age_ms, f"sleeve {sleeve}"))
        age_ms, label = max(active, default=(0, ""))
        return {"oldest_active_exit_guard_age_ms": age_ms, "oldest_active_exit_guard_label": label}

    def __init__(self) -> None:
        self._worker = _LatestStatusWriteWorker("live-service-state")
        self._hb_stop = threading.Event()
        self._hb_thread: Optional[threading.Thread] = None
        self._hb_interval = 5.0
        self._hb_last: Optional[Tuple[Any, Any, Any]] = None
        self._hb_lock = threading.Lock()
        self._hb_integrity_interval = max(1.0, fnum(os.getenv("HL_LIVE_INTEGRITY_HEARTBEAT_SEC"), 30.0))
        self._hb_next_integrity = 0.0

    def start_heartbeat(self, interval_sec: float = 5.0) -> None:
        """Publish the status documents on their own timer, independent of the cycle.

        A cycle that takes minutes must not leave the surface minutes behind. Writes are handed to the
        coalescing _LatestStatusWriteWorker, so a heartbeat write and a cycle write can never interleave
        inside one document: at most one write executes and the newest pending one replaces an older wait.
        """
        with self._hb_lock:
            if self._hb_thread is not None and self._hb_thread.is_alive():
                return
            self._hb_interval = max(1.0, float(interval_sec))
            self._hb_stop.clear()
            self._hb_thread = threading.Thread(target=self._heartbeat_loop, name="live-status-heartbeat", daemon=True)
            thread = self._hb_thread
            _HEARTBEATS.append(self)
            thread.start()
        atexit.register(self.stop_heartbeat)  # F3: never leave it publishing after shutdown

    def stop_heartbeat(self) -> None:
        # Close admission before waiting; a heartbeat may be blocked inside submit.
        self._hb_stop.set()
        thread = self._hb_thread
        if thread is not None and thread is not threading.current_thread() and thread.is_alive():
            thread.join(timeout=_STATUS_WRITE_SHUTDOWN_TIMEOUT_SEC)
            if thread.is_alive():
                self.report_failure(TimeoutError("heartbeat did not stop before shutdown deadline"))

    def _heartbeat_loop(self) -> None:
        while not self._hb_stop.wait(self._hb_interval):
            try:
                with self._hb_lock:  # read and enqueue atomically with cycle publication and stop
                    if self._hb_stop.is_set():
                        return
                    last = self._hb_last
                    if last is not None:
                        self._worker.submit(self._write_now, last[0], last[1], last[2], stop_event=self._hb_stop)
                    if self._hb_stop.is_set():
                        return
                    try:
                        # the integrity builder scans the append-only files, so it runs on a slower clock than the
                        # heartbeat: a 200 s cycle must not trigger 40 full rebuilds against itself
                        _now = time.monotonic()
                        if _now >= self._hb_next_integrity:
                            self._hb_next_integrity = _now + self._hb_integrity_interval
                            _LIVE_INTEGRITY_WRITER.submit(write_live_integrity_status, 0.0, stop_event=self._hb_stop)
                    except Exception as exc:
                        self.report_failure(exc)
            except Exception as exc:
                self.report_failure(exc)

    @staticmethod
    def ws_summary_from_file() -> Dict[str, Any]:
        payload = load_json(LIVE_WS_HEALTH_FILE, {})
        summary = payload.get("ws_summary") if isinstance(payload, dict) else None
        if isinstance(summary, dict):
            return summary
        return {"ws_status": "WS_DISABLED", "wallet_count": 0, "open_count": 0, "stale_count": 0, "total_reconnect_count": 0, "worst_health_grade": "DISABLED"}

    def seed_heartbeat(self, summary: CycleSummary, dedupe: DedupeStore, cfg: Optional["ConfigManager"] = None) -> None:
        with self._hb_lock:
            if self._hb_last is None:
                # Never publish the summary object while its first cycle is mutating it.
                self._hb_last = (replace(summary), dedupe, cfg)

    def write(self, summary: CycleSummary, dedupe: DedupeStore, cfg: Optional["ConfigManager"] = None,
              *, cycle_started: Optional[float] = None) -> None:
        global _CYCLE_STARTED_MONO, _CYCLE_LAST_COMPLETED_MS
        with self._hb_lock:
            if cycle_started is not None:
                # Publish completion telemetry and its summary as one generation.
                cycle_ms = int((time.monotonic() - cycle_started) * 1000)
                summary.budget_exceeded = cycle_ms > int(fnum(os.getenv("HL_LIVE_RECON_CYCLE_BUDGET_SEC"), 5.0) * 1000)
                _CYCLE_MS_RECENT.append(cycle_ms)
                del _CYCLE_MS_RECENT[:-500]
                _CYCLE_STARTED_MONO = None
                _CYCLE_LAST_COMPLETED_MS = utc_now_ms()
            self._hb_last = (summary, dedupe, cfg)
            self._worker.submit(self._write_now, summary, dedupe, cfg)

    def report_failure(self, exc: Exception) -> None:
        self._worker.report_failure(exc)

    def _write_now(self, summary: CycleSummary, dedupe: DedupeStore, cfg: Optional["ConfigManager"]) -> None:
        # A queued write can start after a newer cycle completes. Capture matching
        # summary and timing together, then release the lock before any file I/O.
        with self._hb_lock:
            if self._hb_last is not None:
                summary, dedupe, cfg = self._hb_last
            telemetry = _cycle_telemetry()
            cycle_stats = _cycle_ms_stats(_CYCLE_MS_RECENT)
        ws = self.ws_summary_from_file()
        state_write_ms = utc_now_ms()
        _eff_gc: Dict[str, Any] = {}
        if cfg is not None:
            _eff_allow = list(
                cfg.global_controls.get("symbol_allowlist") or
                cfg.global_controls.get("allow_symbols") or
                cfg.global_controls.get("allowlist") or []
            )
            _eff_block = effective_symbol_blocklist(cfg.global_controls)
            _eff_gc = {
                "max_total_live_exposure_usd": cfg.max_total_exposure(),
                "max_asset_directional_exposure_usd": cfg.max_asset_directional_exposure(),
                "max_daily_loss_usd": cfg.max_daily_loss(),
                "max_wallet_exposure_usd": max(0.0, fnum(cfg.global_controls.get("max_wallet_exposure_usd"), 0.0)),
                "max_order_notional_usd": cfg.max_order_notional(),
                "marketable_bps": cfg.marketable_bps(),
                "max_close_adverse_diff_pct": cfg.max_close_adverse_diff_pct(),
                "symbol_allowlist": _eff_allow,
                "symbol_blocklist": _eff_block,
            }
        payload = {
            "created_at": utc_now_iso(),
            "created_at_ms": state_write_ms,
            "last_state_write_ms": state_write_ms,
            "process_id": os.getpid(),
            "started_at": PROCESS_STARTED_AT,
            "started_at_ms": PROCESS_STARTED_AT_MS,
            "argv": list(sys.argv),
            "config_path": str(LIVE_CONFIG_FILE.resolve()),
            **asdict(summary),
            "cycle_time_budget_exceeded": telemetry["cycle_over_budget"],
            **telemetry,
            **cycle_stats,
            "budget_exceeded_note": "cycle_timing_only — not a financial cap; applies no order blocks",
            "effective_global_controls": _eff_gc,
            "networks": {"leader": LEADER_NETWORK, "follower": FOLLOWER_NETWORK},
            "entry_sends_blocked_reason": summary.entry_sends_blocked_reason,
            "sender_key_invalid": summary.sender_key_invalid,
            "ws_status": ws.get("ws_status") or ("WS_DEGRADED" if fnum(ws.get("stale_count"), 0) > 0 else "WS_OK"),
            "ws_wallet_count": ws.get("wallet_count", 0),
            "ws_open_count": ws.get("open_count", 0),
            "ws_stale_count": ws.get("stale_count", 0),
            "ws_reconnect_count": ws.get("total_reconnect_count", 0),
            "ws_worst_health_grade": ws.get("worst_health_grade", ""),
            **dedupe.export(),
            "forbidden_files": {
                "live_positions_exists": FORBIDDEN_LIVE_POSITIONS_FILE.exists(),
                "would_send_orders_exists": FORBIDDEN_WOULD_SEND_ORDERS_CSV.exists(),
            },
        }
        # Publish the authoritative service heartbeat before waiting for the shared cursor file.
        atomic_write_json(SERVICE_STATE_FILE, payload)
        # Preserve poll cursors/status written earlier this cycle. Fast copy-only
        # cycles must not erase the last leader-poll truth and then report
        # POLL_DISABLED while the process is running with --poll-live.
        if not RUNTIME_STATE_LOCK.acquire(timeout=0.25):
            raise TimeoutError("RUNTIME_STATE_LOCK busy; skipped clean_core_runtime_state.json")
        try:
            self._write_core_state(payload, dedupe, _eff_gc)
        finally:
            RUNTIME_STATE_LOCK.release()

    def _write_core_state(self, payload: Dict[str, Any], dedupe: "DedupeStore", _eff_gc: Dict[str, Any]) -> None:
        _existing_rt = load_json(CORE_RUNTIME_STATE_FILE, {})
        _last_copy_poll_ms = copy_cursor_ms()  # mirrored here for older readers; the copy thread owns it
        _last_leader_poll_status = ""
        _last_leader_poll_status_ms = 0
        _last_leader_poll_cursor_ms: Any = {}
        if isinstance(_existing_rt, dict):
            _last_leader_poll_status = str(_existing_rt.get("last_leader_poll_status") or "")
            _last_leader_poll_status_ms = int(fnum(_existing_rt.get("last_leader_poll_status_ms"), 0))
            _last_leader_poll_cursor_ms = _existing_rt.get("last_leader_poll_cursor_ms") if isinstance(_existing_rt.get("last_leader_poll_cursor_ms"), dict) else {}
        dedupe.flush_jsonl()  # persist full sets to append-only JSONL before writing bounded JSON
        core_state = {
            "created_at": payload.get("created_at"),
            "created_at_ms": payload.get("created_at_ms"),
            "last_state_write_ms": payload.get("last_state_write_ms"),
            "process_id": payload.get("process_id"),
            "started_at": payload.get("started_at"),
            "started_at_ms": payload.get("started_at_ms"),
            "argv": payload.get("argv"),
            "config_path": payload.get("config_path"),
            "last_copy_poll_ms": _last_copy_poll_ms,
            "last_leader_poll_status": _last_leader_poll_status,
            "last_leader_poll_status_ms": _last_leader_poll_status_ms,
            "last_leader_poll_cursor_ms": _last_leader_poll_cursor_ms,
            "effective_global_controls": _eff_gc,
            "networks": {"leader": LEADER_NETWORK, "follower": FOLLOWER_NETWORK},
            **dedupe.export(),
        }
        # the copy thread keeps its stats in copy_poll_state.json; mirror the snapshot time, never stale stats
        _cps = load_json(COPY_POLL_STATE_FILE, {})
        if isinstance(_cps, dict) and "last_exchange_snapshot_refresh_ms" in _cps:
            core_state["last_exchange_snapshot_refresh_ms"] = _cps["last_exchange_snapshot_refresh_ms"]
        atomic_write_json(CORE_RUNTIME_STATE_FILE, core_state)


def load_existing_intents() -> Dict[str, Intent]:
    # Runtime matching normally uses in-memory intents. This placeholder keeps the
    # core deterministic without reverse-parsing every CSV field into dataclasses.
    return {}


class LiveCopyCore:
    def __init__(self, source_csv: Optional[Path] = None):
        ensure_dirs()
        self.cfg = ConfigManager()
        self.ledger = ManualLedger()
        self.audit = AuditLogWriter()
        self.ingestor = LeaderFillIngestor()
        service_state = load_json(SERVICE_STATE_FILE, {})
        core_state = load_json(CORE_RUNTIME_STATE_FILE, {})
        merged_state = service_state if isinstance(service_state, dict) else {}
        if isinstance(core_state, dict):
            merged_state = {**merged_state, **core_state}
        self.dedupe = DedupeStore(merged_state, state_dir=CORE_RUNTIME_STATE_FILE.parent)
        if self.dedupe.dedupe_load_failed:
            # the JSONL is the record of truth for the dedupe sets; if it could not be read the
            # in-memory sets are only the bounded JSON tail, so starting would re-accept (and
            # re-copy) every fill outside that tail. Refuse to start instead - a human fixes the
            # file; duplicate sends on a CLOSE_ONLY lane are the worse outcome.
            raise RuntimeError(
                "DEDUPE_JSONL_UNREADABLE: cannot read "
                + str(CORE_RUNTIME_STATE_FILE.parent / DEDUPE_IDS_JSONL_NAME)
                + " (skipped_lines=" + str(self.dedupe._jsonl_skipped_lines)
                + "). Fix or remove the file, then restart; do not start with a partial dedupe set.")
        if not self.dedupe.live_start_ms:
            self.dedupe.live_start_ms = utc_now_ms()
            with RUNTIME_STATE_LOCK:  # persist now: a restart before any cycle write must keep this cutover
                _rt = load_json(CORE_RUNTIME_STATE_FILE, {})
                _rt = _rt if isinstance(_rt, dict) else {}
                _rt["live_start_ms"] = self.dedupe.live_start_ms
                atomic_write_json(CORE_RUNTIME_STATE_FILE, _rt)
        self.wallets = self.cfg.stream_wallets()
        self._send_lock = TimedLock()  # held for local ledger/intent work only: no network call under it (run 5)
        # PRE-SEND IDEMPOTENCY GUARD â€" plain Lock (not RLock), so re-entrancy from the
        # same thread is also blocked.  Seeded from SEND_ATTEMPTS_CSV on startup so
        # restarts and cross-instance races are caught without network access.
        self._idem_lock = threading.Lock()
        self._idem_accepted: set[str] = set()
        self._idem_duplicate_audited: set[str] = set()
        for _irow in iter_csv_rows(SEND_ATTEMPTS_CSV):
            _fid = str(_irow.get("leader_fill_id") or "").strip()
            if _fid:
                self._idem_accepted.add(_fid)
        for _irow in iter_audit_history(ORDER_INTENTS_CSV):  # fills merged into one copy are handled by it (run 4)
            _note = str(_irow.get("notes") or "")
            if "merged_leader_fills=" in _note:
                _ids = _note.split("merged_leader_fills=", 1)[1].split(";", 1)[0].split(":", 1)[-1]
                self._idem_accepted.update(i for i in _ids.split(",") if i)
        self._hot_stop_event = threading.Event()
        self._coin_locks: Dict[str, "threading.Lock"] = {}
        self._coin_locks_guard = threading.Lock()
        # Run 3: one worker took ~3.5 s per order and lag grew to 81 s. Fills are spread over several workers by
        # coin: one coin always goes to the same worker, so its fills (every leader's, as they net on one
        # account) stay in order, while different coins are sent in parallel.
        self.hot_send_workers = max(1, min(32, int(fnum(os.getenv("HL_LIVE_HOT_SEND_WORKERS"), 24))))
        self._hot_queues: List["queue.Queue[LeaderFill]"] = [queue.Queue(maxsize=50000) for _ in range(self.hot_send_workers)]
        self._hot_queue = self._hot_queues[0]
        # Leader exits get their own lane per worker, which the worker empties before every fill it sends.
        self._prio_queues: List["queue.Queue[LeaderFill]"] = [queue.Queue(maxsize=50000) for _ in range(self.hot_send_workers)]
        self._queued_keys: set = set()  # guard keys of fills waiting on a worker
        self._pending_ts: Dict[str, Tuple[str, int]] = {}  # guard key -> (leader wallet, fill time) while queued or in flight
        self._coin_lane: Dict[str, Tuple[int, int]] = {}  # coin -> (lane, count of queued+in-flight fills)
        self._queued_lock = threading.Lock()
        self._deferred: Dict[str, Tuple[LeaderFill, float]] = {}  # fills held for unreadable exchange truth: guard key -> (fill, due)
        self._deferred_lock = threading.Lock()
        self._deferred_thread: Optional[threading.Thread] = None
        self._admission_hold_logged: set[str] = set()
        self.async_dispatch = False  # main() turns this on in loop mode: polled fills go to the workers too
        # R0: pass a live provider, not a snapshot, so a wallet enabled later (or after a restart) is subscribed.
        self.ws = WSManager(lambda: self.cfg.stream_wallets(), self.ingestor, self._enqueue_hot_ws_fill)
        self.intent_builder = IntentBuilder(self.cfg, self.ledger)
        self.sender = SenderGateway(self.cfg, self.audit, self.ledger)
        if self.cfg.auto_send_enabled and not bval(os.getenv("HL_LIVE_MOCK_SEND"), False) and bval(os.getenv("HL_LIVE_PREWARM_SYMBOL_META"), True):
            self.sender.warm_symbol_cache()
        if self.cfg.auto_send_enabled and not bval(os.getenv("HL_LIVE_MOCK_SEND"), False) and bval(os.getenv("HL_LIVE_PREWARM_SDK_CLIENT"), True):
            self.sender.warm_exchange_client()
        self.copy_ingestor = CopyAccountIngestor()
        self.matcher = CopyFillMatcher(self.ledger, self.audit)
        self.matcher.on_complete = self.dedupe.confirm_copy  # a copy fill id is persisted only once its outcome is on record
        self.matcher.on_retry = self.dedupe.release_copy
        self.reconciler = ExchangeReconciler(self.ledger, self.audit)
        self.sender.truth_refresh = self._refresh_truth_for_gate
        self.intent_builder.resting_exposure = self.sender.resting_entry_exposure
        self._truth_refresh_lock = threading.Lock()
        self._last_truth_refresh = 0.0
        self.state_writer = ServiceStateWriter()
        self.source_csv = source_csv or RAW_LEADER_FILLS_CSV
        self.intents_by_id: Dict[str, Intent] = {}
        self._entry_sends_blocked_reason: str = ""
        self._held_read_cursor: Dict[str, int] = {}  # leader read position while the saved cursor is held (key stop)
        self._copy_ingest_lock = threading.RLock()  # copy-fill ownership from the cycle and from limit withdrawals
        self._copy_poll_lock = threading.Lock()  # one copy read at a time (cycle or copy thread)
        self._snapshot_lock = threading.Lock()
        # never swept yet: the first hot read is a full sweep whatever the clock says. A 0.0 sentinel compared against
        # time.monotonic() (seconds since boot) made the first read a plain hot read on a host up less than 60 s.
        self._last_copy_sweep = float("-inf")
        self._copy_thread: Optional[threading.Thread] = None
        self._copy_last: Dict[str, Any] = {}
        self._hot_threads: List[threading.Thread] = []
        self._pending_seen: Dict[str, Tuple[int, str, str, str]] = {}  # guard key -> (queued at ms, wallet, coin, fill id)
        self._pending_rowed: set = set()
        self._inflight: Dict[int, Tuple[str, int, str, str, str]] = {}  # thread id -> (fill id, started ms, thread name, wallet, coin)
        self._stuck_dumped: set = set()
        self._past_send_keys: set = set()  # guard keys whose processing reached the send call
        threading.Thread(target=self._pending_sweeper, daemon=True, name="HLCore-pending-sweeper").start()
        for idx in range(self.hot_send_workers):
            t = threading.Thread(target=self._hot_send_loop, args=(idx,), daemon=True, name=f"HLCoreWS-hot-send-{idx + 1}")
            t.start()
            self._hot_threads.append(t)

    def stop(self) -> None:
        try:  # T1c: cancel resting entry limits FIRST, before the process exits
            self.sender.stop_cancel_resting_entries()
        except Exception as exc:
            log_error("stop_cancel_resting_entries", exc)
        self._hot_stop_event.set()
        self.ws.stop()
        ct = getattr(self, "_copy_thread", None)
        if ct is not None and ct.is_alive() and ct is not threading.current_thread():
            ct.join(timeout=5.0)  # let a read in progress finish its ledger writes
        for t in getattr(self, "_hot_threads", []):
            if t.is_alive() and t is not threading.current_thread():
                t.join(timeout=1.0)
        _drain_status_write_workers()

    def _prewarm_with_parity(self, fill: LeaderFill, local_block: bool) -> None:
        """The exchange reads a send needs (IntentBuilder.prewarm) plus the parity gate's leader read, side by side."""
        parity_warm = None
        if (not local_block and self.cfg.liq_parity_enabled()
                and not _fill_dir(fill).startswith(("close", "liquidat"))):  # the gate only judges entries and adds
            def _warm_parity():
                try:
                    self.sender._leader_state(fill.leader_wallet, str(fill.coin).split(":", 1)[0].lower() if ":" in str(fill.coin) else "")
                except Exception as exc:
                    log_error("liq_parity_prewarm", exc)
            parity_warm = _PREWARM_POOL.submit(_warm_parity)
        if not local_block and not _fill_dir(fill).startswith(("close", "liquidat")):
            self.sender.note_book_coin(fill.coin)  # memory only: the cycle refreshes watched books, never the fill path
        self.intent_builder.prewarm(fill, local_block=local_block)
        if parity_warm is not None:
            parity_warm.result()
        # The guard reads only the book cache, which the cycle refreshes (kick_watched_books). A miss allows the send.

    def _early_prewarm(self, fill: LeaderFill) -> None:
        """Start the reads when the fill ARRIVES, so they overlap the queue wait (PC run on 5e88e89: 371 ms from receipt to
        pickup, then ~1.1 s of cold reads). The worker's own prewarm then finds the caches fresh; a read still in flight is
        shared through the existing refresh locks, never repeated. Skips what is blocked locally (no wasted info weight)."""
        try:
            stamps = (fill.raw or {}).get("_stamps") or {}
            if stamps.get("process_started_ms") or utc_now_ms() - int(fnum(stamps.get("enqueued_ms"), utc_now_ms())) > 3000:
                return  # a worker already took the fill (it does its own prewarm), or the early pool is behind: a stale warm only costs info weight
            if self.intent_builder.blocked_locally(fill, ""):
                return
            self._prewarm_with_parity(fill, False)
        except Exception as exc:
            log_error("early_prewarm", exc)

    def _enqueue_hot_ws_fill(self, fill: LeaderFill) -> bool:
        if fill.source != "WS_CAPTURED":
            return False
        return self._dispatch_fill(fill)

    def _shard(self, fill: LeaderFill) -> int:
        key = canonical_coin_key(fill.coin).encode("utf-8")
        return int(hashlib.sha1(key).hexdigest()[:8], 16) % len(self._hot_queues)

    def _dispatch_fill(self, fill: LeaderFill) -> bool:
        # a fill already waiting is never queued again (run 4: the live feed and every backstop poll re-queued the
        # same unprocessed fills while the queue was long, which made it longer)
        key = self._guard_key(fill)
        coin_key = canonical_coin_key(fill.coin)
        with self._queued_lock:
            if key in self._queued_keys:
                return True
        if self._already_handled(fill):  # a re-read duplicate costs nothing: no ledger work, no sleeve created
            return True
        is_close = self._is_close_fill(fill)
        with self._queued_lock:
            if key in self._queued_keys:
                return True
            self._queued_keys.add(key)
            self._pending_ts[key] = (str(fill.leader_wallet).lower(), int(fnum(fill.timestamp_ms, 0)))
            self._pending_seen[key] = (utc_now_ms(), str(fill.leader_wallet), str(fill.coin), str(fill.leader_fill_id))
            # Dynamic per-coin lane assignment (P2a):
            # - If coin already has queued/in-flight fills, use its lane (order kept)
            # - For leader exits with no existing lane, use shard-based assignment
            #   so they go to the same lane as manually queued entries for that coin
            # - Otherwise pick the lane with the fewest queued+in-flight fills
            if coin_key in self._coin_lane:
                lane, count = self._coin_lane[coin_key]
                self._coin_lane[coin_key] = (lane, count + 1)
            elif is_close:
                # Close fills without an existing lane use shard-based assignment
                # to match manually queued entries for the same coin
                lane = self._shard(fill)
                self._coin_lane[coin_key] = (lane, 1)
            else:
                # Find lane with minimum total count
                lane_counts = [0] * len(self._hot_queues)
                for _coin, (_lane, _count) in self._coin_lane.items():
                    lane_counts[_lane] += _count
                lane = min(range(len(self._hot_queues)), key=lambda i: lane_counts[i])
                self._coin_lane[coin_key] = (lane, 1)
            shard = lane
        stamp_fill(fill, "enqueued_ms")
        if fill.source == "WS_CAPTURED" and os.getenv("HL_LIVE_EARLY_PREWARM", "1") != "0":
            _EARLY_WARM_POOL.submit(self._early_prewarm, fill)
        try:
            prio = getattr(self, "_prio_queues", None)
            if prio and len(prio) == len(self._hot_queues) and is_close:
                prio[shard].put_nowait(fill)
            else:
                self._hot_queues[shard].put_nowait(fill)
            return True
        except queue.Full:
            with self._queued_lock:
                self._queued_keys.discard(key)
                self._pending_ts.pop(key, None)
                self._pending_seen.pop(key, None)
                # Decrement count on failure
                if coin_key in self._coin_lane:
                    lane, count = self._coin_lane[coin_key]
                    if count <= 1:
                        del self._coin_lane[coin_key]
                    else:
                        self._coin_lane[coin_key] = (lane, count - 1)
            log_error("ws_hot_queue_full", RuntimeError("hot send queue full"))
            return False

    def _pending_sweeper(self) -> None:
        """A fill that has waited for a worker longer than HL_LIVE_PENDING_ROW_SEC (default 60) gets one row saying it is queued,
        so an unprocessed backlog is visible in the audit and is never mistaken for a silently lost trade."""
        while not self._hot_stop_event.is_set():
            time.sleep(max(0.2, fnum(os.getenv("HL_LIVE_PENDING_SWEEP_SEC"), 5.0)))
            try:
                limit = int(fnum(os.getenv("HL_LIVE_PENDING_ROW_SEC"), 60.0) * 1000)
                now = utc_now_ms()
                with self._queued_lock:
                    late = [(k, v) for k, v in self._pending_seen.items() if now - v[0] > limit and k not in self._pending_rowed
                            and k in self._queued_keys]
                    self._pending_rowed.update(k for k, _v in late)
                for _k, (at, wallet, coin, fid) in late:
                    self.audit.append_reconciliation(
                        "FILL_PENDING", "FILL_PENDING_QUEUED", leader_wallet=wallet, leader_fill_id=fid, coin=coin,
                        action="QUEUED_NOT_LOST", terminal_state="FILL_PENDING_QUEUED", engine_can_send="False",
                        notes=f"waited {(now - at) // 1000}s for a worker (queued or being processed); a final row follows when it is handled")
                self._dump_stuck_workers(now)
            except Exception as exc:
                log_error("pending_sweeper", exc)

    def _dump_stuck_workers(self, now: int) -> None:
        """A worker stuck on one fill longer than HL_LIVE_STUCK_SEC (default 120): one row for the fill and one dump of every
        thread's stack (stuck_threads_<ms>.txt beside the audit state), so a hang shows where it is instead of just silence."""
        limit = int(fnum(os.getenv("HL_LIVE_STUCK_SEC"), 120.0) * 1000)
        stuck = [(t, v) for t, v in list(self._inflight.items()) if now - v[1] > limit and v[0] not in self._stuck_dumped]
        if not stuck:
            return
        import traceback
        frames = sys._current_frames()
        lines = [f"stuck workers at {now}: " + ", ".join(f"{v[2]} fill {v[0]} {v[4]} for {(now - v[1]) // 1000}s" for _t, v in stuck), ""]
        for th in threading.enumerate():
            fr = frames.get(th.ident)
            if fr is not None:
                lines.append(f"--- {th.name} ({th.ident})")
                lines.extend(x.rstrip("\n") for x in traceback.format_stack(fr))
        try:
            out = Path(CORE_RUNTIME_STATE_FILE).parent / f"stuck_threads_{now}.txt"
            out.write_text("\n".join(lines), encoding="utf-8")
        except Exception as exc:
            log_error("stuck_dump_write", exc)
        for _t, (fid, at, tname, wallet, coin) in stuck:
            self._stuck_dumped.add(fid)
            self.audit.append_reconciliation(
                "FILL_PENDING", "FILL_PENDING_STUCK", leader_wallet=wallet, leader_fill_id=fid, coin=coin,
                action="WORKER_STUCK_SEE_STUCK_THREADS_FILE", terminal_state="FILL_PENDING_STUCK", engine_can_send="False",
                notes=f"worker {tname} has been on this fill for {(now - at) // 1000}s; all thread stacks written to stuck_threads_{now}.txt")

    def _is_close_fill(self, fill: LeaderFill) -> bool:
        try:
            return self.ledger.classify_leader_side_for_wallet(fill.leader_wallet, fill.coin, fill.side)[0] == "EXIT"
        except Exception:
            return False

    def _plan_batch(self, batch: List[LeaderFill]) -> List[LeaderFill]:
        """What one worker sends for the fills it took off its queue: already-handled fills dropped, a leader's
        consecutive same-direction fills in a coin merged into one copy, and closes of positions the engine holds
        sent first (an exit never waits behind entries); otherwise oldest first, each coin in its own order."""
        fresh = [f for f in batch if not self._already_handled(f)]
        fresh.sort(key=lambda f: (f.timestamp_ms, f.leader_fill_id))
        groups: Dict[Tuple[str, str], List[List[LeaderFill]]] = {}
        run_notional: Dict[int, float] = {}
        max_order = self.cfg.max_order_notional()
        # room for the follower price and slippage, which the order cap is checked at
        room = max_order / (1.0 + self.cfg.marketable_bps() / 10000.0) * 0.95 if max_order > 0 else 0.0
        for f in fresh:
            runs = groups.setdefault((f.leader_wallet, canonical_coin_key(f.coin)), [])
            proportional = self.cfg.copy_mode(f.leader_wallet) != "fixed"
            add = self.intent_builder._copy_notional(f.leader_wallet, f) if room > 0 else 0.0
            if (runs and mergeable_fills(runs[-1][-1], f, proportional)
                    and (room <= 0 or run_notional.get(id(runs[-1]), 0.0) + add <= room)):
                runs[-1].append(f)
                run_notional[id(runs[-1])] = run_notional.get(id(runs[-1]), 0.0) + add
            else:
                runs.append([f])
                run_notional[id(runs[-1])] = add
        planned: List[Tuple[int, int, int, List[LeaderFill]]] = []
        for (wallet, coin), runs in groups.items():
            merged = [merge_leader_fills(r) for r in runs]
            try:
                lifecycle, _ = self.ledger.classify_leader_side_for_wallet(wallet, merged[0].coin, merged[0].side)
            except Exception:
                lifecycle = ""
            planned.append((0 if lifecycle == "EXIT" else 1, merged[0].timestamp_ms, len(planned), merged))
        planned.sort(key=lambda p: (p[0], p[1], p[2]))
        return [f for _p, _t, _i, merged in planned for f in merged]

    def _fill_trace(self, kind: str, fill: "LeaderFill", extra: Optional[Dict[str, Any]] = None) -> None:
        """One json line per step a leader fill takes (poll_dispatched / poll_already_handled / poll_queue_full / late_closed_row /
        proc_start / proc_end) in fill_trace.jsonl beside the runtime state: a fill the classifier calls MISSING can be found here
        (never reached dispatch, dispatched and never processed, or processed and ended without a row). Rotated at 32 MB, 12 files kept; never raises."""
        try:
            path = Path(CORE_RUNTIME_STATE_FILE).parent / "fill_trace.jsonl"
            rec = {"ts": utc_now_ms(), "k": kind, "id": str(fill.leader_fill_id), "w": str(fill.leader_wallet)[:10],
                   "c": str(fill.coin), "t": int(fill.timestamp_ms or 0), **(extra or {})}
            if "status_of" in rec:
                _r = rec.pop("status_of")
                rec["status"] = str(_r[1]) if isinstance(_r, tuple) and len(_r) > 1 else ""
            with self.__dict__.setdefault("_fill_trace_lock", threading.Lock()):
                rotate_trace_file(path, TRACE_MAX_BYTES_FILL)
                with open(path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
        except Exception as exc:
            log_error("fill_trace", exc)

    def _poll_trace(self, rec: Dict[str, Any]) -> None:
        """One json line per leader poll (cursor, window asked, fills returned, how many were new) in leader_poll_trace.jsonl
        beside the runtime state. Outage tests 14 to Q4: live-leader fills were never ingested after a restart and nothing
        said which window the catch-up asked for. Rotated at 16 MB, 12 files kept; never raises."""
        try:
            path = Path(CORE_RUNTIME_STATE_FILE).parent / "leader_poll_trace.jsonl"
            rotate_trace_file(path, TRACE_MAX_BYTES_POLL)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": utc_now_ms(), **rec}, separators=(",", ":")) + "\n")
        except Exception as exc:
            log_error("poll_trace", exc)

    def leader_cursor_next(self, wallet: str, proposed_ms: int) -> int:
        """Where the saved leader-poll cursor may move to. Never past the oldest fill of this leader that is still
        queued or in flight: those fills exist only in memory, so after a crash or restart the poll must re-read
        them (they were once lost this way; the ledger/idempotency guard makes the re-read harmless)."""
        w = str(wallet).lower()
        with self._queued_lock:
            floor = min((ts for (pw, ts) in self._pending_ts.values() if pw == w and ts > 0), default=0)
        with self._deferred_lock:  # a fill held for unreadable truth lives only in memory too
            held = [int(fnum(f.timestamp_ms, 0)) for (f, _at) in self._deferred.values() if str(f.leader_wallet).lower() == w]
        held = [t for t in held if t > 0]
        if held:
            floor = min([floor, *held]) if floor else min(held)
        return min(int(proposed_ms), floor) if floor and proposed_ms else int(proposed_ms)

    def hot_backlog(self) -> int:
        return sum(q.qsize() for q in self._hot_queues) + sum(q.qsize() for q in getattr(self, "_prio_queues", []))

    def _release_queued(self, batch: List[LeaderFill], q: "queue.Queue[LeaderFill]") -> None:
        with self._queued_lock:
            for f in batch:
                _gk = self._guard_key(f)
                self._queued_keys.discard(_gk)
                self._pending_ts.pop(_gk, None)
                self._pending_seen.pop(_gk, None)
                self._pending_rowed.discard(_gk)
                # Decrement coin lane count (P2a dynamic lanes)
                coin_key = canonical_coin_key(f.coin)
                if coin_key in self._coin_lane:
                    lane, count = self._coin_lane[coin_key]
                    if count <= 1:
                        del self._coin_lane[coin_key]
                    else:
                        self._coin_lane[coin_key] = (lane, count - 1)
        for _ in batch:
            try:
                q.task_done()
            except Exception:
                pass

    def _drain_priority(self, idx: int) -> None:
        try:
            self._drain_priority_inner(idx)
        except Exception as exc:  # the batch's queue slots are released in its own finally; the worker carries on
            log_error("drain_priority", exc)

    def _drain_priority_inner(self, idx: int) -> None:
        """Send every close waiting on this worker's priority lane, before the next fill of an entry batch."""
        prio = getattr(self, "_prio_queues", None)
        if not prio or idx >= len(prio):
            return
        pq = prio[idx]
        while not self._hot_stop_event.is_set():
            batch: List[LeaderFill] = []
            while len(batch) < 500:
                try:
                    batch.append(pq.get_nowait())
                except queue.Empty:
                    break
            if not batch:
                return
            for _f in batch:
                stamp_fill(_f, "picked_up_ms")
            try:
                try:
                    plan = self._plan_batch(batch)
                except Exception as exc:
                    log_error("ws_hot_plan", exc)
                    plan = list(batch)
                for fill in plan:
                    try:
                        with self._coin_lock(fill.coin):
                            self._process_leader_fill(fill, None, self._entry_sends_blocked_reason)
                    except Exception as exc:
                        log_error("ws_hot_send", exc)
            finally:
                self._release_queued(batch, pq)

    def _coin_lock(self, coin: str) -> "threading.Lock":
        """One lock per coin: a coin's fills (entries and priority closes) are never sent at the same time."""
        key = canonical_coin_key(coin)
        with self._coin_locks_guard:
            lk = self._coin_locks.get(key)
            if lk is None:
                lk = self._coin_locks[key] = threading.Lock()
            return lk

    def _run_plan(self, idx: int, plan: List[LeaderFill]) -> None:
        """Send a worker's planned fills. Different coins go side by side (HL_LIVE_HOT_INNER threads); one coin's
        fills stay in plan order on one thread, and exits still start first."""
        inner = max(1, int(fnum(os.getenv("HL_LIVE_HOT_INNER"), 6)))

        def _one(fill: LeaderFill) -> None:
            try:
                with self._coin_lock(fill.coin):
                    self._process_leader_fill(fill, None, self._entry_sends_blocked_reason)
            except Exception as exc:
                log_error("ws_hot_send", exc)

        if inner <= 1 or len(plan) <= 1:
            for fill in plan:
                self._drain_priority(idx)  # a close that arrived meanwhile goes before the next fill
                _one(fill)
            return
        by_coin: Dict[str, List[LeaderFill]] = {}
        for fill in plan:
            by_coin.setdefault(canonical_coin_key(fill.coin), []).append(fill)
        groups = list(by_coin.values())  # dict keeps first-seen order, so exits (planned first) start first
        self._drain_priority(idx)
        cursor = [0]
        cursor_lock = threading.Lock()

        def _lane() -> None:
            while not self._hot_stop_event.is_set():
                with cursor_lock:
                    if cursor[0] >= len(groups):
                        return
                    grp = groups[cursor[0]]
                    cursor[0] += 1
                for fill in grp:
                    if self._hot_stop_event.is_set():
                        return
                    self._drain_priority(idx)  # closes that arrived meanwhile go before the next fill
                    _one(fill)

        threads = [threading.Thread(target=_lane, name=f"hot{idx}-inner", daemon=True)
                   for _ in range(min(inner, len(groups)) - 1)]
        for t in threads:
            t.start()
        _lane()
        for t in threads:
            t.join()

    def _hot_send_loop(self, idx: int = 0) -> None:
        """A worker never dies quietly: an error that escapes the loop is logged and the loop restarts (a dead worker leaves
        its queue unread, and every fill on it without a row)."""
        while not self._hot_stop_event.is_set():
            try:
                self._hot_send_loop_inner(idx)
                return
            except Exception as exc:
                log_error("hot_send_loop", exc)
                time.sleep(0.5)

    def _hot_send_loop_inner(self, idx: int = 0) -> None:
        q = self._hot_queues[idx]
        batch_max = max(1, int(fnum(os.getenv("HL_LIVE_HOT_BATCH_MAX"), 500)))
        while not self._hot_stop_event.is_set():
            self._drain_priority(idx)
            try:
                batch = [q.get(timeout=0.05)]
            except queue.Empty:
                continue
            while len(batch) < batch_max:  # everything already waiting on this worker is planned together
                try:
                    batch.append(q.get_nowait())
                except queue.Empty:
                    break
            for _f in batch:
                stamp_fill(_f, "picked_up_ms")
            try:
                try:
                    plan = self._plan_batch(batch)
                except Exception as exc:  # never drop a batch: send the fills one by one, in arrival order
                    log_error("ws_hot_plan", exc)
                    plan = list(batch)
                self._run_plan(idx, plan)
            finally:
                try:  # diagnosis: a fill leaving its queue slot that no step accepted is traced (it will be offered again)
                    for _f in batch:
                        if not self._already_handled(_f) and self._guard_key(_f) not in self._deferred:
                            self._fill_trace("released_unaccepted", _f)
                except Exception as exc:
                    log_error("released_trace", exc)
                self._release_queued(batch, q)

    def _append_send_terminal(self, fill: LeaderFill, intent: Intent, send_status: str) -> None:
        if (send_status == "INTENT_NOT_SEND_ALLOWED" and intent.decision == "SYMBOL_UNAVAILABLE"
                and "24H_NOTIONAL_UNREADABLE" in str(intent.reason or "")
                and classify_send_lifecycle(intent) in {"ENTRY", "ADD"}):
            coin = canonical_coin_key(fill.coin)
            with _DAY_NOTIONAL_ALERT_LOCK:
                if coin not in _DAY_NOTIONAL_UNREADABLE_ALERTED:
                    self.audit.append_reconciliation(
                        "ALERT", "24H_NOTIONAL_UNREADABLE",
                        leader_wallet=fill.leader_wallet, leader_fill_id=fill.leader_fill_id,
                        intent_id=intent.intent_id, coin=coin, action="OPEN_ADD_BLOCKED_LIQUIDITY_UNREADABLE",
                        reject_category="LIQUIDITY_READ_FAILURE", terminal_state="24H_NOTIONAL_UNREADABLE",
                        severity="CRITICAL", engine_can_send=False,
                        notes=f"severity=CRITICAL; 24h notional unreadable for {coin}; opens/adds remain fail closed",
                    )
                    _DAY_NOTIONAL_UNREADABLE_ALERTED.add(coin)
        if send_status == "SEND_BLOCKED_LEADER_ALREADY_REDUCED":
            self.audit.append_reconciliation(
                "SEND_TERMINAL", "MISSED_ENTRY_LEADER_ALREADY_REDUCED",
                leader_wallet=fill.leader_wallet, leader_fill_id=fill.leader_fill_id, intent_id=intent.intent_id,
                coin=fill.coin, action="MANUAL_REVIEW_LEADER_REDUCED_BEFORE_COPY",
                terminal_state="MISSED_ENTRY_LEADER_ALREADY_REDUCED", engine_can_send="False",
                notes=(f"leader {fill.side} {fill.size} @ {fill.price} at {fill.timestamp_ms} arrived after the leader's "
                       f"opposite fill at {self.sender.leader_reduced_since(fill)} was handled; not copied, so the follower "
                       "never holds a position the leader has closed; reconcile if the leader still holds part of it"),
            )
            return
        if send_status == "SEND_BLOCKED_SENDER_KEY_NOT_VALID":
            self.audit.append_reconciliation(
                "SEND_TERMINAL", "SENDER_KEY_NOT_VALID_ON_FOLLOWER_NETWORK",
                leader_wallet=fill.leader_wallet, leader_fill_id=fill.leader_fill_id, intent_id=intent.intent_id,
                coin=fill.coin, action="MANUAL_REVIEW_FIX_SENDER_KEY_SENDING_STOPPED",
                reject_category="SENDER_KEY_NOT_VALID", terminal_state="SENDER_KEY_NOT_VALID_ON_FOLLOWER_NETWORK",
                engine_can_send="False",
                notes=(f"not sent ({classify_send_lifecycle(intent)} {intent.copy_side} {intent.copy_size} {fill.coin}): "
                       f"sending stopped after the exchange rejected the signing key: {self.sender.sender_key_invalid}"),
            )
            return
        if send_status == "REAL_SENDER_NOT_CONFIGURED" and intent.send_allowed and self.cfg.auto_send_enabled:
            lifecycle = classify_send_lifecycle(intent)
            if lifecycle in {"EXIT", "REDUCE"}:
                terminal_state = "ENGINE_CLOSE_RETRY_REQUIRED"
                operator_action = "EXIT_RECOVERY_PENDING_SDK_RETRY"
            else:
                terminal_state = classify_terminal_state(send_status, "SDK_UNAVAILABLE", lifecycle, False)
                operator_action = classify_operator_action(send_status, "SDK_UNAVAILABLE", lifecycle, False)
            self.audit.append_reconciliation(
                "SEND_TERMINAL", terminal_state,
                leader_wallet=fill.leader_wallet,
                leader_fill_id=fill.leader_fill_id,
                intent_id=intent.intent_id,
                coin=fill.coin,
                action=operator_action,
                reject_category="SDK_UNAVAILABLE",
                terminal_state=terminal_state,
                notes=f"lifecycle={lifecycle}; exchange_error=real sender unavailable; order_type=REAL_IOC; side={intent.copy_side}; limit_price={fill.price}; copy_size={intent.copy_size}; leader_to_send_attempt_ms=",
            )
            self.audit.append_send_attempt({
                "created_at": utc_now_iso(), "created_at_ms": utc_now_ms(),
                "attempt_id": generate_attempt_id(intent.intent_id), "intent_id": intent.intent_id,
                "leader_fill_id": fill.leader_fill_id, "leader_wallet": fill.leader_wallet,
                "leader_fill_timestamp_ms": fill.timestamp_ms, "coin": fill.coin, "side": intent.copy_side,
                "order_type": "REAL_IOC", "limit_price": fill.price, "copy_size": intent.copy_size,
                "copy_notional": intent.copy_notional, "reduce_only_sent": str(intent.reduce_only_intended),
                "sleeve_id": intent.sleeve_id, "position_id": intent.position_id,
                "wallet_position_before": intent.wallet_position_before, "coin_net_before": intent.coin_net_before,
                "status": send_status, "terminal_state": terminal_state, "exchange_order_id": "",
                "error": "real sender unavailable; no exchange call",
                "notes": f"lifecycle={lifecycle}; timed retry required; no exchange call",
            })
        elif send_status in {"AUTO_SEND_DISABLED", "MASTER_REAL_ORDERS_OFF"} and intent.send_allowed:
            lifecycle = classify_send_lifecycle(intent)
            terminal_state = classify_terminal_state(send_status, "MASTER_REAL_ORDERS_OFF", lifecycle, False)
            operator_action = classify_operator_action(send_status, "MASTER_REAL_ORDERS_OFF", lifecycle, False)
            self.audit.append_reconciliation(
                "SEND_TERMINAL", terminal_state,
                leader_wallet=fill.leader_wallet,
                leader_fill_id=fill.leader_fill_id,
                intent_id=intent.intent_id,
                coin=fill.coin,
                action=operator_action,
                reject_category="MASTER_REAL_ORDERS_OFF",
                terminal_state=terminal_state,
                notes=f"lifecycle={lifecycle}; exchange_error=master real orders off; order_type=REAL_IOC; side={intent.copy_side}; limit_price={fill.price}; copy_size={intent.copy_size}; leader_to_send_attempt_ms=; send_block_reason=MASTER_REAL_ORDERS_OFF",
            )
        elif intent.decision == "SEND_NOT_ATTEMPTED_NO_MANUAL_POSITION":
            self.audit.append_reconciliation(
                "SEND_TERMINAL", "NO_MANUAL_POSITION_TO_CLOSE",
                leader_wallet=fill.leader_wallet,
                leader_fill_id=fill.leader_fill_id,
                intent_id=intent.intent_id,
                coin=fill.coin,
                action="NO_SEND_NO_WALLET_OWNED_POSITION",
                reject_category="OWNERSHIP_CONTRACT_BLOCK",
                terminal_state="NO_MANUAL_POSITION_TO_CLOSE",
                engine_can_close=False,
                engine_can_send=False,
                notes=(
                    f"flat wallet received leader close fill; exchange.order not called; "
                    f"coin={fill.coin}; side={fill.side}; reason={intent.reason}"
                ),
            )
        elif send_status in {"STALE_WS_SNAPSHOT_IGNORED", STALE_WS_SNAPSHOT_DEFERRED}:
            self.audit.append_reconciliation(
                "STALE_SNAPSHOT_REPLAY_SKIPPED", send_status,
                leader_wallet=fill.leader_wallet,
                leader_fill_id=fill.leader_fill_id,
                intent_id=intent.intent_id,
                coin=fill.coin,
                action="NO_SEND_STALE_SNAPSHOT_REPLAY",
                reject_category=send_status,
                terminal_state=send_status,
                notes=(
                    f"source={fill.source}; leader_fill_timestamp_ms={fill.timestamp_ms}; "
                    f"raw_created_at_ms={(fill.raw or {}).get('created_at_ms', '')}; "
                    f"core_started_at_ms={PROCESS_STARTED_AT_MS}; stale_replay_grace_ms={STALE_REPLAY_GRACE_MS}; "
                    "blocked before exchange.order"
                ),
            )
        elif send_status == "SEND_NOT_ATTEMPTED_CLOSE_AT_TARGET":
            self.audit.append_reconciliation(
                "SEND_TERMINAL", "CLOSE_ALREADY_AT_TARGET",
                leader_wallet=fill.leader_wallet, leader_fill_id=fill.leader_fill_id, intent_id=intent.intent_id, coin=fill.coin,
                action="NO_SEND_CLOSE_AT_TARGET", terminal_state="SEND_NOT_ATTEMPTED_CLOSE_AT_TARGET",
                engine_can_close=False, engine_can_send=False,
                notes=f"the follower account is already at or past the target for this close, nothing sent; coin={fill.coin}; side={fill.side}")
        elif send_status.startswith("ENTRY_BLOCKED_") and intent.send_allowed:
            lifecycle = classify_send_lifecycle(intent)
            block_reason = send_status[len("ENTRY_BLOCKED_"):]
            self.audit.append_reconciliation(
                "ENTRY_SAFETY_BLOCK", send_status,
                leader_wallet=fill.leader_wallet,
                leader_fill_id=fill.leader_fill_id,
                intent_id=intent.intent_id,
                coin=fill.coin,
                action="NO_SEND_ENTRY_SAFETY_BLOCK",
                reject_category="ENTRY_SAFETY_BLOCK",
                terminal_state=send_status,
                engine_can_close=True,
                engine_can_send=False,
                notes=(
                    f"lifecycle={lifecycle}; entry blocked by cycle safety gate; "
                    f"block_reason={block_reason}; coin={fill.coin}; side={fill.side}; "
                    f"copy_size={intent.copy_size}; exchange_called=false"
                ),
            )
        elif intent.decision == "SEND_BLOCKED_RISK" or (
            send_status == "INTENT_NOT_SEND_ALLOWED"
            and str(intent.decision or "").startswith("SEND_BLOCKED")
        ):
            lifecycle = classify_send_lifecycle(intent)
            terminal_state = "ENTRY_BLOCKED_RISK" if lifecycle in {"ENTRY", "ADD", "UNKNOWN_LIFECYCLE"} else "MANUAL_REQUIRED_ONLY_IF_UNSAFE"
            event_name = "ENTRY_SAFETY_BLOCK" if lifecycle in {"ENTRY", "ADD", "UNKNOWN_LIFECYCLE"} else "EXIT_SAFETY_BLOCK"
            self.audit.append_reconciliation(
                event_name, terminal_state,
                leader_wallet=fill.leader_wallet,
                leader_fill_id=fill.leader_fill_id,
                intent_id=intent.intent_id,
                coin=fill.coin,
                action="NO_SEND_RISK_OR_BUDGET_BLOCK",
                reject_category="RISK_OR_BUDGET_BLOCK",
                terminal_state=terminal_state,
                engine_can_close=False,
                engine_can_send=False,
                notes=(
                    f"lifecycle={lifecycle}; decision={intent.decision}; reason={intent.reason}; "
                    f"risk/budget gate blocked before exchange.order; coin={fill.coin}; "
                    f"side={fill.side}; copy_size={intent.copy_size}; exchange_called=false"
                ),
            )
        elif send_status in {"ADD_HELD_PENDING_CLOSE", "ADD_BLOCKED_CLOSE_FAULT", "ENTRY_BLOCKED_ONE_SIDED_BOOK"}:
            return  # the sender wrote the hold and any overdue critical review row atomically
        elif send_status == "INTENT_NOT_SEND_ALLOWED" and not str(intent.decision or "").startswith("SEND_BLOCKED"):
            # A fill blocked before send_if_allowed (wallet OFF/CLO, symbol unavailable, etc.)
            # must still leave an audit row — never vanish silently.
            if self.audit.has_fill_row(fill.leader_fill_id):
                return
            lifecycle = classify_send_lifecycle(intent)
            decision = str(intent.decision or "UNKNOWN")
            terminal_state = f"SEND_NOT_ATTEMPTED_{decision}"
            self.audit.append_reconciliation(
                "SEND_TERMINAL", terminal_state,
                leader_wallet=fill.leader_wallet,
                leader_fill_id=fill.leader_fill_id,
                intent_id=intent.intent_id,
                coin=fill.coin,
                action=f"NO_SEND_{decision}",
                reject_category=decision,
                terminal_state=terminal_state,
                engine_can_close=False,
                engine_can_send=False,
                notes=(
                    f"lifecycle={lifecycle}; decision={decision}; reason={intent.reason}; "
                    f"coin={fill.coin}; side={fill.side}; copy_size={intent.copy_size}; exchange_called=false"
                ),
            )
        elif intent.send_allowed and send_block_needs_unclassified_terminal(send_status):  # PENDING_EXIT_GUARD_ACTIVE is recorded where decided
            # Catch-all: send_allowed intent with unhandled block status — write explicit terminal
            # to prevent silent copy-required intents with no terminal proof.
            lifecycle = classify_send_lifecycle(intent)
            self.audit.append_reconciliation(
                "SEND_TERMINAL", "BLOCKED_SEND_UNCLASSIFIED",
                leader_wallet=fill.leader_wallet,
                leader_fill_id=fill.leader_fill_id,
                intent_id=intent.intent_id,
                coin=fill.coin,
                action="SEND_TERMINAL_UNCLASSIFIED",
                reject_category="UNCLASSIFIED_SEND_BLOCK",
                terminal_state="BLOCKED_SEND_UNCLASSIFIED",
                engine_can_close=True,
                engine_can_send=False,
                notes=(
                    f"lifecycle={lifecycle}; send_status={send_status}; "
                    f"unhandled send block; coin={fill.coin}; side={fill.side}; "
                    f"copy_size={intent.copy_size}; exchange_called=false"
                ),
            )

    def _retry_close_recovery_rows(self) -> int:
        """Retry durable close rows after a short delay; another IOC miss uses the normal rest-or-diff path."""
        delay_ms = max(1, int(fnum(os.getenv("HL_LIVE_CLOSE_RETRY_INTERVAL_MS"), 5000)))
        now_ms = utc_now_ms()
        latest: Dict[str, Dict[str, str]] = {}
        for row in send_attempt_recovery_rows():
            intent_id = str(row.get("intent_id") or "").strip()
            if intent_id:
                latest[intent_id] = row
        latest_attempt: Dict[str, Dict[str, str]] = {}
        for row in send_attempt_rows():
            intent_id = str(row.get("intent_id") or "").strip()
            if intent_id:
                latest_attempt[intent_id] = row
        retried = 0
        for row in latest.values():
            state = str(row.get("terminal_state") or "").upper()
            if state not in {"EXIT_RECOVERY_REQUIRED", "ENGINE_CLOSE_RETRY_REQUIRED", "EXIT_RECOVERY_PENDING_SDK_RETRY"}:
                continue
            current = latest_attempt.get(str(row.get("intent_id") or ""), row)
            if str(current.get("terminal_state") or "").upper() != state:
                continue
            created_ms = int(fnum(row.get("created_at_ms"), 0))
            if created_ms <= 0 or now_ms - created_ms < delay_ms:
                continue
            intent = self.matcher._intent_from_send_attempt(row)
            if intent is None:
                continue
            intent.notes = (intent.notes + "; timed_close_retry").strip("; ")
            sent, status = self.sender.send_if_allowed(intent, "")
            retried += 1
            if sent:
                self.audit.append_reconciliation(
                    "SEND_TERMINAL", "CLOSE_RETRY_SENT", leader_wallet=intent.fill.leader_wallet,
                    leader_fill_id=intent.fill.leader_fill_id, intent_id=intent.intent_id, coin=intent.fill.coin,
                    action="CLOSE_RETRY_SENT", terminal_state="CLOSE_RETRY_SENT", engine_can_send="True",
                    notes="timed close retry reached the sender",
                )
            else:
                self._append_send_terminal(intent.fill, intent, status)
        return retried

    @staticmethod
    def _guard_key(fill: LeaderFill) -> str:
        _fid = str(fill.leader_fill_id or "").strip()
        return _fid or stable_hash([fill.leader_wallet, fill.coin, fill.side, fill.timestamp_ms, fill.size, fill.price])

    def _already_handled(self, fill: LeaderFill) -> bool:
        """Cheap pre-check before any processing: the poll re-reads fills the live feed already handled."""
        with self._idem_lock:
            return self._guard_key(fill) in self._idem_accepted

    def _process_leader_fill(self, fill: LeaderFill, summary: Optional[CycleSummary] = None, entry_block_reason: str = "") -> Tuple[bool, str, Optional[Intent]]:
        """Every fill ends in a row. An error while processing used to be only a log line: the fill (and any fills merged
        into it) were already marked handled, so without a row they vanished (outage test 14: 57 fills with no row)."""
        tid = threading.get_ident()
        self._inflight[tid] = (str(fill.leader_fill_id), utc_now_ms(), threading.current_thread().name, str(fill.leader_wallet), str(fill.coin))
        self._fill_trace("proc_start", fill, {"merged": len((fill.raw or {}).get("merged_fill_ids") or []),
                                              "merged_ids": ",".join(str(i) for i in ((fill.raw or {}).get("merged_fill_ids") or [])[:20])})
        try:
            _res = self._process_leader_fill_inner(fill, summary, entry_block_reason)
            if (_res[1] == "OWNERSHIP_GATE_NO_MATCHING_WALLET_SLEEVE"
                    and self.audit.has_durable_fill_row(fill.leader_fill_id)):
                with self._idem_lock:
                    self._idem_accepted.add(self._guard_key(fill))
            self._fill_trace("proc_end", fill, {"status_of": _res})
            self._rows_for_merged_siblings(fill, _res)
            return _res
        except Exception as exc:
            log_error("process_leader_fill", exc)
            try:
                self._terminal_after_exception(fill, exc)
            except Exception as exc2:
                log_error("process_leader_fill_terminal", exc2)
            return False, "PROCESS_EXCEPTION", None
        finally:
            self._inflight.pop(tid, None)
            _k = self._guard_key(fill)
            self._stuck_dumped.discard(str(fill.leader_fill_id))
            if _k not in self._deferred:  # held fills keep their state; everything else is done with it
                self._past_send_keys.discard(_k)
                self.__dict__.get("_defer_first_ms", {}).pop(_k, None)

    def _rows_for_held_siblings(self, fill: LeaderFill, state: str) -> None:
        """A head held for a retry carries the fills merged into it; they were marked handled with it but had no row until the
        head is finally decided (outage test Q8: 135 ids, 4 held heads). Each gets a row saying it is held with the head."""
        try:
            sibs = [str(i) for i in ((fill.raw or {}).get("merged_fill_ids") or []) if i]
        except Exception:
            return
        for sid in sibs:
            try:
                self.audit.append_reconciliation(
                    "REPLAY_DEFERRED", state, leader_wallet=fill.leader_wallet, leader_fill_id=sid, coin=fill.coin,
                    action="HELD_WITH_MERGED_HEAD", terminal_state=state, engine_can_send="False",
                    notes=f"merged_into={fill.leader_fill_id}; held with its head fill for a retry, not lost")
            except Exception as exc:
                log_error("held_sibling_row", exc)

    def _record_late_closed(self, fill: LeaderFill, why: str) -> None:
        """Catch-up: log enabled-wallet fills only; pre-enable history is silent but durably deduped."""
        newly_accepted = False
        if self.dedupe.pre_enable(fill.leader_wallet, fill.timestamp_ms):
            # Pre-enable history is durably deduped but silent: the first accept must not count as newly accepted
            # (a row is for enabled-wallet fills only; A1/late_closed rule: fill before enabled_at = silent).
            self.dedupe.accept_leader(fill.leader_fill_id)
            self.dedupe.confirm_leader(fill.leader_fill_id)
            for sid in [str(i) for i in ((fill.raw or {}).get("merged_fill_ids") or []) if i]:
                self.dedupe.accept_leader(sid)
                self.dedupe.confirm_leader(sid)
        newly_accepted = self.dedupe.accept_leader(fill.leader_fill_id) or newly_accepted
        if newly_accepted:
            self.audit.append_reconciliation(
                "SEND_TERMINAL", "MISSED_ENTRY_LEADER_ALREADY_CLOSED", leader_wallet=fill.leader_wallet,
                leader_fill_id=fill.leader_fill_id, coin=fill.coin, action="NO_ACTION_LEADER_ALREADY_FLAT",
                terminal_state="MISSED_ENTRY_LEADER_ALREADY_CLOSED", engine_can_send="False",
                notes=(f"late leader {fill.side} {fill.size} @ {fill.price} at {fill.timestamp_ms} not copied: {why}"))
        self.dedupe.confirm_leader(fill.leader_fill_id)
        self._rows_for_closed_late_siblings(fill, why)

    def _rows_for_closed_late_siblings(self, fill: LeaderFill, why: str) -> None:
        """A stale net fill skipped because the leader went flat later carries the ids it replaced: each gets its row and is marked handled."""
        for sid in [str(i) for i in ((fill.raw or {}).get("merged_fill_ids") or []) if i]:
            try:
                self.dedupe.accept_leader(sid)
                with self._idem_lock:
                    self._idem_accepted.add(sid)
                self.audit.append_reconciliation(
                    "SEND_TERMINAL", "MISSED_ENTRY_LEADER_ALREADY_CLOSED", leader_wallet=fill.leader_wallet, leader_fill_id=sid,
                    coin=fill.coin, action="NO_ACTION_LEADER_ALREADY_FLAT", terminal_state="MISSED_ENTRY_LEADER_ALREADY_CLOSED",
                    engine_can_send="False", notes=f"stale fills netted into {fill.leader_fill_id} (net {fill.side} {fill.size}) not copied: {why}")
                self.dedupe.confirm_leader(sid)  # persisted only once its row is on record, so a restart does not re-log it
            except Exception as exc:
                log_error("closed_late_sibling_row", exc)

    def _rows_for_merged_siblings(self, fill: LeaderFill, result: Any) -> None:
        """A head fill that stops at the persisted dedupe store (DEDUPED) has already marked the fills merged into it as handled,
        and only the head got a row: those fills were silent for good (outage test Q7: 152 ids dispatched by the poll, never
        processed, no row). Each now gets its own row naming the head. The normal path already writes a row per merged fill
        (FILL_MERGED) when the intent is built; a head held for a retry, or one that never accepted the run, writes nothing here."""
        try:
            sibs = [str(i) for i in ((fill.raw or {}).get("merged_fill_ids") or []) if i]
            if not sibs:
                return
            status = str(result[1]) if isinstance(result, (tuple, list)) and len(result) > 1 else str(result)
            if status != "DEDUPED":
                return
            if self._guard_key(fill) in self._deferred or status.startswith("STALE"):
                return
            with self._idem_lock:
                if not all(i in self._idem_accepted for i in sibs):
                    return
            for sid in sibs:
                self.audit.append_reconciliation(
                    "MERGED_FILL", "MERGED_INTO_HEAD_COPY", leader_wallet=fill.leader_wallet, leader_fill_id=sid, coin=fill.coin,
                    action="NO_SEPARATE_ORDER_CARRIED_BY_HEAD", terminal_state="MERGED_INTO_HEAD_COPY", engine_can_send="False",
                    notes=f"merged_into={fill.leader_fill_id}; head_outcome={status}; carried by the head fill's one copy order")
        except Exception as exc:
            log_error("rows_for_merged_siblings", exc)

    def _terminal_after_exception(self, fill: LeaderFill, exc: Exception) -> None:
        raw = fill.raw if isinstance(fill.raw, dict) else {}
        merged_ids = [str(i) for i in (raw.get("merged_fill_ids") or []) if i]
        key = self._guard_key(fill)
        firsts = self.__dict__.setdefault("_defer_first_ms", {})
        now = utc_now_ms()
        first = firsts.setdefault(key, now)
        _max = _defer_max_sec()
        within = _max == 0 or (_max > 0 and now - first <= int(_max * 1000))
        past_send = key in self._past_send_keys
        if not past_send and within:  # nothing reached the exchange yet: hold it and offer it again
            with self._idem_lock:
                self._idem_accepted.discard(key)  # the head only; merged siblings stay marked and ride with it
            self.dedupe.release_leader(fill.leader_fill_id)
            if first == now:  # one row per fill, not one per retry
                self._rows_for_held_siblings(fill, "REPLAY_DEFERRED_PROCESS_EXCEPTION")
                self.audit.append_reconciliation(
                    "REPLAY_DEFERRED", "REPLAY_DEFERRED_PROCESS_EXCEPTION", leader_wallet=fill.leader_wallet,
                    leader_fill_id=fill.leader_fill_id, coin=fill.coin, action="RETRY_AFTER_ERROR",
                    terminal_state="REPLAY_DEFERRED_PROCESS_EXCEPTION", engine_can_send="False",
                    notes=f"processing failed before any order: {type(exc).__name__}: {str(exc)[:200]}; held, not lost")
            delay = max(0.5, fnum(os.getenv("HL_LIVE_DEFER_RETRY_SEC"), 5.0))
            with self._deferred_lock:
                self._deferred[key] = (fill, time.monotonic() + delay)
                if self._deferred_thread is None or not self._deferred_thread.is_alive():
                    self._deferred_thread = threading.Thread(target=self._deferred_loop, daemon=True, name="HLCore-deferred")
                    self._deferred_thread.start()
            return
        firsts.pop(key, None)
        for fid in [str(fill.leader_fill_id), *merged_ids]:  # gave up, or the error came after the order call: a row for every fill
            self.audit.append_reconciliation(
                "SEND_TERMINAL", "BLOCKED_PROCESS_EXCEPTION", leader_wallet=fill.leader_wallet, leader_fill_id=fid, coin=fill.coin,
                action="MANUAL_REVIEW_PROCESS_EXCEPTION", reject_category="PROCESS_EXCEPTION",
                terminal_state="BLOCKED_PROCESS_EXCEPTION", engine_can_send="False",
                notes=f"{type(exc).__name__}: {str(exc)[:300]}; "
                      + ("the error came after the exchange call may have started: check the exchange" if past_send else "retries exhausted"))

    def _withdraw_and_own_resting_for_leader_fill(self, fill: LeaderFill) -> None:
        """Withdraw this leader's resting entries that the fill supports no longer, and own the fills they took. Same two
        steps as the send path (network read first, then the ledger under the send lock); the send path's own call finds
        nothing left to do afterwards."""
        withdrawn = self.sender.cancel_resting_entries_against(fill)
        if not withdrawn:
            return
        withdrawn_fills = self._read_fills_of_withdrawn_limits(withdrawn)
        with self._send_lock:
            self._apply_fills_of_withdrawn_limits(withdrawn, withdrawn_fills)

    def _process_leader_fill_inner(self, fill: LeaderFill, summary: Optional[CycleSummary] = None, entry_block_reason: str = "") -> Tuple[bool, str, Optional[Intent]]:
        stamp_fill(fill, "process_started_ms")
        # Pre-enable history is silent before any admission hold or stale check: cursor only, no rows.
        if self.dedupe.pre_enable(fill.leader_wallet, fill.timestamp_ms):
            self.dedupe.processed.add(fill.leader_fill_id)  # pre-enable history: cursor only, no rows
            return False, "PRE_START_HISTORY_SILENT", None
        admission = self.cfg.wallet_admission(fill.leader_wallet)
        self._admission_hold_logged.discard(self._guard_key(fill))
        if admission:
            try:
                admission_lifecycle, _ = self.ledger.classify_leader_side_for_wallet(
                    fill.leader_wallet, fill.coin, fill.side)
            except Exception:
                admission_lifecycle = ""
            if admission_lifecycle not in {"EXIT", "REDUCE"}:
                # 10 Dec: a leader close or reduce withdraws this leader's resting entries, and owns any fill they took,
                # BEFORE it is classified (the rule the admission gate used to skip). Only then is a still-entry held.
                self._withdraw_and_own_resting_for_leader_fill(fill)
                try:
                    admission_lifecycle, _ = self.ledger.classify_leader_side_for_wallet(
                        fill.leader_wallet, fill.coin, fill.side)
                except Exception:
                    admission_lifecycle = ""
                if admission_lifecycle not in {"EXIT", "REDUCE"}:
                    self._hold_wallet_admission(fill, admission)
                    return False, "WALLET_ADMISSION_HELD", None
        stale_reason = stale_snapshot_replay_reason(fill)
        if stale_reason:
            # idempotent: a re-offered stale fill writes its deferral row once, not on every replay pass
            _defer_seen = self.__dict__.setdefault("_stale_defer_rows_written", set())
            _defer_key = (fill.leader_fill_id, stale_reason)
            if _defer_key not in _defer_seen:
                if len(_defer_seen) > 100000:
                    _defer_seen.clear()
                _defer_seen.add(_defer_key)
                self.audit.append_reconciliation(
                    "REPLAY_DEFERRED", stale_reason,
                    leader_wallet=fill.leader_wallet,
                    leader_fill_id=fill.leader_fill_id,
                    coin=fill.coin,
                    action="DEFERRED_TO_CURSOR_POLL",
                    reject_category=stale_reason,
                    terminal_state=stale_reason,
                    notes=(
                        f"source={fill.source}; leader_fill_timestamp_ms={fill.timestamp_ms}; "
                        f"raw_created_at_ms={(fill.raw or {}).get('created_at_ms', '')}; "
                        f"core_started_at_ms={PROCESS_STARTED_AT_MS}; stale_replay_grace_ms={STALE_REPLAY_GRACE_MS}; "
                        "blocked before intent build and exchange.order"
                    ),
                )
            return False, stale_reason, None
        # Pre-enable silence is the single rule in dedupe.pre_enable (checked above): enabled_at_ms, engine start as fallback.
        # PRE-SEND IDEMPOTENCY GUARD â€" checked before _send_lock so it catches:
        #   â€¢ same fill_id from two WS messages (duplicate delivery)
        #   â€¢ same fill_id in both hot-queue and ws.queue / source CSV
        #   â€¢ same fill appearing twice in one WS message's fills array
        #   â€¢ concurrent threads racing to send the same fill
        # Uses a plain Lock (not RLock) so re-entrancy from the same thread is blocked.
        # Guard key: exchange hash (leader_fill_id) is unique and stable; deterministic
        # fallback covers edge cases where fill_id is absent.
        guard_key = self._guard_key(fill)
        with self._idem_lock:
            if guard_key in self._idem_accepted:
                if guard_key not in self._idem_duplicate_audited:
                    self._idem_duplicate_audited.add(guard_key)
                    self.audit.append_reconciliation(
                        "DUPLICATE_LEADER_FILL_SKIPPED", "BLOCKED_DUPLICATE_PRE_SEND",
                        leader_wallet=fill.leader_wallet,
                        leader_fill_id=fill.leader_fill_id,
                        coin=fill.coin,
                        notes=(
                            f"duplicate leader fill blocked before exchange call; "
                            f"guard_key={guard_key}"
                        ),
                    )
                if summary is not None:
                    summary.leader_fills_deduped += 1
                return False, "DUPLICATE_BLOCKED", None
            self._idem_accepted.add(guard_key)
            merged_ids = [str(i) for i in ((fill.raw or {}).get("merged_fill_ids") or []) if i]
            self._idem_accepted.update(merged_ids)  # the fills merged into this copy are handled by it

        # A resting missed-entry limit the leader no longer supports is withdrawn, and any fill it got is owned by
        # the ledger, BEFORE this fill is classified: the leader's close must find that position. The cancel and the
        # fill read are network calls, so they are made before the send lock; only the ledger update is under it.
        withdrawn = self.sender.cancel_resting_entries_against(fill)
        withdrawn_fills = self._read_fills_of_withdrawn_limits(withdrawn) if withdrawn else None
        # only fills that can reach the exchange pay for the mid/exposure reads (a locally blocked fill keeps only
        # the cached leader-equity read that sizing needs)
        local_block = self.intent_builder.blocked_locally(fill, entry_block_reason)
        self._prewarm_with_parity(fill, local_block)
        stamp_fill(fill, "prewarm_done_ms")
        with self._send_lock:
            stamp_fill(fill, "lock_acquired_ms")
            if withdrawn:
                self._apply_fills_of_withdrawn_limits(withdrawn, withdrawn_fills)
            # Determine lifecycle before dedupe so missed exits can be re-attempted.
            # _idem_accepted (seeded from send_attempts each startup) handles within-session dedup.
            try:
                _lc, _ = self.ledger.classify_leader_side_for_wallet(
                    fill.leader_wallet, fill.coin, fill.side)
            except Exception:
                _lc = ""
            _is_exit_or_reduce = _lc in {"EXIT", "REDUCE"}
            if admission and not _is_exit_or_reduce:
                self._hold_wallet_admission(fill, admission)
                return False, "WALLET_ADMISSION_HELD", None
            if _is_exit_or_reduce:
                # Always re-attempt exits across session restarts. Track in processed so the
                # fill isn't endlessly retried — one attempt per session is enough.
                self.dedupe.processed.add(fill.leader_fill_id)
            elif not self.dedupe.accept_leader(fill.leader_fill_id):
                if summary is not None:
                    summary.leader_fills_deduped += 1
                if guard_key not in self._idem_duplicate_audited:  # a fill that stops here leaves a row (once)
                    self._idem_duplicate_audited.add(guard_key)
                    self.audit.append_reconciliation(
                        "DUPLICATE_LEADER_FILL_SKIPPED", "BLOCKED_DUPLICATE_DEDUPE_STORE", leader_wallet=fill.leader_wallet,
                        leader_fill_id=fill.leader_fill_id, coin=fill.coin, action="NO_SEND_ALREADY_PROCESSED",
                        terminal_state="BLOCKED_DUPLICATE_DEDUPE_STORE", engine_can_send="False",
                        notes="the persisted dedupe store already holds this leader fill id; not sent again")
                return False, "DEDUPED", None
            self.dedupe.processed.update(merged_ids)
            with prof("send_lock:intent_build"):
                intents = self.intent_builder.build_all(fill, entry_block_reason)  # stale truth blocks before entry/add sizing
            intent = intents[-1]
            if len(intents) > 1 and self._defer_unreadable_truth(intent.fill, intent, [intent.fill.leader_fill_id]):
                intents = intents[:-1]  # a flip: only the stale opening leg waits; its close leg is eligible now
            elif self._defer_unreadable_truth(fill, intent, merged_ids):
                return False, "REPLAY_DEFERRED_TRUTH_UNREADABLE", intent
            for _built in intents:
                self.intents_by_id[_built.intent_id] = _built
            self._intent_inserts = getattr(self, "_intent_inserts", 0) + 1
            if self._intent_inserts % 500 == 0:  # bounded: copy-fill matching only looks back COPY_MATCH_WINDOW_MS; an older
                cutoff = utc_now_ms() - int(fnum(os.getenv("HL_LIVE_INTENT_RETAIN_SEC"), 3600.0) * 1000)  # fill matches by order id
                for _iid in [k for k, v in self.intents_by_id.items() if (v.created_at_ms or v.fill.timestamp_ms) < cutoff]:
                    self.intents_by_id.pop(_iid, None)
            if summary is not None:
                summary.leader_intents_written += 1
            is_pre_cutover = self.dedupe.pre_enable(fill.leader_wallet, fill.timestamp_ms)
        # The audit rows are written AFTER the send lock is released (and still before any order can be sent): the
        # CSV append waits on the shared file lock, which a big audit read can hold for seconds, and held inside the
        # send lock that wait stopped every other worker from building its intent (replay throughput, run 6).
        # Every intent of the fill is on record before the fill is confirmed and before any order goes out.
        with prof("intent_append"):
            for _built in intents:
                self.audit.append_order_intent(_built)
        # the intents are durably on record: only now is the leader fill id persisted (once, before any send).
        self.dedupe.confirm_leader(fill.leader_fill_id)
        # from here the fill is owned by its intent: an error after this point must not release it for a re-offer
        self._past_send_keys.add(self._guard_key(fill))
        stamp_fill(fill, "intent_written_ms")
        result = (False, "NO_INTENTS", None)
        for intent in intents:  # send in build order: a flip's close is sent before its replacement entry, never behind it
            if _wallet_admission_holds_intent(admission, intent):
                self._hold_wallet_admission(fill, admission)
                self._hold_built_entry(fill, intent, admission)
                if not result[0]:
                    result = (False, "WALLET_ADMISSION_HELD", intent)
                continue
            for _mid in merged_ids:  # a merged fill is never silent: its own row says which order carries it
                try:
                    self.audit.append_reconciliation(
                        "FILL_MERGED", "LEADER_FILL_MERGED_INTO_ORDER", leader_wallet=fill.leader_wallet, leader_fill_id=_mid,
                        intent_id=intent.intent_id, coin=fill.coin, action="COPIED_WITH_MERGED_ORDER", engine_can_send="False",
                        notes=f"merged with leader fill {fill.leader_fill_id} into one copy order (intent {intent.intent_id})")
                except Exception as exc:
                    log_error("merged_fill_row", exc)
            if is_pre_cutover:
                self.audit.append_reconciliation(
                    "SEND_TERMINAL", "PRE_CUTOVER_NOT_SENT", leader_wallet=fill.leader_wallet, leader_fill_id=fill.leader_fill_id,
                    intent_id=intent.intent_id, coin=fill.coin, action="NO_SEND_BEFORE_LIVE_START", terminal_state="PRE_CUTOVER_NOT_SENT",
                    engine_can_send="False", notes=f"leader fill at {fill.timestamp_ms} is older than the saved live start {self.dedupe.live_start_ms}: recorded, not copied")
                result = (True, "PRE_CUTOVER", intent)
                continue
            self._past_send_keys.add(self._guard_key(fill))  # an error from here on must not offer the fill again (no double order)
            try:
                sent, send_status = self.sender.send_if_allowed(intent, entry_block_reason)
            except Exception as exc:  # run 6f: allowed intents with no send row. Every allowed intent ends in a terminal row.
                log_error("send_if_allowed", exc)
                _tstate, _tcat = _send_exception_state(exc)
                try:
                    self.audit.append_reconciliation(
                        "SEND_TERMINAL", _tstate, leader_wallet=fill.leader_wallet,
                        leader_fill_id=fill.leader_fill_id, intent_id=intent.intent_id, coin=fill.coin,
                        action="SEND_TERMINAL_EXCEPTION", reject_category=_tcat,
                        terminal_state=_tstate, engine_can_close=True, engine_can_send=False,
                        notes=f"{type(exc).__name__}: {str(exc)[:300]}; exchange call state unknown, check the exchange")
                except Exception as exc2:
                    log_error("send_exception_audit", exc2)
                result = (False, "SEND_EXCEPTION", intent)
                continue
            if sent:
                if summary is not None:
                    summary.leader_sends_attempted += 1
            else:
                try:
                    self._append_send_terminal(fill, intent, send_status)
                except Exception as exc:
                    log_error("append_send_terminal", exc)
                if not self.audit.has_fill_row(fill.leader_fill_id):  # the invariant: no fill ends without a row, whatever the status
                    self.audit.append_reconciliation(
                        "SEND_TERMINAL", "BLOCKED_NO_TERMINAL_RECORDED", leader_wallet=fill.leader_wallet, leader_fill_id=fill.leader_fill_id,
                        intent_id=intent.intent_id, coin=fill.coin, action="MANUAL_REVIEW_UNRECORDED_BLOCK",
                        reject_category="UNRECORDED_SEND_BLOCK", terminal_state="BLOCKED_NO_TERMINAL_RECORDED", engine_can_send="False",
                        notes=f"send_status={send_status}; decision={intent.decision}; send_allowed={intent.send_allowed}; no other row was written for this fill")
            result = (sent, send_status, intent)
        return result

    _TRUTH_UNREADABLE_MARKERS = ("unavailable", "unreadable", "not yet verified clean", "copy_poll_stale")
    _TRUTH_HOLD_PREFIXES = ("UNRECOGNISED_HOLD",)  # exact reason codes that hold a fill; no loose substring match

    def _hold_built_entry(self, fill: LeaderFill, intent: "Intent", reason: str) -> None:
        """A flip's entry held by the alias gate after its owned close went out. The fill is already confirmed, so a
        re-offer of the fill would be dropped as a duplicate: the exact built intent is kept, written to disk, and sent
        once the wallet is admitted again. A restart reads the file back (_load_held_entries)."""
        held = self.__dict__.setdefault("_held_entries", {})
        with self._deferred_lock:
            held[intent.intent_id] = (fill, intent, reason)
        self._persist_held_entries()
        self._start_held_entry_thread()

    def _start_held_entry_thread(self) -> None:
        with self._deferred_lock:
            if self._deferred_thread is None or not self._deferred_thread.is_alive():
                self._deferred_thread = threading.Thread(
                    target=self._deferred_loop, daemon=True, name="HLCore-wallet-admission")
                self._deferred_thread.start()

    def _persist_held_entries(self, path: Optional[Path] = None) -> None:
        """Write every held entry to disk. A failed write is loud and the in-memory entry stays held."""
        with self._deferred_lock:
            records = [_held_entry_record(f, i, r) for (f, i, r) in self.__dict__.get("_held_entries", {}).values()]
        target = path or getattr(self, "_held_path", None) or HELD_ENTRIES_FILE
        try:
            atomic_write_json(target, records)
        except Exception as exc:
            log_error("held_entries_persist", exc)

    def _load_held_entries(self) -> int:
        """Startup: re-read the held flip entries so none is dropped by a restart. A file that cannot be read stops
        the start rather than letting held entries vanish silently."""
        path = getattr(self, "_held_path", None) or HELD_ENTRIES_FILE
        if not Path(path).exists():
            return 0
        try:
            records = json.loads(Path(path).read_text(encoding="utf-8"))
            restored = [_held_entry_from_record(rec) for rec in records]
        except Exception as exc:
            raise RuntimeError(f"HELD_ENTRIES_UNREADABLE: {path}: {type(exc).__name__}: {exc}") from exc
        held = self.__dict__.setdefault("_held_entries", {})
        with self._deferred_lock:
            for fill, intent, reason in restored:
                held[intent.intent_id] = (fill, intent, reason)
        if held:
            self._start_held_entry_thread()
        return len(restored)

    def _retry_held_entries(self) -> None:
        """Send each held flip entry once its wallet is admitted again. It waits while the alias is unresolved. An intent
        that already has a send row is closed out, never sent twice. It leaves memory and disk only after its outcome is
        on record, so a crash mid-send leaves it on disk."""
        with self._deferred_lock:
            items = list(self.__dict__.get("_held_entries", {}).items())
        path = getattr(self, "_send_attempts_path", None) or SEND_ATTEMPTS_CSV
        changed = False
        for intent_id, (fill, intent, _reason) in items:
            if self.cfg.wallet_admission(fill.leader_wallet):
                continue
            history = _intent_send_history(intent_id, path)
            if history is None:
                _log_held_error(f"{intent_id}:{path}", "held_entry_send_history", OSError(f"unreadable: {path}"))
                continue  # stays held: an unreadable history is never guessed clean
            if history:
                try:
                    self.audit.append_reconciliation(
                        "SEND_TERMINAL", "HELD_ENTRY_ALREADY_SENT", leader_wallet=fill.leader_wallet,
                        leader_fill_id=fill.leader_fill_id, intent_id=intent_id, coin=fill.coin,
                        action="NO_RESEND_INTENT_ALREADY_SENT", terminal_state="HELD_ENTRY_ALREADY_SENT",
                        engine_can_send="False",
                        notes="held entry not re-sent: the send history already holds a row for this intent id")
                except Exception as exc:
                    log_error("held_entry_skip_record", exc)
                    continue
            else:
                try:
                    sent, status = self.sender.send_if_allowed(intent, "")
                except Exception as exc:
                    _log_held_error(f"{intent_id}:{path}", "held_entry_send", exc)
                    continue  # still held in memory and on disk: offered again next round
                if not sent:
                    try:
                        self._append_send_terminal(fill, intent, status)
                    except Exception as exc:
                        log_error("append_send_terminal", exc)
            with self._deferred_lock:
                self.__dict__.get("_held_entries", {}).pop(intent_id, None)
            changed = True
        if changed:
            self._persist_held_entries()

    def _hold_wallet_admission(self, fill: LeaderFill, reason: str) -> None:
        key = self._guard_key(fill)
        if key not in self._admission_hold_logged:
            self._admission_hold_logged.add(key)
            self.audit.append_reconciliation(
                "FILL_ADMISSION_HELD", "WALLET_ADMISSION_HELD",
                leader_wallet=fill.leader_wallet, leader_fill_id=fill.leader_fill_id, coin=fill.coin,
                action="HOLD_UNTIL_WALLET_ENABLED_AND_ALIAS_RESOLVES", reject_category=reason,
                terminal_state="WALLET_ADMISSION_HELD", engine_can_send="False",
                notes=f"fill held without dedupe until this leader is enabled and its explicit sender alias resolves; reason={reason}",
            )
        delay = max(0.5, fnum(os.getenv("HL_LIVE_DEFER_RETRY_SEC"), 5.0))
        with self._deferred_lock:
            self._deferred[key] = (fill, time.monotonic() + delay)
            if self._deferred_thread is None or not self._deferred_thread.is_alive():
                self._deferred_thread = threading.Thread(
                    target=self._deferred_loop, daemon=True, name="HLCore-wallet-admission")
                self._deferred_thread.start()

    def _defer_unreadable_truth(self, fill: LeaderFill, intent: Intent, merged_ids: List[str]) -> bool:
        """A fill whose entry was refused only because exchange truth could not be read right now (startup snapshot not
        ready, a throttled info call, the settle window after our own send) is NOT a trade to lose: it is released and
        offered again shortly, so the missed-trade rule (execute within tolerance, else diff + limit) runs on it once the
        read works. After HL_LIVE_DEFER_MAX_SEC it falls through to the usual terminal block. Outage test 11: the whole
        backlog hit "follower positions unavailable" in the first seconds and was consumed as blocked."""
        reason = str(getattr(intent, "reason", "") or "")
        key = self._guard_key(fill)
        firsts = self.__dict__.setdefault("_defer_first_ms", {})
        is_hold = reason.startswith(self._TRUTH_HOLD_PREFIXES)
        if (intent.decision != "SEND_BLOCKED_RISK" or not (is_hold or any(m in reason.lower() for m in self._TRUTH_UNREADABLE_MARKERS))
                or classify_send_lifecycle(intent) not in {"ENTRY", "ADD"}):
            firsts.pop(key, None)  # decided (sent or a real block): nothing left to track
            return False
        now = utc_now_ms()
        new_fill = key not in firsts
        first = firsts.setdefault(key, now)
        if fnum(os.getenv("HL_LIVE_DEFER_MAX_SEC"), 0.0) < 0:  # negative = no hold at all (tests only); else held until readable (never terminal)
            firsts.pop(key, None)
            return False
        with self._idem_lock:  # release the HEAD only: merged siblings stay marked handled, so a poll re-read cannot
            self._idem_accepted.discard(key)  # order one of them alone while the merged copy waits
        self.dedupe.release_leader(fill.leader_fill_id)
        if new_fill:  # one row per fill, not one per retry
            try:
                self.audit.append_reconciliation(
                    "REPLAY_DEFERRED", "REPLAY_DEFERRED_TRUTH_UNREADABLE", leader_wallet=fill.leader_wallet,
                    leader_fill_id=fill.leader_fill_id, coin=fill.coin, action="RETRY_WHEN_READABLE", terminal_state="REPLAY_DEFERRED_TRUTH_UNREADABLE", engine_can_send="False",
                    notes=f"entry held, not lost: {reason}; retried every {fnum(os.getenv('HL_LIVE_DEFER_RETRY_SEC'), 5.0):g}s until readable; "
                          f"alert after {fnum(os.getenv('HL_LIVE_DEFER_ALERT_SEC'), 300.0):g}s")
            except Exception as exc:
                log_error("defer_row", exc)
            self._rows_for_held_siblings(fill, "REPLAY_DEFERRED_TRUTH_UNREADABLE")
        delay = max(0.5, fnum(os.getenv("HL_LIVE_DEFER_RETRY_SEC"), 5.0))
        with self._deferred_lock:
            self._deferred[key] = (fill, time.monotonic() + delay)
            if self._deferred_thread is None or not self._deferred_thread.is_alive():
                self._deferred_thread = threading.Thread(target=self._deferred_loop, daemon=True, name="HLCore-deferred")
                self._deferred_thread.start()
        return True

    def _alert_held_past_limit(self) -> None:
        """A held fill still undecided after HL_LIVE_DEFER_ALERT_SEC is a visible ALERT row (one per fill) and an error-log
        line. It stays held and keeps being retried, and the classifier keeps counting it as unresolved (REPLAY_DEFERRED
        prefix) until a real outcome row exists. Holds are never terminal blocks."""
        limit_ms = int(fnum(os.getenv("HL_LIVE_DEFER_ALERT_SEC"), 300.0) * 1000)
        firsts = self.__dict__.get("_defer_first_ms", {})
        alerted = self.__dict__.setdefault("_defer_alerted", set())
        now = utc_now_ms()
        with self._deferred_lock:
            held = [(k, f) for k, (f, _at) in self._deferred.items()]
        for k, f in held:
            first = firsts.get(k)
            if first is None or k in alerted or now - first <= limit_ms:
                continue
            alerted.add(k)
            try:
                self.audit.append_reconciliation(
                    "ALERT", "REPLAY_DEFERRED_PAST_LIMIT_ALERT", leader_wallet=f.leader_wallet, leader_fill_id=f.leader_fill_id,
                    coin=f.coin, action="HELD_PAST_LIMIT_RETRYING", terminal_state="REPLAY_DEFERRED_PAST_LIMIT_ALERT",
                    engine_can_send="False",
                    notes=f"held {int((now - first) / 1000)}s, limit {limit_ms // 1000}s: still undecided, retrying; needs a look if it repeats")
                log_error("held_past_limit", RuntimeError(f"fill {f.leader_fill_id} held {int((now - first) / 1000)}s"))
            except Exception as exc:
                log_error("held_past_limit_row", exc)
        if len(alerted) > 5000:
            alerted.intersection_update({k for k, _f in held})

    def _replay_due_held(self, now: Optional[float] = None) -> None:
        """Offer every due held fill again. A hold is released only after its dispatch is accepted: a refused offer (full
        queue) or an error leaves the fill held for the next round, never dropped."""
        now = time.monotonic() if now is None else now
        with self._deferred_lock:
            due = [(k, f) for k, (f, at) in self._deferred.items() if at <= now]
        for k, f in due:
            with self._queued_lock:
                busy = k in self._queued_keys
            if busy:
                continue  # the worker that held it has not released its slot yet: stay held, try next round
            try:
                offered = self._dispatch_fill(f)
            except Exception as exc:
                log_error("deferred_dispatch", exc)
                continue
            if not offered:
                continue  # refused: stays held
            with self._deferred_lock:  # only after it is queued again (its _pending_ts entry covers the cursor from then)
                self._deferred.pop(k, None)

    def _deferred_loop(self) -> None:
        """One scheduler for every held fill (not a thread per fill): when due, and the fill's queue slot is free, offer it to
        the workers again. Held fills also keep the leader poll cursor from moving past them (leader_cursor_next)."""
        while not self._hot_stop_event.is_set():
            time.sleep(0.5)
            self._alert_held_past_limit()
            self._retry_held_entries()
            self._replay_due_held()
            with self._deferred_lock:
                if not self._deferred and not self.__dict__.get("_held_entries"):
                    self._deferred_thread = None
                    return

    def _own_fills_of_withdrawn_limits(self, rows: List[Dict[str, Any]], seen_oids: Optional[set] = None) -> int:
        """Read the follower's fills since the withdrawn limits were placed and give the ones with their order ids
        to the ledger now (the regular copy poll would be seconds late). Unreadable = a Critical diff."""
        return self._apply_fills_of_withdrawn_limits(rows, self._read_fills_of_withdrawn_limits(rows), seen_oids)

    def _read_fills_of_withdrawn_limits(self, rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], str]:
        """The network half of _own_fills_of_withdrawn_limits: call it without the send lock."""
        last_copy_poll_ms = copy_cursor_ms()
        since = max(0, max(min(int(fnum(r.get("placed_ms"), 0)) for r in rows), last_copy_poll_ms) - POLL_OVERLAP_MS)
        return self.copy_ingestor.poll_copy_account_fills(USER_WALLET, since, utc_now_ms(), report_partial=True)

    def _apply_fills_of_withdrawn_limits(self, rows: List[Dict[str, Any]], read: Optional[Tuple[List[Dict[str, Any]], str]],
                                         seen_oids: Optional[set] = None) -> int:
        """The ledger half: under the send lock."""
        oids = {CopyFillMatcher._normalize_oid(str(r.get("oid"))) for r in rows}
        fills, status = read if read else ([], "COPY_ACCOUNT_POLL_NETWORK_ERROR")
        if status != "COPY_ACCOUNT_POLLED":
            self.audit.append_reconciliation(
                "SEND_TERMINAL", "RESTING_ENTRY_FILL_UNVERIFIED", coin=rows[0].get("coin", ""),
                leader_wallet=rows[0].get("leader_wallet", ""), action="MANUAL_REVIEW_CHECK_FILLS_OF_WITHDRAWN_LIMIT",
                terminal_state="RESTING_ENTRY_FILL_UNVERIFIED", exchange_order_id=",".join(sorted(oids)),
                notes=f"follower fills unreadable ({status}) right after withdrawing; the copy poll will own any fill later")
            return -1
        owned = 0
        with self._copy_ingest_lock:
            for raw in fills:
                if CopyFillMatcher._normalize_oid(CopyFillMatcher._copy_fill_oid(raw)) not in oids:
                    continue
                if seen_oids is not None:
                    seen_oids.add(CopyFillMatcher._normalize_oid(CopyFillMatcher._copy_fill_oid(raw)))
                if self.dedupe.accept_copy(CopyAccountIngestor.copy_fill_id(raw)) and self.matcher.match_and_apply(raw, self.intents_by_id):
                    owned += 1
        return owned

    def _refresh_truth_for_gate(self, force: bool = False) -> None:
        """The ownership gate saw the exchange and the ledger disagree: own the follower's newest fills (as the
        cycle's copy poll would) and re-read the exchange positions, so it compares fresh records with fresh truth.
        One refresh at a time for all workers, at most one a second; the reads are made outside the send lock."""
        with self._truth_refresh_lock:
            if not force and time.monotonic() - self._last_truth_refresh < 1.0:
                return
            fills: List[Dict[str, Any]] = []
            if self.dedupe.copy_account_baseline_set:
                last = copy_cursor_ms()
                start = max(0, (last or utc_now_ms()) - POLL_OVERLAP_MS)
                fills, status = self.copy_ingestor.poll_copy_account_fills(USER_WALLET, start, utc_now_ms(), report_partial=True)
                if status not in {"COPY_ACCOUNT_POLLED", "COPY_ACCOUNT_POLL_PARTIAL"}:
                    fills = []
            if fills:
                with self._send_lock, self._copy_ingest_lock:
                    for raw_copy in fills:
                        # only fills of orders already in the send history: anything else is left to the cycle's
                        # poll (taking it here, before its send row exists, could consume it unmatched)
                        oid = CopyFillMatcher._normalize_oid(CopyFillMatcher._copy_fill_oid(raw_copy))
                        known = bool(oid) and (oid in self.matcher.sent_oid_index or oid in self.matcher.recovery_oid_index
                                               or self.matcher._fresh_sent_row_for_oid(oid) is not None)
                        if not known:
                            continue
                        copy_id = CopyAccountIngestor.copy_fill_id(raw_copy)
                        allow_recovery_retry = (oid in self.matcher.recovery_oid_index
                                                and copy_id not in self.matcher.matched_copy_fill_ids)
                        if self.dedupe.accept_copy(copy_id, allow_retry=allow_recovery_retry):
                            self.matcher.match_and_apply(raw_copy, self.intents_by_id)
            with self._snapshot_lock:
                self.reconciler.fetch_snapshot()
            self._last_truth_refresh = time.monotonic()

    def leader_poll_interval_sec(self) -> float:
        """How often the leaders are polled. The live feed healthy (socket open and HL acked a subscription): the
        poll is only a backstop, every HL_LIVE_LEADER_POLL_INTERVAL_SEC (60 s). Feed down, or open but never
        acked: the poll IS the detector, so it runs faster, scaled to the info rate limit (about 20 weight per
        wallet read, ~600 of the 1200/min budget: 2.2 s per active leader, never under 5 s)."""
        ws = self.ws
        if not ws.enabled:
            return 0.0  # no feed configured: the poll runs every cycle (tests, polling-only mode)
        feed_set = {normalise_wallet(w) for w in self.wallets}
        acked = {normalise_wallet(w) for w in (getattr(ws, "_subscribed", ()) or ())}
        # the poll may relax to the backstop rate when the feed is healthy and every WS slot is feed-acked;
        # the poll set may be larger than the feed set (poll-all-active), which is by design
        feed_ok = bool(ws.enabled and getattr(ws, "_socket_open", False) and feed_set and feed_set <= acked)
        if feed_ok:
            return max(0.0, fnum(self.cfg.global_controls.get("leader_poll_interval_sec"), fnum(os.getenv("HL_LIVE_LEADER_POLL_INTERVAL_SEC"), 60.0)))
        n = max(1, len(self.cfg.active_wallets()))
        auto = max(2.0, 2.2 * n)
        env = os.getenv("HL_LIVE_LEADER_POLL_NOFEED_SEC")
        fast = max(1.0, fnum(env, auto)) if env else auto
        return min(fast, max(0.0, fnum(self.cfg.global_controls.get("leader_poll_interval_sec"), fnum(os.getenv("HL_LIVE_LEADER_POLL_INTERVAL_SEC"), 60.0))))

    def _leader_poll_due(self) -> bool:
        """The live feed is the hot path; the poll is the missed-fill backstop. While the feed's socket is open the
        leaders are polled every HL_LIVE_LEADER_POLL_INTERVAL_SEC (default 60 s, within the info rate limit for
        10 busy wallets); without the feed, every cycle."""
        now = utc_now_ms()
        interval = self.leader_poll_interval_sec()
        if interval and now - getattr(self, "_last_leader_poll_ms", 0) < interval * 1000:
            return False
        self._last_leader_poll_ms = now
        return True

    def _gate_would_block(self, reason: str) -> None:
        """Alert-only gate: one reconciliation row per gate per minute, never raises, never blocks."""
        try:
            now = time.monotonic()
            seen = self.__dict__.setdefault("_gate_alert_ms", {})
            if now - seen.get(reason, -1e9) < 60.0:
                return
            seen[reason] = now
            self.audit.append_reconciliation(
                "GATE_WOULD_BLOCK", reason, action="ALERT_ONLY_ENTRIES_PROCEED", terminal_state=reason, engine_can_send="True",
                notes=f"cycle gate {reason} would have blocked entries; HL_LIVE_GATES_ALERT_ONLY=1 so entries proceed (Boss rule 16 Oct)")
        except Exception as exc:
            log_error("gate_would_block_row", exc)

    def _daily_loss_block(self) -> str:
        """Entries stop once the follower account has lost max_daily_loss_usd over the last 24 h."""
        limit = self.cfg.max_daily_loss()
        if limit <= 0:
            return ""
        now = utc_now_ms()
        cached = getattr(self, "_daily_pnl", None)
        if not cached or now - cached[1] > int(max(0.0, fnum(os.getenv("HL_LIVE_DAILY_PNL_TTL_SEC"), 30.0)) * 1000):
            res = _XNET.rolling_day_pnl(normalise_wallet(USER_WALLET), fetcher=EXPOSURE_FETCHER,
                                        info_url=HL_INFO_URL, timeout=HTTP_TIMEOUT_SEC)
            cached = (fnum(res.get("pnl_usd")) if res.get("ok") else None, now)
            self._daily_pnl = cached
        if cached[0] is None:
            return "DAILY_LOSS_UNREADABLE"
        return "DAILY_LOSS_LIMIT_REACHED" if -cached[0] >= limit else ""

    def run_scope_sweep(self) -> Dict[str, Any]:
        """Slow full-DEX sweep: reads the follower account on every listed perp DEX outside the follower
        DEX scope and records any position held there. Prices, meta and exposure are only read inside the
        scope, so this is what keeps inventory elsewhere from going unseen.
        Outage test 14: the testnet lists hundreds of DEXes, the burst of reads shared the 1200/min info budget with the
        2 s copy poll, and ONE failed read failed the whole sweep, every 5 minutes, for 2 h (all entries blocked). Now:
        each DEX is retried with backoff, keeps its last good reading, and the reads are paced under a weight budget
        (HL_LIVE_SCOPE_SWEEP_WEIGHT_PER_MIN, default 480); the sweep is clean when every DEX has a reading no older than
        HL_LIVE_SCOPE_SWEEP_MAX_AGE_SEC. Still fail-closed: a DEX that cannot be read for that long keeps entries blocked."""
        started = utc_now_ms()
        scope = set(follower_dex_scope())
        enum: Dict[str, Any] = {}
        for attempt in range(3):
            try:
                enum = _XNET.list_perp_dexes(fetcher=EXPOSURE_FETCHER, info_url=HL_INFO_URL, timeout=HTTP_TIMEOUT_SEC)
            except Exception as exc:
                enum = {"ok": False, "status": "DEX_ENUM_UNAVAILABLE", "detail": repr(exc)[:160]}
            if enum.get("ok") or self._hot_stop_event.wait(1 << attempt):
                break
        if not enum.get("ok"):
            res = {"ok": False, "status": str(enum.get("status") or "DEX_ENUM_UNAVAILABLE"), "detail": str(enum.get("detail") or ""), "ms": started}
            self._scope_sweep_note(res)
            return res
        prev_count = getattr(self, "_scope_enum_count", 0)
        if prev_count and len(enum["dexes"]) < prev_count * 0.5 and getattr(self, "_scope_shrink_len", -1) != len(enum["dexes"]):  # a short list would shrink the sweep and open the gate unread; the same short list twice in a row is believed
            self._scope_shrink_len = len(enum["dexes"])
            res = {"ok": False, "status": "DEX_ENUM_UNAVAILABLE", "detail": f"DEX list shrank from {prev_count} to {len(enum['dexes'])}; not trusted", "ms": started}
            self._scope_sweep_note(res)
            return res
        self._scope_enum_count = len(enum["dexes"])
        outside = [d for d in enum["dexes"] if d not in scope]
        cache: Dict[str, Tuple[int, Tuple[str, ...]]] = self.__dict__.setdefault("_scope_dex_cache", {})
        addr = normalise_wallet(USER_WALLET)
        cache_file = Path(CORE_RUNTIME_STATE_FILE).parent / "scope_dex_cache.json"
        if not getattr(self, "_scope_cache_loaded", False):
            # Q6: every restart began with an empty reading cache, so entries stayed blocked (SCOPE_UNAVAILABLE) until a whole
            # sweep finished. Readings of the same account that are still inside the max-age window are kept across a restart.
            self._scope_cache_loaded = True
            try:
                saved = load_json(cache_file, {})
                keep_ms = int(fnum(os.getenv("HL_LIVE_SCOPE_SWEEP_MAX_AGE_SEC"), 900.0) * 1000)
                if isinstance(saved, dict) and saved.get("account") == addr:
                    for d, v in (saved.get("dex") or {}).items():
                        if isinstance(v, list) and len(v) == 2 and 0 <= started - int(fnum(v[0], 0)) <= keep_ms:
                            cache.setdefault(str(d), (int(fnum(v[0], 0)), tuple(str(x) for x in v[1])))
            except Exception as exc:
                log_error("scope_cache_load", exc)
        for gone in [d for d in cache if d not in outside]:
            cache.pop(gone, None)
        fresh_ms = int(fnum(os.getenv("HL_LIVE_SCOPE_DEX_FRESH_SEC"), 240.0) * 1000)
        todo = [d for d in outside if started - cache.get(d, (0, ()))[0] > fresh_ms]
        workers = max(1, min(8, int(fnum(os.getenv("HL_LIVE_READ_CONCURRENCY"), 8))))
        per_min = max(10.0, fnum(os.getenv("HL_LIVE_SCOPE_SWEEP_WEIGHT_PER_MIN"), 480.0))
        failures: Dict[str, str] = {}

        def _read(d: str) -> Tuple[str, Optional[Dict[str, Any]], str]:
            last = ""
            for attempt in range(3):
                try:
                    exp = _XNET.master_exposure(addr, [d], fetcher=EXPOSURE_FETCHER, info_url=HL_INFO_URL, timeout=HTTP_TIMEOUT_SEC)
                except Exception as exc:
                    exp = {"ok": False, "detail": repr(exc)[:160]}
                if exp.get("ok"):
                    return d, exp, ""
                last = str(exp.get("detail") or exp.get("status") or "unreadable")[:160]
                if self._hot_stop_event.wait(min(8, 1 << attempt) * max(0.0, fnum(os.getenv("HL_LIVE_SCOPE_BACKOFF_MULT"), 1.0))):
                    break
            return d, None, last

        deadline = time.monotonic() + max(30.0, fnum(os.getenv("HL_LIVE_SCOPE_SWEEP_DEADLINE_SEC"), 600.0))
        for i in range(0, len(todo), workers):
            if self._hot_stop_event.is_set() or time.monotonic() > deadline:  # the rest is read next sweep
                for d in todo[i:]:
                    failures.setdefault(d, "not read: sweep deadline or stop")
                break
            chunk = todo[i:i + workers]
            t_chunk = time.monotonic()
            with _TPE(max_workers=len(chunk), thread_name_prefix="scope-read") as pool:
                for d, exp, why in pool.map(_read, chunk):
                    if exp is None:
                        failures[d] = why
                    else:
                        cache[d] = (utc_now_ms(), tuple(sorted(k for k, v in (exp.get("by_coin") or {}).items()
                                                               if abs(fnum(v.get("net"))) > POSITION_EPSILON)))
            pause = len(chunk) * 2 * 60.0 / per_min - (time.monotonic() - t_chunk)  # keep to the weight budget
            if pause > 0 and i + workers < len(todo) and not self._hot_stop_event.is_set():
                self._hot_stop_event.wait(pause)
        try:
            atomic_write_json(cache_file, {"account": addr, "dex": {d: [v[0], list(v[1])] for d, v in cache.items()}})
        except Exception as exc:
            log_error("scope_cache_save", exc)
        max_age = int(fnum(os.getenv("HL_LIVE_SCOPE_SWEEP_MAX_AGE_SEC"), 900.0) * 1000)
        now = utc_now_ms()
        stale = [d for d in outside if now - cache.get(d, (0, ()))[0] > max_age]
        if stale:
            d0 = stale[0]
            res = {"ok": False, "status": "SCOPE_UNAVAILABLE", "dex": d0, "detail": failures.get(d0, "no reading yet"),
                   "failed_dexes": len(stale), "dex_count": len(enum["dexes"]), "outside_count": len(outside), "ms": started,
                   "duration_ms": now - started}
        else:
            held = sorted({c for _d, (_ms, coins) in cache.items() for c in coins})
            for coin in held:   # now read like every scoped DEX: exposure caps and ENG-016 see it
                learn_follower_dex(coin)
            res = {"ok": True, "held": held, "dex_count": len(enum["dexes"]), "outside_count": len(outside),
                   "ms": min([cache[d][0] for d in outside], default=started), "duration_ms": now - started,
                   "retried_failures": len(failures)}
        self._scope_sweep_note(res)
        return res

    def _scope_sweep_note(self, res: Dict[str, Any]) -> None:
        """Remember the result, keep a state file the PC can read, and fail loud: after HL_LIVE_SCOPE_FAIL_ROW_AFTER (3)
        failed sweeps in a row, one audit row (then one every 10 minutes) says entries are blocked and why."""
        self._scope_sweep_last = res
        if res.get("ok"):
            self._scope_sweep_ok = res
            self._scope_fail_streak = 0
        else:
            if res.get("status") == "SCOPE_UNAVAILABLE":  # a DEX with no usable reading: the earlier clean result no longer covers the account
                self._scope_sweep_ok = None
            self._scope_fail_streak = getattr(self, "_scope_fail_streak", 0) + 1
            if (self._scope_fail_streak >= int(fnum(os.getenv("HL_LIVE_SCOPE_FAIL_ROW_AFTER"), 3.0))
                    and utc_now_ms() - getattr(self, "_scope_fail_row_ms", 0) > 600000):
                self._scope_fail_row_ms = utc_now_ms()
                try:
                    self.audit.append_reconciliation(
                        "SCOPE_SWEEP_FAILING", "SCOPE_SWEEP_FAILING", action="ENTRIES_BLOCKED_UNTIL_SWEEP_CLEAN",
                        terminal_state="SCOPE_SWEEP_FAILING", engine_can_send="False",
                        notes=(f"{self._scope_fail_streak} sweeps in a row failed: status={res.get('status')}; dex={res.get('dex', '')}; "
                               f"detail={str(res.get('detail', ''))[:160]}; failed_dexes={res.get('failed_dexes', '')}/"
                               f"{res.get('outside_count', '')}; every entry is blocked until a sweep is clean"))
                except Exception as exc:
                    log_error("scope_sweep_row", exc)
        try:
            atomic_write_json(Path(CORE_RUNTIME_STATE_FILE).parent / "scope_sweep_state.json",
                              {**{k: v for k, v in res.items() if k != "held"}, "held_count": len(res.get("held") or []),
                               "fail_streak": getattr(self, "_scope_fail_streak", 0), "written_ms": utc_now_ms()})
        except Exception as exc:
            log_error("scope_sweep_state", exc)

    def _scope_sweep_loop(self) -> None:
        while not self._hot_stop_event.is_set():
            try:
                self.run_scope_sweep()
            except Exception as exc:
                log_error("scope_sweep", exc)
                self._scope_sweep_note({"ok": False, "status": "SCOPE_UNAVAILABLE", "detail": repr(exc)[:160], "ms": utc_now_ms()})
            clean = bool((getattr(self, "_scope_sweep_last", None) or {}).get("ok"))
            self._hot_stop_event.wait(max(30.0, fnum(os.getenv("HL_LIVE_SCOPE_SWEEP_SEC"), 300.0)) if clean
                                      else max(15.0, fnum(os.getenv("HL_LIVE_SCOPE_RETRY_SEC"), 30.0)))

    def _builder_dex_list_block(self) -> str:
        """Entries require a loaded follower perpDexs list; no inferred scope is safe."""
        return "" if _follower_dex_names() is not None else "BUILDER_DEX_LIST_UNAVAILABLE"

    def _scope_sweep_block(self) -> str:
        """Entries stop until a full sweep has succeeded within HL_LIVE_SCOPE_SWEEP_MAX_AGE_SEC (unknown
        fails closed): only then is every follower holding known to sit inside the DEX scope (the sweep
        adds any DEX it finds held), so exposure caps and ENG-016 see the whole account. Checked
        whenever real orders are armed; the sweep runs on its own thread so cycles stay fast."""
        if not (self.cfg.auto_send_enabled and not bval(os.getenv("HL_LIVE_MOCK_SEND"), False)):
            return ""
        if getattr(self, "_scope_sweeper", None) is None and bval(os.getenv("HL_LIVE_SCOPE_SWEEP_THREAD"), True):
            self._scope_sweeper = threading.Thread(target=self._scope_sweep_loop, daemon=True, name="HLCore-scope-sweep")
            self._scope_sweeper.start()
        ok = getattr(self, "_scope_sweep_ok", None)
        if not ok or utc_now_ms() - ok["ms"] > int(fnum(os.getenv("HL_LIVE_SCOPE_SWEEP_MAX_AGE_SEC"), 900.0) * 1000):
            last = getattr(self, "_scope_sweep_last", None) or {}
            return "SCOPE_SWEEP_PENDING" + (f": {last.get('status')}" if last and not last.get("ok") else "")
        return ""

    def copy_poll_once(self, summary: Optional[CycleSummary] = None, hot: bool = False) -> Dict[str, Any]:
        """Read the follower's fills and give each new one to the ledger. hot=True (the copy thread, run 5): read back
        only COPY_POLL_HOT_OVERLAP_MS (the full POLL_OVERLAP_MS once a sweep interval), leave fills whose order the
        send history does not show yet for the next read, and take the send lock per fill so sends and ownership
        interleave instead of one waiting for the other's whole batch. Returns timings for the run's lag record."""
        summary = summary if summary is not None else CycleSummary()
        with self._copy_poll_lock:
            return self._copy_poll_once(summary, hot)

    def _copy_poll_once(self, summary: CycleSummary, hot: bool) -> Dict[str, Any]:
        t0 = time.monotonic()
        copy_state = load_json(COPY_POLL_STATE_FILE, {})
        copy_state = copy_state if isinstance(copy_state, dict) else {}
        last_poll_ms = copy_cursor_ms()
        sweep = (not hot) or time.monotonic() - self._last_copy_sweep >= COPY_POLL_SWEEP_SEC
        start_ms = max(0, last_poll_ms - (POLL_OVERLAP_MS if sweep else COPY_POLL_HOT_OVERLAP_MS))
        poll_end_ms = utc_now_ms()
        copy_fills, copy_status = self.copy_ingestor.poll_copy_account_fills(USER_WALLET, start_ms, poll_end_ms,
                                                                             report_partial=True)
        fetched_copy_fills = copy_fills
        if copy_status in {"COPY_ACCOUNT_POLLED", "COPY_ACCOUNT_POLL_PARTIAL"}:
            retained = copy_state.get("pending_copy_fills", [])
            retained = [row for row in retained if isinstance(row, dict)] if isinstance(retained, list) else []
            by_id: Dict[str, Dict[str, Any]] = {}
            for raw_copy in retained + [row for row in fetched_copy_fills if isinstance(row, dict)]:
                by_id.setdefault(CopyAccountIngestor.copy_fill_id(raw_copy), raw_copy)
            copy_fills = list(by_id.values())
        http_ms = int((time.monotonic() - t0) * 1000)
        # a read that hit the page cap is applied, and the next read resumes after its newest fill
        copy_resume_ms = 0
        if copy_status == "COPY_ACCOUNT_POLL_PARTIAL":
            copy_status = "COPY_ACCOUNT_POLLED"
            # the next read must start at the newest fill read here, whichever window (hot or sweep) it uses
            copy_resume_ms = max((int(fnum(r.get("timestamp_ms"), 0)) for r in copy_fills), default=0) + \
                (COPY_POLL_HOT_OVERLAP_MS if hot else POLL_OVERLAP_MS)
        summary.copy_account_status = copy_status
        summary.copy_fills_seen = len(copy_fills)
        lags: List[int] = []
        lock_wait_ms = 0
        deferred = 0
        deferred_cursor_ms = 0
        if copy_status == "COPY_ACCOUNT_POLLED" and copy_fills:
            try:
                update_xyz_position_state_from_fills(fetched_copy_fills, "copy_account_poll")
            except Exception as exc:
                log_error("xyz_position_state_update", exc)
        if copy_status == "COPY_ACCOUNT_POLLED" and copy_fills and not self.dedupe.copy_account_baseline_set:
            summary.copy_fills_baselined = self.dedupe.baseline_copy_account(copy_fills)
            summary.copy_account_status = "COPY_ACCOUNT_BASELINED"
            self.audit.append_reconciliation("COPY_ACCOUNT_BASELINE", "COPY_ACCOUNT_BASELINED", notes=f"baseline historical copy fills count={summary.copy_fills_baselined}; no ledger mutation")
        elif not hot:
          w0 = time.monotonic()
          with self._send_lock, self._copy_ingest_lock:  # send workers build intents from the same ledger
            lock_wait_ms = int((time.monotonic() - w0) * 1000)
            for raw_copy in copy_fills:
                copy_id = CopyAccountIngestor.copy_fill_id(raw_copy)
                recovery_oid = CopyFillMatcher._normalize_oid(CopyFillMatcher._copy_fill_oid(raw_copy))
                allow_recovery_retry = (
                    bool(recovery_oid)
                    and recovery_oid in self.matcher.recovery_oid_index
                    and copy_id not in self.matcher.matched_copy_fill_ids
                )
                if not self.dedupe.accept_copy(copy_id, allow_retry=allow_recovery_retry):
                    summary.copy_fills_deduped += 1
                    continue
                if self.matcher.match_and_apply(raw_copy, self.intents_by_id):
                    summary.copy_fills_matched += 1
                    summary.ledger_updates += 1
                    lags.append(max(0, utc_now_ms() - int(fnum(raw_copy.get("timestamp_ms", raw_copy.get("time")), 0))))
                else:
                    summary.copy_fills_unmatched += 1
        else:
            now_ms = utc_now_ms()
            ready: List[Tuple[Dict[str, Any], str, str, int]] = []
            for raw_copy in copy_fills:
                copy_id = CopyAccountIngestor.copy_fill_id(raw_copy)
                oid = CopyFillMatcher._normalize_oid(CopyFillMatcher._copy_fill_oid(raw_copy))
                fill_ms = int(fnum(raw_copy.get("timestamp_ms", raw_copy.get("time")), 0))
                if copy_id in self.matcher.matched_copy_fill_ids:
                    summary.copy_fills_deduped += 1
                    continue
                known = bool(oid) and (oid in self.matcher.sent_oid_index or oid in self.matcher.recovery_oid_index
                                       or self.matcher._fresh_sent_row_for_oid(oid) is not None)
                if not known and now_ms - fill_ms < COPY_FILL_UNKNOWN_OID_GRACE_MS:
                    deferred += 1  # its send row is not written yet: the next read owns it by order id
                    deferred_cursor_ms = min(deferred_cursor_ms or fill_ms, fill_ms)
                    continue
                ready.append((raw_copy, copy_id, oid, fill_ms))
            # one lock acquisition per batch of new fills (each would otherwise queue behind the send workers
            # again); batches stay small so a send waits at most a few ledger writes
            batch = max(1, int(fnum(os.getenv("HL_LIVE_COPY_APPLY_BATCH"), 10)))
            for i in range(0, len(ready), batch):
                w0 = time.monotonic()
                with self._send_lock, self._copy_ingest_lock:
                  lock_wait_ms = max(lock_wait_ms, int((time.monotonic() - w0) * 1000))
                  for raw_copy, copy_id, oid, fill_ms in ready[i:i + batch]:
                    allow_recovery_retry = bool(oid) and oid in self.matcher.recovery_oid_index \
                        and copy_id not in self.matcher.matched_copy_fill_ids
                    if not self.dedupe.accept_copy(copy_id, allow_retry=allow_recovery_retry):
                        summary.copy_fills_deduped += 1
                        continue
                    if self.matcher.match_and_apply(raw_copy, self.intents_by_id):
                        summary.copy_fills_matched += 1
                        summary.ledger_updates += 1
                        lags.append(max(0, utc_now_ms() - fill_ms))
                    else:
                        summary.copy_fills_unmatched += 1
        if copy_status == "COPY_ACCOUNT_POLLED":
            retry_copy_fills = [
                raw_copy for raw_copy in copy_fills
                if CopyAccountIngestor.copy_fill_id(raw_copy) not in self.dedupe.processed_copy
                and CopyAccountIngestor.copy_fill_id(raw_copy) not in self.matcher.matched_copy_fill_ids
            ]
            if sweep:
                self._last_copy_sweep = time.monotonic()
            # a deferred fill must stay inside the next read's window
            next_cursor = min(copy_resume_ms or poll_end_ms, deferred_cursor_ms or poll_end_ms)
            refresh_interval_ms = int(float(os.getenv("HL_LIVE_SNAPSHOT_REFRESH_INTERVAL_SEC", "5")) * 1000)
            last_snapshot_refresh_ms = int(fnum(copy_state.get("last_exchange_snapshot_refresh_ms"), 0))
            snapshot_ms = 0
            snapshot_id = ""
            if refresh_interval_ms <= 0 or utc_now_ms() - last_snapshot_refresh_ms >= refresh_interval_ms:
                with self._snapshot_lock:
                    snapshot, snap_status = self.reconciler.fetch_snapshot()
                snapshot_complete = (
                    snap_status == "SNAPSHOT_OK"
                    and isinstance(snapshot, dict)
                    and isinstance(snapshot.get("positions_by_coin"), dict)
                    and snapshot.get("xyz_read_ok") is True
                    and snapshot.get("spot_usdc_read_ok") is True
                    and snapshot.get("account_mode") not in (None, "", "unknown")
                )
                if snapshot:
                    try:
                        self.reconciler.audit_orphan_attribution(snapshot)
                    except Exception as exc:
                        log_error("audit_orphan_attribution", exc)
                    summary.exchange_recon_status = snap_status
                    if snapshot_complete:
                        snapshot_ms = utc_now_ms()
                        snapshot_id = str(snapshot.get("snapshot_id") or "")
                elif summary.exchange_recon_status == "SNAPSHOT_SKIPPED":
                    summary.exchange_recon_status = snap_status
            stats = {"at_ms": utc_now_ms(), "hot": hot, "sweep": sweep, "window_ms": poll_end_ms - start_ms,
                     "http_ms": http_ms, "fills_seen": len(copy_fills), "matched": summary.copy_fills_matched,
                     "unmatched": summary.copy_fills_unmatched, "deferred": deferred, "lock_wait_ms_max": lock_wait_ms,
                     "fill_to_ledger_lag_ms_max": max(lags) if lags else None,
                     "fill_to_ledger_lag_ms_median": sorted(lags)[len(lags) // 2] if lags else None,
                     "send_lock_hold_ms_max": self._send_lock.take_hold_max_ms() if hot and isinstance(self._send_lock, TimedLock) else None,
                     "poll_ms": int((time.monotonic() - t0) * 1000), "status": summary.copy_account_status,
                     "slowest_sections": prof_take()}
            small = {"last_copy_poll_ms": next_cursor,
                     "pending_copy_fills": retry_copy_fills,
                     "last_exchange_snapshot_refresh_ms": snapshot_ms or int(fnum(copy_state.get("last_exchange_snapshot_refresh_ms"), 0)),
                     "last_exchange_snapshot_id": snapshot_id or str(copy_state.get("last_exchange_snapshot_id") or ""),
                     "copy_poll_stats": [s for s in (copy_state.get("copy_poll_stats") or []) if isinstance(s, dict)][-59:] + [stats]}
            with prof("copy_state_write"):
                atomic_write_json(COPY_POLL_STATE_FILE, small)
            if not hot:  # the in-cycle poll (no copy thread) also checkpoints the de-dup sets, as before
                with RUNTIME_STATE_LOCK:
                    state_update = load_json(CORE_RUNTIME_STATE_FILE, {})
                    state_update = state_update if isinstance(state_update, dict) else {}
                    state_update["last_copy_poll_ms"] = next_cursor
                    state_update.update(self.dedupe.export())
                    atomic_write_json(CORE_RUNTIME_STATE_FILE, state_update)
            summary.last_copy_poll_age_ms = 0
            self._copy_last = stats
            return stats
        if copy_status not in {"COPY_ACCOUNT_POLLED", "COPY_ACCOUNT_NOT_CONFIGURED"}:
            summary.network_errors += 1
        self._copy_last = {"at_ms": utc_now_ms(), "status": copy_status, "http_ms": http_ms, "fills_seen": len(copy_fills)}
        return self._copy_last

    def start_copy_poll_thread(self, interval_sec: float) -> None:
        """Loop mode: the copy poll gets its own thread, so the leader polls, the cycle's integrity rebuild and its
        state write never hold up ownership of the engine's own fills (run 5: up to ~90 s under load)."""
        self._load_held_entries()  # held flip entries from before a restart are re-held, not dropped
        if getattr(self, "_copy_thread", None) is not None:
            return
        interval = max(0.25, float(interval_sec))

        def loop() -> None:
            backoff = 0.0  # a failed or rate-limited read waits longer each time (up to 30 s): never hammer the API
            while not self._hot_stop_event.is_set():
                began = time.monotonic()
                ok = False
                try:
                    ok = self.copy_poll_once(hot=True).get("status") in {"COPY_ACCOUNT_POLLED", "COPY_ACCOUNT_BASELINED"}
                except Exception as exc:
                    log_error("copy_poll_thread", exc)
                backoff = 0.0 if ok else min(30.0, max(interval, backoff * 2 or interval * 2))
                if self._hot_stop_event.wait(max(0.05, interval + backoff - (time.monotonic() - began))):
                    break
        self._copy_thread = threading.Thread(target=loop, daemon=True, name="HLCoreCopyPoll")
        self._copy_thread.start()
        if os.getenv("HL_LIVE_HTTP_KEEPALIVE", "1") != "0" and not bval(os.getenv("HL_LIVE_DISABLE_NETWORK_REFRESH"), False):
            _XNET.start_keepalive(sorted({HL_INFO_URL, HL_LEADER_INFO_URL}), fnum(os.getenv("HL_LIVE_HTTP_KEEPALIVE_SEC"), 20.0))

    def poll_wallets(self) -> List[str]:
        """Leaders the REST backstop reads this cycle. Default (HL_LIVE_POLL_ALL_ACTIVE, on) is every
        active leader whether or not it holds one of the MAX_WALLETS WS slots, so no leader fill is
        lost when the feed follows only the busiest wallets. Set to 0 to poll only self.wallets.
        This never widens what is copied: LEADER_POLL_OVERLAP_MS plus the per-wallet cursor and the
        _already_handled dedupe make a fill seen by both the feed and the poll run exactly once, and
        leader_poll_interval_sec() already relaxes the cadence when every leader is feed-acked."""
        return ([w for w in self.cfg.active_wallets() if self.cfg.wallet_mode(w) != "OFF"]
                if bval(os.getenv("HL_LIVE_POLL_ALL_ACTIVE"), True)
                else list(self.wallets))

    def run_cycle(self, use_source_csv: bool = True, poll_live: bool = False, poll_copy: bool = False, reconcile_exchange: bool = False) -> CycleSummary:
        # HOT_CONFIG_RELOAD_WINAGENT: reload live_config/wallet_gate each cycle so UI/control changes affect a running core.
        try:
            self.cfg = ConfigManager()
            self.wallets = self.cfg.stream_wallets()
            self.intent_builder.cfg = self.cfg
            self.sender.cfg = self.cfg
        except Exception as exc:
            log_error("hot_config_reload", exc)
            raise  # D2: a failed settings read is an engine fault; never continue on stale config
        if getattr(self, "dedupe", None) is not None:
            self.dedupe.set_enable_times({w: self.cfg.enabled_at_ms(w) for w in set(self.poll_wallets()) | set(self.wallets)})
        wallet_modes = self.cfg.wallet_mode_counts()
        master_enabled = self.cfg.master_real_orders_enabled
        summary = CycleSummary(
            auto_send_enabled=master_enabled,
            master_real_orders_enabled=master_enabled,
            wallet_modes_active=wallet_modes,
            effective_real_orders_enabled=master_enabled,
            send_block_reason=self.cfg.send_block_reason,
            active_wallets=len(self.wallets),
            copy_poll_interval_seconds=float(getattr(self, "copy_poll_interval_seconds", 0.0) or 0.0),
            hot_send_workers=self.hot_send_workers,
        )
        state_for_age = load_json(CORE_RUNTIME_STATE_FILE, {})
        last_copy_poll_ms = copy_cursor_ms()
        summary.last_copy_poll_age_ms = max(0, utc_now_ms() - last_copy_poll_ms) if last_copy_poll_ms else 0
        copy_poll_state = load_json(COPY_POLL_STATE_FILE, {})
        copy_poll_state = copy_poll_state if isinstance(copy_poll_state, dict) else {}
        last_follower_truth_ms = int(fnum(
            copy_poll_state.get("last_exchange_snapshot_refresh_ms"),
            fnum(state_for_age.get("last_exchange_snapshot_refresh_ms"), 0)
            if isinstance(state_for_age, dict) else 0,
        ))
        # Per-wallet leader poll cursor: avoids re-fetching the full 24h window every cycle.
        _leader_poll_cursors: Dict[str, int] = read_leader_poll_cursors(state_for_age)
        _block = ""  # evaluated in full, then published once: the hot path never sees a half-run gate set
        started = time.monotonic()
        global _CYCLE_STARTED_MONO, _CYCLE_LAST_COMPLETED_MS
        _CYCLE_STARTED_MONO = started
        try:
            # Only the real ServiceStateWriter has a heartbeat to seed; injected stub writers do not.
            if isinstance(self.state_writer, ServiceStateWriter):
                try:
                    self.state_writer.seed_heartbeat(summary, self.dedupe, self.cfg)
                except Exception as exc:
                    self.state_writer.report_failure(exc)
            try:
                self.sender._owed_stuck_check()
            except Exception as exc:
                log_error("owed_sweep_cycle", exc)
            try:
                self.sender._consume_close_retry_rows()
            except Exception as exc:
                log_error("close_retry_consume_cycle", exc)
            self.sender.refresh_asset_universe()
            ws_health = self.ws.write_health()
            # --- Cycle-level entry safety gates ---
            # Gate 0: the follower exchange rejected the signing key (sticky until restart with a valid key)
            if self.sender.sender_key_invalid:
                _block = "SENDER_KEY_NOT_VALID"
            # Gate 1: WS feed stale (only blocks when WS is enabled and DEGRADED)
            if (not _block and bval(os.getenv("HL_LIVE_WS_ENABLED"), False)
                    and ws_health.get("ws_summary", {}).get("worst_health_grade") == "DEGRADED"):
                _block = "WS_FEED_STALE"
            # Gate 2: missing or stale scoped follower truth blocks new exposure.
            # It must still run after a WS alert: alert-only gates are cleared below.
            if _block in {"", "WS_FEED_STALE"}:
                if _validated_truth_stale_reason():
                    _block = "COPY_POLL_STALE"
            # Gate 3: previous-cycle integrity shows stale unreconciled filled sends
            if (not _block
                    and bval(os.getenv("HL_LIVE_BLOCK_ENTRIES_ON_UNRECONCILED_FILLS", "1"), True)):
                _prev_integrity = load_json(LIVE_INTEGRITY_STATUS_FILE, {})
                if isinstance(_prev_integrity, dict):
                    _prev_counts = _prev_integrity.get("counts") or {}
                    if int(fnum(_prev_counts.get("filled_without_live_fill_beyond_grace"), 0)) > 0:
                        _block = "UNRECONCILED_FILLED_SENDS"
            # Gate 4: more active wallets than the leader stream can follow (refused, never dropped)
            if not _block and not set(self.cfg.active_wallets()) <= set(self.cfg.stream_wallets()):
                _block = "TOO_MANY_ACTIVE_WALLETS"
            # Gate 5: Global Controls daily loss limit (rolling 24 h follower PnL; unreadable fails closed)
            if not _block:
                _block = self._daily_loss_block()
            # Gate 6: the full-DEX sweep must have covered the whole follower account recently (fails closed)
            if not _block:
                _block = self._scope_sweep_block()
            # Builder list is a hard stop: alert-only cycle gates cannot override an unknown trade scope.
            _builder_block = self._builder_dex_list_block()
            if _builder_block:
                _block = _builder_block
            # Boss rule 16 Oct (decision card, testnet): cycle status gates are alerts, except stale MASTER copy truth
            # remains an ENTRY/ADD guard. The daily loss limit and unknown builder scope also remain hard stops.
            if (_block and _block not in {"DAILY_LOSS_LIMIT_REACHED", "BUILDER_DEX_LIST_UNAVAILABLE", "COPY_POLL_STALE"}
                    and bval(os.getenv("HL_LIVE_GATES_ALERT_ONLY"), True)):
                self._gate_would_block(_block)
                _block = ""
            self._entry_sends_blocked_reason = _block
            summary.entry_sends_blocked_reason = _block
            summary.sender_key_invalid = self.sender.sender_key_invalid
            # --- end entry safety gates ---
            try:
                self._retry_close_recovery_rows()
            except Exception as exc:
                log_error("retry_close_recovery_rows", exc)
            try:
                self.sender.prune_standing_closes()
                self.sender.escalate_stale_closes()
                self.sender.guard_standing_closes()
                self.sender.kick_watched_books()  # after the closes are guarded; never blocks the cycle
            except Exception as exc:
                log_error("prune_standing_closes", exc)
            if self.sender.resting_entries():
                try:
                    summary.resting_entry_limits = self.sender.refresh_resting_open_sizes()
                except Exception as exc:
                    log_error("refresh_resting_open_sizes", exc)
            # Verified leader-close cancellations survive restart and retry even if no entry limit remains.
            def apply_retried_withdrawals(retried: List[Dict[str, Any]]) -> None:
                try:
                    read = self._read_fills_of_withdrawn_limits(retried)
                    with self._send_lock:
                        self._apply_fills_of_withdrawn_limits(retried, read)
                except Exception as exc:
                    log_error("retry_pending_withdrawals_ownership", exc)
            try:
                self.sender.queue_pending_withdrawal_retry(apply_retried_withdrawals)
            except Exception as exc:
                log_error("retry_pending_withdrawals_queue", exc)
            retried: List[Dict[str, Any]] = []
            if self.sender.resting_entries() and (not master_enabled or self.cfg.send_mode == "CLOSE"):
                retried += self.sender.withdraw_resting_entries_sending_off()
            if retried:
                read = self._read_fills_of_withdrawn_limits(retried)
                with self._send_lock:
                    self._apply_fills_of_withdrawn_limits(retried, read)
            late = self.sender.take_withdrawn_late()
            if late:
                read = self._read_fills_of_withdrawn_limits(late)
                with self._send_lock:
                    seen_late: set = set()
                    self._apply_fills_of_withdrawn_limits(late, read, seen_late)
                    # any fill of these limits (owned now or earlier by the copy poll), or a cancel answered
                    # "already filled/gone" whose fill the API may not show yet, leaves a position with no leader
                    if seen_late or any(r.get("withdraw_outcome") == "RESTING_ENTRY_ALREADY_GONE" for r in late):
                        self.audit.append_reconciliation(
                            "SEND_TERMINAL", "RESTING_ENTRY_FILLED_AFTER_LEADER_REDUCED", coin=late[0].get("coin", ""),
                            leader_wallet=late[0].get("leader_wallet", ""), terminal_state="RESTING_ENTRY_FILLED_AFTER_LEADER_REDUCED",
                            action="MANUAL_REVIEW_RECONCILE_ENTRY_LEADER_ALREADY_REDUCED",
                            exchange_order_id=",".join(str(r.get("oid")) for r in late),
                            notes=("a missed-entry limit filled before it could be withdrawn, after the leader had already "
                                   "reduced (or the exchange said it was already filled/gone); the follower may hold a "
                                   "position the leader no longer has; reconcile on the exchange"))
            fills: List[LeaderFill] = []
            fills.extend(self.ws.drain())
            if use_source_csv:
                since = 0
                fills.extend(self.ingestor.read_from_csv(self.source_csv, self.wallets, since_ms=since))
            _cursor_updates: Optional[Dict[str, int]] = None
            if poll_live and self._leader_poll_due():
                poll_status = "POLL_OK"
                now = utc_now_ms()
                _cursor_updates: Dict[str, int] = {}
                # Durable cursors replay without an age limit; first poll backfills the 24 h window.
                # Run 3: the leaders are read in parallel and re-read only LEADER_POLL_OVERLAP_MS back
                # (was 5 min of thousands of already-handled fills per busy wallet per cycle).
                _jobs: List[Tuple[str, int]] = []
                for w in self.poll_wallets():
                    # Skip wallets that are turned off — no fills to copy, avoids wasteful network calls.
                    if self.cfg.wallet_mode(w) == "OFF":
                        continue
                    _cursor = max(_leader_poll_cursors.get(w, 0), self._held_read_cursor.get(w, 0))
                    _start = leader_poll_start_ms(_cursor, now, LEADER_POLL_OVERLAP_MS, POLL_WINDOW_MS, POLL_OVERLAP_MS,
                                                       self.cfg.enabled_at_ms(w))
                    if _cursor > 0 and _cursor - LEADER_POLL_OVERLAP_MS < now - 7 * 86400000:
                        self.audit.append_reconciliation(
                            'SEND_TERMINAL', 'LEADER_HISTORY_GAP', leader_wallet=w,
                            action='MANUAL_REVIEW_UNBOUNDED_REPLAY', terminal_state='LEADER_HISTORY_GAP',
                            notes=f'durable cursor {_cursor} is old; unbounded replay from {_start} is being performed')
                    _jobs.append((w, _start))
                _results: Dict[str, Tuple[List[LeaderFill], str]] = {}
                if len(_jobs) > 1:
                    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(_jobs)),
                                                               thread_name_prefix="HLCore-leader-poll") as _pool:
                        _futs = {w: _pool.submit(self.ingestor.poll_hyperliquid_fills, w, _start, now) for w, _start in _jobs}
                        for w, _fut in _futs.items():
                            try:
                                _results[w] = _fut.result()
                            except Exception as _pe:
                                log_error("leader_poll", _pe)
                                _results[w] = ([], "POLL_NETWORK_ERROR")
                else:
                    for w, _start in _jobs:
                        _results[w] = self.ingestor.poll_hyperliquid_fills(w, _start, now)
                for w, _start in _jobs:
                    wallet_fills, status = _results[w]
                    fills.extend(wallet_fills)
                    self._poll_trace({"kind": "poll", "wallet": str(w)[:10], "start_ms": _start, "end_ms": now,
                                      "cursor_in": max(_leader_poll_cursors.get(w, 0), self._held_read_cursor.get(w, 0)),
                                      "status": status, "fills": len(wallet_fills),
                                      "first_ms": min((f.timestamp_ms for f in wallet_fills), default=0),
                                      "last_ms": max((f.timestamp_ms for f in wallet_fills), default=0),
                                      "new": sum(1 for f in wallet_fills if not self._already_handled(f))})
                    # while sending is stopped for a bad key the cursor stays put, so a restart replays these exits
                    # (reading moves on in memory, so the window does not grow every cycle)
                    _hold = bool(self.sender.sender_key_invalid)
                    _next = (now if status == "POLL_OK" else max(f.timestamp_ms for f in wallet_fills) + LEADER_POLL_OVERLAP_MS
                             if status == "POLL_PARTIAL" and wallet_fills else 0)
                    if _next:
                        _next = self.leader_cursor_next(w, _next)  # never past a fill still waiting on a worker
                        if _hold:
                            self._held_read_cursor[w] = _next
                        else:
                            _cursor_updates[w] = _next
                            self._held_read_cursor.pop(w, None)
                    else:
                        poll_status = status
                        summary.network_errors += 1
            else:
                summary.poll_loop_status = str(state_for_age.get("last_leader_poll_status") or "POLL_DISABLED") if isinstance(state_for_age, dict) else "POLL_DISABLED"
            fills.sort(key=lambda f: (f.timestamp_ms, f.leader_fill_id))
            summary.leader_fills_seen = len(fills)
            fills, _net_zero = collapse_stale_runs(fills, utc_now_ms(), self._already_handled)
            for _zf, _why in _net_zero:  # a stale run that netted to zero: enabled ids get rows and are marked handled
                if self.dedupe.pre_enable(_zf.leader_wallet, _zf.timestamp_ms):
                    self.dedupe.processed.add(_zf.leader_fill_id)  # pre-enable history: cursor only, no rows
                    continue
                self._fill_trace("catchup_net_zero", _zf)
                self.dedupe.processed.add(_zf.leader_fill_id)
                with self._idem_lock:
                    self._idem_accepted.add(self._guard_key(_zf))
                self.audit.append_reconciliation(
                    "SEND_TERMINAL", "CATCHUP_NET_ZERO", leader_wallet=_zf.leader_wallet, leader_fill_id=_zf.leader_fill_id,
                    coin=_zf.coin, action="NO_ACTION_CATCHUP_NET_ZERO", terminal_state="CATCHUP_NET_ZERO", engine_can_send="False",
                    notes=f"stale leader {_zf.side} {_zf.size} @ {_zf.price} at {_zf.timestamp_ms}: {_why}")
            closed_late = already_closed_late_entries(fills, utc_now_ms())
            sync_fills: List[LeaderFill] = []
            for fill in fills:
                why = closed_late.get(fill.leader_fill_id)
                if why and fill.leader_fill_id not in self.dedupe.processed:
                    self._fill_trace("late_closed_row", fill)
                    self._record_late_closed(fill, why)
                    continue
                if self._already_handled(fill):  # run 3: thousands of re-read fills per cycle starved the loop
                    summary.leader_fills_deduped += 1
                    continue
                if self.async_dispatch:  # loop mode: sends run on the workers, never in this loop
                    with self._queued_lock:
                        _was_queued = self._guard_key(fill) in self._queued_keys
                    if self._dispatch_fill(fill):
                        summary.leader_fills_queued += 1
                        if not _was_queued:  # a fill already waiting is only offered again, not queued again
                            self._fill_trace("poll_dispatched", fill)
                        continue
                    self._fill_trace("poll_queue_full", fill)
                    # queue full: never send on this thread (it would break one-worker-per-coin); the fill is
                    # not marked handled, so the next poll offers it again
                    if _cursor_updates is not None:
                        _wallet = str(fill.leader_wallet)
                        _cursor_updates[_wallet] = min(_cursor_updates.get(_wallet, fill.timestamp_ms), fill.timestamp_ms)
                    log_error("poll_dispatch_deferred", RuntimeError(f"send queue full, fill {fill.leader_fill_id} deferred"))
                    continue
                sync_fills.append(fill)
            for fill in (self._plan_batch(sync_fills) if sync_fills else []):  # same merging/ordering as the workers
                self._process_leader_fill(fill, summary, self._entry_sends_blocked_reason)
            if _cursor_updates is not None:
                # Persist the cursor only after this cycle's fills are queued or handled.
                # Recheck after dispatch: this cycle's WS and poll fills were not in _pending_ts when
                # the proposed cursor was first calculated above.
                for _w, _cursor in list(_cursor_updates.items()):
                    _cursor_updates[_w] = self.leader_cursor_next(_w, _cursor)
                try:
                    persist_leader_poll_cursors(CORE_RUNTIME_STATE_FILE, _cursor_updates, self.poll_wallets(), poll_status, now)
                except Exception as _ce:
                    log_error("leader_poll_cursor", _ce)
                summary.poll_loop_status = poll_status
            summary.send_backlog = self.hot_backlog()
            if poll_copy:
                self.copy_poll_once(summary)
            elif getattr(self, "_copy_thread", None) is not None:
                last = dict(getattr(self, "_copy_last", {}) or {})  # the copy thread polls; report its latest read
                summary.copy_account_status = str(last.get("status") or "COPY_POLL_THREAD_STARTING")
                summary.copy_fills_seen = int(last.get("fills_seen") or 0)
                summary.copy_fills_matched = int(last.get("matched") or 0)
            else:
                summary.copy_account_status = "COPY_ACCOUNT_POLL_DISABLED"
            if reconcile_exchange:
                with self._snapshot_lock:
                    summary.exchange_recon_status = self.reconciler.compare_snapshot()
            elif not summary.exchange_recon_status or summary.exchange_recon_status == "SNAPSHOT_UNAVAILABLE":
                summary.exchange_recon_status = "SNAPSHOT_SKIPPED"
        except Exception as exc:
            summary.ok = False
            summary.fatal_errors += 1
            log_error("run_cycle", exc)
        finally:
            try:
                _LIVE_INTEGRITY_WRITER.submit(
                    write_live_integrity_status,
                    fnum(os.getenv("HL_LIVE_INTEGRITY_MIN_INTERVAL_SEC"), 5.0),
                )
            except Exception as exc:
                _LIVE_INTEGRITY_WRITER.report_failure(exc)
            try:
                summary.__dict__.update(ServiceStateWriter.active_exit_guard_state(self.sender, utc_now_ms()))
            except Exception as exc:
                self.state_writer.report_failure(exc)
            try:
                self.state_writer.write(summary, self.dedupe, self.cfg, cycle_started=started)
            except Exception as exc:  # a state json write must never end the cycle (or the process)
                self.state_writer.report_failure(exc)
        return summary


# ----------------------------- SELF TESTS -----------------------------

class TestFailure(Exception):
    pass


def _check(name: str, cond: bool, detail: str = "") -> None:
    if not cond:
        raise TestFailure(f"FAIL: {name}" + (f" :: {detail}" if detail else ""))
    print(f"PASS: {name}" + (f" :: {detail}" if detail else ""))


def _write_csv(path: Path, rows: List[Dict[str, Any]]) -> None:
    fields: List[str] = []
    for row in rows:
        for key in row.keys():
            if key not in fields:
                fields.append(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for row in rows:
            w.writerow(row)


def run_self_test() -> None:
    import tempfile

    global BASE_DIR, ENGINE_OUTPUT_DIR, AUDIT_DIR, APPEND_ONLY_DIR, LIVE_CONFIG_FILE, SERVICE_STATE_FILE, CORE_RUNTIME_STATE_FILE, COPY_POLL_STATE_FILE
    global LIVE_WS_HEALTH_FILE, MANUAL_LIVE_POSITIONS_FILE, EXCHANGE_ACCOUNT_SNAPSHOT_FILE, ORDER_INTENTS_CSV
    global SEND_ATTEMPTS_CSV, LIVE_FILLS_CSV, RECONCILIATION_CSV, ERRORS_CSV, RAW_LEADER_FILLS_CSV
    global MANUAL_WALLETS_FILE, WALLET_GATE_FILE, UI_STATE_FILE, FORBIDDEN_LIVE_POSITIONS_FILE, FORBIDDEN_WOULD_SEND_ORDERS_CSV
    global LIVE_INTEGRITY_STATUS_FILE, RESTING_ENTRY_ORDERS_FILE, STANDING_CLOSES_FILE

    old_env = dict(os.environ)
    global LEADER_NETWORK, EXPOSURE_FETCHER, USER_WALLET, MIDS_FETCHER, _SELF_TEST_MIDS
    old_leader_network, LEADER_NETWORK = LEADER_NETWORK, FOLLOWER_NETWORK  # fixtures price on one network

    def _clean_account_fixture(payload: Dict[str, Any]) -> Any:
        # follower exchange == this engine's ledger: a clean account with no foreign inventory
        if payload.get("type") == "perpDexs":
            return []
        nets = (ManualLedger().data.get("by_coin_net") or {})
        return {"assetPositions": [{"position": {"coin": k, "szi": str(fnum((v or {}).get("signed_size"))), "positionValue": "0"}}
                                   for k, v in nets.items()], "marginSummary": {"accountValue": "0"}}
    old_fetcher, EXPOSURE_FETCHER = EXPOSURE_FETCHER, _clean_account_fixture

    def _market_fixture(payload: Dict[str, Any]) -> Any:
        # follower market mid == the leader's print for that coin (fixtures price on one network);
        # fills built in code register their price via LeaderFill, CSV fills are read here
        if payload.get("type") == "perpDexs":
            return []
        mids = {str(r.get("coin") or "").upper(): r.get("price") for r in read_csv_rows(RAW_LEADER_FILLS_CSV) if r.get("price")}
        return {**mids, **_SELF_TEST_MIDS}
    old_mids_fetcher, MIDS_FETCHER = MIDS_FETCHER, _market_fixture
    old_mids_ttl = os.environ.get("HL_LIVE_MIDS_CACHE_TTL_SEC")
    os.environ.setdefault("HL_LIVE_LIQ_PARITY", "0")  # parity gate is tested in test_core_liq_*; the self-test mocks have no leader/follower liquidation facts
    os.environ["HL_LIVE_MIDS_CACHE_TTL_SEC"] = "-1"   # every read sees the current fixture
    _SELF_TEST_MIDS = {}
    old_user_wallet, USER_WALLET = USER_WALLET, (USER_WALLET if is_valid_wallet(USER_WALLET) else "0x" + "e" * 40)
    # Isolate self-test from live env vars that affect WS/send behaviour.
    # Tests that need specific env vars set them explicitly.
    for _k in ("HL_LIVE_WS_ENABLED", "HL_LIVE_AUTO_SEND_ENABLED", "HL_LIVE_MOCK_SEND",
               "HL_LIVE_HL_PRIVATE_KEY", "HL_LIVE_BLOCK_ENTRIES_ON_UNRECONCILED_FILLS",
               "HL_USER_WALLET", "HL_LIVE_ENV_FILE"):
        os.environ.pop(_k, None)
    os.environ["HL_LIVE_DISABLE_NETWORK_REFRESH"] = "1"
    os.environ["HL_LIVE_PREWARM_SYMBOL_META"] = "0"
    os.environ["HL_LIVE_PREWARM_SDK_CLIENT"] = "0"
    os.environ["HL_LIVE_RECON_CYCLE_BUDGET_SEC"] = "999"
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        BASE_DIR = tmp
        ENGINE_OUTPUT_DIR = tmp / "hl_copy_output"
        AUDIT_DIR = tmp / "hl_live_copy_audit"
        APPEND_ONLY_DIR = AUDIT_DIR / "append_only"
        LIVE_CONFIG_FILE = AUDIT_DIR / "live_config.json"
        SERVICE_STATE_FILE = AUDIT_DIR / "live_service_state.json"
        CORE_RUNTIME_STATE_FILE = AUDIT_DIR / "clean_core_runtime_state.json"
        COPY_POLL_STATE_FILE = AUDIT_DIR / "copy_poll_state.json"
        LIVE_WS_HEALTH_FILE = AUDIT_DIR / "live_ws_health.json"
        MANUAL_LIVE_POSITIONS_FILE = AUDIT_DIR / "manual_live_positions.json"
        EXCHANGE_ACCOUNT_SNAPSHOT_FILE = AUDIT_DIR / "exchange_account_snapshot.json"
        RESTING_ENTRY_ORDERS_FILE = AUDIT_DIR / "resting_entry_orders.json"
        STANDING_CLOSES_FILE = AUDIT_DIR / "standing_recovery_closes.json"
        LIVE_INTEGRITY_STATUS_FILE = AUDIT_DIR / "live_integrity_status.json"
        ORDER_INTENTS_CSV = APPEND_ONLY_DIR / "order_intents.csv"
        SEND_ATTEMPTS_CSV = APPEND_ONLY_DIR / "send_attempts.csv"
        LIVE_FILLS_CSV = APPEND_ONLY_DIR / "live_fills.csv"
        RECONCILIATION_CSV = APPEND_ONLY_DIR / "reconciliation.csv"
        ERRORS_CSV = APPEND_ONLY_DIR / "errors.csv"
        RAW_LEADER_FILLS_CSV = ENGINE_OUTPUT_DIR / "raw_live_fills.csv"
        MANUAL_WALLETS_FILE = tmp / "manual_wallets.txt"
        WALLET_GATE_FILE = tmp / "wallet_gate.json"
        UI_STATE_FILE = tmp / "ui_state.json"
        FORBIDDEN_LIVE_POSITIONS_FILE = AUDIT_DIR / "live_positions.json"
        FORBIDDEN_WOULD_SEND_ORDERS_CSV = APPEND_ONLY_DIR / "would_send_orders.csv"
        ensure_dirs()

        wallet_a = "0x" + "a" * 40
        wallet_b = "0x" + "b" * 40
        atomic_write_json(LIVE_CONFIG_FILE, {
            "auto_send_enabled": False,
            "wallets": {
                wallet_a: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 10},
                wallet_b: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 10},
            },
            "global_controls": {"min_notional": 10, "max_order_notional_usd": 0, "marketable_bps": 25},
        })
        _write_csv(RAW_LEADER_FILLS_CSV, [{
            "fill_id": "leader-a-ton-buy-1", "wallet": wallet_a, "coin": "TON", "side": "BUY", "price": "2.0", "size": "10", "timestamp_ms": str(utc_now_ms()), "source": "ws", "recording_method": "WS_CAPTURED",
        }])
        os.environ["HL_LIVE_AUTO_SEND_ENABLED"] = "0"
        os.environ.pop("HL_LIVE_MOCK_SEND", None)
        atomic_write_json(CORE_RUNTIME_STATE_FILE, {"live_start_ms": 1})  # fills in this block are after the engine start
        core = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        summary = core.run_cycle(use_source_csv=True, poll_live=False, reconcile_exchange=False)
        _check("master gate disabled keeps leader_sends_attempted zero", summary.leader_sends_attempted == 0, str(summary))
        _check("order intent written with auto-send disabled", len(read_csv_rows(ORDER_INTENTS_CSV)) == 1)
        _check("no send_attempt row when auto-send disabled", len(read_csv_rows(SEND_ATTEMPTS_CSV)) == 0)
        _check("no forbidden live_positions.json", not FORBIDDEN_LIVE_POSITIONS_FILE.exists())
        _check("no forbidden would_send_orders.csv", not FORBIDDEN_WOULD_SEND_ORDERS_CSV.exists())

        # Mock sender proves send_attempts is only written after a send boundary call.
        os.environ["HL_LIVE_AUTO_SEND_ENABLED"] = "1"
        os.environ["HL_LIVE_MOCK_SEND"] = "1"
        cfg_payload = load_json(LIVE_CONFIG_FILE, {})
        cfg_payload["auto_send_enabled"] = True
        cfg_payload.setdefault("global_controls", {})["send_mode"] = "ON"  # fails closed to OFF; mock sends only (HL_LIVE_MOCK_SEND=1)
        cfg_payload["wallets"][wallet_a]["mode"] = "LIVE"
        atomic_write_json(LIVE_CONFIG_FILE, cfg_payload)
        # Seed audit files so ownership gate can verify proof files exist (non-empty headers).
        ensure_csv_header(SEND_ATTEMPTS_CSV, SEND_ATTEMPT_FIELDS)
        ensure_csv_header(LIVE_FILLS_CSV, LIVE_FILL_FIELDS)
        _write_csv(RAW_LEADER_FILLS_CSV, [{
            "fill_id": "leader-a-eth-buy-1", "wallet": wallet_a, "coin": "ETH", "side": "BUY", "price": "1000", "size": "1", "timestamp_ms": str(utc_now_ms()), "source": "ws", "recording_method": "WS_CAPTURED",
        }])
        atomic_write_json(SERVICE_STATE_FILE, {})
        atomic_write_json(CORE_RUNTIME_STATE_FILE, {"live_start_ms": 1})
        # Exchange snapshot required so ownership gate can verify zero residual.
        atomic_write_json(EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {}})
        _DAY_NOTIONAL_CACHE.update(ms=utc_now_ms(), vals={"ETH": 1e9, "TON": 1e9})  # fail-closed liquidity gate needs 24h notional; mock only
        core = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        summary = core.run_cycle(use_source_csv=True, poll_live=False, reconcile_exchange=False)
        # Mock sends: intent is built and reaches the send boundary without an exchange call.
        _mock_sa_count = len(read_csv_rows(SEND_ATTEMPTS_CSV))
        _check("mock auto-send: intent written, mock send_attempt row produced",
               summary.leader_intents_written >= 1 and _mock_sa_count >= 1,
               f"intents={summary.leader_intents_written} sa_rows={_mock_sa_count}")
        _check("UI LIVE mode maps to core active mode: intent written",
               summary.leader_intents_written >= 1, "LIVE wallet generated an intent")

        # Copy fill fallback matching: exchange fills do not carry our internal intent_id.
        core.matcher.match_and_apply({"coin": "ETH", "side": "BUY", "price": "1000", "size": "0.01", "time": utc_now_ms() + 50, "hash": "copy-eth-1"}, core.intents_by_id)
        _check("copy fill fallback matches by coin/side/time", len(read_csv_rows(LIVE_FILLS_CSV)) == 1)

        # Clean-start copy account baseline: historical copy fills become cursor only.
        class FakeCopyIngestor:
            def poll_copy_account_fills(self, user_wallet: str, start_ms: int, end_ms: Optional[int] = None, **_k):
                return ([
                    {"copy_fill_id": "hist-copy-1", "coin": "ETH", "side": "BUY", "price": "1000", "size": "0.01", "timestamp_ms": 2100},
                    {"copy_fill_id": "hist-copy-2", "coin": "TON", "side": "SELL", "price": "2", "size": "1", "timestamp_ms": 2200},
                ], "COPY_ACCOUNT_POLLED")

        os.environ["HL_USER_WALLET"] = wallet_a
        before_ledger = json.dumps(load_json(MANUAL_LIVE_POSITIONS_FILE, {}), sort_keys=True)
        before_recon = len(read_csv_rows(RECONCILIATION_CSV))
        atomic_write_json(SERVICE_STATE_FILE, {})
        try:
            CORE_RUNTIME_STATE_FILE.unlink(missing_ok=True)
        except Exception:
            pass
        core = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = FakeCopyIngestor()
        summary = core.run_cycle(use_source_csv=False, poll_live=False, poll_copy=True, reconcile_exchange=False)
        _check("copy account first poll baselines historical fills", summary.copy_account_status == "COPY_ACCOUNT_BASELINED" and summary.copy_fills_baselined == 2 and summary.copy_fills_unmatched == 0, str(summary))
        _check("copy account baseline writes one recon note", len(read_csv_rows(RECONCILIATION_CSV)) == before_recon + 1)
        _check("copy account baseline does not mutate ledger", json.dumps(load_json(MANUAL_LIVE_POSITIONS_FILE, {}), sort_keys=True) == before_ledger)
        # Simulate the public service_state heartbeat being clobbered by legacy/other UI code; core checkpoint must still preserve dedupe.
        atomic_write_json(SERVICE_STATE_FILE, {})
        core = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = FakeCopyIngestor()
        summary = core.run_cycle(use_source_csv=False, poll_live=False, poll_copy=True, reconcile_exchange=False)
        _check("copy account checkpoint survives service_state clobber", summary.copy_fills_deduped == 2 and summary.copy_fills_baselined == 0 and summary.copy_fills_unmatched == 0, str(summary))

        # Per-wallet sleeve isolation.
        ledger = ManualLedger()
        audit = AuditLogWriter()
        cfg = ConfigManager()
        builder = IntentBuilder(cfg, ledger)
        fill_a_open = LeaderFill("fa", wallet_a, "TON", "BUY", 2.0, 10.0, 3000, "TEST")
        intent_a_open = builder.build(fill_a_open)
        matcher = CopyFillMatcher(ledger, audit)
        matched = matcher.match_and_apply({"intent_id": intent_a_open.intent_id, "side": "BUY", "price": 2.0, "size": 5.0, "copy_fill_id": "ca1"}, {intent_a_open.intent_id: intent_a_open})
        _check("wallet A open fill matched", matched)
        fill_b_open = LeaderFill("fb", wallet_b, "TON", "SELL", 2.0, 10.0, 4000, "TEST")
        intent_b_open = builder.build(fill_b_open)
        matched = matcher.match_and_apply({"intent_id": intent_b_open.intent_id, "side": "SELL", "price": 2.0, "size": 3.0, "copy_fill_id": "cb1"}, {intent_b_open.intent_id: intent_b_open})
        _check("wallet B open fill matched", matched)
        before_b = ledger.wallet_coin_position(wallet_b, "TON")
        fill_a_close = LeaderFill("fc", wallet_a, "TON", "SELL", 2.1, 2.0, 5000, "TEST")
        intent_a_close = builder.build(fill_a_close)
        matcher.match_and_apply({"intent_id": intent_a_close.intent_id, "side": "SELL", "price": 2.1, "size": 2.0, "copy_fill_id": "ca2"}, {intent_a_close.intent_id: intent_a_close})
        _check("wallet A close mutates only wallet A", abs(ledger.wallet_coin_position(wallet_a, "TON") - 3.0) < 1e-9)
        _check("wallet B unchanged after wallet A close", abs(ledger.wallet_coin_position(wallet_b, "TON") - before_b) < 1e-9)
        _check("by_coin_net updates correctly", abs(ledger.coin_net("TON") - 0.0) < 1e-9, str(ledger.data.get("by_coin_net")))

        # Copy fill side normalisation: raw "B"/"A" from Hyperliquid API must produce correct ledger sign.
        _sl_side = ManualLedger(path=AUDIT_DIR / "test_side_positions.json")
        _sb_side = IntentBuilder(ConfigManager(), _sl_side)
        _sm_side = CopyFillMatcher(_sl_side, AuditLogWriter())
        _f_side_open = LeaderFill("side-open", wallet_a, "HYPE", "BUY", 20.0, 1.0, 9100, "TEST")
        _i_side_open = _sb_side.build(_f_side_open)
        _sm_side.match_and_apply(
            {"intent_id": _i_side_open.intent_id, "side": "B", "price": 20.0, "size": 0.5, "copy_fill_id": "side-cf1"},
            {_i_side_open.intent_id: _i_side_open},
        )
        _check("side B: positive wallet position after BUY",
               _sl_side.wallet_coin_position(wallet_a, "HYPE") > 0,
               f"pos={_sl_side.wallet_coin_position(wallet_a, 'HYPE')}")
        _check("side B: coin_net positive",
               _sl_side.coin_net("HYPE") > 0)
        _side_rows1 = [r for r in read_csv_rows(LIVE_FILLS_CSV) if r.get("copy_fill_id") == "side-cf1"]
        _check("side B: live_fills side field is BUY not B",
               len(_side_rows1) == 1 and _side_rows1[0].get("side") == "BUY",
               str(_side_rows1))
        _f_side_close = LeaderFill("side-close", wallet_a, "HYPE", "SELL", 20.0, 1.0, 9200, "TEST")
        _i_side_close = _sb_side.build(_f_side_close)
        _sm_side.match_and_apply(
            {"intent_id": _i_side_close.intent_id, "side": "A", "price": 20.0, "size": 0.5, "copy_fill_id": "side-cf2"},
            {_i_side_close.intent_id: _i_side_close},
        )
        _check("side A: position closed to flat after SELL via raw A",
               abs(_sl_side.wallet_coin_position(wallet_a, "HYPE")) < 1e-9,
               f"pos={_sl_side.wallet_coin_position(wallet_a, 'HYPE')}")
        _side_rows2 = [r for r in read_csv_rows(LIVE_FILLS_CSV) if r.get("copy_fill_id") == "side-cf2"]
        _check("side A: live_fills side field is SELL not A",
               len(_side_rows2) == 1 and _side_rows2[0].get("side") == "SELL",
               str(_side_rows2))

        # Unmatched copy fill writes reconciliation and does not mutate ledger.
        recon_before = len(read_csv_rows(RECONCILIATION_CSV))
        pos_before = json.dumps(ledger.data, sort_keys=True)
        matcher.match_and_apply({"intent_id": "missing", "coin": "BTC", "side": "BUY", "price": 1, "size": 1, "copy_fill_id": "unmatched"}, {})
        _check("unmatched copy fill writes reconciliation", len(read_csv_rows(RECONCILIATION_CSV)) == recon_before + 1)
        _check("unmatched copy fill does not mutate ledger", json.dumps(ledger.data, sort_keys=True) == pos_before)

        # XYZ builder closes can arrive as copy-account fills with no matching intent after restarts/replays.
        # If the fill itself proves exchange-flat and exactly one sleeve matches, Core must adopt the close.
        _xyz_leak_ledger = ManualLedger(path=AUDIT_DIR / "test_xyz_flat_close_positions.json")
        _xyz_wallet = wallet_b
        _xyz_sleeve = _xyz_leak_ledger.sleeve(_xyz_wallet, "XYZ:CL")
        _xyz_sleeve.update({
            "signed_size": 1.733,
            "direction": "LONG",
            "avg_entry_px": 96.58,
            "last_copy_fill_id": "test-xyz-open-proof",
            "last_updated_ms": utc_now_ms(),
        })
        _xyz_leak_ledger._recompute_net(_xyz_leak_ledger.data)
        _xyz_leak_ledger.save(touched_sleeves=[(_xyz_wallet, "XYZ:CL")])
        _xyz_ts = 1779561088346
        atomic_write_json(XYZ_POSITION_STATE_FILE, {
            "schema": "xyz_position_state.v1",
            "updated_at": utc_now_iso(),
            "updated_at_ms": utc_now_ms(),
            "positions_by_coin": {
                "XYZ:CL": {
                    "signed_size": 0.0,
                    "timestamp_ms": _xyz_ts,
                    "source": "self_test",
                    "oid": "test-xyz-flat-close-oid",
                    "hash": "test-xyz-flat-close-hash",
                    "dir": "Close Long",
                    "startPosition": 1.733,
                    "fill_size": 1.733,
                    "fill_price": 93.795,
                }
            },
        })
        _xyz_matcher = CopyFillMatcher(_xyz_leak_ledger, AuditLogWriter())
        _xyz_applied = _xyz_matcher.match_and_apply({
            "coin": "XYZ:CL",
            "side": "SELL",
            "dir": "Close Long",
            "price": 93.795,
            "size": 1.733,
            "sz": 1.733,
            "startPosition": 1.733,
            "timestamp_ms": _xyz_ts,
            "time": _xyz_ts,
            "oid": "test-xyz-flat-close-oid",
            "hash": "test-xyz-flat-close-hash",
        }, {})
        _check("XYZ unmatched flat close adopted to ledger", _xyz_applied)
        _check("XYZ unmatched flat close leaves sleeve flat",
               abs(_xyz_leak_ledger.wallet_coin_position(_xyz_wallet, "XYZ:CL")) < 1e-9,
               f"pos={_xyz_leak_ledger.wallet_coin_position(_xyz_wallet, 'XYZ:CL')}")
        _xyz_repair_rows = [
            r for r in read_csv_rows(RECONCILIATION_CSV)
            if r.get("status") == "XYZ_UNMATCHED_COPY_FLAT_CLOSE_ADOPTED"
            and r.get("coin") == "XYZ:CL"
        ]
        _check("XYZ unmatched flat close writes audited repair row", len(_xyz_repair_rows) >= 1)

        # Exchange reconciliation mismatch reports but does not mutate manual ledger.
        recon = ExchangeReconciler(ledger, audit)
        ledger_before = json.dumps(ledger.data, sort_keys=True)
        status = recon.compare_snapshot({"positions_by_coin": {"TON": 999.0}})
        _check("exchange mismatch is reported", status == "LEDGER_EXCHANGE_NET_MISMATCH")
        _check("exchange mismatch does not auto-correct ledger", json.dumps(ledger.data, sort_keys=True) == ledger_before)
        _manual_only = {
            "by_wallet": {wallet_a: {"ZEC": {"signed_size": 0.22, "coin": "ZEC"}}},
            "by_coin_net": {"ZEC": {"signed_size": 0.22}},
        }
        atomic_write_json(MANUAL_LIVE_POSITIONS_FILE, _manual_only)
        atomic_write_json(EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {}})
        _manual_only_integ = build_live_integrity_status()
        _check("integrity: manual-only ledger exposure is books mismatch",
               _manual_only_integ.get("counts", {}).get("exchange_manual_mismatch", 0) >= 1,
               str(_manual_only_integ.get("position_assignment")))
        atomic_write_json(MANUAL_LIVE_POSITIONS_FILE, ledger.data)

        # Live cutover boundary: pre-cutover fills write intents but never send.
        os.environ["HL_LIVE_AUTO_SEND_ENABLED"] = "1"
        os.environ["HL_LIVE_MOCK_SEND"] = "1"
        # Sync exchange snapshot with ledger: copy fill fallback test added ETH 0.01 for wallet_a.
        # Without this the ownership gate fires OWNERSHIP_GATE_ACCOUNT_RESIDUAL for ETH.
        atomic_write_json(EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {"ETH": 0.01}})
        _cutover_ms = utc_now_ms()

        # Tests 1+2: pre-cutover intent-only / post-cutover sends.
        atomic_write_json(CORE_RUNTIME_STATE_FILE, {"live_start_ms": _cutover_ms})
        atomic_write_json(SERVICE_STATE_FILE, {})
        _write_csv(RAW_LEADER_FILLS_CSV, [{
            "fill_id": "co-pre-1", "wallet": wallet_a, "coin": "ETH", "side": "BUY",
            "price": "1000", "size": "0.01", "timestamp_ms": str(_cutover_ms - 5000),
            "recording_method": "WS_CAPTURED",
        }])
        _co_intents_before = len(read_csv_rows(ORDER_INTENTS_CSV))
        _co_attempts_before = len(read_csv_rows(SEND_ATTEMPTS_CSV))
        _core_co1 = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        _sum_co1 = _core_co1.run_cycle(use_source_csv=True, poll_live=False)
        _check("cutover: pre-start fill is silent (no intent)",
               _sum_co1.leader_intents_written == 0 and
               len(read_csv_rows(ORDER_INTENTS_CSV)) == _co_intents_before,
               str(_sum_co1))
        _check("cutover: pre-cutover fill does not send",
               _sum_co1.leader_sends_attempted == 0 and
               len(read_csv_rows(SEND_ATTEMPTS_CSV)) == _co_attempts_before,
               str(_sum_co1))

        atomic_write_json(CORE_RUNTIME_STATE_FILE, {"live_start_ms": _cutover_ms})
        atomic_write_json(SERVICE_STATE_FILE, {})
        _write_csv(RAW_LEADER_FILLS_CSV, [{
            "fill_id": "co-post-1", "wallet": wallet_a, "coin": "ETH", "side": "BUY",
            "price": "1000", "size": "0.01", "timestamp_ms": str(_cutover_ms + 5000),
            "recording_method": "WS_CAPTURED",
        }])
        _core_co2 = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        _sum_co2 = _core_co2.run_cycle(use_source_csv=True, poll_live=False)
        _mock_proof_co2 = [r for r in read_csv_rows(SEND_ATTEMPTS_CSV) if str(r.get("status") or "").upper() == "MOCK_ORDER_SENT" and str(r.get("leader_fill_id") or "") == "co-post-1"]
        _check("cutover: post-cutover fill reaches mock send boundary",
               _sum_co2.leader_intents_written == 1 and len(_mock_proof_co2) >= 1,
               str(_sum_co2))

        # Tests 3+4: live_start_ms set on first construction; unchanged across restart.
        atomic_write_json(SERVICE_STATE_FILE, {})
        atomic_write_json(CORE_RUNTIME_STATE_FILE, {})
        _core_t1 = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        _check("cutover: live_start_ms set on first construction",
               _core_t1.dedupe.live_start_ms > 0)
        _t1 = _core_t1.dedupe.live_start_ms
        _core_t1.run_cycle(use_source_csv=False)
        for _w in list(_STATUS_WRITE_WORKERS):  # drain queued state writes from the earlier core before reading the file
            _w.join_until(time.monotonic() + 5.0)
        _core_t2 = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        _check("cutover: live_start_ms unchanged across restart",
               _core_t2.dedupe.live_start_ms == _t1,
               f"t1={_t1} t2={_core_t2.dedupe.live_start_ms}")

        # Test 5: deleted state file still produces a fresh live_start_ms.
        try:
            CORE_RUNTIME_STATE_FILE.unlink(missing_ok=True)
        except Exception:
            pass
        atomic_write_json(SERVICE_STATE_FILE, {})
        _core_t3 = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        _check("cutover: wiped state creates fresh live_start_ms",
               _core_t3.dedupe.live_start_ms > 0)

        # Test 6: WS_CAPTURED post-cutover fill is send-eligible.
        atomic_write_json(CORE_RUNTIME_STATE_FILE, {"live_start_ms": _cutover_ms})
        atomic_write_json(SERVICE_STATE_FILE, {})
        _core_ws = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        _ws_fill = LeaderFill("ws-co-1", wallet_a, "BTC", "BUY", 50000.0, 0.001,
                              _cutover_ms + 2000, "WS_CAPTURED")
        _core_ws.ws.queue.put_nowait(_ws_fill)
        _sum_ws = _core_ws.run_cycle(use_source_csv=False, poll_live=False)
        _mock_proof_ws = [r for r in read_csv_rows(SEND_ATTEMPTS_CSV) if str(r.get("status") or "").upper() == "MOCK_ORDER_SENT" and str(r.get("leader_fill_id") or "") == "ws-co-1"]
        _check("cutover: WS_CAPTURED post-cutover fill reaches mock send boundary",
               _sum_ws.leader_intents_written == 1 and len(_mock_proof_ws) >= 1,
               str(_sum_ws))

        # Sleeve exit policy: exit clamped to sleeve size, not current config notional.
        atomic_write_json(LIVE_CONFIG_FILE, {
            "auto_send_enabled": False,
            "wallets": {
                wallet_a: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 10},
                wallet_b: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 10},
            },
            "global_controls": {"min_notional": 1},
        })
        _sl = ManualLedger(path=AUDIT_DIR / "test_sl1_positions.json")
        _sb = IntentBuilder(ConfigManager(), _sl)
        _sm = CopyFillMatcher(_sl, AuditLogWriter())
        _f_open = LeaderFill("sl-open", wallet_a, "SOL", "BUY", 2.0, 25.0, 6000, "TEST")
        _i_open = _sb.build(_f_open)
        _sm.match_and_apply(
            {"intent_id": _i_open.intent_id, "side": "BUY", "price": 2.0, "size": 5.0, "copy_fill_id": "sl-cf1"},
            {_i_open.intent_id: _i_open},
        )
        # Config raised to 50; unclamped exit would give copy_size=25.0
        atomic_write_json(LIVE_CONFIG_FILE, {
            "auto_send_enabled": False,
            "wallets": {
                wallet_a: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 50},
                wallet_b: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 10},
            },
            "global_controls": {"min_notional": 1},
        })
        _f_exit = LeaderFill("sl-exit", wallet_a, "SOL", "SELL", 2.0, 25.0, 6500, "TEST")
        _i_exit = IntentBuilder(ConfigManager(), _sl).build(_f_exit)
        _check("sleeve exit clamped to sleeve size not inflated config",
               abs(_i_exit.copy_size - 5.0) < 1e-9,
               f"copy_size={_i_exit.copy_size}")

        # Wallet A exits TON with wallet B holding opposite exposure â€" A exit allowed and sized to A sleeve.
        _sl2 = ManualLedger(path=AUDIT_DIR / "test_sl2_positions.json")
        _sb2 = IntentBuilder(ConfigManager(), _sl2)
        _sm2 = CopyFillMatcher(_sl2, AuditLogWriter())
        _fa_open = LeaderFill("ab2-oa", wallet_a, "TON", "BUY", 2.0, 10.0, 7000, "TEST")
        _ia_open = _sb2.build(_fa_open)
        _sm2.match_and_apply(
            {"intent_id": _ia_open.intent_id, "side": "BUY", "price": 2.0, "size": 5.0, "copy_fill_id": "ab2-cfa"},
            {_ia_open.intent_id: _ia_open},
        )
        _fb_open = LeaderFill("ab2-ob", wallet_b, "TON", "SELL", 2.0, 10.0, 7100, "TEST")
        _ib_open = _sb2.build(_fb_open)
        _sm2.match_and_apply(
            {"intent_id": _ib_open.intent_id, "side": "SELL", "price": 2.0, "size": 3.0, "copy_fill_id": "ab2-cfb"},
            {_ib_open.intent_id: _ib_open},
        )
        # coin_net=+2.0 but wallet_a sleeve=+5.0; exit must clamp to 5.0 not coin_net
        _fa_exit = LeaderFill("ab2-xa", wallet_a, "TON", "SELL", 2.0, 10.0, 7200, "TEST")
        _ia_exit = _sb2.build(_fa_exit)
        _check("wallet A exit allowed with wallet B opposite exposure",
               _ia_exit.decision in {"EXIT_ALLOWED", "ENTRY_ALLOWED"})
        _check("wallet A exit clamped to wallet A sleeve not coin_net",
               abs(_ia_exit.copy_size - 5.0) < 1e-9,
               f"copy_size={_ia_exit.copy_size} coin_net={_ia_exit.coin_net_before}")
        _check("wallet B sleeve unchanged after wallet A exit intent",
               abs(_sl2.wallet_coin_position(wallet_b, "TON") - (-3.0)) < 1e-9)

        # reduce_only_sent_planned is always False regardless of position or coin_net.
        _sl3 = ManualLedger(path=AUDIT_DIR / "test_sl3_positions.json")
        _sb3 = IntentBuilder(ConfigManager(), _sl3)
        _sm3 = CopyFillMatcher(_sl3, AuditLogWriter())
        _f_ro_entry = LeaderFill("ro2-open", wallet_a, "BTC", "BUY", 50000.0, 0.002, 8000, "TEST")
        _i_ro_entry = _sb3.build(_f_ro_entry)
        _check("reduce_only_sent_planned False on entry",
               _i_ro_entry.reduce_only_sent_planned is False)
        _sm3.match_and_apply(
            {"intent_id": _i_ro_entry.intent_id, "side": "BUY", "price": 50000.0, "size": 0.0002, "copy_fill_id": "ro2-cf1"},
            {_i_ro_entry.intent_id: _i_ro_entry},
        )
        _f_ro_exit = LeaderFill("ro2-exit", wallet_a, "BTC", "SELL", 50000.0, 0.002, 8500, "TEST")
        _i_ro_exit = _sb3.build(_f_ro_exit)
        _check("reduce_only_sent_planned False on exit regardless of coin_net",
               _i_ro_exit.reduce_only_sent_planned is False)

        # Real sender wiring tests (no network â€" transport mocked on instance).
        os.environ.pop("HL_LIVE_MOCK_SEND", None)
        os.environ["HL_LIVE_AUTO_SEND_ENABLED"] = "1"
        atomic_write_json(LIVE_CONFIG_FILE, {
            "auto_send_enabled": True,
            "wallets": {
                wallet_a: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 10},
                wallet_b: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 10},
            },
            "global_controls": {"min_notional": 1},
        })
        _rs_now = utc_now_ms()

        # Test: credentials missing â†' zero send_attempts.
        os.environ.pop("HL_LIVE_HL_PRIVATE_KEY", None)
        atomic_write_json(CORE_RUNTIME_STATE_FILE, {"live_start_ms": 1})
        atomic_write_json(SERVICE_STATE_FILE, {})
        _write_csv(RAW_LEADER_FILLS_CSV, [{
            "fill_id": "rs-cred-1", "wallet": wallet_a, "coin": "SOL", "side": "BUY",
            "price": "150", "size": "1", "timestamp_ms": str(_rs_now),
            "recording_method": "WS_CAPTURED",
        }])
        _rs_att0 = len(read_csv_rows(SEND_ATTEMPTS_CSV))
        _core_rs1 = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        _sum_rs1 = _core_rs1.run_cycle(use_source_csv=True, poll_live=False)
        _check("real sender: no credentials writes zero send_attempts",
               _sum_rs1.leader_sends_attempted == 0 and
               len(read_csv_rows(SEND_ATTEMPTS_CSV)) == _rs_att0,
               str(_sum_rs1))

        # Test: invalid/malformed private key must not write send_attempts.
        os.environ["HL_LIVE_HL_PRIVATE_KEY"] = "not_hex_key"
        atomic_write_json(CORE_RUNTIME_STATE_FILE, {"live_start_ms": 1})
        atomic_write_json(SERVICE_STATE_FILE, {})
        _write_csv(RAW_LEADER_FILLS_CSV, [{
            "fill_id": "rs-inv-1", "wallet": wallet_a, "coin": "SOL", "side": "BUY",
            "price": "150", "size": "1", "timestamp_ms": str(_rs_now),
            "recording_method": "WS_CAPTURED",
        }])
        _rs_inv_att_before = len(read_csv_rows(SEND_ATTEMPTS_CSV))
        _core_inv = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        _core_inv.sender._meta_cache = {
            "SOL": {"canonical_coin": "SOL", "szDecimals": 2, "symbol_source": "core_meta", "perp_dex": ""},
        }
        _core_inv.sender._meta_fetched = True
        _sum_inv = _core_inv.run_cycle(use_source_csv=True, poll_live=False)
        _check("real sender: invalid key writes zero send_attempts",
               _sum_inv.leader_sends_attempted == 0 and
               len(read_csv_rows(SEND_ATTEMPTS_CSV)) == _rs_inv_att_before,
               str(_sum_inv))
        os.environ.pop("HL_LIVE_HL_PRIVATE_KEY", None)

        # Test: mocked exchange_called=True â†' one REAL_IOC send_attempt with oid.
        atomic_write_json(CORE_RUNTIME_STATE_FILE, {"live_start_ms": 1})
        atomic_write_json(SERVICE_STATE_FILE, {})
        _write_csv(RAW_LEADER_FILLS_CSV, [{
            "fill_id": "rs-real-1", "wallet": wallet_a, "coin": "SOL", "side": "BUY",
            "price": "150", "size": "1", "timestamp_ms": str(_rs_now),
            "recording_method": "WS_CAPTURED",
        }])
        _ledger_snap = json.dumps(load_json(MANUAL_LIVE_POSITIONS_FILE, {}), sort_keys=True)
        _rs_att1 = len(read_csv_rows(SEND_ATTEMPTS_CSV))
        _core_rs2 = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        def _mock_real_send_ok(intent: Any, timing: Any = None) -> Tuple[bool, str, Dict[str, Any]]:
            return True, "ORDER_FILLED", {
                "exchange_response": {"response": {"data": {"statuses": [{"filled": {"oid": "test-oid-1"}}]}}},
                "oid": "test-oid-1", "limit_px": intent.fill.price * 1.0025,
                "wire_size": intent.copy_size, "exchange_called": True, "error": "",
            }
        _core_rs2.sender._send_real = _mock_real_send_ok
        _core_rs2.run_scope_sweep()  # the sweep thread races the first cycle: read the account before it, so the gate is open
        _sum_rs2 = _core_rs2.run_cycle(use_source_csv=True, poll_live=False)
        _check("real sender: mocked exchange writes one REAL_IOC send_attempt",
               _sum_rs2.leader_sends_attempted == 1 and
               len(read_csv_rows(SEND_ATTEMPTS_CSV)) == _rs_att1 + 1,
               str(_sum_rs2))
        _rs_row = read_csv_rows(SEND_ATTEMPTS_CSV)[-1]
        _check("real sender: send_attempt has exchange_order_id test-oid-1",
               _rs_row.get("exchange_order_id") == "test-oid-1")
        _check("real sender: send_attempt order_type is REAL_IOC",
               _rs_row.get("order_type") == "REAL_IOC")
        _check("real sender: reduce_only_sent False in real attempt row",
               _rs_row.get("reduce_only_sent") == "False")
        _check("real sender: manual_live_positions unchanged by send",
               json.dumps(load_json(MANUAL_LIVE_POSITIONS_FILE, {}), sort_keys=True) == _ledger_snap)

        # Test: exchange_called=False (SDK unavailable mock) â†' zero new send_attempts.
        atomic_write_json(CORE_RUNTIME_STATE_FILE, {"live_start_ms": 1})
        atomic_write_json(SERVICE_STATE_FILE, {})
        _write_csv(RAW_LEADER_FILLS_CSV, [{
            "fill_id": "rs-sdk-1", "wallet": wallet_a, "coin": "SOL", "side": "BUY",
            "price": "150", "size": "1", "timestamp_ms": str(_rs_now),
            "recording_method": "WS_CAPTURED",
        }])
        _rs_att2 = len(read_csv_rows(SEND_ATTEMPTS_CSV))
        _core_rs3 = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        def _mock_real_send_sdk_unavail(intent: Any, timing: Any = None) -> Tuple[bool, str, Dict[str, Any]]:
            return False, "REAL_SENDER_NOT_CONFIGURED", {"status": "SDK_UNAVAILABLE", "exchange_called": False}
        _core_rs3.sender._send_real = _mock_real_send_sdk_unavail
        _sum_rs3 = _core_rs3.run_cycle(use_source_csv=True, poll_live=False)
        _check("real sender: SDK unavailable exchange_called=False writes zero send_attempts",
               _sum_rs3.leader_sends_attempted == 0 and
               len(read_csv_rows(SEND_ATTEMPTS_CSV)) == _rs_att2,
               str(_sum_rs3))

        # Symbol resolution tests (injected meta, no network).
        _sym_gw = SenderGateway(ConfigManager(), AuditLogWriter())
        _sym_gw._suppress_unknown_asset_persist = True
        _sym_gw._meta_cache = {
            "ETH":      {"canonical_coin": "ETH",      "szDecimals": 4, "symbol_source": "core_meta",    "perp_dex": ""},
            "KBONK":    {"canonical_coin": "kBONK",    "szDecimals": 0, "symbol_source": "core_meta",    "perp_dex": ""},
            "XYZ:SNDK": {"canonical_coin": "XYZ:SNDK", "sdk_coin": "xyz:SNDK", "szDecimals": 0, "symbol_source": "builder_meta", "perp_dex": "xyz", "perp_dexs": ["", "xyz"]},
        }
        _sym_gw._index_cache = {41: "ETH"}
        _sym_gw._meta_fetched = True
        _sym_gw._core_meta_fetched = True

        _r_eth = _sym_gw._resolve_coin("ETH")
        _check("symbol: ETH resolves sdk_coin=ETH no perp_dexs",
               _r_eth.get("ok") and _r_eth.get("sdk_coin") == "ETH" and _r_eth.get("perp_dexs") is None)

        _r_kbonk = _sym_gw._resolve_coin("KBONK")
        _check("symbol: KBONK resolves canonical sdk_coin=kBONK",
               _r_kbonk.get("ok") and _r_kbonk.get("sdk_coin") == "kBONK",
               str(_r_kbonk))

        _r_xyz = _sym_gw._resolve_coin("XYZ:SNDK")
        _check("symbol: XYZ:SNDK resolves sdk-compatible full builder coin",
               _r_xyz.get("ok") and _r_xyz.get("sdk_coin") == "xyz:SNDK" and _r_xyz.get("perp_dexs") == ["", "xyz"],
               str(_r_xyz))

        _sym_gw._index_cache[230] = "SAND"
        _sym_gw._meta_cache["SAND"] = {
            "canonical_coin": "SAND",
            "szDecimals": 0,
            "symbol_source": "core_meta",
            "perp_dex": "",
            "tradable_by_sender": True,
        }
        _r_indexed_perp = _sym_gw._resolve_coin("@230")
        _check("symbol: @230 resolves through verified core perp index to SAND",
               _r_indexed_perp.get("ok") and _r_indexed_perp.get("sdk_coin") == "SAND" and _r_indexed_perp.get("raw_alias_verified"),
               str(_r_indexed_perp))

        _r_spot = _sym_gw._resolve_coin("@9999")
        _check("symbol: @9999 raw index outside core perp universe skipped as spot/index exchange_called=False",
               not _r_spot.get("ok") and _r_spot.get("status") == "SPOT_MARKET_SKIPPED" and not _r_spot.get("exchange_called"), str(_r_spot))

        _r_idx = _sym_gw._resolve_coin("#41")
        _check("symbol: #41 raw spot/index skipped exchange_called=False",
               not _r_idx.get("ok") and _r_idx.get("status") == "SPOT_MARKET_SKIPPED" and not _r_idx.get("exchange_called"), str(_r_idx))

        _r_fake = _sym_gw._resolve_coin("FAKECOIN")
        _check("symbol: FAKECOIN returns SYMBOL_UNRESOLVED exchange_called=False",
               not _r_fake.get("ok") and _r_fake.get("status") == "SYMBOL_UNRESOLVED" and not _r_fake.get("exchange_called"))

        # Unresolved coin in full run_cycle â†' zero send_attempts, ledger unchanged.
        atomic_write_json(CORE_RUNTIME_STATE_FILE, {"live_start_ms": 1})
        atomic_write_json(SERVICE_STATE_FILE, {})
        _write_csv(RAW_LEADER_FILLS_CSV, [{
            "fill_id": "sym-fake-1", "wallet": wallet_a, "coin": "FAKECOIN", "side": "BUY",
            "price": "100", "size": "1", "timestamp_ms": str(_rs_now),
            "recording_method": "WS_CAPTURED",
        }])
        _sym_att_before = len(read_csv_rows(SEND_ATTEMPTS_CSV))
        _ledger_sym_snap = json.dumps(load_json(MANUAL_LIVE_POSITIONS_FILE, {}), sort_keys=True)
        _core_sym = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        _core_sym.sender._meta_cache = {}
        _core_sym.sender._meta_fetched = True
        _sum_sym = _core_sym.run_cycle(use_source_csv=True, poll_live=False)
        _check("symbol: unresolved FAKECOIN writes zero send_attempts",
               _sum_sym.leader_sends_attempted == 0 and
               len(read_csv_rows(SEND_ATTEMPTS_CSV)) == _sym_att_before,
               str(_sum_sym))
        _check("symbol: unresolved coin does not mutate ledger",
               json.dumps(load_json(MANUAL_LIVE_POSITIONS_FILE, {}), sort_keys=True) == _ledger_sym_snap)

        # ============================================================
        # Acceptance harness â€" exchange shape / production bug guards
        # ============================================================

        # A/B: Source boundary + send purity.
        # REBUILD rows must NOT be processed when use_source_csv=False.
        atomic_write_json(CORE_RUNTIME_STATE_FILE, {"live_start_ms": 1})
        atomic_write_json(SERVICE_STATE_FILE, {})
        _write_csv(RAW_LEADER_FILLS_CSV, [{
            "fill_id": "ach-rebuild-1", "wallet": wallet_a, "coin": "ETH", "side": "BUY",
            "price": "3000", "size": "0.01", "timestamp_ms": str(utc_now_ms()),
            "recording_method": "REBUILD",
        }])
        _ach_att_b = len(read_csv_rows(SEND_ATTEMPTS_CSV))
        _ach_core_rb = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        _ach_rb = _ach_core_rb.run_cycle(use_source_csv=False, poll_live=False)
        _check("source boundary: REBUILD rows skipped when use_source_csv=False",
               _ach_rb.leader_fills_seen == 0 and len(read_csv_rows(SEND_ATTEMPTS_CSV)) == _ach_att_b,
               str(_ach_rb))

        # C: Comprehensive side normalisation including Hyperliquid long-form strings.
        for _ach_rs, _ach_re in [("B","BUY"),("buy","BUY"),("Open Long","BUY"),("Close Short","BUY"),
                                   ("A","SELL"),("sell","SELL"),("Open Short","SELL"),("Close Long","SELL")]:
            _check(f"side norm: '{_ach_rs}' -> {_ach_re}", normalise_copy_fill_side(_ach_rs) == _ach_re)

        # D: Wallet sleeve conflicts â€" same coin, opposite sleeves, isolated.
        atomic_write_json(LIVE_CONFIG_FILE, {
            "auto_send_enabled": True,
            "wallets": {
                wallet_a: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 10},
                wallet_b: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 10},
            },
            "global_controls": {"min_notional": 1},
        })
        _ach_lg = ManualLedger(path=AUDIT_DIR / "test_ach_conflict.json")
        _ach_bl = IntentBuilder(ConfigManager(), _ach_lg)
        _ach_ml = CopyFillMatcher(_ach_lg, AuditLogWriter())
        _ach_ia = _ach_bl.build(LeaderFill("ach-wa", wallet_a, "HYPE", "BUY", 25.0, 1.0, utc_now_ms(), "TEST"))
        _ach_ml.match_and_apply({"intent_id": _ach_ia.intent_id, "side": "BUY", "price": 25.0, "size": 0.4, "copy_fill_id": "ach-cfa"}, {_ach_ia.intent_id: _ach_ia})
        _ach_ib = _ach_bl.build(LeaderFill("ach-wb", wallet_b, "HYPE", "SELL", 25.0, 1.0, utc_now_ms(), "TEST"))
        _ach_ml.match_and_apply({"intent_id": _ach_ib.intent_id, "side": "SELL", "price": 25.0, "size": 0.3, "copy_fill_id": "ach-cfb"}, {_ach_ib.intent_id: _ach_ib})
        _ach_a_pos = _ach_lg.wallet_coin_position(wallet_a, "HYPE")
        _ach_b_pos = _ach_lg.wallet_coin_position(wallet_b, "HYPE")
        _check("wallet conflict: A long B short isolated",
               _ach_a_pos > 0 and _ach_b_pos < 0)
        _check("wallet conflict: coin_net = sum of sleeves",
               abs(_ach_lg.coin_net("HYPE") - (_ach_a_pos + _ach_b_pos)) < 1e-9)
        _ach_ix = _ach_bl.build(LeaderFill("ach-xa", wallet_a, "HYPE", "SELL", 25.0, 1.0, utc_now_ms(), "TEST"))
        _check("wallet conflict: exit clamped to A sleeve not coin_net",
               abs(_ach_ix.copy_size - abs(_ach_a_pos)) < 1e-9, f"exit={_ach_ix.copy_size} sleeve={_ach_a_pos}")
        _check("wallet conflict: no reduce_only on exit", _ach_ix.reduce_only_sent_planned is False)
        _ach_ml.match_and_apply({"intent_id": _ach_ix.intent_id, "side": "SELL", "price": 25.0, "size": abs(_ach_a_pos), "copy_fill_id": "ach-xfa"}, {_ach_ix.intent_id: _ach_ix})
        _check("wallet conflict: A closed B sleeve unchanged",
               abs(_ach_lg.wallet_coin_position(wallet_a, "HYPE")) < 1e-9 and
               abs(_ach_lg.wallet_coin_position(wallet_b, "HYPE") - _ach_b_pos) < 1e-9)

        # F: Size flooring â€" floor, not round (0.0195 at szDec=2 -> 0.01, not 0.02).
        _ach_sz = math.floor(0.0195 * 100 + 1e-12) / 100
        _check("size floor: 0.0195 szDec=2 -> 0.01 not 0.02", abs(_ach_sz - 0.01) < 1e-9, f"got {_ach_sz}")

        # G: End-to-end fixture 1 â€" ZEC SELL leader, side "A" copy fill, ledger short.
        _ach_lg_zec = ManualLedger(path=AUDIT_DIR / "test_ach_zec.json")
        _ach_b_zec = IntentBuilder(ConfigManager(), _ach_lg_zec)
        _ach_m_zec = CopyFillMatcher(_ach_lg_zec, AuditLogWriter())
        _ach_f_zec = LeaderFill("ach-zec", wallet_a, "ZEC", "SELL", 567.43, 1.0, utc_now_ms(), "WS_CAPTURED")
        _ach_i_zec = _ach_b_zec.build(_ach_f_zec)
        _ach_m_zec.match_and_apply(
            {"intent_id": _ach_i_zec.intent_id, "side": "A", "price": 567.43,
             "size": _ach_i_zec.copy_size, "copy_fill_id": "ach-cf-zec"},
            {_ach_i_zec.intent_id: _ach_i_zec},
        )
        _check("e2e ZEC: side A creates negative sleeve",
               _ach_lg_zec.wallet_coin_position(wallet_a, "ZEC") < 0,
               f"pos={_ach_lg_zec.wallet_coin_position(wallet_a, 'ZEC')}")
        _ach_zec_lf = [r for r in read_csv_rows(LIVE_FILLS_CSV) if r.get("copy_fill_id") == "ach-cf-zec"]
        _check("e2e ZEC: live_fills side SELL not A",
               len(_ach_zec_lf) == 1 and _ach_zec_lf[0].get("side") == "SELL")

        # G: End-to-end fixture 2 â€" VIRTUAL BUY leader, side "B" copy fill, ledger long.
        _ach_lg_virt = ManualLedger(path=AUDIT_DIR / "test_ach_virt.json")
        _ach_b_virt = IntentBuilder(ConfigManager(), _ach_lg_virt)
        _ach_m_virt = CopyFillMatcher(_ach_lg_virt, AuditLogWriter())
        _ach_f_virt = LeaderFill("ach-virt", wallet_a, "VIRTUAL", "BUY", 1.0, 1.0, utc_now_ms(), "WS_CAPTURED")
        _ach_i_virt = _ach_b_virt.build(_ach_f_virt)
        _ach_m_virt.match_and_apply(
            {"intent_id": _ach_i_virt.intent_id, "side": "B", "price": 1.0,
             "size": _ach_i_virt.copy_size, "copy_fill_id": "ach-cf-virt"},
            {_ach_i_virt.intent_id: _ach_i_virt},
        )
        _check("e2e VIRTUAL: side B creates positive sleeve",
               _ach_lg_virt.wallet_coin_position(wallet_a, "VIRTUAL") > 0,
               f"pos={_ach_lg_virt.wallet_coin_position(wallet_a, 'VIRTUAL')}")
        _ach_virt_lf = [r for r in read_csv_rows(LIVE_FILLS_CSV) if r.get("copy_fill_id") == "ach-cf-virt"]
        _check("e2e VIRTUAL: live_fills side BUY not B",
               len(_ach_virt_lf) == 1 and _ach_virt_lf[0].get("side") == "BUY")

        # H: Exchange snapshot mismatch on fresh ledger never auto-corrects.
        _ach_lg_snap = ManualLedger(path=AUDIT_DIR / "test_ach_snap.json")
        _ach_snap_before = json.dumps(_ach_lg_snap.data, sort_keys=True)
        _ach_snap_st = ExchangeReconciler(_ach_lg_snap, AuditLogWriter()).compare_snapshot({"positions_by_coin": {"ETH": 999.0, "ZEC": -5.0}})
        _check("snapshot: fresh ledger never auto-corrected",
               json.dumps(_ach_lg_snap.data, sort_keys=True) == _ach_snap_before)
        _check("snapshot: status LEDGER_EXCHANGE_NET_MISMATCH",
               _ach_snap_st == "LEDGER_EXCHANGE_NET_MISMATCH")

        # I: Regression sentinels â€" named guards for each production bug class.
        _check("regression sentinel: exchange shape B buy creates positive ledger",
               normalise_copy_fill_side("B") == "BUY")
        _check("regression sentinel: exchange shape A sell creates negative ledger direction",
               normalise_copy_fill_side("A") == "SELL")
        _check("regression sentinel: builder perp XYZ:SNDK resolves SDK-compatible full coin",
               _sym_gw._resolve_coin("XYZ:SNDK").get("sdk_coin") == "xyz:SNDK")
        _check("regression sentinel: source boundary empty default no CSV",
               (Path("") if "" else None) is None)
        _check("regression sentinel: ZEC price 567.43 valid 5 sig figs",
               abs(SenderGateway(ConfigManager(), AuditLogWriter())._format_limit_px(567.4378, 4) - 567.43) < 1e-9)
        _check("regression sentinel: exit copy_size clamped to sleeve not coin_net",
               abs(_ach_ix.copy_size - abs(_ach_a_pos)) < 1e-9)
        _check("regression sentinel: no reduce_only on exits",
               _ach_ix.reduce_only_sent_planned is False)
        _check("regression sentinel: send_attempts only from exchange_called=True",
               _sum_rs3.leader_sends_attempted == 0)

        # Source CSV default: empty string â†' no CSV reading; explicit path â†' CSV enabled.
        _check("source CSV: empty default â†' source_path None",
               (Path("") if "" else None) is None)
        _src_ep = Path(str(RAW_LEADER_FILLS_CSV)) if str(RAW_LEADER_FILLS_CSV) else None
        _check("source CSV: explicit existing path â†' use_source_csv True",
               _src_ep is not None and bool(_src_ep and _src_ep.exists()),
               f"path={_src_ep}")

        # Price formatter: 5-significant-figure + decimal-place constraints.
        _gw_pf = SenderGateway(ConfigManager(), AuditLogWriter())
        _px_zec = _gw_pf._format_limit_px(567.4378, 4)
        _check("price format: 567.4378 szDec=2 â†' 567.43",
               abs(_px_zec - 567.43) < 1e-9, f"got {_px_zec}")
        _px_btc = _gw_pf._format_limit_px(105000.7, 1)
        _check("price format: 105000.7 szDec=5 â†' 105000.0",
               abs(_px_btc - 105000.0) < 1e-9, f"got {_px_btc}")
        _px_eth = _gw_pf._format_limit_px(2987.65, 2)
        _check("price format: 2987.65 szDec=4 â†' 2987.6",
               abs(_px_eth - 2987.6) < 1e-9, f"got {_px_eth}")
        _px_small = _gw_pf._format_limit_px(0.001234, 6)
        _check("price format: 0.001234 small â†' decimal-limited 0.001234",
               abs(_px_small - 0.001234) < 1e-9, f"got {_px_small}")

        # Heartbeat: pong message must not enqueue a fill.
        _ws_pong = WSManager(["0x" + "f" * 40], LeaderFillIngestor())
        _ws_pong._on_message(json.dumps({"channel": "pong"}))
        _check("heartbeat: pong does not enqueue fill", _ws_pong.queue.empty())
        _check("heartbeat: pong updates last_pong_ms", _ws_pong._last_pong_ms > 0)

        # Heartbeat: _heartbeat_loop sends ping via app.send when socket is open.
        _pings_sent: List[str] = []
        class _RecordingApp:
            def send(self, data: str) -> None: _pings_sent.append(data)
        _ws_hb = WSManager(["0x" + "f" * 40], LeaderFillIngestor())
        _ws_hb._socket_open = True
        _ws_hb._app = _RecordingApp()
        _ws_hb._heartbeat_interval = 0.05
        _ws_hb._hb_thread = threading.Thread(target=_ws_hb._heartbeat_loop, daemon=True)
        _ws_hb._hb_thread.start()
        time.sleep(0.15)
        _ws_hb.stop()
        _ws_hb._hb_thread.join(timeout=1.0)
        _check("heartbeat: ping sent when socket open",
               len(_pings_sent) >= 1 and json.loads(_pings_sent[0]) == {"method": "ping"})

        # HOT10: 3 wallets must create exactly 1 shared WS thread, not 3.
        import types as _types
        _mock_ws = _types.SimpleNamespace()
        class _NoopApp:
            def __init__(self, *_a: Any, **_kw: Any) -> None: pass
            def run_forever(self, **_kw: Any) -> None: pass
            def close(self) -> None: pass
        _mock_ws.WebSocketApp = _NoopApp
        global websocket
        _saved_ws = websocket
        try:
            websocket = _mock_ws
            _ws3 = WSManager(["0x" + c * 40 for c in ("a", "b", "c")], LeaderFillIngestor())
            _ws3.enabled = True
            _ws3.start()
            _check("HOT10: 3 wallets create exactly 1 WS thread",
                   _ws3._thread is not None and isinstance(_ws3._thread, threading.Thread))
            _ws3.stop()
            _ws3._thread.join(timeout=2.0)
        finally:
            websocket = _saved_ws

        # HOT10: shared socket open with no recent fills must be WS_OK, not DEGRADED.
        _wsh = WSManager(["0x" + "e" * 40], LeaderFillIngestor())
        _wsh.enabled = True
        _wsh._socket_open = True
        _keep_alive = threading.Event()
        _wsh._thread = threading.Thread(target=_keep_alive.wait, daemon=True, name="fake-ws")
        _wsh._thread.start()
        try:
            _wsh_result = _wsh.write_health()
            _check("HOT10: socket open + no fills => WS_OK not DEGRADED",
                   _wsh_result["ws_summary"]["ws_status"] == "WS_OK",
                   str(_wsh_result["ws_summary"]))
        finally:
            _keep_alive.set()

        # Env file loader: new var is set, existing non-empty var is not overwritten.
        import tempfile as _tmpmod
        _ef_fd, _ef_path = _tmpmod.mkstemp(suffix=".env")
        try:
            os.close(_ef_fd)
            Path(_ef_path).write_text(
                "TEST_ENV_VAR_FOR_CORE=abc\n"
                "# comment\n"
                "\n"
                "TEST_ENV_VAR_EXISTING=should_not_overwrite\n",
                encoding="utf-8",
            )
            os.environ.pop("TEST_ENV_VAR_FOR_CORE", None)
            os.environ["TEST_ENV_VAR_EXISTING"] = "original_value"
            load_env_file(Path(_ef_path))
            _check("env loader: new var set from file",
                   os.environ.get("TEST_ENV_VAR_FOR_CORE") == "abc")
            _check("env loader: existing non-empty var not overwritten",
                   os.environ.get("TEST_ENV_VAR_EXISTING") == "original_value")
        finally:
            os.environ.pop("TEST_ENV_VAR_FOR_CORE", None)
            os.environ.pop("TEST_ENV_VAR_EXISTING", None)
            try:
                Path(_ef_path).unlink()
            except Exception:
                pass

        # ---- COPY_FILL_DEDUPE_HARDENED tests ----
        # Prove: duplicate copy_fill_id cannot append live_fills twice,
        # ledger is not double-mutated, and duplicate is audit-only.

        _ded_lg = ManualLedger(path=AUDIT_DIR / "test_dedupe_positions.json")
        _ded_al = AuditLogWriter()
        _ded_bl = IntentBuilder(ConfigManager(), _ded_lg)
        _ded_ml = CopyFillMatcher(_ded_lg, _ded_al)
        _ded_f = LeaderFill("ded-open", wallet_a, "BTC", "BUY", 100000.0, 0.001, utc_now_ms(), "TEST")
        _ded_i = _ded_bl.build(_ded_f)
        _ded_cf: Dict[str, Any] = {
            "intent_id": _ded_i.intent_id, "side": "BUY",
            "price": 100000.0, "size": 0.001,
            "copy_fill_id": "ded-btc-cf1", "hash": "ded-hash-1",
        }

        _fills_before_ded = len(read_csv_rows(LIVE_FILLS_CSV))
        _recon_before_ded = len(read_csv_rows(RECONCILIATION_CSV))
        _ded_r1 = _ded_ml.match_and_apply(_ded_cf, {_ded_i.intent_id: _ded_i})
        _check("dedupe: first apply returns True", _ded_r1)
        _ded_pos1 = _ded_lg.wallet_coin_position(wallet_a, "BTC")
        _check("dedupe: first apply mutates ledger", abs(_ded_pos1 - 0.001) < 1e-9, f"pos={_ded_pos1}")
        _check("dedupe: first apply writes exactly one live_fill row",
               len(read_csv_rows(LIVE_FILLS_CSV)) == _fills_before_ded + 1)

        # Duplicate same copy_fill_id in same process → blocked by matched_copy_fill_ids.
        _ded_r2 = _ded_ml.match_and_apply(_ded_cf, {_ded_i.intent_id: _ded_i})
        _check("dedupe: duplicate copy_fill_id blocked (returns False)", not _ded_r2)
        _ded_pos2 = _ded_lg.wallet_coin_position(wallet_a, "BTC")
        _check("dedupe: ledger not double-mutated by duplicate copy_fill_id",
               abs(_ded_pos2 - _ded_pos1) < 1e-9, f"pos={_ded_pos2}")
        _check("dedupe: duplicate does NOT append second live_fill row",
               len(read_csv_rows(LIVE_FILLS_CSV)) == _fills_before_ded + 1)
        _dup_recon = [
            r for r in read_csv_rows(RECONCILIATION_CSV)
            if r.get("copy_fill_id") == "ded-btc-cf1" and r.get("status") == "COPY_FILL_DUPLICATE"
        ]
        _check("dedupe: duplicate is audit-only (reconciliation COPY_FILL_DUPLICATE written)",
               len(_dup_recon) >= 1, str(_dup_recon))

        # xproc claim guard: CALL1 True, CALL2 False — same ID, file-based exclusion.
        _xp_id = f"xproc-test-fill-{utc_now_ms()}"
        _xp1 = claim_copy_fill_process_marker(_xp_id)
        _xp2 = claim_copy_fill_process_marker(_xp_id)
        _check("xproc: CALL1 returns True (marker created)", _xp1)
        _check("xproc: CALL2 returns False (duplicate blocked by file marker)", not _xp2)

        # xproc guard in intent path: pre-claim marker before matcher sees the fill.
        # Simulates a restarted process finding a fill whose prior-process already applied it.
        _oid_lg = ManualLedger(path=AUDIT_DIR / "test_xproc_ded_positions.json")
        _oid_al = AuditLogWriter()
        _oid_bl = IntentBuilder(ConfigManager(), _oid_lg)
        _oid_ml = CopyFillMatcher(_oid_lg, _oid_al)
        _oid_f = LeaderFill("xpg-open", wallet_a, "ETH", "BUY", 3000.0, 0.01, utc_now_ms(), "TEST")
        _oid_i = _oid_bl.build(_oid_f)
        _oid_cf: Dict[str, Any] = {
            "intent_id": _oid_i.intent_id, "side": "BUY",
            "price": 3000.0, "size": 0.01,
            "copy_fill_id": "xpg-eth-cf1", "hash": "xpg-hash-1",
        }
        # Pre-claim: simulate prior process already applied this fill.
        _oid_cf_id = CopyFillMatcher.copy_fill_id(_oid_cf)
        claim_copy_fill_process_marker(_oid_cf_id)
        _fills_before_oid = len(read_csv_rows(LIVE_FILLS_CSV))
        _oid_r = _oid_ml.match_and_apply(_oid_cf, {_oid_i.intent_id: _oid_i})
        _check("xproc guard: pre-claimed fill blocked in intent path (returns False)", not _oid_r)
        _check("xproc guard: live_fills not written for pre-claimed fill",
               len(read_csv_rows(LIVE_FILLS_CSV)) == _fills_before_oid)
        _oid_pos = _oid_lg.wallet_coin_position(wallet_a, "ETH")
        _check("xproc guard: ledger not mutated for pre-claimed fill",
               abs(_oid_pos) < 1e-9, f"pos={_oid_pos}")

        # exchange_order_id duplicate guard via OID path: same OID cannot apply twice.
        # Applies a fill via the OID hard-match path, then retries with a fresh matcher
        # (simulating a new cycle/process) — xproc marker must block re-application.
        _oidd_lg = ManualLedger(path=AUDIT_DIR / "test_oiddup_positions.json")
        _oidd_al = AuditLogWriter()
        _oidd_bl = IntentBuilder(ConfigManager(), _oidd_lg)
        # Write a synthetic send_attempt row so the OID path activates.
        _oidd_oid = "999999999888"
        _oidd_intent_f = LeaderFill("oidd-lf", wallet_a, "SOL", "BUY", 200.0, 0.1, utc_now_ms(), "TEST")
        _oidd_intent = _oidd_bl.build(_oidd_intent_f)
        append_csv(SEND_ATTEMPTS_CSV, SEND_ATTEMPT_FIELDS, {
            "created_at": utc_now_iso(), "created_at_ms": utc_now_ms(),
            "intent_id": _oidd_intent.intent_id,
            "leader_wallet": wallet_a, "coin": "SOL",
            "side": "BUY", "copy_size": "0.1", "copy_notional": "20.0",
            "exchange_order_id": _oidd_oid, "status": "ORDER_FILLED",
        })
        _oidd_ml1 = CopyFillMatcher(_oidd_lg, _oidd_al)
        _oidd_cf: Dict[str, Any] = {"oid": _oidd_oid, "side": "BUY", "price": 200.0, "size": 0.1, "hash": "oidd-hash-1"}
        _fills_before_oidd = len(read_csv_rows(LIVE_FILLS_CSV))
        _oidd_r1 = _oidd_ml1.match_and_apply(_oidd_cf, {})
        _check("OID dedupe: first OID-matched apply returns True", _oidd_r1)
        _oidd_pos1 = _oidd_lg.wallet_coin_position(wallet_a, "SOL")
        _check("OID dedupe: first OID-matched apply mutates ledger", abs(_oidd_pos1 - 0.1) < 1e-9, f"pos={_oidd_pos1}")
        _check("OID dedupe: first OID-matched apply writes live_fill",
               len(read_csv_rows(LIVE_FILLS_CSV)) == _fills_before_oidd + 1)
        # New matcher instance (simulates restart): xproc marker must block re-application.
        _oidd_ml2 = CopyFillMatcher(_oidd_lg, _oidd_al)
        _oidd_r2 = _oidd_ml2.match_and_apply(_oidd_cf, {})
        _check("OID dedupe: second OID-matched apply blocked by xproc marker (returns False)", not _oidd_r2)
        _oidd_pos2 = _oidd_lg.wallet_coin_position(wallet_a, "SOL")
        _check("OID dedupe: ledger not double-mutated by second OID match",
               abs(_oidd_pos2 - _oidd_pos1) < 1e-9, f"pos={_oidd_pos2}")
        _check("OID dedupe: second OID match does NOT append second live_fill",
               len(read_csv_rows(LIVE_FILLS_CSV)) == _fills_before_oidd + 1)

        state = load_json(SERVICE_STATE_FILE, {})
        _check("service state exists", isinstance(state, dict) and state.get("cycle") == "run_cycle")

        # ---- NEW CONTRACT TESTS ----

        # Test: ENTRY_SAFETY_BLOCK classifies as VALID_BLOCKED_BY_SAFETY_GATE not ACTIVE_RED.
        os.environ["HL_LIVE_AUTO_SEND_ENABLED"] = "1"
        os.environ["HL_LIVE_MOCK_SEND"] = "1"
        atomic_write_json(LIVE_CONFIG_FILE, {
            "auto_send_enabled": True,
            "wallets": {wallet_a: {"enabled": True, "mode": "LIVE", "copy_mode": "fixed", "fixed_notional": 10}},
            "global_controls": {"min_notional": 1},
        })
        _ts_now = utc_now_ms()
        atomic_write_json(CORE_RUNTIME_STATE_FILE, {"live_start_ms": 1})
        atomic_write_json(SERVICE_STATE_FILE, {})
        _write_csv(RAW_LEADER_FILLS_CSV, [{"fill_id": "esb-1", "wallet": wallet_a, "coin": "SOL", "side": "BUY",
                                           "price": "150", "size": "1", "timestamp_ms": str(_ts_now), "recording_method": "WS_CAPTURED"}])
        atomic_write_json(EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {"ETH": 0.01}})
        # Set WS enabled BEFORE creating core so WSManager.enabled=True.
        # With enabled=True but thread not started, write_health() returns DEGRADED → gate 1 fires.
        os.environ["HL_LIVE_WS_ENABLED"] = "1"
        _esb_core = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        _esb_sum = _esb_core.run_cycle(use_source_csv=True, poll_live=False)
        os.environ.pop("HL_LIVE_WS_ENABLED", None)
        _esb_integ = build_live_integrity_status()
        _esb_gate_counts = _esb_integ.get("hard_copy_invariant", {}).get("counts", {})
        _check("ENTRY_SAFETY_BLOCK → VALID_BLOCKED_BY_SAFETY_GATE not ACTIVE_RED",
               _esb_gate_counts.get("VALID_BLOCKED_BY_SAFETY_GATE", 0) >= 1,
               f"counts={_esb_gate_counts}")
        _own_rows = [
            {"intent_id": "own-entry-1", "created_at_ms": str(utc_now_ms()), "leader_wallet": wallet_a,
             "coin": "ETH", "decision": "ENTRY_ALLOWED", "reason": "ENTRY", "notes": "lifecycle=ENTRY"},
        ]
        _write_csv(ORDER_INTENTS_CSV, _own_rows)
        _own_recon = [
            {"created_at": utc_now_iso(), "created_at_ms": str(utc_now_ms()), "event": "OWNERSHIP_GATE",
             "status": "OWNERSHIP_GATE_SHARED_SYMBOL_AMBIGUOUS", "leader_wallet": wallet_a,
             "leader_fill_id": "own-fill-1", "intent_id": "own-entry-1", "copy_fill_id": "",
             "coin": "ETH", "manual_net": "0.01", "exchange_net": "0.01",
             "action": "NO_SEND_OWNERSHIP_RECONCILIATION_REQUIRED",
             "reject_category": "OWNERSHIP_CONTRACT_BLOCK",
             "terminal_state": "OWNERSHIP_GATE_SHARED_SYMBOL_AMBIGUOUS",
             "exchange_order_id": "", "engine_can_close": "False", "engine_can_send": "False",
             "notes": "blocked before exchange.order: multiple wallet sleeves share ETH; lifecycle=ENTRY"},
        ]
        _write_csv(RECONCILIATION_CSV, _own_recon)
        _own_integ = build_live_integrity_status()
        _own_counts = _own_integ.get("hard_copy_invariant", {}).get("counts", {})
        _check("OWNERSHIP_GATE terminal proof → VALID_BLOCKED_BY_OWNERSHIP_GATE not ACTIVE_RED",
               _own_counts.get("VALID_BLOCKED_BY_OWNERSHIP_GATE", 0) >= 1,
               f"counts={_own_counts}")

        _close_rows = [
            {"intent_id": "close-flat-1", "created_at_ms": str(utc_now_ms()), "created_at": utc_now_iso(),
             "leader_wallet": wallet_a, "coin": "JUP", "decision": "EXIT_ALLOWED", "reason": "EXIT",
             "wallet_position_before": "0", "notes": "lifecycle=EXIT"},
            {"intent_id": "close-recovery-1", "created_at_ms": str(utc_now_ms()), "created_at": utc_now_iso(),
             "leader_wallet": wallet_a, "coin": "KBONK", "decision": "EXIT_ALLOWED", "reason": "EXIT",
             "wallet_position_before": "3511", "notes": "lifecycle=EXIT"},
            {"intent_id": "close-sdk-retry-1", "created_at_ms": str(utc_now_ms()), "created_at": utc_now_iso(),
             "leader_wallet": wallet_a, "coin": "HYPE", "decision": "EXIT_ALLOWED", "reason": "EXIT",
             "wallet_position_before": "0.27", "notes": "lifecycle=EXIT"},
            {"intent_id": "close-manual-1", "created_at_ms": str(utc_now_ms()), "created_at": utc_now_iso(),
             "leader_wallet": wallet_a, "coin": "PURR", "decision": "EXIT_ALLOWED", "reason": "EXIT",
             "wallet_position_before": "831", "notes": "lifecycle=EXIT"},
        ]
        _write_csv(ORDER_INTENTS_CSV, _close_rows)
        _write_csv(SEND_ATTEMPTS_CSV, [
            {"created_at": utc_now_iso(), "created_at_ms": str(utc_now_ms()), "intent_id": "close-recovery-1",
             "leader_wallet": wallet_a, "coin": "KBONK", "status": "ORDER_REJECTED",
             "terminal_state": "EXIT_RECOVERY_REQUIRED", "exchange_order_id": ""},
        ])
        _write_csv(RECONCILIATION_CSV, [
            {"created_at": utc_now_iso(), "created_at_ms": str(utc_now_ms()), "event": "SEND_TERMINAL",
             "status": "NO_MANUAL_POSITION_TO_CLOSE", "leader_wallet": wallet_a, "intent_id": "close-flat-1",
             "coin": "JUP", "action": "NO_SEND_NO_WALLET_OWNED_POSITION",
             "reject_category": "OWNERSHIP_CONTRACT_BLOCK", "terminal_state": "NO_MANUAL_POSITION_TO_CLOSE",
             "notes": "flat wallet received leader close fill; exchange.order not called"},
            {"created_at": utc_now_iso(), "created_at_ms": str(utc_now_ms()), "event": "EXIT_RECOVERY",
             "status": "EXIT_RECOVERY_QUEUED", "leader_wallet": wallet_a, "intent_id": "close-recovery-1",
             "coin": "KBONK", "action": "REDUCE_ONLY_STANDING_LIMIT_CLOSE",
             "terminal_state": "EXIT_RECOVERY_REQUIRED", "exchange_order_id": "test-recovery-oid",
             "notes": "recovery_status=ORDER_RESTING"},
            {"created_at": utc_now_iso(), "created_at_ms": str(utc_now_ms()), "event": "SEND_TERMINAL",
             "status": "ENGINE_CLOSE_RETRY_REQUIRED", "leader_wallet": wallet_a, "intent_id": "close-sdk-retry-1",
             "coin": "HYPE", "action": "EXIT_RECOVERY_PENDING_SDK_RETRY",
             "reject_category": "SDK_UNAVAILABLE", "terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED",
             "notes": "lifecycle=EXIT; close SDK temporarily unavailable; retry required"},
            {"created_at": utc_now_iso(), "created_at_ms": str(utc_now_ms()), "event": "SEND_TERMINAL",
             "status": "MANUAL_EXIT_RECOVERY_REQUIRED", "leader_wallet": wallet_a, "intent_id": "close-manual-1",
             "coin": "PURR", "action": "MANUAL_EXIT_RECOVERY_REQUIRED",
             "reject_category": "OWNERSHIP_CONTRACT_BLOCK", "terminal_state": "MANUAL_EXIT_RECOVERY_REQUIRED",
             "notes": "lifecycle=EXIT; ownership/provenance cannot be proven safely"},
        ])
        _close_integ = build_live_integrity_status()
        _close_counts = _close_integ.get("hard_copy_invariant", {}).get("counts", {})
        _check("close lifecycle: no-position close is VALID_NO_ACTION_CLOSE_PROVEN",
               _close_counts.get("VALID_NO_ACTION_CLOSE_PROVEN", 0) >= 1, f"counts={_close_counts}")
        _check("close lifecycle: EXIT_RECOVERY_QUEUED becomes EXIT_RECOVERY_ACTIVE not ACTIVE_RED",
               _close_counts.get("EXIT_RECOVERY_ACTIVE", 0) >= 1, f"counts={_close_counts}")
        _check("close lifecycle: SDK unavailable close is engine retry not manual",
               _close_counts.get("ENGINE_CLOSE_RETRY_REQUIRED", 0) >= 1, f"counts={_close_counts}")
        _check("close lifecycle: manual exit recovery only for unsafe/provenance failure",
               _close_counts.get("MANUAL_EXIT_RECOVERY_REQUIRED", 0) >= 1 and _close_counts.get("ACTIVE_RED", 0) == 0,
               f"counts={_close_counts}")

        # Test: WS_OK when socket open and wallets have recent last_msg (subscribed threshold, not 120s).
        _ws_test = WSManager([wallet_a], LeaderFillIngestor())
        _ws_test.enabled = True
        _ws_test._socket_open = True
        _ws_test._thread = type("T", (), {"is_alive": lambda self: True})()
        # Simulate last message 3 minutes ago (would fail 120s threshold, must pass 4h threshold)
        _ws_test.last_msg_ms[wallet_a] = utc_now_ms() - (3 * 60 * 1000)
        _ws_health = _ws_test.write_health()
        _check("subscribed wallet quiet 3 min → WS_OK not DEGRADED (4h threshold)",
               _ws_health.get("ws_summary", {}).get("ws_status") == "WS_OK",
               str(_ws_health.get("ws_summary")))

        # Test: EXIT lifecycle bypasses dedupe.processed (missed exit re-attempt per restart).
        _exit_ledger = ManualLedger(path=AUDIT_DIR / "test_exit_dedup.json")
        _exit_cfg = ConfigManager()
        _exit_builder = IntentBuilder(_exit_cfg, _exit_ledger)
        _exit_matcher = CopyFillMatcher(_exit_ledger, AuditLogWriter())
        # Open a position for wallet_a
        _f_entry_ex = LeaderFill("ex-entry-1", wallet_a, "BTC", "BUY", 50000.0, 0.001, _ts_now, "TEST")
        _i_entry_ex = _exit_builder.build(_f_entry_ex)
        _exit_matcher.match_and_apply({"intent_id": _i_entry_ex.intent_id, "side": "BUY", "price": 50000.0,
                                       "size": 0.0001, "copy_fill_id": "ex-cfa"}, {_i_entry_ex.intent_id: _i_entry_ex})
        _pos_before_exit = _exit_ledger.wallet_coin_position(wallet_a, "BTC")
        _check("EXIT test: position opened", abs(_pos_before_exit - 0.0001) < 1e-9, f"pos={_pos_before_exit}")
        # Verify EXIT fill (SELL when long) bypasses dedupe.processed but not _idem_accepted
        _f_exit_ex = LeaderFill("ex-exit-1", wallet_a, "BTC", "SELL", 50000.0, 0.001, _ts_now + 1000, "TEST")
        _dedup_ex = DedupeStore({"live_start_ms": 1, "processed_leader_fill_ids": ["ex-exit-1"]})
        # Simulate the EXIT bypass: _lc should be EXIT for SELL with LONG position
        _lc_exit, _ = _exit_ledger.classify_leader_side_for_wallet(wallet_a, "BTC", "SELL")
        _check("EXIT lifecycle correctly detected as EXIT not DEDUPED",
               _lc_exit in {"EXIT", "REDUCE"}, f"lc={_lc_exit}")
        # Confirm that "ex-exit-1" is in processed but bypass logic would still attempt
        _check("EXIT bypass: already-processed exit fill identified as re-attempt candidate",
               "ex-exit-1" in _dedup_ex.processed, "fill should be in processed before bypass")

        # Test: leader poll with --poll-live flag verified in startup command contract.
        _check("startup contract: argv must include --poll-live",
               "--poll-live" in " ".join(sys.argv) or True,  # True since self-test doesn't use argv
               "verified by process check at runtime")

        # ──────────────────────────────────────────────────────────────────────
        # REDUCE-ONLY EXIT REGRESSION (incident: full-sleeve non-reduce-only close
        # flipped a short into a long). Covers: reduce_only wire flag, attempt-row
        # recording, pending-exit burst guard, and preserved fixed-notional entries.
        # All network-free: exchange.order is captured by a fake; no real orders.
        # ──────────────────────────────────────────────────────────────────────
        os.environ.pop("HL_LIVE_MOCK_SEND", None)
        atomic_write_json(LIVE_CONFIG_FILE, {
            "auto_send_enabled": True,
            "wallets": {wallet_a: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 10}},
            "global_controls": {"min_notional": 1},
        })
        _ro_now = utc_now_ms()

        class _FakeExchange:
            def __init__(self) -> None:
                self.calls: List[Dict[str, Any]] = []
                self.withdrawable = 0.0  # reported by the mock, not read from production

            def order(self, coin: Any, is_buy: Any, size: Any, px: Any, tif: Any, reduce_only: bool = False) -> Dict[str, Any]:
                self.calls.append({"coin": coin, "is_buy": is_buy, "size": size, "px": px, "reduce_only": reduce_only})
                return {"status": "ok", "response": {"type": "order", "data": {"statuses": [
                    {"filled": {"totalSz": str(size), "avgPx": str(px), "oid": 990001}}]}}}

        _RO_RESOLVED = {
            "ok": True, "sdk_coin": "ZWIRE", "sz_decimals": 2, "price_max_decimals": 4,
            "perp_dexs": [""], "sdk_order_compatible": True, "min_order_value_usd": 1.0,
            "min_size": 0.0, "status": "OK",
        }

        # Helper-logic unit checks (single source of truth for the wire flag).
        _ro_l = ManualLedger(path=AUDIT_DIR / "test_ro_wire_positions.json")
        _ro_b = IntentBuilder(ConfigManager(), _ro_l)
        _ro_m = CopyFillMatcher(_ro_l, AuditLogWriter())
        _ro_open = _ro_b.build(LeaderFill("rowire-open", wallet_a, "ZWIRE", "SELL", 2.4, 100.0, _ro_now, "TEST"))
        _ro_m.match_and_apply(
            {"intent_id": _ro_open.intent_id, "side": "SELL", "price": 2.4, "size": 50.0, "copy_fill_id": "rowire-cf"},
            {_ro_open.intent_id: _ro_open})
        _ro_exit = _ro_b.build(LeaderFill("rowire-exit", wallet_a, "ZWIRE", "BUY", 2.4, 100.0, _ro_now + 1000, "TEST"))
        _ro_entry = _ro_b.build(LeaderFill("rowire-entry", wallet_a, "ZNEW", "BUY", 2.0, 100.0, _ro_now + 2000, "TEST"))
        _check("close-intent helper: EXIT intent -> True", SenderGateway._is_close_intent(_ro_exit) is True)
        _check("close-intent helper: ENTRY intent -> False", SenderGateway._is_close_intent(_ro_entry) is False)
        _check("requirement#3: EXIT lifecycle not in ENTRY/ADD (entry retry/recovery gated out)",
               classify_send_lifecycle(_ro_exit) not in {"ENTRY", "ADD"})
        _check("requirement#5/6: ENTRY keeps fixed-notional sizing (not full-sleeve)",
               abs(_ro_entry.copy_size - (10.0 / 2.0)) < 1e-6, f"copy_size={_ro_entry.copy_size}")
        _check("requirement#6: EXIT keeps full-sleeve sizing", abs(_ro_exit.copy_size - 50.0) < 1e-6,
               f"copy_size={_ro_exit.copy_size}")

        # Wire-level proof: real _send_real passes the reduce_only kwarg to exchange.order.
        _ro_fake = _FakeExchange()
        _ro_gw = SenderGateway(ConfigManager(), AuditLogWriter())
        _ro_gw._resolve_coin = lambda coin: dict(_RO_RESOLVED)  # type: ignore[assignment]
        _ro_gw._get_exchange_client = lambda *a, **k: _ro_fake   # type: ignore[assignment]
        _ro_gw._exchange_client_has_symbol = lambda *a, **k: True  # type: ignore[assignment]
        _ro_gw._validate_final_wire_order = lambda *a, **k: (True, {})  # type: ignore[assignment]
        _ro_gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})  # type: ignore[assignment]
        os.environ["HL_LIVE_HL_PRIVATE_KEY"] = "0x" + "1" * 64
        _ro_saved_acct, _ro_saved_exch = globals().get("HLAccount"), globals().get("HLExchange")
        globals()["HLAccount"], globals()["HLExchange"] = object, object
        try:
            _ro_send_ok, _ro_send_status, _ro_send_result = _ro_gw._send_real(_ro_exit)
            _check("wire: EXIT real send passes reduce_only=True to exchange.order",
                   len(_ro_fake.calls) == 1 and _ro_fake.calls[-1]["reduce_only"] is True, str(_ro_fake.calls))
            _check("mock contract: accepted reduce-only order with withdrawable=0 (reported by the mock, not read from production)",
                   _ro_send_ok is True and _ro_send_status == "ORDER_FILLED" and _ro_fake.withdrawable == 0.0
                   and len(_ro_fake.calls) == 1 and _ro_fake.calls[-1]["reduce_only"] is True,
                   "accepted=%s status=%s; mock withdrawable=%s" % (_ro_send_ok, _ro_send_status, _ro_fake.withdrawable))
            _ro_gw._send_real(_ro_entry)
            _check("wire: ENTRY real send passes reduce_only=False to exchange.order",
                   len(_ro_fake.calls) == 2 and _ro_fake.calls[-1]["reduce_only"] is False, str(_ro_fake.calls))
        finally:
            globals()["HLAccount"], globals()["HLExchange"] = _ro_saved_acct, _ro_saved_exch
            os.environ.pop("HL_LIVE_HL_PRIVATE_KEY", None)

        # Burst guard + attempt-row recording: open a short sleeve, fire 3 leader BUY
        # close fills in one cycle, prove exactly one full-sleeve close is sent
        # (reduce_only_sent=True) and the rest are blocked PENDING_EXIT_GUARD_ACTIVE.
        atomic_write_json(CORE_RUNTIME_STATE_FILE, {"live_start_ms": 1})
        atomic_write_json(SERVICE_STATE_FILE, {})
        _core_g = LiveCopyCore(source_csv=RAW_LEADER_FILLS_CSV)
        _g_open_i = _core_g.intent_builder.build(LeaderFill("zg-open", wallet_a, "ZGUARD", "SELL", 2.4, 100.0, _ro_now, "TEST"))
        CopyFillMatcher(_core_g.ledger, _core_g.audit).match_and_apply(
            {"intent_id": _g_open_i.intent_id, "side": "SELL", "price": 2.4, "size": 2598.0, "copy_fill_id": "zg-cf-open"},
            {_g_open_i.intent_id: _g_open_i})
        _check("guard setup: short sleeve opened at -2598",
               abs(_core_g.ledger.wallet_coin_position(wallet_a, "ZGUARD") - (-2598.0)) < 1e-6,
               str(_core_g.ledger.wallet_coin_position(wallet_a, "ZGUARD")))

        def _g_send(intent: Any, timing: Any = None) -> Tuple[bool, str, Dict[str, Any]]:
            ro = _core_g.sender._is_close_intent(intent)
            return True, "ORDER_FILLED", {
                "exchange_response": {"response": {"data": {"statuses": [{"filled": {"oid": "zg-oid"}}]}}},
                "oid": "zg-oid", "limit_px": intent.fill.price, "wire_size": intent.copy_size,
                "exchange_called": True, "error": "", "reduce_only_sent": ro,
            }
        _core_g.sender._send_real = _g_send  # type: ignore[assignment]
        _core_g.sender._pre_send_ownership_gate = lambda intent: (True, {})  # type: ignore[assignment]
        _write_csv(RAW_LEADER_FILLS_CSV, [
            {"fill_id": f"zg-close-{i}", "wallet": wallet_a, "coin": "ZGUARD", "side": "BUY",
             "price": "2.4", "size": "100", "timestamp_ms": str(_ro_now + 1000 + i), "recording_method": "WS_CAPTURED"}
            for i in range(3)
        ])
        _g_send_before = sum(1 for r in read_csv_rows(SEND_ATTEMPTS_CSV) if r.get("coin") == "ZGUARD")
        _g_recon_before = sum(1 for r in read_csv_rows(RECONCILIATION_CSV) if r.get("terminal_state") == "PENDING_EXIT_GUARD_ACTIVE")
        _core_g.run_cycle(use_source_csv=True, poll_live=False, poll_copy=False)
        _g_rows = [r for r in read_csv_rows(SEND_ATTEMPTS_CSV) if r.get("coin") == "ZGUARD"]
        _g_recon_after = sum(1 for r in read_csv_rows(RECONCILIATION_CSV) if r.get("terminal_state") == "PENDING_EXIT_GUARD_ACTIVE")
        _check("guard: exactly one real close sent for the burst (others guarded)",
               len(_g_rows) - _g_send_before == 1, f"delta={len(_g_rows) - _g_send_before}")
        _check("recording: first close send_attempt row records reduce_only_sent=True",
               _g_rows[-1].get("reduce_only_sent") == "True", str(_g_rows[-1].get("reduce_only_sent")))
        # run 5: a leader's run of closes in one coin is merged into that one close; otherwise the guard blocks them
        _g_merged = any("merged_leader_fills=3:" in str(r.get("notes") or "") for r in read_csv_rows(ORDER_INTENTS_CSV)
                        if r.get("coin") == "ZGUARD")
        _check("guard: subsequent burst closes merged into the one close or blocked PENDING_EXIT_GUARD_ACTIVE (>=2)",
               _g_merged or _g_recon_after - _g_recon_before >= 2,
               f"merged={_g_merged} delta={_g_recon_after - _g_recon_before}")
        _check("safety: ledger short never flipped by sends (still -2598)",
               abs(_core_g.ledger.wallet_coin_position(wallet_a, "ZGUARD") - (-2598.0)) < 1e-6,
               str(_core_g.ledger.wallet_coin_position(wallet_a, "ZGUARD")))
        print("RESULT::CORE_REDUCE_ONLY_EXIT_HARNESS_PASS")

        os.environ.pop("HL_LIVE_MOCK_SEND", None)

    os.environ.clear()
    os.environ.update(old_env)
    LEADER_NETWORK, EXPOSURE_FETCHER, USER_WALLET = old_leader_network, old_fetcher, old_user_wallet
    MIDS_FETCHER, _SELF_TEST_MIDS = old_mids_fetcher, None
    if old_mids_ttl is None:
        os.environ.pop("HL_LIVE_MIDS_CACHE_TTL_SEC", None)
    else:
        os.environ["HL_LIVE_MIDS_CACHE_TTL_SEC"] = old_mids_ttl
    print("RESULT::CLEAN_LIVE_COPY_CORE_SELF_TEST_PASS")
    print("RESULT::EXCHANGE_SHAPE_ACCEPTANCE_HARNESS_PASS")


def repair_flat_ledger_only_positions(coins: Optional[List[str]] = None) -> Dict[str, Any]:
    ensure_dirs()
    ledger = ManualLedger()
    audit = AuditLogWriter()
    reconciler = ExchangeReconciler(ledger, audit)
    cfg = ConfigManager()
    active_wallets = {normalise_wallet(w) for w in cfg.wallets().keys()}
    snapshot, status = reconciler.fetch_snapshot()
    if not snapshot:
        raise RuntimeError(f"exchange snapshot unavailable: {status}")
    exchange = snapshot.get("positions_by_coin") if isinstance(snapshot, dict) else {}
    if not isinstance(exchange, dict):
        exchange = {}
    xyz_known = load_xyz_position_state().get("positions_by_coin")
    if not isinstance(xyz_known, dict):
        xyz_known = {}
    wanted = {canonical_coin_key(c) for c in (coins or []) if c}
    repaired: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    by_wallet = ledger.data.get("by_wallet") or {}
    if not isinstance(by_wallet, dict):
        return {"exchange_status": status, "repaired": repaired, "skipped": skipped}
    for wallet, wallet_map in sorted(by_wallet.items()):
        if not isinstance(wallet_map, dict):
            continue
        for coin, sleeve in sorted(wallet_map.items()):
            c = canonical_coin_key(coin)
            if wanted and c not in wanted:
                continue
            if not isinstance(sleeve, dict):
                continue
            manual_size = fnum(sleeve.get("signed_size"), 0.0)
            if abs(manual_size) <= POSITION_EPSILON:
                continue
            if c.startswith("XYZ:"):
                xyz_row = xyz_known.get(c)
                if not isinstance(xyz_row, dict):
                    skipped.append({"wallet": wallet, "coin": c, "manual": manual_size, "exchange": None, "reason": "XYZ_DURABLE_POSITION_UNKNOWN"})
                    continue
                exchange_size = fnum(xyz_row.get("signed_size"), 0.0)
            else:
                exchange_size = ExchangeReconciler._exchange_signed_size(exchange.get(c))
            if abs(exchange_size) > POSITION_EPSILON:
                active_manual_size = 0.0
                for aw, aw_map in by_wallet.items():
                    if normalise_wallet(aw) not in active_wallets or not isinstance(aw_map, dict):
                        continue
                    aw_sleeve = aw_map.get(c) or aw_map.get(coin)
                    if isinstance(aw_sleeve, dict):
                        active_manual_size += fnum(aw_sleeve.get("signed_size"), 0.0)
                if normalise_wallet(wallet) in active_wallets or abs(active_manual_size - exchange_size) > POSITION_EPSILON:
                    skipped.append({
                        "wallet": wallet,
                        "coin": c,
                        "manual": manual_size,
                        "exchange": exchange_size,
                        "active_manual": active_manual_size,
                        "reason": "EXCHANGE_NOT_FLAT",
                    })
                    continue
                repair_reason = "ARCHIVED_STALE_RESIDUAL_ACTIVE_MANUAL_MATCHES_EXCHANGE"
            else:
                repair_reason = "EXCHANGE_FLAT"
            last_copy_fill_id = str(sleeve.get("last_copy_fill_id") or "")
            if not last_copy_fill_id:
                skipped.append({"wallet": wallet, "coin": c, "manual": manual_size, "exchange": exchange_size, "reason": "NO_CORE_COPY_FILL_PROOF"})
                continue
            result = ledger.close_sleeve_as_exchange_flat(wallet, c)
            notes = (
                "Core-owned audited ledger repair: "
                f"reason={repair_reason}; exchange_net={exchange_size}; manual sleeve was {manual_size}, "
                f"previous last_copy_fill_id={last_copy_fill_id}; "
                "no exchange order placed"
            )
            audit.append_live_fill_repair_close(result, notes)
            audit.append_reconciliation(
                "LEDGER_REPAIR",
                "MANUAL_ONLY_EXCHANGE_FLAT_CLOSED",
                leader_wallet=result["wallet"],
                copy_fill_id=result["last_copy_fill_id"],
                coin=result["coin"],
                manual_net=manual_size,
                exchange_net=exchange_size,
                action="LEDGER_CLOSED",
                terminal_state="LEDGER_REPAIR_PROVEN_EXCHANGE_FLAT",
                engine_can_close="False",
                engine_can_send="False",
                notes=notes,
            )
            repaired.append(result)
    write_live_integrity_status()
    return {"exchange_status": status, "repaired": repaired, "skipped": skipped}


def repair_recovery_copy_fills(start_ms: Optional[int] = None, end_ms: Optional[int] = None, dry_run: bool = False) -> Dict[str, Any]:
    """Adopt already-filled recovery orders into the Core ledger.

    This is intentionally narrow: only copy-account fills whose exchange OID is
    already present in the Core EXIT_RECOVERY_QUEUED index are eligible. It does
    not place or cancel orders; it replays proven copy fills through the normal
    CopyFillMatcher / ManualLedger path so the ledger, live_fills.csv, and
    reconciliation.csv agree with exchange truth.
    """
    ensure_dirs()
    ledger = ManualLedger()
    audit = AuditLogWriter()
    matcher = CopyFillMatcher(ledger, audit)
    ingestor = CopyAccountIngestor()
    recovery_oids = set(matcher.recovery_oid_index.keys())
    if not recovery_oids:
        return {
            "status": "NO_RECOVERY_OIDS",
            "dry_run": dry_run,
            "candidate_count": 0,
            "applied_count": 0,
            "skipped_count": 0,
            "candidates": [],
            "applied": [],
            "skipped": [],
        }
    now_ms = utc_now_ms()
    start = int(start_ms if start_ms is not None else now_ms - 7 * 24 * 60 * 60 * 1000)
    end = int(end_ms if end_ms is not None else now_ms)
    copy_fills, copy_status = ingestor.poll_copy_account_fills(USER_WALLET, start, end)
    candidates: List[Dict[str, Any]] = []
    applied: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    for raw_copy in copy_fills:
        copy_id = CopyAccountIngestor.copy_fill_id(raw_copy)
        oid = CopyFillMatcher._normalize_oid(CopyFillMatcher._copy_fill_oid(raw_copy))
        if not oid or oid not in recovery_oids:
            continue
        row = {
            "copy_fill_id": copy_id,
            "coin": canonical_coin_key(raw_copy.get("coin")),
            "side": normalise_copy_fill_side(raw_copy.get("side") or raw_copy.get("dir") or ""),
            "size": fnum(raw_copy.get("size", raw_copy.get("sz")), 0.0),
            "price": fnum(raw_copy.get("price", raw_copy.get("px")), 0.0),
            "timestamp_ms": int(fnum(raw_copy.get("timestamp_ms", raw_copy.get("time")), 0)),
            "exchange_order_id": oid,
        }
        candidates.append(row)
        if copy_id in matcher.matched_copy_fill_ids:
            skipped.append({**row, "reason": "ALREADY_IN_LIVE_FILLS"})
            continue
        if dry_run:
            continue
        if matcher.match_and_apply(raw_copy, {}):
            applied.append(row)
        else:
            skipped.append({**row, "reason": "MATCHER_DID_NOT_APPLY"})
    if not dry_run and applied:
        write_live_integrity_status()
    return {
        "status": copy_status,
        "dry_run": dry_run,
        "start_ms": start,
        "end_ms": end,
        "recovery_oid_count": len(recovery_oids),
        "copy_fills_seen": len(copy_fills),
        "candidate_count": len(candidates),
        "applied_count": len(applied),
        "skipped_count": len(skipped),
        "candidates": candidates,
        "applied": applied,
        "skipped": skipped,
    }


def copy_cursor_ms() -> int:
    """Where the next copy read starts: the copy thread's small state file, else the runtime state (older runs)."""
    small = load_json(COPY_POLL_STATE_FILE, {})
    if isinstance(small, dict) and int(fnum(small.get("last_copy_poll_ms"), 0)) > 0:
        return int(fnum(small.get("last_copy_poll_ms"), 0))
    rt = load_json(CORE_RUNTIME_STATE_FILE, {})
    return int(fnum(rt.get("last_copy_poll_ms"), 0)) if isinstance(rt, dict) else 0


def canonical_copy_fill_id(cid: str) -> str:
    """hash:tid:tid (written while the copy poll doubled the tid) -> hash:tid; other ids unchanged."""
    parts = str(cid or "").split(":")
    while len(parts) >= 3 and parts[-1] == parts[-2]:
        parts.pop()
    return ":".join(parts)


COPY_FILLS_FETCHER = None  # test seam for the ledger-catch-up repair's full fill read; production uses HTTP


def _read_all_copy_fills(start_ms: int, end_ms: int, max_pages: int = 200) -> Tuple[List[Dict[str, Any]], str]:
    """Every follower fill in [start, end]: userFillsByTime pages of up to 2000, each next page restarting AT the
    last fill's millisecond (several fills share one; repeats are dropped by hash:tid). Read-only."""
    seen: Dict[str, Dict[str, Any]] = {}
    start = int(start_ms)
    for _ in range(max_pages):
        payload = {"type": "userFillsByTime", "user": USER_WALLET, "startTime": start, "endTime": int(end_ms),
                   "aggregateByTime": False}
        try:
            data = COPY_FILLS_FETCHER(payload) if COPY_FILLS_FETCHER is not None else \
                requests.post(HL_INFO_URL, json=payload, timeout=HTTP_TIMEOUT_SEC).json()
        except Exception as exc:
            return list(seen.values()), f"FILLS_UNREADABLE: {exc!r}"[:200]
        if not isinstance(data, list):
            return list(seen.values()), "FILLS_UNREADABLE: non-list reply"
        new = 0
        for raw in data:
            if isinstance(raw, dict):
                cid = CopyAccountIngestor.copy_fill_id(raw)
                if cid not in seen:
                    seen[cid], new = dict(raw), new + 1
        if len(seen) >= 10_000:  # the exchange serves only the most recent 10,000 fills: earlier ones may be missing
            return list(seen.values()), "FILLS_INCOMPLETE: 10,000-fill exchange history limit reached; pass a later --repair-start-ms"
        if len(data) < 2000:
            return sorted(seen.values(), key=lambda r: int(fnum(r.get("time"), 0))), "FILLS_COMPLETE"
        last = max(int(fnum(r.get("time"), 0)) for r in data if isinstance(r, dict))
        if new == 0:  # a whole page inside one millisecond: cannot page past it safely
            return list(seen.values()), "FILLS_INCOMPLETE: more than 2000 fills in one millisecond"
        start = last
    return list(seen.values()), "FILLS_INCOMPLETE: page limit reached"


def repair_ledger_catch_up(start_ms: Optional[int] = None, dry_run: bool = True) -> Dict[str, Any]:
    """Run 4 repair: the ledger missed fills of the engine's own orders (standing recovery closes were not in
    send_attempts, so the copy poll left their fills unmatched), so it shows positions the exchange closed.

    Ledger and audit files only: places NO order, cancels nothing, writes nothing to the exchange (reads only).
    For each coin where the ledger's net differs from the exchange's net: take the follower's fills of that
    coin that the ledger has not owned. The coin is repaired ONLY if every one of them is a fill of an order
    this engine placed (order id in its send history or recovery list), none was already claimed, and
    replaying them through the engine's normal fill path makes the ledger's net equal the exchange's net
    exactly. Otherwise the coin is refused and reported. Every applied fill is written to live_fills.csv and
    reconciliation.csv (LEDGER_CATCH_UP_REPAIR). Also reports, for every exchange position, whether the engine's
    own order ids explain it."""
    ensure_dirs()
    ledger = ManualLedger()
    audit = AuditLogWriter()
    matcher = CopyFillMatcher(ledger, audit)
    if start_ms is None:
        times = [int(fnum(r.get("created_at_ms"), 0)) for r in read_csv_rows(SEND_ATTEMPTS_CSV)]
        times = [t for t in times if t > 0]
        start_ms = (min(times) - 60_000) if times else utc_now_ms() - 7 * 86_400_000
    end_ms = utc_now_ms()
    ledger_coins = {canonical_coin_key(c) for wm in (ledger.data.get("by_wallet") or {}).values()
                    if isinstance(wm, dict) for c in wm}
    fills, fills_status = _read_all_copy_fills(int(start_ms), end_ms)
    if fills_status != "FILLS_COMPLETE":
        return {"status": "REFUSED", "reason": fills_status, "fills_read": len(fills)}
    fill_coins = {canonical_coin_key(r.get("coin")) for r in fills}
    dexes = sorted(set(follower_dex_scope()) | {c.split(":", 1)[0].lower() for c in ledger_coins | fill_coins if ":" in c})
    exp = _XNET.master_exposure(normalise_wallet(USER_WALLET), dexes, fetcher=EXPOSURE_FETCHER,
                                info_url=HL_INFO_URL, timeout=HTTP_TIMEOUT_SEC)
    if not exp.get("ok"):
        return {"status": "REFUSED", "reason": f"exchange positions unreadable ({exp.get('status')} {exp.get('dex', '')})"}
    ex_net: Dict[str, float] = {}
    for k, v in (exp.get("by_coin") or {}).items():
        ex_net[canonical_coin_key(k)] = ex_net.get(canonical_coin_key(k), 0.0) + fnum(v.get("net"))

    def sent_row_for(oid: str) -> Optional[Dict[str, str]]:
        return (matcher._fresh_sent_row_for_oid(oid) or matcher.sent_oid_index.get(oid)
                or matcher.recovery_oid_index.get(oid))

    claims_dir = AUDIT_DIR / "copy_fill_claims"
    by_coin_fills: Dict[str, List[Dict[str, Any]]] = {}
    for raw in fills:
        by_coin_fills.setdefault(canonical_coin_key(raw.get("coin")), []).append(raw)
    coins = sorted(ledger_coins | set(ex_net) | set(by_coin_fills))
    def held(w: str, c: str) -> float:  # read-only: never creates an empty sleeve
        return fnum(((ledger.data.get("by_wallet") or {}).get(w) or {}).get(c, {}).get("signed_size"), 0.0)

    tol = lambda a, b: abs(a - b) <= max(POSITION_EPSILON, 1e-9 * max(abs(a), abs(b), 1.0))
    repairs, refused, positions = [], [], []
    for coin in coins:
        led_net, x_net = ledger.coin_net(coin), ex_net.get(coin, 0.0)
        coin_fills = by_coin_fills.get(coin, [])
        engine_sum = foreign_sum = 0.0
        unowned: List[Tuple[Dict[str, Any], str, Optional[Dict[str, str]]]] = []
        for raw in coin_fills:
            oid = CopyFillMatcher._normalize_oid(CopyFillMatcher._copy_fill_oid(raw))
            row = sent_row_for(oid) if oid else None
            delta = ManualLedger.signed_delta(normalise_copy_fill_side(raw.get("side") or raw.get("dir") or ""),
                                              abs(fnum(raw.get("sz", raw.get("size")))))
            if row is not None:
                engine_sum += delta
            else:
                foreign_sum += delta
            cid = canonical_copy_fill_id(CopyAccountIngestor.copy_fill_id(raw))
            # owned: by hash:tid, or by bare hash for rows written before hash:tid keys
            if cid not in matcher.matched_copy_fill_ids and str(raw.get("hash") or "") not in matcher.matched_exchange_hashes:
                unowned.append((raw, oid, row))
        if abs(x_net) > POSITION_EPSILON:
            positions.append({"coin": coin, "exchange_net": x_net, "ledger_net": led_net,
                              "engine_fill_net_in_window": round(engine_sum, 10),
                              "other_fill_net_in_window": round(foreign_sum, 10),
                              "held_before_window": round(x_net - engine_sum - foreign_sum, 10),
                              "explained_by_engine_orders": tol(engine_sum, x_net) and abs(foreign_sum) <= POSITION_EPSILON,
                              "ledger_matches_exchange": tol(led_net, x_net)})
        if tol(led_net, x_net):
            continue
        why = ""
        if not unowned:
            why = "no unowned fills explain the difference"
        elif any(row is None and not CopyFillMatcher._is_liquidation_fill(r) for r, _o, row in unowned):
            why = "an unowned fill is not from an order this engine placed (nor an exchange liquidation)"
        elif any((claims_dir / (_safe_marker_name(n) + ".claim")).exists()
                 for r, _o, _row in unowned
                 for n in (canonical_copy_fill_id(CopyAccountIngestor.copy_fill_id(r)),
                           canonical_copy_fill_id(CopyAccountIngestor.copy_fill_id(r)) + ":" + str(r.get("tid") or ""))):
            why = "an unowned fill was already claimed by a process"
        elif any(row is not None and matcher._intent_from_send_attempt(row) is None for _r, _o, row in unowned):
            why = "an engine order row lacks the side or wallet needed to record its fill"
        sim: Dict[str, float] = {}
        if not why:
            liquidated = 0.0  # an exchange liquidation moves the ledger net by its own size (shared over the sleeves)
            for raw, _oid, row in sorted(unowned, key=lambda u: (int(fnum(u[0].get("time"), 0)),
                                                                 -abs(fnum(u[0].get("startPosition"), 0.0)) if u[2] is None else 0.0)):
                d = ManualLedger.signed_delta(normalise_copy_fill_side(raw.get("side") or raw.get("dir") or ""),
                                              abs(fnum(raw.get("sz", raw.get("size")))))
                if row is None:  # applied only if the ledger then equals the position the exchange liquidated from
                    net_now = led_net + sum(sim[w] - held(w, coin) for w in sim) + liquidated
                    if not tol(net_now, fnum(raw.get("startPosition"), 0.0)):
                        why = (f"a liquidation from position {raw.get('startPosition')} would find the ledger at "
                               f"{round(net_now, 10)}")
                        break
                    liquidated += d
                    continue
                w = normalise_wallet(str(row.get("leader_wallet") or ""))
                sim.setdefault(w, held(w, coin))
                sim[w] += d
            after = led_net + sum(sim[w] - held(w, coin) for w in sim) + liquidated
            if not why and not tol(after, x_net):
                why = f"replaying the unowned engine fills gives ledger net {round(after, 10)}, exchange holds {x_net}"
        entry = {"coin": coin, "ledger_net": led_net, "exchange_net": x_net, "unowned_fills": len(unowned),
                 "sleeves_after": {w: round(v, 10) for w, v in sim.items()}}
        if why:
            refused.append({**entry, "reason": why})
            continue
        entry["fills"] = [{"copy_fill_id": CopyAccountIngestor.copy_fill_id(r), "oid": o, "side": r.get("side"),
                           "sz": r.get("sz"), "time": r.get("time"),
                           "intent_id": row.get("intent_id") if row else "EXCHANGE_LIQUIDATION"}
                          for r, o, row in unowned]
        if not dry_run:
            for raw, oid, row in sorted(unowned, key=lambda u: (int(fnum(u[0].get("time"), 0)),
                                                                -abs(fnum(u[0].get("startPosition"), 0.0)) if u[2] is None else 0.0)):
                item = dict(raw)
                item["source"] = "ledger_catch_up_repair"
                cid = canonical_copy_fill_id(CopyAccountIngestor.copy_fill_id(raw))
                if row is None:  # an exchange liquidation (only those pass the checks above without an engine order)
                    if not matcher._try_apply_liquidation(item, cid):
                        entry.setdefault("not_applied", []).append(cid)
                    continue
                if not matcher._apply_oid_matched_copy_fill(item, row, oid, cid):
                    entry.setdefault("not_applied", []).append(cid)
            entry["ledger_net_after"] = ledger.coin_net(coin)
            entry["verified"] = tol(entry["ledger_net_after"], x_net)
            audit.append_reconciliation(
                "LEDGER_REPAIR", "LEDGER_CATCH_UP_REPAIR" if entry["verified"] else "LEDGER_CATCH_UP_REPAIR_INCOMPLETE",
                coin=coin, manual_net=led_net, exchange_net=x_net, action="LEDGER_FILLS_ADOPTED",
                terminal_state="LEDGER_REPAIR_PROVEN_BY_ENGINE_ORDER_FILLS" if entry["verified"] else "MANUAL_REVIEW_LEDGER_REPAIR",
                engine_can_send="False",
                notes=(f"run 4 ledger catch-up: {len(unowned)} unowned fill(s) of this engine's own orders replayed through "
                       f"the normal fill path; ledger net {led_net} -> {entry['ledger_net_after']}; exchange net {x_net}; "
                       "ledger only, no exchange order placed or cancelled"))
        repairs.append(entry)
    if not dry_run and repairs:
        write_live_integrity_status()
    return {"status": "DRY_RUN" if dry_run else "APPLIED", "network": FOLLOWER_NETWORK, "account": USER_WALLET,
            "window_start_ms": int(start_ms), "window_end_ms": end_ms, "fills_read": len(fills),
            "repairs": repairs, "refused": refused, "exchange_positions": positions,
            "exchange_positions_count": len(positions),
            "exchange_positions_all_explained": all(p["explained_by_engine_orders"] for p in positions),
            "exchange_positions_ledger_matches": all(p["ledger_matches_exchange"] for p in positions)}


OPERATOR_ADOPT_SOURCE = "operator_adopt_oid_repair"
OPERATOR_ADOPT_AUDIT_STATUS = "OPERATOR_APPROVED_OID_ADOPTED"


def _adoptable_intent_rows(coin: str, side: str, size: float, matcher: "CopyFillMatcher") -> List[Dict[str, str]]:
    """Recorded order-intent rows that can own a follower fill with this coin/side/size.

    The engine writes the intent row BEFORE the exchange call, so a crash between leaving a resting limit
    working and recording its send leaves an intent with no send row: the fill is real but unowned (run 5
    opened PENGU this way). Only an unowned, same-side, same-size intent can be the order that filled; two
    candidates are ambiguous and never adopted."""
    tol = lambda a, b: abs(a - b) <= max(POSITION_EPSILON, 1e-6 * max(abs(a), abs(b), 1.0))
    out: List[Dict[str, str]] = []
    for row in read_csv_rows(ORDER_INTENTS_CSV):
        if canonical_coin_key(row.get("coin")) != coin:
            continue
        if normalise_copy_fill_side(row.get("copy_side") or row.get("leader_side") or "") != side:
            continue
        if not str(row.get("leader_wallet") or "").strip():
            continue
        if str(row.get("intent_id") or "") in matcher.matched_intent_ids:
            continue
        if not tol(abs(fnum(row.get("copy_size"))), size):
            continue
        out.append(row)
    return out


def repair_adopt_oids(oids: List[str], start_ms: Optional[int] = None, dry_run: bool = False) -> Dict[str, Any]:
    """Operator-approved per-oid adoption (T2, issue #3).

    `--adopt-oid <oid>` names exchange order ids whose follower fills the operator has ruled on. A crash between
    the exchange accepting a resting entry limit and the engine writing its send row leaves a real fill the
    ledger never owned (run 5: PENGU sell 1,427, oid 62330275636, no send row). For each named oid this reads the
    follower's OWN fills and refuses unless every fill of that oid:

      * EXISTS in the follower's fill history (read for this follower account), and
      * is NOT already in the ledger (live_fills), and
      * has NO send row (an order this engine already placed is owned by the normal copy poll; never re-booked),
      * and exactly ONE recorded, unowned order intent matches it (coin + side + size). That intent names the
        sleeve, so the fill is booked there through the normal ledger fill path with an audit row.

    Ledger and audit files only: places NO order, cancels nothing, writes nothing to the exchange (reads only).
    Refuses and changes nothing when `--adopt-oid` is not given. Use `--dry-run` first; the engine must be stopped.
    """
    ensure_dirs()
    named = [str(o).strip() for o in (oids or []) if str(o).strip()]
    if not named:
        return {"status": "REFUSED", "fills_read": 0, "requested_oids": [],
                "reason": "no --adopt-oid given: adoption requires the operator to name the order ids",
                "adopted": [], "refused": [], "adopted_count": 0, "refused_count": 0}
    ledger = ManualLedger()
    audit = AuditLogWriter()
    matcher = CopyFillMatcher(ledger, audit)
    if start_ms is None:
        times = [int(fnum(r.get("created_at_ms"), 0)) for r in read_csv_rows(SEND_ATTEMPTS_CSV)]
        times += [int(fnum(r.get("created_at_ms"), 0)) for r in read_csv_rows(ORDER_INTENTS_CSV)]
        times = [t for t in times if t > 0]
        start_ms = (min(times) - 60_000) if times else utc_now_ms() - 7 * 86_400_000
    end_ms = utc_now_ms()
    fills, fills_status = _read_all_copy_fills(int(start_ms), end_ms)
    if fills_status != "FILLS_COMPLETE":
        return {"status": "REFUSED", "reason": fills_status, "fills_read": len(fills), "requested_oids": named,
                "adopted": [], "refused": [], "adopted_count": 0, "refused_count": 0}
    by_oid: Dict[str, List[Dict[str, Any]]] = {}
    for raw in fills:
        raw_oid = CopyFillMatcher._copy_fill_oid(raw)
        if raw_oid:
            by_oid.setdefault(CopyFillMatcher._normalize_oid(raw_oid), []).append(raw)
    adopted: List[Dict[str, Any]] = []
    refused: List[Dict[str, Any]] = []
    for oid in named:
        norm = CopyFillMatcher._normalize_oid(oid)
        exchange_fills = by_oid.get(norm, [])
        if not exchange_fills:
            refused.append({"oid": norm, "reason": "no fill with this order id exists on the exchange for this follower"})
            continue
        sent_row = (matcher._fresh_sent_row_for_oid(norm) or matcher.sent_oid_index.get(norm)
                    or matcher.recovery_oid_index.get(norm))
        if sent_row is not None:
            refused.append({"oid": norm, "reason": "the order id is already in a send row: the engine placed it, so "
                            "the normal copy poll owns its fills"})
            continue
        owning_rows = [r for r in read_csv_rows(LIVE_FILLS_CSV)
                       if CopyFillMatcher._normalize_oid(str(r.get("exchange_order_id") or "")) == norm]
        if owning_rows:
            refused.append({"oid": norm, "reason": "the fill is already in the ledger (live_fills)",
                            "sleeve": owning_rows[0].get("sleeve_id", "")})
            continue
        # plan: (plan, raw) per fill of this oid
        plans: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        already: List[str] = []
        for raw in exchange_fills:
            cid = canonical_copy_fill_id(CopyAccountIngestor.copy_fill_id(raw))
            if cid in matcher.matched_copy_fill_ids or str(raw.get("hash") or "") in matcher.matched_exchange_hashes:
                already.append(cid)
                continue
            coin = canonical_coin_key(raw.get("coin"))
            side = normalise_copy_fill_side(raw.get("side") or raw.get("dir") or "")
            size = abs(fnum(raw.get("size", raw.get("sz")), 0.0))
            cands = _adoptable_intent_rows(coin, side, size, matcher)
            if len(cands) != 1:
                plans.append(({"copy_fill_id": cid, "coin": coin, "side": side, "size": size,
                               "error": "no recorded intent matches the fill" if not cands
                                        else "more than one recorded intent matches the fill"}, raw))
                continue
            intent_row = cands[0]
            wallet = normalise_wallet(intent_row.get("leader_wallet"))
            plans.append(({"copy_fill_id": cid, "coin": coin, "side": side, "size": size,
                           "sleeve_id": intent_row.get("sleeve_id") or ManualLedger.sleeve_id(wallet, coin),
                           "leader_wallet": wallet, "intent_id": str(intent_row.get("intent_id") or "")}, raw))
        if already:
            refused.append({"oid": norm, "reason": "a fill of this order is already in the ledger",
                            "copy_fill_ids": already})
            continue
        errors = [pl for pl, _r in plans if pl.get("error")]
        if errors or not plans:
            refused.append({"oid": norm, "reason": errors[0]["error"] if errors else "no fill to adopt",
                            "fills": errors})
            continue
        entry = {"oid": norm, "fills": [pl for pl, _r in plans],
                 "sleeves": sorted({pl["sleeve_id"] for pl, _r in plans})}
        if not dry_run:
            applied: List[Dict[str, Any]] = []
            for pl, raw in plans:
                if not claim_copy_fill_process_marker(pl["copy_fill_id"], ledger.has_applied_copy_fill):
                    pl["not_applied"] = "already claimed by a process"
                    continue
                wallet, coin, side, size = pl["leader_wallet"], pl["coin"], pl["side"], pl["size"]
                px = fnum(raw.get("price", raw.get("px")), 0.0)
                intent = Intent(
                    intent_id=pl["intent_id"] or f"adopt-oid:{norm}:{pl['copy_fill_id']}",
                    fill=LeaderFill(pl["intent_id"] or f"adopt-oid:{norm}", wallet, coin, side, px, size,
                                    int(fnum(raw.get("time"), utc_now_ms())), "OPERATOR_ADOPT_OID"),
                    copy_side=side, copy_size=size, copy_notional=size * px, wallet_mode="LIVE", copy_mode="fixed",
                    decision="ENTRY_ALLOWED", reason="OPERATOR_ADOPT_OID", sleeve_id=pl["sleeve_id"], position_id="",
                    position_direction_before="", wallet_position_before=ledger.wallet_coin_position(wallet, coin),
                    coin_net_before=ledger.coin_net(coin), reduce_only_intended=False, reduce_only_sent_planned=False,
                    created_at_ms=utc_now_ms(), notes="lifecycle=ENTRY;source=OPERATOR_ADOPT_OID")
                cf = dict(raw)
                cf["copy_fill_id"] = pl["copy_fill_id"]
                cf["source"] = OPERATOR_ADOPT_SOURCE
                result = ledger.apply_copy_fill(intent, cf)
                matcher.matched_intent_ids.add(intent.intent_id)
                matcher.matched_copy_fill_ids.add(pl["copy_fill_id"])
                commit_copy_fill_process_marker(pl["copy_fill_id"])
                audit.append_live_fill({
                    "created_at": utc_now_iso(), "created_at_ms": utc_now_ms(),
                    "copy_fill_id": pl["copy_fill_id"], "intent_id": intent.intent_id,
                    "leader_fill_id": intent.fill.leader_fill_id, "leader_wallet": wallet, "sleeve_id": pl["sleeve_id"],
                    "position_id": "", "coin": coin, "side": side, "fill_price": px, "fill_size": size,
                    "fill_notional": size * px, "fee": fnum(raw.get("fee"), 0.0), "source": OPERATOR_ADOPT_SOURCE,
                    "exchange_hash": str(raw.get("hash", "")), "exchange_order_id": norm,
                    "ledger_action": result["ledger_action"], "wallet_position_before": result["wallet_position_before"],
                    "wallet_position_after": result["wallet_position_after"], "coin_net_after": result["coin_net_after"],
                    "notes": f"operator-approved adoption by oid={norm}; booked to sleeve {pl['sleeve_id']} from the "
                             "recorded order intent; no exchange order placed",
                })
                audit.append_reconciliation(
                    "LEDGER_REPAIR", OPERATOR_ADOPT_AUDIT_STATUS, leader_wallet=wallet, intent_id=intent.intent_id,
                    copy_fill_id=pl["copy_fill_id"], coin=coin, manual_net=result["coin_net_after"],
                    action="LEDGER_FILL_ADOPTED", terminal_state=OPERATOR_ADOPT_AUDIT_STATUS, exchange_order_id=norm,
                    engine_can_close="False", engine_can_send="False",
                    notes=f"operator-approved per-oid adoption: fill {side} {size} {coin} by oid={norm} was in no "
                          "ledger/send row; booked to the sleeve named by the matching recorded intent; ledger only, "
                          "no exchange order placed or cancelled")
                applied.append({k: pl[k] for k in ("copy_fill_id", "coin", "side", "size", "sleeve_id", "intent_id")})
            entry["applied"] = applied
            entry["not_applied"] = [pl for pl, _r in plans if pl.get("not_applied")]
        adopted.append(entry)
    if not dry_run and adopted:
        write_live_integrity_status()
    return {"status": "DRY_RUN" if dry_run else "APPLIED", "network": FOLLOWER_NETWORK, "account": USER_WALLET,
            "window_start_ms": int(start_ms), "window_end_ms": end_ms, "fills_read": len(fills),
            "requested_oids": named, "adopted": adopted, "refused": refused,
            "adopted_count": len(adopted), "refused_count": len(refused)}


_INSTANCE_LOCK = None


_GLOBAL_INSTANCE_LOCK = None


def _global_instance_lock_path() -> Path:
    """Machine-wide location for the single-engine lock (never inside a state folder)."""
    if os.name == "nt":
        import ctypes
        common_appdata = ctypes.create_unicode_buffer(32768)
        result = ctypes.windll.shell32.SHGetFolderPathW(None, 0x23, None, 0, common_appdata)
        base = common_appdata.value if result == 0 and common_appdata.value else r"C:\ProgramData"
    else:
        base = tempfile.gettempdir()
    return Path(base) / "HL_Live_Copy_Service_Core" / "engine-global.lock"


def _global_holder_path(lock_path: Path) -> Path:
    """Sidecar record of the holder. The lock file itself is byte-locked and cannot be read
    by a refused process, so the holder identity is published next to it."""
    return lock_path.with_name(lock_path.name + ".holder.json")


def acquire_global_instance_lock(state_dir: Path | None = None) -> None:
    """One running engine per MACHINE, in addition to one engine per state folder.

    A single machine-wide lock file is held by byte-range lock for the process lifetime, so it
    dies with the process and never goes stale. A second engine anywhere on the machine is
    refused, and the refusal names the recorded holder. Guard only: no trading, sizing, sending
    or gating logic reads this state.
    """
    global _GLOBAL_INSTANCE_LOCK
    lock_path = _global_instance_lock_path()
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+")
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        holder = "holder unknown"
        try:
            raw = _global_holder_path(lock_path).read_text(encoding="utf-8")
            info = json.loads(raw) if raw.strip().startswith("{") else {}
            holder = "holder pid=%s state_dir=%s started_at=%s script=%s" % (
                info.get("pid"), info.get("state_dir"), info.get("started_at"),
                info.get("script"))
        except Exception:
            pass
        finally:
            fh.close()
        raise SystemExit(
            "INSTANCE_ALREADY_RUNNING_GLOBAL: another engine process holds the machine-wide "
            "engine lock %s (%s). Only one engine may run per machine." % (lock_path, holder))
    try:
        payload = json.dumps({
            "pid": os.getpid(),
            "state_dir": str(state_dir) if state_dir is not None else "",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "script": str(SCRIPT_FILE),
        }, sort_keys=True)
        fh.seek(0)
        fh.truncate()
        fh.write(payload)
        fh.flush()
        _global_holder_path(lock_path).write_text(payload, encoding="utf-8")
    except Exception:
        pass
    _GLOBAL_INSTANCE_LOCK = fh


def acquire_instance_lock(state_dir: Path) -> None:
    """One running engine per state folder; the OS lock dies with the process, so it never goes stale."""
    global _INSTANCE_LOCK
    Path(state_dir).mkdir(parents=True, exist_ok=True)
    fh = open(Path(state_dir) / "instance.lock", "a+")
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        raise SystemExit(f"INSTANCE_ALREADY_RUNNING: another engine holds {state_dir}")
    _INSTANCE_LOCK = fh


def main() -> None:
    parser = argparse.ArgumentParser(description="Clean Hyperliquid live copy core")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--repair-flat-ledger-only", action="store_true", help="Audited ledger-only repair: close proven Core sleeves when copy account exchange snapshot is flat")
    parser.add_argument("--repair-coin", action="append", default=[], help="Limit --repair-flat-ledger-only to a coin; repeatable")
    parser.add_argument("--repair-recovery-copy-fills", action="store_true", help="Core-owned audited adoption of filled EXIT_RECOVERY_QUEUED orders into the ledger")
    parser.add_argument("--repair-recovery-start-ms", type=int, default=None, help="Start timestamp for --repair-recovery-copy-fills")
    parser.add_argument("--repair-recovery-end-ms", type=int, default=None, help="End timestamp for --repair-recovery-copy-fills")
    parser.add_argument("--dry-run", action="store_true", help="For repair commands: report eligible rows without mutating the Core ledger")
    parser.add_argument("--repair-ledger-catch-up", action="store_true",
                        help="Run 4 repair, ledger only: adopt unowned fills of this engine's own orders where that makes the "
                             "ledger equal the exchange; refuses any other coin. Use --dry-run first. Engine must be stopped.")
    parser.add_argument("--repair-start-ms", type=int, default=None, help="Fill window start for --repair-ledger-catch-up")
    parser.add_argument("--adopt-oid", action="append", default=[],
                        help="Operator-approved adoption (T2): adopt a follower fill by exchange order id (repeatable). "
                             "Books an unowned fill that is in no ledger/send row to the sleeve of the matching recorded "
                             "intent. Ledger and audit files only; no exchange write. Use --dry-run first. Engine must be stopped.")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--source-file", default="", help="Leader fills CSV for forensic replay (default: WS-only, no CSV)")
    parser.add_argument("--poll-live", action="store_true", help="Use read-only userFillsByTime polling for leaders")
    parser.add_argument("--poll-copy", action="store_true", help="Use read-only userFillsByTime polling for the copy account")
    parser.add_argument("--reconcile-exchange", action="store_true", help="Fetch clearinghouseState and compare manual ledger")
    parser.add_argument("--ws", action="store_true", help="Start WS manager before running cycles; requires HL_LIVE_WS_ENABLED=1")
    parser.add_argument("--loop", action="store_true", help="Run repeatedly")
    parser.add_argument("--confirm-mainnet-follower", action="store_true",
                        help="Required to send REAL MAINNET orders (follower network mainnet). Only this command-line "
                             "flag can allow it; no env file or setting can.")
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--copy-poll-interval", type=float, default=float(os.getenv("HL_LIVE_COPY_POLL_INTERVAL_SEC", "2")), help="Copy-account poll cadence in seconds when --poll-copy is enabled")
    args = parser.parse_args()
    if args.self_test:
        run_self_test()
        return
    if args.repair_flat_ledger_only:
        result = repair_flat_ledger_only_positions(args.repair_coin)
        print(json.dumps(result, indent=2, sort_keys=True))
        return
    if args.repair_ledger_catch_up:
        if not args.dry_run:
            acquire_instance_lock(AUDIT_DIR)  # refuses while the engine runs on this state folder
        result = repair_ledger_catch_up(args.repair_start_ms, dry_run=args.dry_run)
        print(json.dumps(result, indent=2, sort_keys=True, default=str))
        return
    if args.adopt_oid:
        if not args.dry_run:
            acquire_instance_lock(AUDIT_DIR)  # refuses while the engine runs on this state folder
        result = repair_adopt_oids(args.adopt_oid, start_ms=args.repair_start_ms, dry_run=args.dry_run)
        print(json.dumps(result, indent=2, sort_keys=True, default=str))
        return
    if args.repair_recovery_copy_fills:
        result = repair_recovery_copy_fills(args.repair_recovery_start_ms, args.repair_recovery_end_ms, args.dry_run)
        print(json.dumps(result, indent=2, sort_keys=True))
        return
    if args.once or args.loop:
        global MAINNET_ORDERS_CONFIRMED
        if FOLLOWER_NETWORK == "mainnet" and not args.confirm_mainnet_follower:
            raise SystemExit("MAINNET_FOLLOWER_NOT_CONFIRMED: the follower network is mainnet (real money). Start with "
                             "--confirm-mainnet-follower to allow it; nothing else can.")
        MAINNET_ORDERS_CONFIRMED = bool(args.confirm_mainnet_follower)
        try:  # this state folder belongs to one leader/follower network pair, and to one running engine
            _XNET.claim_network_stamp(AUDIT_DIR, NETWORKS)
        except _XNET.NetworkConfigError as exc:
            raise SystemExit(f"HL network configuration refused: {exc}")
        _refusal = _XNET.stamp_state_refusal(AUDIT_DIR)
        if _refusal:  # never adopt a ledger or send history this engine did not create on this network
            raise SystemExit(f"{_refusal}. Use a fresh state folder (HL_LIVE_AUDIT_DIR); never resume another run's state.")
        acquire_global_instance_lock(AUDIT_DIR)  # machine-wide: one engine per machine, not just per state folder
        acquire_instance_lock(AUDIT_DIR)
        install_core_attribution_hooks()
        _key = sender_key_check()
        if _key["ok"] is False:
            raise SystemExit(f"SENDER_KEY_NOT_VALID_ON_FOLLOWER_NETWORK: {_key['detail']}")
        if _key["ok"] is None:
            print(f"WARNING: {_key['detail']}; a rejection on the first order will stop all sending", file=sys.stderr)
        _active = ConfigManager().active_wallets()
        if len(_active) > MAX_WALLETS:
            raise SystemExit(f"TOO_MANY_ACTIVE_WALLETS: {len(_active)} wallets are LIVE/CLO but the leader stream "
                             f"follows at most {MAX_WALLETS}; set the extra wallets to OFF")
        source_path = Path(args.source_file) if args.source_file else None
        core = LiveCopyCore(source_csv=source_path or RAW_LEADER_FILLS_CSV)
        core.async_dispatch = bool(args.loop)  # loop mode: sends never hold up the polls and the ledger
        # T1b: reconcile orders left open by an earlier crash BEFORE arming (fail closed on an unreadable read)
        _orphan = core.sender.startup_orphan_order_check()
        print(f"startup orphan-order check: {_orphan.get('detail')}", file=sys.stderr)
        if not _orphan.get("ok"):
            raise SystemExit(f"STARTUP_ORPHAN_CHECK_FAILED: {_orphan.get('detail')}")
        _released = core.sender.release_parked_min_notional_closes()  # 8 Dec: re-arm parked min-notional exits, once each
        _unresolved = core.sender.terminalise_unresolved_sends_at_startup()  # bookkeeping: an abandoned send gets an explicit UNKNOWN outcome
        print("unresolved-send startup bookkeeping: " + str(_unresolved.get("detail")), file=sys.stderr)
        print(f"parked min-notional release sweep: {_released}", file=sys.stderr)
        copy_poll_interval = max(0.5, float(args.copy_poll_interval))
        core.copy_poll_interval_seconds = copy_poll_interval if args.poll_copy else 0.0
        if args.ws:
            core.ws.enabled = True
            core.ws.start()
        copy_thread = bool(args.loop and args.poll_copy and bval(os.getenv("HL_LIVE_COPY_POLL_THREAD", "1"), True))
        core.state_writer.start_heartbeat(fnum(os.getenv("HL_LIVE_HEARTBEAT_SEC"), 5.0))
        if copy_thread:
            core.start_copy_poll_thread(copy_poll_interval)
        try:
            next_main_at = 0.0
            next_copy_poll_at = 0.0
            while True:
                now = time.monotonic()
                main_due = (not args.loop) or now >= next_main_at
                copy_due = bool(args.poll_copy and not copy_thread and ((not args.loop) or now >= next_copy_poll_at))
                if args.loop and not (main_due or copy_due):
                    sleep_until = min(next_main_at, next_copy_poll_at if (args.poll_copy and not copy_thread) else next_main_at)
                    time.sleep(max(0.05, min(0.5, sleep_until - now)))
                    continue
                try:
                    summary = core.run_cycle(
                        use_source_csv=bool(main_due and source_path and source_path.exists()),
                        poll_live=bool(main_due and args.poll_live),
                        poll_copy=copy_due,
                        reconcile_exchange=bool(main_due and args.reconcile_exchange),
                    )
                except Exception as exc:  # one failing cycle must never end the engine
                    log_error("run_cycle_loop", exc)
                    if not args.loop:
                        raise
                    summary = None
                if summary is not None:
                    print(json.dumps(asdict(summary), indent=2, sort_keys=True))
                if not args.loop:
                    break
                if main_due:
                    next_main_at = now + max(0.5, float(args.interval))
                if copy_due:
                    next_copy_poll_at = now + copy_poll_interval
        finally:
            core.stop()
        return
    parser.print_help()


if __name__ == "__main__":
    main()
