#!/usr/bin/env python3
"""Late-closed leader fills: logged once, kept across restarts, silent before the wallet's enable time.

Red before the fix: the catch-up path put the id into dedupe.processed directly, so it never reached the JSONL or
the state tail and every restart re-wrote MISSED_ENTRY_LEADER_ALREADY_CLOSED (HYPE 0x4fd3016c, 09:44/12:28/12:48).
Run: python test_late_closed_persist.py   # exit 0 = pass. No network, no orders."""
import sys
import tempfile
import threading
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as core  # noqa: E402

W_OLD = "0x4fd3016ced8756b0cd9d9a96f390e08633f223d8"
W_NEW = "0x1111111111111111111111111111111111111111"


class _Audit:
    def __init__(self):
        self.rows = []

    def append_reconciliation(self, event, status, **kw):
        self.rows.append((event, status, kw))


def _fill(fid, wallet, ts, siblings=()):
    return types.SimpleNamespace(leader_fill_id=fid, leader_wallet=wallet, coin="HYPE", side="BUY", size=1.0,
                                 price=10.0, timestamp_ms=ts, raw={"merged_fill_ids": list(siblings)})


def _reload_ids(state_dir: Path) -> set:
    s = core.DedupeStore({"live_start_ms": 1}, state_dir=state_dir)
    s._load_from_jsonl(state_dir / core.DEDUPE_IDS_JSONL_NAME)
    return set(s.processed)


def _fake_core(store):
    f = types.SimpleNamespace(dedupe=store, _idem_lock=threading.Lock(), _idem_accepted=set(), audit=_Audit(),
                              _fill_trace=lambda *a, **k: None)
    f._rows_for_closed_late_siblings = lambda fill, why: core.LiveCopyCore._rows_for_closed_late_siblings(f, fill, why)
    return f


def _check(results, label, ok, detail=""):
    results.append(ok)
    print(("PASS" if ok else "FAIL") + ": " + label + (" :: " + str(detail) if detail else ""))


def _run() -> int:
    res = []
    now = 2_000_000_000_000
    tmp = Path(tempfile.mkdtemp(prefix="late_closed_"))

    # 1. netted sibling id survives a restart, one row
    store = core.DedupeStore({"live_start_ms": 1}, state_dir=tmp)
    fake = _fake_core(store)
    core.LiveCopyCore._rows_for_closed_late_siblings(fake, _fill("0xLATE", W_OLD, now, ["0xSIB"]), "flat later")
    store.flush_jsonl()
    _check(res, "netted sibling id survives a restart", "0xSIB" in _reload_ids(tmp))
    _check(res, "exactly one row for the sibling", len(fake.audit.rows) == 1)

    # 2. inline catch-up path: a late entry for a wallet enabled before the engine start -> one row, id durable
    tmp2 = Path(tempfile.mkdtemp(prefix="late_closed_inline_"))
    store2 = core.DedupeStore({"live_start_ms": 1, "wallet_enabled_ms": {W_OLD: 1}}, state_dir=tmp2)
    fake2 = _fake_core(store2)
    f2 = _fill("0xINLINE", W_OLD, now)
    core.LiveCopyCore._record_late_closed(fake2, f2, "flat later")
    store2.flush_jsonl()
    _check(res, "inline path writes exactly one row", len(fake2.audit.rows) == 1, len(fake2.audit.rows))
    _check(res, "inline path id survives a restart", "0xINLINE" in _reload_ids(tmp2))

    # 3. the same inline fill is older than the wallet's enable time -> silent, id still durable (never replayed)
    tmp3 = Path(tempfile.mkdtemp(prefix="late_closed_pre_"))
    store3 = core.DedupeStore({"live_start_ms": 1, "wallet_enabled_ms": {W_NEW: now + 60_000}}, state_dir=tmp3)
    fake3 = _fake_core(store3)
    core.LiveCopyCore._record_late_closed(fake3, _fill("0xOLD", W_NEW, now), "flat later")
    store3.flush_jsonl()
    _check(res, "pre-enable late fill writes no row", len(fake3.audit.rows) == 0, len(fake3.audit.rows))
    _check(res, "pre-enable late fill id still durable", "0xOLD" in _reload_ids(tmp3))

    # 4. per-wallet enable time: first sight after the engine start is the enable time; it survives restart
    tmp4 = Path(tempfile.mkdtemp(prefix="late_closed_enable_"))
    s4 = core.DedupeStore({"live_start_ms": now - 3_600_000, "wallet_enabled_ms": {W_OLD: 1}}, state_dir=tmp4)
    s4.note_active_wallets([W_NEW], now)
    _check(res, "new wallet is silent for fills older than its first sight",
           s4.pre_enable(W_NEW, now - 1000) and not s4.pre_enable(W_NEW, now + 1000))
    exported = s4.export()
    s5 = core.DedupeStore(exported, state_dir=tmp4)
    _check(res, "wallet enable time survives a restart",
           s5.pre_enable(W_NEW, now - 1000) and not s5.pre_enable(W_NEW, now + 1000))
    _check(res, "existing wallet keeps the engine start as its enable time", not s5.pre_enable(W_OLD, now - 2_000_000))

    ok = all(res)
    print(f"TOTAL={len(res)} FAILED={len(res) - sum(res)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(_run())
