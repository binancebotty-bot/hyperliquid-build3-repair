#!/usr/bin/env python3
"""D1: settings that PARSE but are not a JSON object must raise the named fault, not read as "sending OFF".

Today a config containing, say, a JSON string or a bare number loads "successfully" and then behaves exactly like an
operator switching sending OFF - closes held, no fault raised anywhere. That silence is the defect this proves.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
TMP = Path(tempfile.mkdtemp(prefix="d1_obj_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent",
                   "HL_LIVE_WS_ENABLED": "0", "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet"})
import HL_Live_Copy_Service_Core as c

CFG = TMP / "cfg.json"
R = []


def check(n, ok, d=""):
    R.append(bool(ok))
    print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))


def load(text):
    CFG.write_text(text, encoding="utf-8")
    try:
        cfg = c.ConfigManager(CFG)
    except RuntimeError as exc:  # pre-ruling behaviour: raise
        return ("FAULT", str(exc))
    except Exception as exc:
        return ("OTHER", "%s: %s" % (type(exc).__name__, exc))
    # Boss ruling 8 Dec: the engine STARTS in closes-only degraded mode and NAMES the fault.
    if getattr(cfg, "settings_fault", ""):
        return ("DEGRADED", cfg.settings_fault)
    return "OK", cfg


# 1. A JSON string is valid JSON but not settings -> must be a named fault.
kind, detail = load(json.dumps("not settings"))
check("STRING_SETTINGS_NAMED_FAULT", kind in {"FAULT","DEGRADED"} and "SETTINGS_UNREADABLE" in str(detail), (kind, detail))

# 2. A bare number likewise.
kind, detail = load("42")
check("NUMBER_SETTINGS_NAMED_FAULT", kind in {"FAULT","DEGRADED"} and "SETTINGS_UNREADABLE" in str(detail), (kind, detail))

# 3. A JSON list likewise (lists are not settings either).
kind, detail = load("[1,2,3]")
check("LIST_SETTINGS_NAMED_FAULT", kind in {"FAULT","DEGRADED"} and "SETTINGS_UNREADABLE" in str(detail), (kind, detail))

# 4. Genuinely unparseable still raises (unchanged behaviour).
kind, detail = load("{broken")
check("UNPARSEABLE_STILL_NAMES_FAULT", kind in {"FAULT","DEGRADED"} and "SETTINGS_UNREADABLE" in str(detail), (kind, detail))

# 5. Valid settings still load (fidelity: the fix must not block good configs).
kind, detail = load(json.dumps({"auto_send_enabled": True, "global_controls": {"send_mode": "ON"}, "wallets": {}}))
check("VALID_SETTINGS_STILL_LOAD", kind == "OK" and isinstance(detail, c.ConfigManager), (kind, detail))

# 6. An ABSENT file still uses defaults (absence is not a fault - the D2 ruling).
CFG.unlink()
try:
    cfg = c.ConfigManager(CFG)
    ok = True
except Exception as exc:
    ok, cfg = False, exc
check("ABSENT_FILE_NOT_A_FAULT", ok, repr(cfg)[:80])

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
sys.exit(1 if R.count(False) else 0)
