"""A stalled XYZ-dex exchange read must not hold the snapshot refresh (and so the send cycle) for long.
The main clearinghouse read is fast; the XYZ read (dex="xyz") hangs. fetch_snapshot must return within 2 s.
Run directly: python test_xyz_read_bounded.py"""
import os, sys, time, tempfile, pathlib, subprocess


def _run() -> int:
    audit = pathlib.Path(tempfile.mkdtemp(prefix="xyz_bounded_"))
    os.environ["HL_LIVE_AUDIT_DIR"] = str(audit)
    os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
    os.environ.setdefault("HL_LEADER_NETWORK", "mainnet")
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import HL_Live_Copy_Service_Core as m

    class _Resp:
        def __init__(self, data):
            self._data = data

        def raise_for_status(self):
            return None

        def json(self):
            return self._data

    def stalled_xyz(url, json=None, timeout=None, **kwargs):
        if json and json.get("dex") == "xyz":
            # emulate a stalled endpoint: wait as long as the caller allows, then time out
            time.sleep(min(float(timeout or 5.0), 5.0))
            raise TimeoutError("xyz read stalled")
        return _Resp({"marginSummary": {}, "assetPositions": [], "withdrawable": "0"})

    m.requests.post = stalled_xyz
    m.USER_WALLET = m.USER_WALLET or "0x0000000000000000000000000000000000000001"
    t0 = time.monotonic()
    m._fetch_xyz_dex_positions()
    elapsed = time.monotonic() - t0
    ok = elapsed < 2.0
    print(("PASS" if ok else "FAIL") + ": stalled XYZ read returns within 2 s :: elapsed=%.2fs" % elapsed)
    return 0 if ok else 1


def test_xyz_read_bounded():
    result = subprocess.run([sys.executable, __file__], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr


if __name__ == "__main__":
    sys.exit(_run())
