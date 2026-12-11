"""Test isolation, imported before HL_Live_Copy_Service_Core by every touched test.

- Config and raw-fills paths go to a temp directory, so no test can write the repo's or the operator's live data.
  (Audit paths already follow HL_LIVE_AUDIT_DIR, which each test sets to its own temp dir.)
- Every HTTP request made through requests raises at once: no test performs a network call. The core's
  own error handling is what the tests then exercise.
"""
import os
import tempfile

_DIR = tempfile.mkdtemp(prefix="hl_test_isolation_")
os.environ.setdefault("HL_LIVE_CONFIG_FILE", os.path.join(_DIR, "live_config.json"))
os.environ.setdefault("HL_LIVE_SOURCE_FILLS", os.path.join(_DIR, "raw_live_fills.csv"))

try:
    import requests as _requests
except Exception:  # requests is optional for the core; nothing to block without it
    _requests = None

if _requests is not None:
    def _no_network(self, request, **kwargs):
        raise _requests.ConnectionError("network disabled in tests: %s" % (getattr(request, "url", "?"),))

    _requests.sessions.Session.send = _no_network
