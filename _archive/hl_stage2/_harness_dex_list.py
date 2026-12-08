"""Test harness only: the sandbox has no route to Hyperliquid, so the perpDexs builder list is unreadable and the engine
correctly fails closed (BUILDER_DEX_LIST_UNAVAILABLE, Boss 12-07). Tests that exercise gates behind that list import this
module to seed a fresh list ("", "xyz"). Production code is not touched. Import AFTER HL_Live_Copy_Service_Core."""
import time
import HL_Live_Copy_Service_Core as _c

_c._FOLLOWER_DEX_NAMES.update({"names": {"", "xyz"}, "ms": int(time.time() * 1000)})
