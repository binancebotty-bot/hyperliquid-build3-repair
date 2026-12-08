"""Ownership alarm fires instantly on an impossible sleeve state, per leader, with no added send latency.

Impossible state used: a leader's sleeve is SHORT (we hold a short for that leader) and the booked fill is a SELL that the
ledger would have to book against a short with no long to close. The booking must
  1. record an ownership breach in the ledger (ownership_breaches), for that leader only,
  2. append an alert row OWNERSHIP_GATE_FILL_BOOKING_BREACH synchronously, inside the same call, and
  3. classify that row as RED (the banner colour).
Latency: the clean booking path is timed. Run once on the base (ad532a1f) and once on the fix branch; the medians are printed
so the added cost of the alarm can be compared. The check fails if a clean booking exceeds a fixed budget.

Run: python3 test_ownership_alarm_instant.py   (from the hl_stage2 directory of the build under test)
"""
from __future__ import annotations

import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
tmp = Path(tempfile.mkdtemp(prefix="ownership_alarm_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": str(tmp / "none.env")})

import HL_Live_Copy_Service_Core as c  # noqa: E402

RESULTS: list = []
LEADER_A = "0x" + "a" * 40
LEADER_B = "0x" + "b" * 40
CLEAN_BUDGET_MS = 50.0  # generous ceiling per booking; the comparison with the base is the real measure


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok)))
    print("RESULT::%s_%s%s" % (name, "PASS" if ok else "FAIL", (" | " + detail) if detail and not ok else ""))


class Audit:
    """Records what the engine appends, in order, so the test can see the alert row the moment booking returns."""

    def __init__(self):
        self.rows = []

    def append_reconciliation(self, *args, **kwargs):
        self.rows.append((args, kwargs))


def intent(iid: str, wallet: str, side: str, size: float, reduce_only: bool) -> c.Intent:
    f = c.LeaderFill("lf-" + iid, wallet, "BTC", side, 100.0, size, 1, "TEST", raw={"dir": "Close Short" if side == "BUY" else "Close Long"})
    return c.Intent(
        intent_id=iid, fill=f, copy_side=side, copy_size=size, copy_notional=size * 100.0, wallet_mode="LIVE",
        copy_mode="fixed", decision="EXIT_ALLOWED" if reduce_only else "ENTRY_ALLOWED", reason="test",
        sleeve_id=c.ManualLedger.sleeve_id(wallet, "BTC"), position_id="p", position_direction_before="SHORT" if side == "BUY" else "LONG",
        wallet_position_before=0.0, coin_net_before=0.0, reduce_only_intended=reduce_only, reduce_only_sent_planned=reduce_only,
        notes="lifecycle=EXIT" if reduce_only else "lifecycle=ADD",
    )


def seed(ledger: c.ManualLedger, wallet: str, signed: float) -> None:
    ledger.sleeve(wallet, "BTC")["signed_size"] = signed
    ledger._recompute_net(ledger.data)


def book(matcher: c.CopyFillMatcher, ledger: c.ManualLedger, it: c.Intent, fill: dict):
    """The matcher's booking path where it exists; on builds without it, the ledger write the send path makes."""
    fn = getattr(matcher, "_book_copy_fill", None)
    return fn(it, fill) if fn is not None else ledger.apply_copy_fill(it, fill)


def booking_alarm(ledger: c.ManualLedger, wallet: str, name: str):
    audit = Audit()
    matcher = c.CopyFillMatcher(ledger, audit)
    fill = {"side": "SELL", "size": 1.0, "price": 100.0, "copy_fill_id": "impossible-" + name}
    book(matcher, ledger, intent("imp-" + name, wallet, "SELL", 1.0, True), fill)
    return audit


def main() -> None:
    # ---- impossible state per leader: alarm fires synchronously, RED, and only for that leader ----
    for wallet, other, tag in ((LEADER_A, LEADER_B, "A"), (LEADER_B, LEADER_A, "B")):
        ledger = c.ManualLedger(path=tmp / ("imp_%s.json" % tag))
        seed(ledger, wallet, -1.0)
        seed(ledger, other, 0.0)
        audit = booking_alarm(ledger, wallet, tag)
        breaches = ledger.data.get("ownership_breaches") or []
        check("ALARM_RECORDED_IN_LEDGER_FOR_%s" % tag,
              len(breaches) == 1 and breaches[0]["leader_wallet"] == wallet.lower(), str(breaches)[:200])
        rows = [a for a, _ in audit.rows if a and a[1] == "OWNERSHIP_GATE_FILL_BOOKING_BREACH"]
        check("ALERT_ROW_APPENDED_INSTANTLY_FOR_%s" % tag, len(rows) == 1,
              "rows=%s" % [a[1] for a, _ in audit.rows])
        check("ALERT_ROW_CLASSIFIED_RED_FOR_%s" % tag,
              c.classify_integrity_severity("OWNERSHIP_GATE_FILL_BOOKING_BREACH") == "RED")
        check("OTHER_LEADER_NOT_ALARMED_%s" % tag,
              not any((b.get("leader_wallet") or "") == other.lower() for b in breaches))

    # ---- banner half: the real audit writer feeds the integrity status the banner is drawn from ----
    real_ledger = c.ManualLedger(path=tmp / "banner.json")
    seed(real_ledger, LEADER_A, -1.0)
    real_matcher = c.CopyFillMatcher(real_ledger, c.AuditLogWriter())
    book(real_matcher, real_ledger, intent("imp-banner", LEADER_A, "SELL", 1.0, True),
         {"side": "SELL", "size": 1.0, "price": 100.0, "copy_fill_id": "impossible-banner"})
    try:
        status = c.build_live_integrity_status()
        banner = status.get("status")
        banner_detail = str(status.get("counts", {}))[:200]
    except Exception as exc:  # a status build that raises must not pass the check
        banner, banner_detail = "EXCEPTION", repr(exc)
    # RED alone is not evidence: a clean audit dir is already RED (audit proof missing). The banner must name the breach.
    names_breach = "OWNERSHIP_GATE_FILL_BOOKING_BREACH" in str(status) if banner != "EXCEPTION" else False
    check("BANNER_RED_AND_NAMES_THE_BREACH_AFTER_IMPOSSIBLE_BOOKING", banner == "RED" and names_breach,
          "banner=%s names_breach=%s %s" % (banner, names_breach, banner_detail))

    # ---- a clean booking raises nothing and adds no measurable send-path cost ----
    ledger = c.ManualLedger(path=tmp / "clean.json")
    audit = Audit()
    matcher = c.CopyFillMatcher(ledger, audit)
    samples = []
    for i in range(200):
        side = "BUY" if i % 2 == 0 else "SELL"
        f = {"side": side, "size": 0.01, "price": 100.0, "copy_fill_id": "clean-%d" % i}
        it = intent("clean-%d" % i, LEADER_A, side, 0.01, reduce_only=(side == "SELL"))
        t0 = time.perf_counter()
        book(matcher, ledger, it, f)
        samples.append((time.perf_counter() - t0) * 1000.0)
    median_ms = statistics.median(samples)
    clean_breaches = [a for a, _ in audit.rows if a and a[1] == "OWNERSHIP_GATE_FILL_BOOKING_BREACH"]
    check("CLEAN_BOOKINGS_RAISE_NO_ALARM", not clean_breaches and not ledger.data.get("ownership_breaches"))
    check("CLEAN_BOOKING_WITHIN_BUDGET", median_ms <= CLEAN_BUDGET_MS, "median_ms=%.3f" % median_ms)
    print("TIMING::median_booking_ms=%.4f p95_ms=%.4f" % (median_ms, sorted(samples)[int(0.95 * len(samples))]))

    passed = sum(1 for _, ok in RESULTS if ok)
    print("TOTAL=%d PASSED=%d FAILED=%d" % (len(RESULTS), passed, len(RESULTS) - passed))
    sys.exit(0 if passed == len(RESULTS) else 1)


if __name__ == "__main__":
    main()
