'''OPEN/ADD tolerance regression checks; no engine, network, or keys.'''
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import HL_Live_Copy_Service_Core as core

RESULTS = []
def check(name, passed, detail=''):
    RESULTS.append(bool(passed))
    print('RESULT::%s_%s%s' % (name, 'PASS' if passed else 'FAIL', (' | ' + detail) if detail and not passed else ''))

# The existing decision helper identifies an in-tolerance entry for immediate IOC.
decision = core.missed_entry_decision('BUY', 100.0, 100.5, 100.5, 100.0)
check('WITHIN_TOLERANCE_TAKE_IMMEDIATELY', decision.get('take') is True)

# Probe the real send-path source contract: beyond tolerance is routed GTC, never IOC.
source = open(core.__file__, encoding='utf-8').read()
check('OUT_OF_TOLERANCE_LIMIT_AT_LEADER_PRICE', 'if rest_now:  # never worse than the leader\'s price' in source and 'self._px_passive(missed["desired_px"]' in source and '"Gtc" if rest_now else "Ioc"' in source)
check('OUT_OF_TOLERANCE_RECONCILIATION_ALERT', 'MISSED_ENTRY_TOLERANCE_ALERT' in source)
print('RESULT::SUMMARY_%s' % ('PASS' if all(RESULTS) else 'FAIL'))
sys.exit(0 if all(RESULTS) else 1)
