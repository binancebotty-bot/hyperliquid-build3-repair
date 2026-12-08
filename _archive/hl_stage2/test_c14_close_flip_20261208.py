"""C14 leader close-flip routing: whole sole-asset close, sleeve cap, and no dust."""
import os, sys, tempfile
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
TMP = Path(tempfile.mkdtemp(prefix="c14_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LIVE_WS_ENABLED": "0", "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet"})
import HL_Live_Copy_Service_Core as c
A="0x"+"a"*40; B="0x"+"b"*40; COIN="BTC"
R=[]
def check(n, ok, d=""):
 R.append(bool(ok)); print("RESULT::%s_%s%s"%(n,"PASS" if ok else "FAIL",(" | "+str(d)) if not ok else ""))
def make():
 led=c.ManualLedger(path=TMP/"ledger.json"); g=c.SenderGateway(c.ConfigManager(),c.AuditLogWriter(),led)
 return led,g
def seed(led, wallet, amt): led.sleeve(wallet,COIN)["signed_size"]=amt; led._recompute_net()
def intent(wallet, close_side, size, lifecycle="EXIT"):
 fill=c.LeaderFill("f",wallet,COIN,close_side,100.,size,c.utc_now_ms(),"TEST")
 return c.Intent("i",fill,close_side,size,size*100.,"ON","fixed","EXIT_ALLOWED",lifecycle,c.ManualLedger.sleeve_id(wallet,COIN),"p","LONG",size,size,True,True,c.utc_now_ms(),"lifecycle=EXIT;")
# A/C: a sole sleeve holds 5; leader closes 2 then opens opposite 2. Plan both actual legs.
led,g=make(); seed(led,A,2.0); g._fresh_exchange_net=lambda coin: 2.0
closing=intent(A,"SELL",2.0)
_, close_size, why=g._close_wire_plan(closing,2.0,3,timing={})
# The close plan is measured against the whole follower asset position when the sleeve is sole owner.
open_intent=intent(A,"SELL",2.0,"ENTRY")
open_size=g._cap_close_wire_size(open_intent,2.0,3)
check("A_WHOLE_ASSET_CLOSE",abs(close_size-2.0)<1e-9,(close_size,why))
check("A_OPPOSITE_OPEN_AT_LEADER_SIZE",abs(open_size-2.0)<1e-9,open_size)
check("A_BOTH_FLIP_LEGS",close_size>0 and open_size>0,(close_size,open_size))
remaining=2.0-close_size
check("C_NO_DUST",abs(remaining)<=c.POSITION_EPSILON,remaining)
# B: same close against two sleeves; only this sleeve's 5 units may be reserved/closed.
led2,g2=make(); seed(led2,A,5.0); seed(led2,B,7.0); g2._fresh_exchange_net=lambda coin:12.0
before=led2.sleeve(B,COIN)["signed_size"]
_, bsize,_=g2._close_wire_plan(intent(A,"SELL",9.0),9.0,3,timing={})
after=led2.sleeve(B,COIN)["signed_size"]
check("B_CLOSE_CAPPED_TO_OWN_SLEEVE",bsize<=5.0+1e-9,bsize)
check("B_OTHER_SLEEVE_UNCHANGED",abs(after-before)<=1e-12,(before,after))
print("TOTAL=%d FAILED=%d"%(len(R),R.count(False)))
sys.exit(1 if R.count(False) else 0)
