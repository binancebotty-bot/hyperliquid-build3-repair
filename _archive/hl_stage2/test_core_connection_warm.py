#!/usr/bin/env python3
"""Connection pre-warm (2026-12-06): the exchange/info session keeps a small pool of warm keep-alive connections, so
a send does not pay a cold TLS handshake (measured ~0.58 s on this PC). Warming reads only: no sizing, no freshness,
no send-path rule changes, and a failed warm never raises into the caller.

P1  tune_session() mounts a pool large enough for concurrent sends.
P2  warm() opens N concurrent keep-alive connections; a second warm reuses them (no new connections).
P3  a dead endpoint: warm() returns a failure count within its timeout and never raises.
P4  ConnectionWarmer runs in its own daemon thread and stop() ends it.

Run: python test_core_connection_warm.py   # RESULT:: markers, exit 0/1. Local server only, no orders.
"""
from __future__ import annotations

import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if (detail and not cond) else ""))


SEEN_PORTS: set = set()  # client ports the server saw: one per TCP connection


import threading as _threading
# Triage C: warm() starts 4 threads; without this barrier a fast reply lets a later thread reuse the first connection,
# so the count of 'connections opened' depended on timing. Hold each request until 4 are in flight (timeout keeps it safe).
_WARM_BARRIER = _threading.Barrier(4)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):  # noqa: N802
        SEEN_PORTS.add(self.client_address[1])
        n = int(self.headers.get("Content-Length", 0))
        self.rfile.read(n)
        try:
            _WARM_BARRIER.wait(timeout=2)
        except _threading.BrokenBarrierError:
            _WARM_BARRIER.reset()
        body = b'{"ok":true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):  # silence
        pass


def main() -> int:
    import requests
    import connection_warm as cw  # the module under test

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/info"

    s = requests.Session()
    cw.tune_session(s, 8)
    adapter = s.get_adapter(url)
    check("P1_pool_size_at_least_8", getattr(adapter, "_pool_maxsize", 0) >= 8,
          str(getattr(adapter, "_pool_maxsize", None)))

    ok, fail = cw.warm(s, url, 4, timeout=5)
    check("P2a_warm_four_ok", ok == 4 and fail == 0, f"ok={ok} fail={fail}")
    first = len(SEEN_PORTS)
    check("P2b_four_connections_opened", first >= 4, f"connections={first}")
    ok2, _ = cw.warm(s, url, 4, timeout=5)
    check("P2c_second_warm_ok", ok2 == 4)
    check("P2d_second_warm_reuses_connections", len(SEEN_PORTS) == first, f"before={first} after={len(SEEN_PORTS)}")

    dead = requests.Session()
    t0 = time.perf_counter()
    try:
        okd, faild = cw.warm(dead, "http://127.0.0.1:1/info", 3, timeout=2)
        raised = False
    except Exception:
        raised = True
        okd, faild = -1, -1
    elapsed = time.perf_counter() - t0
    check("P3a_dead_endpoint_does_not_raise", not raised)
    check("P3b_dead_endpoint_counts_failures", faild == 3 and okd == 0, f"ok={okd} fail={faild}")
    check("P3c_dead_endpoint_bounded_time", elapsed < 6, f"{elapsed:.1f}s")

    w = cw.ConnectionWarmer(s, url, 4, interval_s=0.2, timeout=5)
    w.start()
    time.sleep(0.5)
    check("P4a_warmer_thread_alive", w.is_alive())
    w.stop()
    w.join(3)
    check("P4b_warmer_stops", not w.is_alive())

    srv.shutdown()
    failed = [n for n, ok in RESULTS if not ok]
    print("RESULT::SUMMARY_%s passed=%d failed=%d" % ("PASS" if not failed else "FAIL", len(RESULTS) - len(failed), len(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
