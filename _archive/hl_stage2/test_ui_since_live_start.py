"""UI activity is shown only since the engine's live start: fills older than it are dropped before the P&L tally.
Run directly: python test_ui_since_live_start.py"""
import os, sys, pathlib, subprocess


def _run() -> int:
    here = pathlib.Path(__file__).resolve().parent
    os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
    os.environ.setdefault("HL_LEADER_NETWORK", "mainnet")
    sys.path.insert(0, str(here))
    import HL_Copy_App_SSOT as u
    rows = [{"time": 1000}, {"time": 2000}, {"time": 3000}]
    kept = u._since_live_start(rows, 2000)
    ok = [r["time"] for r in kept] == [2000, 3000]
    print(("PASS" if ok else "FAIL") + ": fills before live start are dropped :: kept=" + str([r["time"] for r in kept]))
    ok2 = len(u._since_live_start(rows, 0)) == 3
    print(("PASS" if ok2 else "FAIL") + ": no live start means no filtering")
    return 0 if (ok and ok2) else 1


def test_fills_before_live_start_are_dropped():
    result = subprocess.run([sys.executable, __file__], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr


if __name__ == "__main__":
    sys.exit(_run())
