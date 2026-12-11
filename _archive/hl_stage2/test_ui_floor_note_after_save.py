"""Runs the real save handler and the floor-note helper (extracted from HL_Copy_App_SSOT.py) under node with a stub DOM.
Checks that after a successful Save Global Controls the header floor line shows the server's stored floor, not the old
one until reload. Run: python test_ui_floor_note_after_save.py"""
import json, subprocess, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
R = []
def check(n, ok, d=""):
    R.append((n, bool(ok))); print(("PASS" if ok else "FAIL"), n, d); print("RESULT::%s_%s" % (n, "PASS" if ok else "FAIL"))

NODE = r'''
const fs = require('fs');
const src = fs.readFileSync(process.argv[1], 'utf8');
const scenario = JSON.parse(process.argv[2]);
const hStart = src.indexOf("root.querySelector('#lcGcSave').addEventListener('click',async()=>{");
const hEnd = src.indexOf(" async function changeSendMode");
const handler = src.slice(hStart, hEnd);
const helpStart = src.indexOf("function gcFloorText(");
const helpEnd = src.indexOf("async function refresh(quiet)");
const helpers = helpStart < 0 ? "" : src.slice(helpStart, helpEnd);
const jgetLine = src.slice(src.indexOf("async function jget("), src.indexOf("\n", src.indexOf("async function jget(")));
const jpostLine = src.slice(src.indexOf("async function jpost("), src.indexOf("\n", src.indexOf("async function jpost(")));
const els = { '#lcGcSave': { addEventListener(ev, fn) { clickHandler = fn; } }, '#lcGcStatus': { textContent: '', className: '' },
              '#gcFloorNote': { textContent: scenario.oldNote } };
let clickHandler = null;
for (const [id, v] of Object.entries(scenario.fields)) els['#' + id] = { value: v };
const root = { querySelector(id) { return els[id]; } };
const win = { __gcBlockCount: 0, __gcBlockLoaded: '', confirm() { return true; } };
const gets = [];
global.fetch = async (url, opts) => {
  if (opts && opts.method === 'POST') return { ok: true, json: async () => ({ ok: true }) };
  gets.push(url);
  return { ok: true, json: async () => ({ global_controls: { min_24h_notional_usd: scenario.storedFloor } }) };
};
const jget = new Function(jgetLine + "; return jget;")();
const jpost = new Function(jpostLine + "; return jpost;")();
new Function('root', 'window', 'jget', 'jpost', helpers + "\n" + handler)(root, win, jget, jpost);
clickHandler().then(() => {
  console.log(JSON.stringify({ note: els['#gcFloorNote'].textContent, status: els['#lcGcStatus'].textContent, gets }));
}).catch(e => console.log(JSON.stringify({ error: String(e && e.stack || e), note: els['#gcFloorNote'].textContent })));
'''

def run_case(storedFloor, oldNote):
    sc = {"fields": {"gcMaxTotal": "0", "gcMaxDir": "0", "gcMaxDailyLoss": "0", "gcMaxWallet": "0", "gcMaxOrder": "0",
                     "gcMktPct": "0", "gcCloseAdv": "0", "gcAllowlist": "", "gcBlocklist": ""},
          "storedFloor": storedFloor, "oldNote": oldNote}
    p = subprocess.run(["node", "-e", NODE, str(HERE / "HL_Copy_App_SSOT.py"), json.dumps(sc)],
                       capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    out = (p.stdout.strip().splitlines() or [""])[-1]
    if not out:
        return {"error": "no output: " + p.stderr[-400:]}
    return json.loads(out)

OLD = "Min 24h notional: 10,000 USD (opens and adds on markets below this are blocked)"
r = run_case(25000, OLD)
check("SAVE_REFRESHES_FLOOR_NOTE_TO_STORED_VALUE", "error" not in r and "25,000 USD" in r.get("note", "") and "10,000 USD" not in r.get("note", ""), json.dumps(r)[:300])
check("SAVE_REFETCHES_GLOBAL_CONTROLS", "error" not in r and "/api/global-controls" in r.get("gets", []), json.dumps(r)[:300])
r = run_case(0, OLD)
check("SAVE_SHOWS_OFF_WHEN_STORED_ZERO", "error" not in r and "off (no floor)" in r.get("note", ""), json.dumps(r)[:300])

if __name__ == "__main__":
    print("TOTAL=%d FAILED=%d" % (len(R), sum(1 for _, ok in R if not ok)))
    raise SystemExit(1 if any(not ok for _, ok in R) else 0)
