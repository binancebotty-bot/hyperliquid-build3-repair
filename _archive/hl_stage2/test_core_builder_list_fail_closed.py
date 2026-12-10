#!/usr/bin/env python3
"""Boss ruling (builder/DEX list): when Hyperliquid's perpDexs (builder/DEX) list cannot be
loaded, the engine must NOT fall back to a fixed or learned list. It refuses to track a wallet
(no order is sent) until a later retry loads the real list, and the state is visible on the
banner/health summary.

Cases:
  (a) list fetch fails  -> no tracking scope, no order sent, hard gate reason published.
  (b) banner/health     -> reports the unknown-list state in operator words.
  (c) retry succeeds    -> tracking resumes and a mock order is sent.

Offline/mock only: no network, no key, no real order. Run (from _archive/hl_stage2):
    HL_LIVE_ENV_FILE=/nonexistent python -u test_core_builder_list_fail_closed.py
Prints RESULT:: lines and TOTAL=/FAILED=, exit 0/1.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
tmp = Path(tempfile.mkdtemp(prefix="bfc_"))
os.environ.update(
    {
        "HL_LIVE_AUDIT_DIR": str(tmp),
        "HL_LIVE_ENV_FILE": "/nonexistent",  # never read a real .env / key
        "HL_LEADER_NETWORK": "testnet",
        "HL_FOLLOWER_NETWORK": "testnet",
        "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
        "HL_LIVE_WS_ENABLED": "0",
        "HL_LIVE_MOCK_SEND": "1",  # mock sender: no exchange call
        "HL_LIVE_HOT_SEND_WORKERS": "1",
        "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
        "HL_LIVE_PREWARM_SYMBOL_META": "0",
        "HL_LIVE_PREWARM_SDK_CLIENT": "0",
    }
)

import HL_Live_Copy_Service_Core as c
import HL_Copy_App_SSOT as ui

RESULTS = []
FOLLOWER = "0x" + "c" * 40
LEADER = "0x" + "a" * 40


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond)))
    print(
        "RESULT::%s_%s%s"
        % (
            name,
            "PASS" if cond else "FAIL",
            (" | " + detail) if (detail and not cond) else "",
        )
    )


def offline(*_a, **_k):
    raise RuntimeError("offline test: no network")


c.requests.post = offline
c.requests.get = offline
c.USER_WALLET = FOLLOWER

# ---- the builder/DEX list source: controlled to fail, then succeed -----------------------------
BOOK = {"ok": False, "dexes": ["", "xyz"]}


def fake_list(*_a, **_k):
    if not BOOK["ok"]:
        return {
            "ok": False,
            "status": "DEX_ENUM_UNAVAILABLE",
            "detail": "simulated perpDexs outage",
        }
    return {"ok": True, "status": "TRUTH_OK", "dexes": list(BOOK["dexes"])}


c._XNET.list_perp_dexes = fake_list

# exchange reads used by the send path: stubbed so only the list gate decides
c._XNET.master_exposure = lambda _addr, _dexes, **_k: {
    "ok": True,
    "status": "TRUTH_OK",
    "total_usd": 0.0,
    "by_coin": {},
    "equity_usd": 1_000_000.0,
}
c._XNET.post_many = lambda _fetcher, payloads, *_a, **_k: [
    {"ok": True, "data": {"BTC": "100", "ETH": "100"}} for _ in payloads
]
c.DAY_VOLUME_FETCHER = lambda: {"BTC": 1_000_000.0}
c._XNET.rolling_day_pnl = lambda _addr, **_k: {
    "ok": True,
    "status": "TRUTH_OK",
    "pnl_usd": 0.0,
    "account_value_usd": 1_000_000.0,
}
c._XNET.master_account_net = lambda _addr, **_k: {
    "ok": True,
    "status": "TRUTH_OK",
    "net_usd": 1_000_000.0,
}

c.atomic_write_json(
    c.LIVE_CONFIG_FILE,
    {
        "auto_send_enabled": True,
        "global_controls": {"send_mode": "ON", "min_notional": 1, "max_order_notional_usd": 100000},
        "wallets": {
            LEADER: {
                "enabled": True,
                "sender_alias": "bfc-desk",  # admission needs a resolved alias (wallet4 ruling)
                "mode": "ON",
                "copy_mode": "fixed",
                "fixed_notional": 12,
            }
        },
    },
)
c.atomic_write_json(c.CORE_RUNTIME_STATE_FILE, {"live_start_ms": 1})

core = c.LiveCopyCore(source_csv=tmp / "none.csv")
core.sender._pre_send_ownership_gate = lambda _intent: (
    True,
    {},
)  # live exchange read, stubbed
core._hot_stop_event.set()
for _t in core._hot_threads:
    _t.join(timeout=2)
core._hot_stop_event.clear()


def reset_list(ok: bool) -> None:
    BOOK["ok"] = ok
    c._FOLLOWER_DEX_NAMES.update({"names": None, "ms": 0})
    c._LEARNED_DEXES.clear()
    c._LEARNED_DEXES.add("xyz")
    if hasattr(c, "_FOLLOWER_DEX_LIST_UNKNOWN"):
        c._FOLLOWER_DEX_LIST_UNKNOWN = False
    core._exposure, core._exposure_ms = None, 0


def fill(fid: str, coin: str = "BTC", side: str = "BUY") -> "c.LeaderFill":
    d = "Open Long" if side == "BUY" else "Close Long"
    return c.LeaderFill(
        fid,
        LEADER,
        coin,
        side,
        100.0,
        0.1,
        c.utc_now_ms(),
        "POLL",
        0,
        {"oid": fid, "dir": d},
    )


def gate_block() -> str:
    fn = getattr(core, "_builder_dex_list_block", None)
    return fn() if fn else ""


# ---------------- (a) list unavailable: fail closed, no order --------------------------------
reset_list(False)
scope = c.follower_dex_scope()
# TRIAGE 12-08: fail-closed (cd36bde9): an unknown DEX list yields no tracking scope, so scope is [].
c._LEARNED_DEXES.clear()  # TRIAGE: isolate from DEXes learned by earlier sections of this process
scope = c.follower_dex_scope()
check("A1_UNKNOWN_LIST_HAS_NO_TRACKING_SCOPE", scope == [], f"scope={scope!r}")
block = gate_block()
check(
    "A2_ENGINE_GATE_SAYS_LIST_UNAVAILABLE",
    block == "BUILDER_DEX_LIST_UNAVAILABLE",
    f"block={block!r}",
)

before = len(c.send_attempt_rows())
ok_a, status_a, _intent_a = core._process_leader_fill(fill("bfc-a-1"), None, block)
after = len(c.send_attempt_rows())
check(
    "A3_NO_ORDER_SENT_WHILE_LIST_UNKNOWN",
    after == before,
    f"send_attempts before={before} after={after}",
)
check(
    "A4_FILL_NOT_TRACKED_WHILE_LIST_UNKNOWN", not ok_a, f"ok={ok_a} status={status_a}"
)

# ---------------- (b) banner/health reports the state ----------------------------------------
now = c.utc_now_ms()
state = {
    "entry_sends_blocked_reason": "BUILDER_DEX_LIST_UNAVAILABLE",
    "last_state_write_ms": now,
    "started_at_ms": now,
}
health = ui._build_health_summary(state, {})
text = str(health.get("text") or "")
check(
    "B1_BANNER_IS_RED_WHEN_LIST_UNKNOWN",
    str(health.get("level")).lower() == "red",
    f"level={health.get('level')!r} text={text!r}",
)
check(
    "B2_BANNER_SAYS_LIST_COULD_NOT_BE_LOADED",
    "could not be loaded" in text.lower(),
    f"text={text!r}",
)
check(
    "B3_BANNER_NAMES_BUILDER_OR_DEX_LIST",
    "builder" in text.lower() or "dex list" in text.lower(),
    f"text={text!r}",
)

# ---------------- (c) retry succeeds: tracking resumes, mock order sent ----------------------
reset_list(True)
block_c = gate_block()
scope_c = c.follower_dex_scope()
check("C1_GATE_CLEARS_AFTER_LIST_LOADS", block_c == "", f"block={block_c!r}")
check("C2_SCOPE_RESTORED_AFTER_LIST_LOADS", "xyz" in scope_c, f"scope={scope_c!r}")

# the copy-truth gate (COPY_POLL_STALE, fail closed) must be fresh so C3 tests only the builder-list gate: a cycle
# normally stamps this; this test never runs one.
c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"snapshot_id": "bfc-c"})
c.atomic_write_json(c.COPY_POLL_STATE_FILE, {"last_exchange_snapshot_refresh_ms": c.utc_now_ms(), "last_exchange_snapshot_id": "bfc-c"})
before_c = len(c.send_attempt_rows())
ok_c, status_c, _intent_c = core._process_leader_fill(fill("bfc-c-1"), None, "")
after_c = len(c.send_attempt_rows())
check(
    "C3_ORDER_SENT_AFTER_LIST_LOADS",
    ok_c and after_c > before_c,
    f"ok={ok_c} status={status_c} before={before_c} after={after_c}",
)

fails = [n for n, ok in RESULTS if not ok]
print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(fails)))
sys.exit(1 if fails else 0)
