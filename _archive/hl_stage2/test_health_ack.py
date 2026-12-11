"""Health banner truthfulness and acknowledgement (UI only).
 - amber names the rows that drive it (UNCLASSIFIED / ACTIVE_RED counts), not a generic pointer
 - an acknowledgement covers exactly those rows: it turns amber into green (and says so)
 - a new or changed row brings the amber back (the acknowledgement no longer matches)
 - a red state is never hidden by an acknowledgement
Run directly: python test_health_ack.py"""
import os, sys, tempfile, pathlib, subprocess, time, json


def _run() -> int:
    audit = pathlib.Path(tempfile.mkdtemp(prefix="health_ack_"))
    os.environ["HL_LIVE_AUDIT_DIR"] = str(audit)
    os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
    os.environ.setdefault("HL_LEADER_NETWORK", "mainnet")
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import HL_Copy_App_SSOT as m

    now = int(time.time() * 1000)
    st = {"last_state_write_ms": now, "created_at_ms": now, "started_at_ms": now - 60_000, "networks": {}}

    def integ(counts: dict, status: str = "AMBER") -> dict:
        return {"status": status, "available": True, "reasons": [], "counts": {},
                "hard_copy_invariant": {"counts": counts}}

    def health(counts: dict, status: str = "AMBER") -> dict:
        return m._build_health_summary(st, integ(counts, status), now_ms=now)

    checks = []
    a = health({"UNCLASSIFIED": 4})
    checks.append(("amber names the unclassified rows", a["level"] == "amber" and "4 unclassified" in a["text"], a["text"]))
    fp = a.get("ack_fingerprint", "")
    checks.append(("amber offers an acknowledgement fingerprint", bool(fp), fp))

    m.HEALTH_ACK_LOG_FILE.write_text(json.dumps({"fingerprint": fp, "at": "t", "note": ""}) + "\n", encoding="utf-8")
    b = health({"UNCLASSIFIED": 4})
    checks.append(("matching acknowledgement turns amber green and says so",
                   b["level"] == "green" and "acknowledged" in b["text"], b["text"]))

    c = health({"UNCLASSIFIED": 5})
    checks.append(("a changed row count brings the amber back", c["level"] == "amber", c["text"]))

    r = health({"UNCLASSIFIED": 4, "ACTIVE_RED": 1})
    checks.append(("a new red row is red, not covered by the old acknowledgement", r["level"] == "red" and "active red" in r["text"], r["text"]))

    ar = health({"UNCLASSIFIED": 0, "ACTIVE_RED": 1})
    checks.append(("an active red row turns the banner red", ar["level"] == "red" and "active red" in ar["text"], ar["text"]))
    checks.append(("an active red row offers no acknowledgement", not ar.get("ack_fingerprint"), ar.get("ack_fingerprint")))
    m.HEALTH_ACK_LOG_FILE.write_text(json.dumps({"fingerprint": m._amber_fingerprint({"ACTIVE_RED": 1}), "at": "t"}) + "\n", encoding="utf-8")
    ar2 = health({"UNCLASSIFIED": 0, "ACTIVE_RED": 1})
    checks.append(("even a matching acknowledgement cannot hide an active red row", ar2["level"] == "red", ar2["text"]))
    m.HEALTH_ACK_LOG_FILE.write_text(json.dumps({"fingerprint": fp, "at": "t", "note": ""}) + "\n", encoding="utf-8")

    st_red = dict(st, sender_key_invalid=True)
    red = m._build_health_summary(st_red, integ({"UNCLASSIFIED": 4}), now_ms=now)
    checks.append(("a red state is never hidden by an acknowledgement", red["level"] == "red", red["text"]))

    # guard: unowned closes (no sleeve or position to close) are not operator faults, however often they are re-logged
    unowned = [{"status": s, "terminal_state": s, "created_at_ms": now - 1000}
               for s in ("MISSED_ENTRY_LEADER_ALREADY_CLOSED", "NO_MANUAL_POSITION_TO_CLOSE")]
    uo = m._build_health_summary(st, integ({"UNCLASSIFIED": 0, "ACTIVE_RED": 0}, "GREEN"), now_ms=now,
                                 reconciliation_rows=unowned * 3)
    checks.append(("unowned closes leave the banner green", uo["level"] == "green" and uo["text"] == "Healthy", uo["text"]))

    ok = True
    for label, passed, detail in checks:
        print(("PASS" if passed else "FAIL") + ": " + label + " :: " + str(detail))
        ok = ok and passed
    return 0 if ok else 1


def test_health_ack():
    result = subprocess.run([sys.executable, __file__], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr


if __name__ == "__main__":
    sys.exit(_run())
