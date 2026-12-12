#!/usr/bin/env python3
"""L8 (DASH-R7-CURSOR-POLICY): a leader wallet absent from the current roster keeps its poll cursor, so a wallet that
returns replays from where it stopped (any-age replay, Invariant A). Per leader: A is active, B is absent.
Run: python test_l8_cursor_retained_for_absent_wallet.py   # exit 0 pass. No network, no orders, no key."""
import os, sys, tempfile
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
A, B = "0x" + "a" * 40, "0x" + "b" * 40
tmp = Path(tempfile.mkdtemp())
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
                   "HL_LIVE_ENV_FILE": str(tmp / "none.env"), "HL_LIVE_CONFIG_FILE": str(tmp / "live_config.json"),
                   "HL_LIVE_TELEGRAM_BOT_TOKEN": "", "HL_LIVE_TELEGRAM_CHAT_ID": "", "HL_LIVE_GITHUB_TOKEN": "", "GITHUB_TOKEN": ""})
import HL_Live_Copy_Service_Core as c
state = tmp / "state.json"
c.persist_leader_poll_cursors(state, {A: 1000, B: 2000}, [A, B], "POLL_OK", 5000)
c.persist_leader_poll_cursors(state, {A: 3000}, [A], "POLL_OK", 6000)  # B dropped from the roster this cycle
got = c.read_leader_poll_cursors(c.load_json(state, {}))
ok = got.get(A) == 3000 and got.get(B) == 2000
print("RESULT::l8_absent_wallet_cursor_retained_%s %r" % ("PASS" if ok else "FAIL", got))
sys.exit(0 if ok else 1)
