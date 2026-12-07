"""Connection pre-warm for the exchange/info session (2026-12-06).

A cold TLS connection costs about 0.58 s on this PC; a warm one about 0.24 s. These helpers keep a small pool of
keep-alive connections open so a send does not pay the handshake. Warming only ever posts a read (an info request,
never /exchange): a dropped connection surfaces as a failed warm, not a retried order. Runs off the send path in
its own daemon thread, so it cannot delay or block a close.
"""
from __future__ import annotations

import threading
from typing import Any, Dict, Optional, Tuple

from requests.adapters import HTTPAdapter

META_PAYLOAD: Dict[str, Any] = {"type": "meta"}  # a read: the same call the engine already makes at startup


def new_warm_session(pool_size: int = 4) -> Any:
    """A session of the warmer's own: it shares no connection with the send session."""
    import requests

    s = requests.Session()
    tune_session(s, pool_size)
    return s


def tune_session(session: Any, pool_size: int = 8) -> None:
    """Let concurrent requests on one session each use their own warm connection instead of queueing."""
    adapter = HTTPAdapter(pool_connections=pool_size, pool_maxsize=pool_size)
    session.mount("https://", adapter)
    session.mount("http://", adapter)


def warm(session: Any, url: str, n: int, timeout: float = 3.0, payload: Optional[Dict[str, Any]] = None) -> Tuple[int, int]:
    """Open n concurrent keep-alive connections with one read each. Returns (ok, failed). Never raises."""
    body = payload or META_PAYLOAD
    results = [False] * n

    def one(i: int) -> None:
        try:
            results[i] = session.post(url, json=body, timeout=timeout).status_code == 200
        except Exception:
            results[i] = False

    threads = [threading.Thread(target=one, args=(i,), daemon=True) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout + 1.0)
    ok = sum(1 for r in results if r)
    return ok, n - ok


class ConnectionWarmer(threading.Thread):
    """Re-warms the pool every interval_s so idle connections stay open. Daemon: never blocks shutdown."""

    def __init__(self, session: Any, url: str, n: int, interval_s: float = 20.0, timeout: float = 3.0) -> None:
        super().__init__(daemon=True, name="conn-warm")
        self._session, self._url, self._n = session, url, n
        self._interval, self._timeout = interval_s, timeout
        self._halt = threading.Event()

    def run(self) -> None:
        while not self._halt.is_set():
            try:
                warm(self._session, self._url, self._n, self._timeout)
            except Exception:
                pass  # a failed warm costs nothing: the next send opens a connection as before
            self._halt.wait(self._interval)

    def stop(self) -> None:
        self._halt.set()
