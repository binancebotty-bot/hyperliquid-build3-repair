#!/usr/bin/env python3
"""L3 behaviour check in a real headless browser: the REAL ORDERS pill (#lcBannerSending) on /live-copy shows the
engine's effective send state, never a guess.

Starts the UI (uvicorn, isolated state folder, no network), then for each case writes the engine's
live_service_state.json and the live config, loads the page in headless Chromium (Node Playwright, pre-installed),
and reads the pill text.

Expected pill text:
  send ON, engine effective        -> ON
  send CLOSE, engine effective     -> CLOSE ONLY
  send OFF, engine not effective   -> OFF
  send ON, no engine state file    -> UNKNOWN (never ON without the engine's word)
  send OFF, engine effective=true  -> not ON (the stored switch wins over a stale engine flag only as UNKNOWN/OFF, never ON)

Run: python3 test_live_screen_pill_browser.py   # RESULT:: markers, exit 0/1. No orders, no keys, no network.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
FOLLOWER = "0x" + "c" * 40
FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"RESULT::{name}_{'PASS' if cond else 'FAIL'}" + ("" if cond else f" | {detail}"), flush=True)
    if not cond:
        FAILS.append(name)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


NODE_PILL = r"""
const { chromium } = require('playwright');
(async () => {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    await page.goto(process.argv[1], { waitUntil: 'domcontentloaded', timeout: 30000 });
    await page.waitForFunction(() => {
      const e = document.getElementById('lcBannerSending');
      return !!e && e.textContent.trim() !== '' && e.textContent.trim() !== '—';
    }, null, { timeout: 20000 }).catch(() => {});
    const text = await page.evaluate(() => {
      const e = document.getElementById('lcBannerSending');
      return e ? e.textContent.trim() : '<missing>';
    });
    process.stdout.write(text);
  } finally {
    await browser.close();
  }
})().catch(e => { process.stdout.write('ERROR:' + e.message); process.exit(0); });
"""


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="pill_"))
    env_file = tmp / "stage2.env"
    env_file.write_text(f"HL_LIVE_HL_ACCOUNT_ADDRESS={FOLLOWER}\n", encoding="utf-8")
    config = tmp / "live_config.json"
    state = tmp / "live_service_state.json"
    base_env = dict(os.environ)
    for k in ("HL_LIVE_HL_ACCOUNT_ADDRESS", "HL_USER_WALLET", "HL_FOLLOWER_DEXES"):
        base_env.pop(k, None)
    # the app resolves its config through HL_LIVE_CONFIG_FILE (D4: one resolution); the case writes to `config`, so point the server there
    base_env.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LEADER_NETWORK": "mainnet", "HL_FOLLOWER_NETWORK": "testnet",
                     "HL_LIVE_ENV_FILE": str(env_file), "HL_LIVE_CONFIG_FILE": str(config), "PYTHONDONTWRITEBYTECODE": "1"})

    def read_pill(send_mode: str, engine) -> str:
        # The UI caches its audit summary, so every case gets a fresh server that reads the files it finds.
        config.write_text(json.dumps({"auto_send_enabled": send_mode != "OFF", "global_controls": {"send_mode": send_mode},
                                      "wallets": {}}), encoding="utf-8")
        if engine is None:
            state.unlink(missing_ok=True)
        else:
            state.write_text(json.dumps({"effective_real_orders_enabled": engine}), encoding="utf-8")
        port = free_port()
        env = dict(base_env, HL_APP_PORT=str(port))
        server = subprocess.Popen([sys.executable, "-m", "uvicorn", "HL_Copy_App_SSOT:app", "--host", "127.0.0.1",
                                   "--port", str(port), "--log-level", "warning"],
                                  cwd=str(HERE), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            base = f"http://127.0.0.1:{port}"
            for _ in range(100):
                try:
                    urllib.request.urlopen(base + "/api/live-config", timeout=1)
                    break
                except Exception:
                    time.sleep(0.2)
            else:
                return "<server did not start>"
            out = subprocess.run(["node", "-e", NODE_PILL, f"{base}/live-copy"], capture_output=True, text=True,
                                 timeout=120, env=env, cwd=str(tmp))
            output = out.stdout.strip() or out.stderr.strip()
            if "Cannot find module 'playwright'" in out.stdout + out.stderr:
                return "<PILL_BROWSER_ENV_BLOCKED: Node cannot load the Playwright module>"
            return output
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()

    cases = [
        ("send ON, engine effective", "ON", True, "PILL_ON_WHEN_ENGINE_EFFECTIVE", lambda t: t == "ON"),
        ("send CLOSE, engine effective", "CLOSE", True, "PILL_CLOSE_ONLY_WHEN_ENGINE_EFFECTIVE", lambda t: t == "CLOSE ONLY"),
        ("send OFF, engine not effective", "OFF", False, "PILL_OFF_WHEN_ENGINE_NOT_EFFECTIVE", lambda t: t == "OFF"),
        ("send ON, no engine state file", "ON", None, "PILL_UNKNOWN_NOT_ON_WITHOUT_ENGINE_STATE", lambda t: t == "UNKNOWN"),
        ("send OFF, engine says effective", "OFF", True, "PILL_NEVER_ON_WHEN_SWITCH_OFF", lambda t: t != "ON"),
    ]
    for label, mode, engine, name, ok in cases:
        text = read_pill(mode, engine)
        if text.startswith("<PILL_BROWSER_ENV_BLOCKED:"):
            print(f"RESULT::PILL_BROWSER_ENV_BLOCKED | {text[1:-1]}", flush=True)
            return 0
        print(f"  {label}: pill={text!r}", flush=True)
        check(name, ok(text), text)
    print(f"TOTAL={len(cases)} FAILED={len(FAILS)}", flush=True)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
