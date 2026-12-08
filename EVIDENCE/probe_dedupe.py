from types import SimpleNamespace
from _archive.hl_stage2.HL_Live_Copy_Service_Core import LiveCopyCore
class Dedup:
    def __init__(self): self.ids=set()
    def pre_enable(self, *a): return False
    def accept_leader(self, fid):
        if fid in self.ids: return False
        self.ids.add(fid); return True
    def confirm_leader(self, fid): pass
class Audit:
    def __init__(self): self.rows=[]
    def append_reconciliation(self, *args, **kwargs): self.rows.append((args,kwargs))
c=LiveCopyCore.__new__(LiveCopyCore); c.dedupe=Dedup(); c.audit=Audit()
c._rows_for_closed_late_siblings=lambda *args: None
f=SimpleNamespace(leader_wallet='test-wallet',timestamp_ms=1,leader_fill_id='fill-dup',raw={},coin='BTC',side='BUY',size=1,price=100)
c._record_late_closed(f,'probe')
c._record_late_closed(f,'probe')
count=sum(1 for args,kw in c.audit.rows if len(args)>1 and args[1]=='MISSED_ENTRY_LEADER_ALREADY_CLOSED')
print(f'TERMINAL_ROWS={count}')
assert count == 1
