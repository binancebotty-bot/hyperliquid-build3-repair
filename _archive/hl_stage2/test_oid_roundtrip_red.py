"""Order-id round-trip checks: an 11+ digit exchange oid must survive every normaliser and parse path unchanged."""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="oid_roundtrip_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
    "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0",
})
import HL_Live_Copy_Service_Core as c

R = []
def check(name, ok, detail=""):
    R.append((name, bool(ok)))
    print(("PASS" if ok else "FAIL"), name, detail)
    print("RESULT::%s_%s" % (name, "PASS" if ok else "FAIL"))

OID = "66710584062"  # 11 digits, from the testnet audit (send row 2026-12-07T14:32:34)
N = c.CopyFillMatcher._normalize_oid

check("OID_NORMALISE_STRING", N(OID) == OID, "got=%r" % N(OID))
check("OID_NORMALISE_INT", N(66710584062) == OID, "got=%r" % N(66710584062))
check("OID_NORMALISE_PADDED_STRING", N("  " + OID + " ") == OID, "got=%r" % N("  " + OID + " "))
check("OID_NORMALISE_FLOAT_TEXT", N("66710584062.0") == OID, "got=%r" % N("66710584062.0"))
check("OID_NORMALISE_FLOAT_VALUE", N(66710584062.0) == OID, "got=%r" % N(66710584062.0))
check("OID_COPY_FILL_KEY_KEEPS_DIGITS",
      c.CopyFillMatcher._copy_fill_oid({"oid": 66710584062}) == OID,
      "got=%r" % c.CopyFillMatcher._copy_fill_oid({"oid": 66710584062}))
check("OID_PARSE_HL_RESPONSE_FILLED_KEEPS_DIGITS",
      c.SenderGateway._parse_hl_response({"status": "ok", "response": {"data": {"statuses": [
          {"filled": {"oid": 66710584062, "totalSz": "0.00154", "avgPx": "48145.0"}}]}}}) == (True, "ORDER_FILLED", OID, ""))

print("TOTAL=%d FAILED=%d" % (len(R), len([1 for _n, ok in R if not ok])))
raise SystemExit(1 if any(not ok for _n, ok in R) else 0)
