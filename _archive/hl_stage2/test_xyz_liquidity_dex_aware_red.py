"""XYZ builder-dex coins read their 24h notional from the XYZ dex (not only the default dex).

Opens and adds fail closed when volume is unreadable. Closes and reductions are never blocked by liquidity.
"""
import os, sys, tempfile
from pathlib import Path
from unittest.mock import patch


def main():
    core_name = "HL_Live_Copy_Service_Core"
    core_was_loaded = core_name in sys.modules
    tmp = tempfile.mkdtemp(prefix="xyz_liquidity_")
    env = {
        "HL_LIVE_AUDIT_DIR": tmp,
        "HL_LIVE_ENV_FILE": "/nonexistent",
        "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
        "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
        "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0",
        "HL_LIVE_HOT_SEND_WORKERS": "1", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
        "HL_LIVE_MISSED_ENTRY_RULE": "1", "HL_LIVE_HL_PRIVATE_KEY": "test-stub-key",
    }
    results = []

    def check(name, ok, detail=""):
        results.append((name, bool(ok)))
        print("RESULT::%s_%s" % (name, "PASS" if ok else "FAIL"))
        if detail:
            print("DETAIL::" + detail)

    class Resp:
        def __init__(self, body):
            self.status_code, self._b = 200, body
        def json(self):
            return self._b

    default_body = [{"universe": [{"name": "BTC"}]}, [{"dayNtlVlm": "1000000000"}]]
    xyz_body = [{"universe": [{"name": "xyz:NVDA"}, {"name": "xyz:PLTR"}]}, [{"dayNtlVlm": "3223592"}, {"dayNtlVlm": "0.0"}]]
    requests_seen = []

    def fake_post(url, json=None, timeout=None):
        payload = dict(json or {})
        requests_seen.append(payload)
        return Resp(xyz_body if payload.get("dex") == "xyz" else default_body)

    try:
        source_dir = os.path.dirname(os.path.abspath(__file__))
        with patch.dict(os.environ, env), patch.object(sys, "path", [source_dir, *sys.path]):
            import HL_Live_Copy_Service_Core as c
            cfg = c.ConfigManager.__new__(c.ConfigManager)
            cfg.config = {"global_controls": {"min_24h_notional_usd": 10000}}
            with patch.object(c.requests, "post", new=fake_post), \
                    patch.object(c, "_LEARNED_DEXES", new=set()), \
                    patch.object(c, "DAY_VOLUME_FETCHER", new=None), \
                    patch.object(c, "_DAY_NOTIONAL_CACHE", new={"ms": 0, "vals": {}}), \
                    patch.object(c, "_DAY_NOTIONAL_UNREADABLE_ALERTED", new=set()), \
                    patch.object(c, "_ensure_day_notional_refresher", new=lambda: None):
                c.learn_follower_dex("xyz:NVDA")
                c._refresh_day_notional_once()
                vals = c._DAY_NOTIONAL_CACHE["vals"]

                check("X_XYZ_DEX_REQUEST_AND_CACHE",
                      [p.get("dex", "") for p in requests_seen] == ["", "xyz"]
                      and all(p.get("type") == "metaAndAssetCtxs" for p in requests_seen)
                      and vals.get("XYZ:NVDA") == 3223592.0 and vals.get("XYZ:PLTR") == 0.0,
                      f"requests={requests_seen!r} cache_nvda={vals.get('XYZ:NVDA')!r} cache_pltr={vals.get('XYZ:PLTR')!r}")

                ok_a, why_a = cfg.liquidity_block("XYZ:NVDA")
                check("A_XYZ_REAL_VOLUME_OPEN_ALLOWED", ok_a,
                      f"allowed={ok_a} reason={why_a!r} vals_has_nvda={'XYZ:NVDA' in vals}")

                ok_e, why_e = cfg.liquidity_block("XYZ:PLTR")
                check("E_XYZ_KNOWN_ZERO_VOLUME_BLOCKED",
                      (not ok_e) and "ILLIQUID_BELOW_24H_NOTIONAL" in why_e
                      and "UNREADABLE" not in why_e and c.day_notional_usd("XYZ:PLTR") == 0.0,
                      f"allowed={ok_e} reason={why_e!r}")

                ok_b, why_b = cfg.liquidity_block("XYZ:UNLISTED")
                check("B_XYZ_UNREADABLE_OPEN_FAILS_CLOSED",
                      (not ok_b) and "UNREADABLE" in why_b
                      and "ILLIQUID_BELOW_24H_NOTIONAL" not in why_b
                      and c.day_notional_usd("XYZ:UNLISTED") is None,
                      f"allowed={ok_b} reason={why_b!r}")

                # Static source-text assertion only; this does not execute a close.
                src = Path(c.__file__).read_text(encoding="utf-8", errors="replace")
                check("C_CLOSE_GATE_STATIC_SOURCE_ONLY",
                      'liquidity_block(fill.coin) if lifecycle in {"ENTRY", "ADD"}' in src)

                ok_d, why_d = cfg.liquidity_block("BTC")
                check("D_DEFAULT_DEX_COIN_UNCHANGED", ok_d,
                      f"allowed={ok_d} reason={why_d!r}")

                failed = [name for name, ok in results if not ok]
                print("TOTAL=%d FAILED=%d" % (len(results), len(failed)))
                return 1 if failed else 0
    finally:
        if not core_was_loaded:
            sys.modules.pop(core_name, None)


if __name__ == "__main__":
    raise SystemExit(main())
