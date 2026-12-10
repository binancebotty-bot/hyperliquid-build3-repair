#!/usr/bin/env python3
"""Core engine: network selection and UI Global Controls.

Network: leader feed and follower account are chosen independently; leader fill polling and the
leader WS use the leader network, every follower read (meta, mids, copy fills, clearinghouseState,
exposure) and every order use the follower network. Unknown names, legacy URLs on the other network
and state folders stamped for another pair refuse to start; one engine per state folder.

Global Controls: all eight take effect in Core with the UI's meaning (0/missing = off, empty
allowlist = all). Total and per-asset caps use follower exchange truth over every DEX scope and fail
closed when it is unreadable; closes are never blocked by entry controls.

Run: python test_core_network_and_global_controls.py   # RESULT:: markers, exit 0/1. No network, no orders.
"""
from __future__ import annotations

import json
import re
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# Liquidity floor (min_24h_notional_usd, default 10000) fails closed on unreadable volume. These tests
# exercise other gates, so every coin reads as liquid here. The floor itself is covered by
# test_core_liquidity_gate.py.
class _LiquidEverything(dict):
    def __init__(self):
        super().__init__({'_': 1.0})
    def get(self, key, default=None):
        return 1e12
RESULTS = []
FOLLOWER = "0x" + "c" * 40
LEADER = "0x" + "d" * 40
T_INFO, M_INFO = "https://api.hyperliquid-testnet.xyz/info", "https://api.hyperliquid.xyz/info"


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if (detail and not cond) else ""))


def run_py(code: str, env: dict, args=()) -> subprocess.CompletedProcess:
    full = {k: v for k, v in os.environ.items() if not k.startswith("HL_")}
    full.update(env)
    full["HL_LIVE_ENV_FILE"] = str(Path(tempfile.mkdtemp()) / "none.env")
    return subprocess.run([sys.executable, "-c", code, *args], cwd=str(HERE), env=full, capture_output=True, text=True, timeout=180)


def last_json(r: subprocess.CompletedProcess):
    return json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 and r.stdout.strip() else r.stderr[-400:]


def network_tests() -> None:
    import exchange_truth as X

    nets = X.resolve_networks({})
    check("N1_DEFAULT_LEADER_MAINNET_FOLLOWER_TESTNET",
          nets["leader"]["info"] == M_INFO and nets["follower"]["info"] == T_INFO
          and nets["follower"]["exchange"] == "https://api.hyperliquid-testnet.xyz/exchange"
          and nets["leader"]["ws"] == "wss://api.hyperliquid.xyz/ws", str(nets))

    def refused(env):
        try:
            X.resolve_networks(env)
            return False
        except X.NetworkConfigError:
            return True
    check("N2_UNKNOWN_NETWORK_REFUSED", refused({"HL_FOLLOWER_NETWORK": "devnet"}) and refused({"HL_LEADER_NETWORK": "x"}))
    check("N3_LEGACY_URLS_ON_OTHER_NETWORK_REFUSED",
          refused({"HL_LIVE_ORDER_ENDPOINT": "https://api.hyperliquid.xyz/exchange"})
          and refused({"HL_LIVE_WS_URL": "wss://api.hyperliquid-testnet.xyz/ws"})
          and refused({"HL_INFO_URL": M_INFO})                       # Core's shared URL cannot serve both
          and not refused({"HL_INFO_URL": M_INFO, "HL_FOLLOWER_NETWORK": "mainnet"}))
    d = Path(tempfile.mkdtemp(prefix="netstamp_"))
    X.claim_network_stamp(d, nets)
    X.claim_network_stamp(d, nets)
    try:
        X.claim_network_stamp(d, X.resolve_networks({"HL_FOLLOWER_NETWORK": "mainnet"}))
        stamped_refused = False
    except X.NetworkConfigError:
        stamped_refused = True
    check("N4_STATE_FOLDER_BOUND_TO_ONE_NETWORK_PAIR", stamped_refused)

    probe = ("import HL_Live_Copy_Service_Core as c, json;"
             "print(json.dumps([c.HL_EXCHANGE_URL, c.HL_WS_URL, c.HL_INFO_URL, c.HL_LEADER_INFO_URL, c.AUDIT_DIR.name]))")
    got = last_json(run_py(probe, {"HL_LEADER_NETWORK": "mainnet", "HL_FOLLOWER_NETWORK": "testnet"}))
    check("N5_CORE_CROSS_NETWORK_ENDPOINTS_AND_STATE_FOLDER",
          got == ["https://api.hyperliquid-testnet.xyz/exchange", "wss://api.hyperliquid.xyz/ws", T_INFO, M_INFO,
                  "hl_live_copy_audit_testnet"], str(got))
    got = last_json(run_py(probe, {"HL_FOLLOWER_NETWORK": "mainnet"}))
    check("N5_CORE_MAINNET_KEEPS_HISTORICAL_STATE_FOLDER",
          got == ["https://api.hyperliquid.xyz/exchange", "wss://api.hyperliquid.xyz/ws", M_INFO, M_INFO,
                  "hl_live_copy_audit"], str(got))
    # these probes import Core with its DEFAULT state folder (the live one on the PC): importing must write nothing
    quiet = Path(tempfile.mkdtemp(prefix="importquiet_"))
    run_py("import HL_Live_Copy_Service_Core as c; print(c.AUDIT_DIR)", {"HL_LIVE_AUDIT_DIR": str(quiet)})
    check("N5_IMPORTING_CORE_WRITES_NOTHING_TO_THE_STATE_FOLDER", not any(quiet.rglob("*")), str(list(quiet.rglob("*"))[:5]))
    r = run_py(probe, {"HL_LIVE_ORDER_ENDPOINT": "https://api.hyperliquid.xyz/exchange"})
    check("N5_CORE_MISMATCHED_ENDPOINT_REFUSES_TO_START", r.returncode != 0 and "NETWORK_ENDPOINT_MISMATCH" in r.stderr, r.stderr[-200:])

    route = r'''
import json, HL_Live_Copy_Service_Core as c
calls = []
class R:
    def __init__(self, body): self.body = body
    def json(self): return self.body
def post(url, json=None, timeout=None):
    calls.append([url, json.get("type")])
    t = json.get("type")
    return R({"BTC": "1"} if t == "allMids" else {"assetPositions": []} if t == "clearinghouseState" else [])
c.requests.post = post
c.USER_WALLET = "''' + FOLLOWER + r'''"
c.LeaderFillIngestor().poll_hyperliquid_fills("''' + LEADER + r'''", 0, 1)
c.CopyAccountIngestor().poll_copy_account_fills("''' + FOLLOWER + r'''", 0, 1)
gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter()); gw._fetch_all_mids()
c.ExchangeReconciler(c.ManualLedger(), c.AuditLogWriter()).fetch_snapshot()
print(json.dumps(calls))
'''
    calls = last_json(run_py(route, {"HL_LEADER_NETWORK": "mainnet", "HL_FOLLOWER_NETWORK": "testnet",
                                     "HL_LIVE_AUDIT_DIR": str(Path(tempfile.mkdtemp()))}))
    check("N6_LEADER_FILLS_FROM_LEADER_NETWORK", isinstance(calls, list) and calls[0] == [M_INFO, "userFillsByTime"], str(calls))
    check("N6_FOLLOWER_FILLS_MIDS_AND_SNAPSHOT_FROM_FOLLOWER_NETWORK",
          isinstance(calls, list) and all(u == T_INFO for u, _ in calls[1:])
          and [t for _, t in calls[1:]][:3] == ["userFillsByTime", "allMids", "clearinghouseState"],
          str(calls))

    lock = "import sys, time, HL_Live_Copy_Service_Core as c; c.acquire_instance_lock(c.AUDIT_DIR); print('LOCKED', flush=True); time.sleep(float(sys.argv[1]))"
    shared = str(Path(tempfile.mkdtemp(prefix="inst_")))
    env = {k: v for k, v in os.environ.items() if not k.startswith("HL_")}
    env.update({"HL_LIVE_AUDIT_DIR": shared, "HL_LIVE_ENV_FILE": "/nonexistent.env"})
    first = subprocess.Popen([sys.executable, "-c", lock, "30"], cwd=str(HERE), env=env, stdout=subprocess.PIPE, text=True)
    first.stdout.readline()
    second = run_py(lock, {"HL_LIVE_AUDIT_DIR": shared}, ["0"])
    other = run_py(lock, {"HL_LIVE_AUDIT_DIR": str(Path(tempfile.mkdtemp(prefix="inst_")))}, ["0"])
    first.kill()
    first.wait()
    after = run_py(lock, {"HL_LIVE_AUDIT_DIR": shared}, ["0"])
    check("N7_SECOND_ENGINE_ON_SAME_STATE_REFUSED", second.returncode != 0 and "INSTANCE_ALREADY_RUNNING" in second.stderr, second.stderr[-200:])
    check("N7_PARALLEL_ENGINES_ON_SEPARATE_STATE_RUN", other.returncode == 0 and "LOCKED" in other.stdout, other.stderr[-200:])
    check("N7_LOCK_RELEASED_WHEN_PROCESS_DIES", after.returncode == 0 and "LOCKED" in after.stdout, after.stderr[-200:])

    path_probe = "import json, HL_Live_Copy_Service_Core as c; print(json.dumps(str(c._global_instance_lock_path())))"
    program_data_a = str(Path(tempfile.mkdtemp(prefix="programdata_a_")))
    program_data_b = str(Path(tempfile.mkdtemp(prefix="programdata_b_")))
    first_env = {k: v for k, v in os.environ.items() if not k.startswith("HL_")}
    first_env.update({"HL_LIVE_AUDIT_DIR": str(Path(tempfile.mkdtemp(prefix="global_a_"))),
                      "HL_LIVE_ENV_FILE": "/nonexistent.env", "PROGRAMDATA": program_data_a,
                      "HL_LIVE_GLOBAL_LOCK_FILE": str(Path(tempfile.mkdtemp(prefix="lock_a_")) / "engine.lock"),
                      "LOCALAPPDATA": str(Path(tempfile.mkdtemp(prefix="user_a_")))})
    second_env = {"PROGRAMDATA": program_data_b,
                  "HL_LIVE_GLOBAL_LOCK_FILE": str(Path(tempfile.mkdtemp(prefix="lock_b_")) / "engine.lock"),
                  "LOCALAPPDATA": str(Path(tempfile.mkdtemp(prefix="user_b_")))}
    first_path = last_json(run_py(path_probe, first_env))
    second_path = last_json(run_py(path_probe, second_env))
    expected_lock_suffix = Path("HL_Live_Copy_Service_Core") / "engine-global.lock"
    check("N7_GLOBAL_LOCK_PATH_MACHINE_PROGRAMDATA_SCOPE",
          first_path == second_path and Path(first_path).parts[-2:] == expected_lock_suffix.parts,
          str([first_path, second_path]))

    global_lock = ("import sys, time, HL_Live_Copy_Service_Core as c; "
                   "c._global_instance_lock_path = lambda: c.Path(sys.argv[2]); "
                   "c.acquire_global_instance_lock(c.AUDIT_DIR); print('LOCKED', flush=True); time.sleep(float(sys.argv[1]))")
    global_lock_path = str(Path(tempfile.mkdtemp(prefix="global_lock_")) / "engine.lock")
    first_global = subprocess.Popen([sys.executable, "-c", global_lock, "30", global_lock_path], cwd=str(HERE), env=first_env,
                                    stdout=subprocess.PIPE, text=True)
    try:
        first_global.stdout.readline()
        second_global = run_py(global_lock, second_env, ["0", global_lock_path])
    finally:
        first_global.kill()
        first_global.wait()
    check("N7_GLOBAL_LOCK_SHARED_ACROSS_USERS",
          second_global.returncode != 0 and "INSTANCE_ALREADY_RUNNING_GLOBAL" in second_global.stderr,
          second_global.stderr[-200:])

    ui_probe = ("import HL_Copy_App_SSOT as u, json; print(json.dumps([u.LIVE_COPY_AUDIT_DIR.name, u.FOLLOWER_INFO_URL,"
                " u.APP_PORT, u.LIVE_CONFIG_FILE == u.LIVE_COPY_CONFIG_FILE]))")
    ui_dir = Path(tempfile.mkdtemp(prefix="ui_")) / "state_testnet"
    got = last_json(run_py(ui_probe, {"HL_FOLLOWER_NETWORK": "testnet", "HL_APP_PORT": "8011", "HL_LIVE_AUDIT_DIR": str(ui_dir)}))
    check("N8_UI_USES_FOLLOWER_NETWORK_STATE_AND_PORT", got == ["state_testnet", T_INFO, 8011, True], str(got))
    r = run_py(ui_probe, {"HL_FOLLOWER_NETWORK": "mainnet", "HL_LIVE_AUDIT_DIR": str(ui_dir)})
    check("N8_UI_REFUSES_STATE_FOLDER_OF_OTHER_NETWORK", r.returncode != 0 and "NETWORK_STAMP_MISMATCH" in r.stderr, r.stderr[-200:])


def global_controls_tests() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="coregc_"))
    os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LEADER_NETWORK": "mainnet", "HL_FOLLOWER_NETWORK": "testnet",
                       "HL_LIVE_ENV_FILE": str(tmp / "none.env"), "HL_FOLLOWER_DEXES": "xyz"})  # HIP-3 DEX in scope
    os.environ["HL_LIVE_CAP_SIZE_DOWN"] = "0"  # these tests pin the block-whole accounting; size-down has its own test file
    import HL_Live_Copy_Service_Core as c
    # Harness seed (12-10): the entry gate needs a FRESH validated follower snapshot stamp (COPY_POLL_STALE).
    import json as _json, time as _time
    _d = c.load_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {})  # the stamp must name the on-disk snapshot (head d6fbd626)
    _sid = str(_d.get("snapshot_id") or "harness-seed") if isinstance(_d, dict) else "harness-seed"
    if not (isinstance(_d, dict) and _d.get("snapshot_id")):
        c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {**(_d if isinstance(_d, dict) else {}), "snapshot_id": _sid})
    c.COPY_POLL_STATE_FILE.write_text(_json.dumps({"last_exchange_snapshot_refresh_ms": int(_time.time() * 1000), "last_exchange_snapshot_id": _sid}))
    import _harness_dex_list  # noqa: F401  (test harness: no network to perpDexs)
    c.DAY_VOLUME_FETCHER = _LiquidEverything
    import HL_Copy_App_SSOT as ui
    from fastapi.testclient import TestClient
    ui.LIVE_COPY_CONFIG_FILE = c.LIVE_CONFIG_FILE
    client = TestClient(ui.app)
    c.USER_WALLET = FOLLOWER
    book = {"positions": [], "down": False, "reads": 0}

    def fetcher(payload):
        if payload.get("type") == "perpDexs":
            return [{"name": "xyz"}]
        book["reads"] += 1
        if book["down"]:
            raise RuntimeError("scope unavailable")
        return {"assetPositions": [{"position": p} for p in book["positions"] if p.get("dex", "") == payload.get("dex", "")]}
    c.EXPOSURE_FETCHER = fetcher
    mids = {"BTC": 100.0, "ETH": 400.0}   # follower-network mids (the leader fills below also print at 100)

    def mids_fetcher(payload):
        if payload.get("type") == "perpDexs":
            return []
        return {k: str(v) for k, v in mids.items()}
    c.MIDS_FETCHER = mids_fetcher
    c.LEADER_MIDS_FETCHER = lambda payload: [] if payload.get("type") == "perpDexs" else {"BTC": "100"}  # leader market now

    def set_mid(px):
        mids.clear()
        if px:
            mids["BTC"] = px
        c._FOLLOWER_MIDS.update(px={}, ms=0)

    def config(_armed=False, **gc):
        c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": _armed,
                                                  "global_controls": {**({"send_mode": "ON"} if _armed else {}), **gc}, "wallets": {
            LEADER: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 1000}}})

    seq = [0]

    def fill(side="BUY", coin="BTC", price=100.0, size=1.0, start=None):
        seq[0] += 1
        raw = {"startPosition": start} if start is not None else {}
        return c.LeaderFill(f"f{seq[0]}", LEADER, coin, side, price, size, c.utc_now_ms(), "TEST", 0, raw)

    def decide(gc, positions=(), side="BUY", coin="BTC", ledger=None, builder=None, start=None):
        config(**gc)
        book["positions"] = list(positions)
        b = builder or c.IntentBuilder(c.ConfigManager(), ledger or c.ManualLedger(path=tmp / f"pos{seq[0]}.json"))
        i = b.build(fill(side, coin, start=start))
        return i.decision, i.reason

    eth = {"coin": "ETH", "szi": "5", "positionValue": "2000"}
    hip3 = {"coin": "xyz:GOLD", "szi": "1", "positionValue": "700", "dex": "xyz"}
    # fixed_notional 1000 at price 100 -> entry of 10 BTC = $1000
    check("G0_ALL_OFF_ENTRY_ALLOWED", decide({})[0] == "ENTRY_ALLOWED", str(decide({})))
    check("G0_NO_EXPOSURE_READS_WHEN_CAPS_OFF", book["reads"] == 0, str(book["reads"]))
    d = decide({"max_total_live_exposure_usd": 3500}, [eth, hip3])
    check("G1_TOTAL_CAP_COUNTS_EVERY_DEX_FROM_EXCHANGE", d == ("SEND_BLOCKED_RISK", "max total exposure exceeded"), str(d))
    check("G1_TOTAL_WITHIN_CAP_ALLOWED", decide({"max_total_live_exposure_usd": 5000}, [eth, hip3])[0] == "ENTRY_ALLOWED")
    d = decide({"max_asset_directional_exposure_usd": 1500}, [{"coin": "BTC", "szi": "6", "positionValue": "600"}])
    check("G2_ASSET_DIRECTIONAL_CAP_BLOCKS", d == ("SEND_BLOCKED_RISK", "max asset directional exposure exceeded"), str(d))
    d = decide({"max_asset_directional_exposure_usd": 1500}, [{"coin": "BTC", "szi": "-6", "positionValue": "600"}])
    check("G2_ASSET_DIRECTIONAL_COUNTS_NET_DIRECTION", d[0] == "ENTRY_ALLOWED", str(d))
    d = decide({"max_wallet_exposure_usd": 500})
    check("G3_WALLET_CAP_BLOCKS", d == ("SEND_BLOCKED_RISK", "max wallet exposure exceeded"), str(d))
    check("G4_BLOCKLIST_BLOCKS_ENTRY", decide({"symbol_blocklist": ["BTC"]}) == ("SYMBOL_UNAVAILABLE", "SYMBOL_BLOCKED"))
    # Symbol blocklist (Boss global control): a blocked symbol takes no new exposure; a close on it is never blocked
    long_btc = [{"coin": "BTC", "szi": "6", "positionValue": "600"}]
    check("G4_BLOCKLIST_BLOCKS_ADD", decide({"symbol_blocklist": ["BTC"]}, long_btc, side="BUY", start=6.0)[1] == "SYMBOL_BLOCKED",
          str(decide({"symbol_blocklist": ["BTC"]}, long_btc, side="BUY", start=6.0)))
    own_led = c.ManualLedger(path=tmp / "blocklist_close_led.json")
    own_led.sleeve(LEADER, "BTC")["signed_size"] = 6.0   # we hold the leader's 6 long: a SELL is a close
    own_led._recompute_net(own_led.data)
    close_d = decide({"symbol_blocklist": ["BTC"]}, long_btc, side="SELL", ledger=own_led, start=6.0)
    check("G4_BLOCKLIST_NEVER_BLOCKS_A_CLOSE", close_d[1] != "SYMBOL_BLOCKED" and close_d[0] != "SYMBOL_UNAVAILABLE", str(close_d))
    # unreadable 24h volume: opens fail closed, a close still goes through
    _seam = c.DAY_VOLUME_FETCHER
    c.DAY_VOLUME_FETCHER = lambda: {}
    add_unreadable = decide({}, long_btc, side="BUY", start=6.0)
    close_unreadable = decide({}, long_btc, side="SELL", ledger=own_led, start=6.0)
    c.DAY_VOLUME_FETCHER = _seam
    check("G4_UNREADABLE_VOLUME_COPIES_ADD", add_unreadable[0] == "ENTRY_ALLOWED", str(add_unreadable))  # CRITICAL row is written on the send
    check("G4_CLOSE_WITH_UNREADABLE_VOLUME_GOES_THROUGH", close_unreadable[0] != "SYMBOL_UNAVAILABLE", str(close_unreadable))
    check("G5_ALLOWLIST_BLOCKS_OTHERS", decide({"symbol_allowlist": ["ETH"]}) == ("SYMBOL_UNAVAILABLE", "SYMBOL_NOT_ALLOWED"))
    check("G5_ALLOWLISTED_PASSES", decide({"symbol_allowlist": ["ETH", "BTC"]})[0] == "ENTRY_ALLOWED")
    check("G6_MAX_ORDER_NOTIONAL_BLOCKS", decide({"max_order_notional_usd": 500}) == ("SEND_BLOCKED_RISK", "max order notional exceeded"))

    book["down"] = True
    d = decide({"max_total_live_exposure_usd": 5000})
    check("G7_UNREADABLE_EXCHANGE_TRUTH_FAILS_CLOSED", d[0] == "SEND_BLOCKED_RISK" and "unavailable" in d[1], str(d))
    book["down"] = False

    config(max_total_live_exposure_usd=3500)
    book["positions"] = [eth]
    b = c.IntentBuilder(c.ConfigManager(), c.ManualLedger(path=tmp / "burst.json"))
    first, second = b.build(fill()), b.build(fill())
    check("G8_BURST_INSIDE_CACHE_WINDOW_CANNOT_PASS_CAP",
          first.decision == "ENTRY_ALLOWED" and second.decision == "SEND_BLOCKED_RISK", f"{first.decision} {second.decision}")

    # a close is never blocked by entry controls, even with every control tripped
    ledger = c.ManualLedger(path=tmp / "exit.json")
    ledger.sleeve(LEADER, "BTC")["signed_size"] = 10.0
    d = decide({"symbol_blocklist": ["BTC"], "symbol_allowlist": ["ETH"], "max_total_live_exposure_usd": 1,
                "max_asset_directional_exposure_usd": 1, "max_wallet_exposure_usd": 1, "max_order_notional_usd": 1},
               side="SELL", ledger=ledger, start="1.0")
    check("G9_CLOSE_NEVER_BLOCKED_BY_ENTRY_CONTROLS", d[0] == "EXIT_ALLOWED", str(d))

    config()
    check("G10_MISSING_SLIPPAGE_IS_BOSS_DEFAULT_02PCT", c.ConfigManager().marketable_bps() == 20.0
          and ui._global_controls_for_ui({})["marketable_slippage_pct"] == 0.2)
    config(marketable_bps=0)
    check("G10_EXPLICIT_ZERO_SLIPPAGE_STAYS_ZERO", c.ConfigManager().marketable_bps() == 0.0)
    config()
    check("G10_MISSING_CLOSE_DIFF_IS_OFF_NOT_HIDDEN_025PCT", c.ConfigManager().max_close_adverse_diff_pct() == 0.0)
    r = client.post("/api/global-controls", json={"marketable_slippage_pct": 0.05, "max_close_adverse_diff_pct": 0.3,
                                                  "max_asset_directional_exposure_usd": 900})
    cm = c.ConfigManager()
    check("G11_UI_SAVE_REACHES_CORE", r.status_code == 200 and cm.marketable_bps() == 5.0
          and cm.max_close_adverse_diff_pct() == 0.3 and cm.max_asset_directional_exposure() == 900.0,
          f"{r.status_code} {cm.marketable_bps()} {cm.max_close_adverse_diff_pct()} {cm.max_asset_directional_exposure()}")
    g = ui._execution_guards_info()
    check("G11_UI_SHOWS_EFFECTIVE_VALUES_AND_NETWORKS", g.get("marketable_bps") == 5.0 and g.get("close_adverse_diff_pct") == 0.3
          and g.get("networks") == {"leader": "mainnet", "follower": "testnet"}, str(g))

    # wire level: limit price, cross-network re-pricing, close-diff guard (fake exchange, no network)
    class FakeExchange:
        def __init__(self):
            self.calls = []

        def order(self, coin, is_buy, size, px, tif, reduce_only=False, cloid=None):  # Triage C: core passes cloid= (T1a)
            self.calls.append({"coin": coin, "size": size, "px": px, "reduce_only": reduce_only})
            return {"status": "ok", "response": {"type": "order", "data": {"statuses": [
                {"filled": {"totalSz": str(size), "avgPx": str(px), "oid": 1}}]}}}

    resolved = {"ok": True, "sdk_coin": "BTC", "sz_decimals": 3, "price_max_decimals": 2, "perp_dexs": [""],
                "sdk_order_compatible": True, "min_order_value_usd": 1.0, "min_size": 0.0, "status": "OK"}

    def send(gc, side="BUY", mid=93.0, sleeve=0.0):
        config(_armed=True, **gc)  # Triage C: sends need sending armed (send_mode ON); missing send_mode is OFF
        led = c.ManualLedger(path=tmp / f"send{seq[0]}.json")
        if sleeve:
            led.sleeve(LEADER, "BTC")["signed_size"] = sleeve
            led._recompute_net(led.data)
        previous_positions = list(book["positions"])
        if side == "SELL" and sleeve:
            book["positions"] = [{"coin": "BTC", "szi": str(sleeve),
                                  "positionValue": str(abs(sleeve) * 100)}]
        # a SELL with a sleeve is a close: the leader fill flattens the leader, so the start proves it
        intent = c.IntentBuilder(c.ConfigManager(), led).build(fill(side, start="1.0" if (side == "SELL" and sleeve) else None))
        fake = FakeExchange()
        gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
        gw._resolve_coin = lambda coin: dict(resolved)
        gw._get_exchange_client = lambda *a, **k: fake
        gw._exchange_client_has_symbol = lambda *a, **k: True
        gw._validate_final_wire_order = lambda *a, **k: (True, {})
        gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
        set_mid(mid)
        os.environ["HL_LIVE_HL_PRIVATE_KEY"] = "0x" + "1" * 64   # placeholder; the fake exchange never signs
        saved = c.HLAccount, c.HLExchange
        c.HLAccount, c.HLExchange = object, object
        try:
            ok, status, res = gw._send_real(intent)
        finally:
            c.HLAccount, c.HLExchange = saved
            os.environ.pop("HL_LIVE_HL_PRIVATE_KEY", None)
            book["positions"] = previous_positions
        return status, fake.calls, intent

    status, calls, intent = send({"marketable_bps": 10, "max_close_adverse_diff_pct": 0.2})
    check("G12_CROSS_NETWORK_LIMIT_FROM_FOLLOWER_MID_UNITS_KEPT",
          len(calls) == 1 and abs(calls[0]["px"] - 93.09) < 1e-9 and abs(calls[0]["size"] - intent.copy_size) < 1e-9,
          f"{status} {calls} size={intent.copy_size}")
    status, calls, _ = send({}, mid=0.0)
    check("G12_CROSS_NETWORK_NO_FOLLOWER_PRICE_NO_ORDER", status == "SEND_NOT_ATTEMPTED_FOLLOWER_PRICE_UNAVAILABLE" and not calls, status)
    status, calls, _ = send({"marketable_bps": 50, "max_close_adverse_diff_pct": 0.2}, side="SELL", mid=100.0, sleeve=10.0)
    check("G13_CLOSE_DIFF_ALERT_DOES_NOT_BLOCK_CLOSE",
          len(calls) == 1, f"{status} {calls}")
    status, calls, _ = send({"marketable_bps": 10, "max_close_adverse_diff_pct": 0.2}, side="SELL", mid=100.0, sleeve=10.0)
    # Triage C: checklist line 9 - closes are not reduce-only unless the exchange requires it; expectation was stale
    check("G13_CLOSE_WITHIN_DIFF_SENT_NOT_REDUCE_ONLY", len(calls) == 1 and calls[0]["reduce_only"] is False, f"{status} {calls}")
    status, calls, _ = send({"marketable_bps": 50}, side="SELL", mid=100.0, sleeve=10.0)
    check("G13_ZERO_CLOSE_DIFF_IS_OFF", len(calls) == 1, f"{status} {calls}")

    # A positive threshold changes the engine alert, not close permission.
    before_alerts = [row for row in c.iter_csv_rows(c.RECONCILIATION_CSV)
                     if row.get("event") == "CLOSE_PRICE_ALERT" and row.get("status") == "CLOSE_DIFF_VS_MID"]
    alert_status, alert_calls, _ = send({"marketable_bps": 50, "max_close_adverse_diff_pct": 0.2},
                                        side="SELL", mid=100.0, sleeve=10.0)
    alert_rows = [row for row in c.iter_csv_rows(c.RECONCILIATION_CSV)
                  if row.get("event") == "CLOSE_PRICE_ALERT" and row.get("status") == "CLOSE_DIFF_VS_MID"]
    no_alert_status, no_alert_calls, _ = send({"marketable_bps": 10, "max_close_adverse_diff_pct": 0.0},
                                               side="SELL", mid=100.0, sleeve=10.0)
    after_rows = [row for row in c.iter_csv_rows(c.RECONCILIATION_CSV)
                  if row.get("event") == "CLOSE_PRICE_ALERT" and row.get("status") == "CLOSE_DIFF_VS_MID"]
    check("G13_CLOSE_THRESHOLD_CHANGES_ALERT", len(alert_rows) > len(before_alerts)
          and len(after_rows) == len(alert_rows)
          and len(alert_calls) == 1 and len(no_alert_calls) == 1
          and alert_status != "SEND_NOT_ATTEMPTED_RISK_BLOCKED"
          and no_alert_status != "SEND_NOT_ATTEMPTED_RISK_BLOCKED",
          f"alerts={len(alert_rows)}->{len(after_rows)} calls={len(alert_calls)}/{len(no_alert_calls)}")

    # ---- review fixes (PR #4 independent review) --------------------------------------------
    # R1: limits are checked at the follower price the order fills at, not the leader price
    set_mid(300.0)                      # testnet book 3x mainnet: $1000 of leader-priced units is $3000 here
    d = decide({"max_order_notional_usd": 2000})
    check("R1_CROSS_NETWORK_MAX_ORDER_AT_FOLLOWER_PRICE", d == ("SEND_BLOCKED_RISK", "max order notional exceeded"), str(d))
    d = decide({"max_total_live_exposure_usd": 2500})
    check("R1_CROSS_NETWORK_TOTAL_CAP_AT_FOLLOWER_PRICE", d == ("SEND_BLOCKED_RISK", "max total exposure exceeded"), str(d))
    d = decide({"max_asset_directional_exposure_usd": 2500})
    check("R1_CROSS_NETWORK_ASSET_CAP_AT_FOLLOWER_PRICE", d[1] == "max asset directional exposure exceeded", str(d))
    d = decide({"max_order_notional_usd": 1000, "marketable_bps": 50}) if set_mid(100.0) is None else None
    check("R1_SLIPPAGE_COUNTS_TOWARD_ORDER_VALUE", d == ("SEND_BLOCKED_RISK", "max order notional exceeded"), str(d))
    set_mid(0.0)
    d = decide({})
    check("R1_NO_FOLLOWER_PRICE_NO_ENTRY", d[0] == "SEND_BLOCKED_RISK" and "no fresh follower" in d[1], str(d))
    set_mid(100.0)
    status, calls, _ = send({"max_order_notional_usd": 1005}, mid=110.0)   # price moved between decision and wire
    check("R1_FINAL_WIRE_NOTIONAL_RECHECKED", status == "SEND_NOT_ATTEMPTED_MAX_ORDER_NOTIONAL" and not calls, f"{status} {calls}")

    # R2 (ENG-016): never net into inventory the engine does not own
    def armed(**gc):
        c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON", **gc}, "wallets": {
            LEADER: {"enabled": True, "mode": "LIVE", "copy_mode": "fixed", "fixed_notional": 1000}}})
    set_mid(100.0)
    armed()
    book["positions"] = [{"coin": "BTC", "szi": "-0.4", "positionValue": "40"}]     # Build 4 leftover short
    i = c.IntentBuilder(c.ConfigManager(), c.ManualLedger(path=tmp / "r2a.json")).build(fill())
    check("R2_FOREIGN_INVENTORY_DOES_NOT_VETO_ENTRY", i.decision == "ENTRY_ALLOWED", i.reason)  # ruling: external inventory cannot veto
    book["positions"] = [{"coin": "ETH", "szi": "-0.4", "positionValue": "40"}]
    i = c.IntentBuilder(c.ConfigManager(), c.ManualLedger(path=tmp / "r2b.json")).build(fill())
    check("R2_OTHER_COINS_UNAFFECTED", i.decision == "ENTRY_ALLOWED", i.reason)
    book["down"] = True
    i = c.IntentBuilder(c.ConfigManager(), c.ManualLedger(path=tmp / "r2c.json")).build(fill())
    check("R2_UNREADABLE_POSITIONS_FAIL_CLOSED", i.decision == "SEND_BLOCKED_RISK" and "FOLLOWER_POSITIONS_UNAVAILABLE" in i.reason, i.reason)
    led = c.ManualLedger(path=tmp / "r2d.json")
    led.sleeve(LEADER, "BTC")["signed_size"] = 10.0
    i = c.IntentBuilder(c.ConfigManager(), led).build(fill("SELL", start="1.0"))
    check("R2_EXITS_NOT_GATED", i.decision == "EXIT_ALLOWED", i.reason)
    book["down"] = False
    book["positions"] = []
    b = c.IntentBuilder(c.ConfigManager(), c.ManualLedger(path=tmp / "r2e.json"))
    first = b.build(fill())
    book["positions"] = [{"coin": "BTC", "szi": "10", "positionValue": "1000"}]     # our own fill, ledger not yet updated
    second = b.build(fill())
    check("R2_OWN_FILL_INSIDE_SETTLE_WINDOW_NOT_MISREAD", first.decision == "ENTRY_ALLOWED" and second.decision == "ENTRY_ALLOWED",
          f"{first.reason} | {second.reason}")
    book["positions"] = []

    # R3: exits are not trapped by a missing or stale follower mid
    calls_seen = []

    def dex_mids(payload):
        calls_seen.append(payload)
        if payload.get("type") == "perpDexs":
            return [{"name": "xyz"}]
        return {"xyz:GOLD": "2500"} if payload.get("dex") == "xyz" else {"BTC": "100"}
    c.MIDS_FETCHER = dex_mids
    c._FOLLOWER_MIDS.update(px={}, ms=0)
    check("R3_HIP3_MIDS_FETCHED_PER_DEX", c.follower_mid("xyz:GOLD") == 2500.0 and c.follower_mid("BTC") == 100.0,
          str(calls_seen))
    c._FOLLOWER_MIDS["ms"] = c.utc_now_ms() - 60_000
    c.MIDS_FETCHER = lambda payload: (_ for _ in ()).throw(RuntimeError("mids down"))
    check("R3_STALE_MIDS_COUNT_AS_NONE", c.follower_mid("BTC") == 0.0)
    book["positions"] = [{"coin": "BTC", "szi": "10", "positionValue": "990"}]
    status, calls, _ = send({"marketable_bps": 10}, side="SELL", mid=0.0, sleeve=10.0)
    # Close crossing rule (commit 72167888: close_base_bps = max(marketable_bps + 1, HL_LIVE_CLOSE_OFFSET_BPS=50)):
    # a SELL close from base 100 rests 50 bps through the book = 99.5. Stale expectation 98.9 (10 bps) removed.
    check("R3_EXIT_PRICED_FROM_OWN_POSITION_WHEN_NO_MID",
          len(calls) == 1 and calls[0]["reduce_only"] is False and abs(calls[0]["px"] - 99.5) < 0.01, f"{status} {calls}")
    book["positions"] = []
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter())
    status, calls, _ = send({}, side="SELL", mid=0.0, sleeve=10.0)
    # C-01 (coordinator 23:54Z; Boss line 5: closes never blocked; line 8: a close rests at the leader's price): an EXIT with
    # no follower price at all is sent reduce-only at the leader's price and is never refused as unpriced.
    check("R3_EXIT_WITH_NO_PRICE_AT_ALL_IS_SENT_AT_LEADER_PRICE", status != "SEND_NOT_ATTEMPTED_FOLLOWER_PRICE_UNAVAILABLE"
          and len(calls) == 1 and calls[0]["reduce_only"] is False, f"{status} {calls}")
    c.MIDS_FETCHER = mids_fetcher

    # F (OD-01, Boss ruling 2026-10-09): entries are priced from a FRESH follower-market mid on any network
    saved_leader = c.LEADER_NETWORK
    c.LEADER_NETWORK = c.FOLLOWER_NETWORK
    try:
        status, calls, intent = send({"marketable_bps": 20}, mid=99.0)            # leader printed at 100
        check("F1_SAME_NETWORK_ENTRY_PRICED_FROM_FRESH_MID_NOT_LEADER_PRICE",
              len(calls) == 1 and abs(calls[0]["px"] - 99.19) < 1e-9 and abs(calls[0]["size"] - intent.copy_size) < 1e-9,
              f"{status} {calls}")
        # Boss's missed-entry rule: 20 % away from the leader's price is far beyond 0.2 % -> no chase (see test_core_missed_entry_rule)
        status, calls, _ = send({"marketable_bps": 20}, mid=120.0)
        check("F1_PRICE_MOVED_TOO_FAR_IS_NOT_CHASED", len(calls) == 1 and abs(calls[0]["px"] - 100.0) < 1e-9, f"{status} {calls}")
        status, calls, _ = send({"marketable_bps": 20}, mid=0.0)
        check("F2_SAME_NETWORK_ENTRY_WITHOUT_FRESH_MID_NOT_SENT",
              status == "SEND_NOT_ATTEMPTED_FOLLOWER_PRICE_UNAVAILABLE" and not calls, status)
        set_mid(120.0)
        c._FOLLOWER_MIDS["ms"] = c.utc_now_ms() - 60_000
        c.MIDS_FETCHER = lambda payload: (_ for _ in ()).throw(RuntimeError("mids down"))
        d = decide({})
        check("F3_STALE_MID_BLOCKS_ENTRY_DECISION", d[0] == "SEND_BLOCKED_RISK" and "no fresh follower" in d[1], str(d))
        c.MIDS_FETCHER = mids_fetcher
        status, calls, _ = send({"marketable_bps": 20}, side="SELL", mid=120.0, sleeve=10.0)
        # Close crossing rule (commit 72167888): base 100, offset max(20 + 1, 50) = 50 bps -> 99.5. Stale expectation 99.8 removed.
        check("F4_SAME_NETWORK_EXIT_UNCHANGED_LEADER_PRICE", len(calls) == 1 and abs(calls[0]["px"] - 99.5) < 1e-9, f"{status} {calls}")
    finally:
        c.LEADER_NETWORK = saved_leader
        c.MIDS_FETCHER = mids_fetcher
        set_mid(100.0)

    # R4 / R5: the UI tells the truth about slippage 0 and reads the engine's env file
    panel = ui.render_live_copy_control_panel()
    check("R4_UI_SAYS_ZERO_SLIPPAGE_MAY_NOT_FILL", "0 = NO slippage allowed" in panel and "0 = no slippage allowed" in panel)
    env_dir = Path(tempfile.mkdtemp(prefix="envf_"))
    (env_dir / "alt.env").write_text("HL_FOLLOWER_NETWORK=mainnet\nHL_LIVE_AUDIT_DIR=" + str(env_dir / "main_state") + "\n")
    probe = ("import HL_Copy_App_SSOT as u, json; print(json.dumps([u.FOLLOWER_NETWORK, u.LIVE_COPY_AUDIT_DIR.name]))")
    r = subprocess.run([sys.executable, "-c", probe], cwd=str(HERE), capture_output=True, text=True, timeout=180,
                       env={**{k: v for k, v in os.environ.items() if not k.startswith("HL_")}, "HL_LIVE_ENV_FILE": str(env_dir / "alt.env")})
    got = last_json(r)
    check("R5_UI_READS_THE_ENGINES_ENV_FILE", got == ["mainnet", "main_state"], str(got))

    src = (HERE / "HL_Live_Copy_Service_Core.py").read_text(encoding="utf-8-sig")
    sites = len(re.findall(r"exchange\.order\((?!\))", src))
    check("G14_NO_NEW_ORDER_SITE", sites <= 4, str(sites))


def main() -> None:
    network_tests()
    global_controls_tests()
    failed = [n for n, ok in RESULTS if not ok]
    print(f"TOTAL={len(RESULTS)} FAILED={len(failed)}")
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
