#!/usr/bin/env python3
"""Core must not import or retain any headroom dependency.

Run: python test_core_no_headroom_dependency.py   # No network, no orders.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHILD = r'''
import sys
from pathlib import Path

core_dir = Path(sys.argv[1])
sys.path.insert(0, str(core_dir))
import HL_Live_Copy_Service_Core as module

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if (detail and not cond) else ""))


source = (core_dir / "HL_Live_Copy_Service_Core.py").read_bytes()
check("headroom_not_imported", "headroom" not in sys.modules)
check("no_HEADROOM_attribute", not hasattr(module, "HEADROOM"))
check("no_headroom_symbols", not any(name in vars(module) for name in ("HeadroomMonitor", "CountingRequests", "scan_foreign_ws")))
check("source_has_no_headroom", b"headroom" not in source.lower())
failed = [name for name, ok in RESULTS if not ok]
print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failed)))
sys.exit(1 if failed else 0)
'''

env = os.environ.copy()
env["PYTHONDONTWRITEBYTECODE"] = "1"
result = subprocess.run(
    [sys.executable, "-c", CHILD, str(HERE)],
    cwd=HERE,
    env=env,
    text=True,
    stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT,
    stdin=subprocess.DEVNULL,
)
print(result.stdout, end="")
sys.exit(result.returncode)
