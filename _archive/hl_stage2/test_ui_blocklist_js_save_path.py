"""Runs the real global-controls save handler (extracted from HL_Copy_App_SSOT.py) under node with a stub DOM.
Checks what the browser would POST: an unchanged blocklist is omitted (the engine default keeps applying), a
cleared list asks first and sends confirm_clear_blocklist, a changed list is sent. Run: python test_ui_blocklist_js_save_path.py"""
import json, os, subprocess, sys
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
const jStart = src.indexOf("async function jpost(");
const jpostLine = src.slice(jStart, src.indexOf("\n", jStart));
const jpost = new Function(jpostLine + "; return jpost;")();
const bodies = []; let confirms = 0; let clickHandler = null;
const els = { '#lcGcSave': { addEventListener(ev, fn) { clickHandler = fn; } }, '#lcGcStatus': { textContent: '', className: '' } };
for (const [id, v] of Object.entries(scenario.fields)) els['#' + id] = { value: v };
const root = { querySelector(id) { return els[id]; } };
const win = { __gcBlockCount: scenario.loadedCount, __gcBlockLoaded: scenario.loadedJoined,
              confirm() { confirms++; return scenario.confirmAnswer; } };
global.fetch = async (url, opts) => { bodies.push(JSON.parse(opts.body)); return { ok: true, json: async () => ({ ok: true }) }; };
new Function('root', 'window', 'jpost', handler)(root, win, jpost);
clickHandler().then(() => {
  console.log(JSON.stringify({ bodies, confirms, status: els['#lcGcStatus'].textContent }));
}).catch(e => console.log(JSON.stringify({ error: String(e && e.stack || e), bodies, confirms })));
'''

def run_case(fields, loaded_list, confirm_answer):
    loaded_count = len(loaded_list)
    sc = {"fields": {"gcMaxTotal": "0", "gcMaxDir": "0", "gcMaxDailyLoss": "0", "gcMaxWallet": "0", "gcMaxOrder": "0",
                     "gcMktPct": "0", "gcCloseAdv": "0", "gcAllowlist": "", **fields},
          "loadedCount": loaded_count, "loadedJoined": ",".join(loaded_list), "confirmAnswer": confirm_answer}
    p = subprocess.run(["node", "-e", NODE, str(HERE / "HL_Copy_App_SSOT.py"), json.dumps(sc)],
                       capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    out = (p.stdout.strip().splitlines() or [""])[-1]
    if not out:
        return {"error": "no output: " + p.stderr[-400:]}
    return json.loads(out)

SAVED_96 = ["XYZ:MRVL", "HYPE"]   # a saved list; the default is now empty
shown = ",".join(SAVED_96)

r = run_case({"gcBlocklist": shown}, SAVED_96, True)
check("JS_UNCHANGED_LIST_IS_OMITTED", "error" not in r and len(r.get("bodies", [])) == 1 and "symbol_blocklist" not in r["bodies"][0], json.dumps(r)[:200])
check("JS_UNCHANGED_LIST_SENDS_NO_CONFIRM", r.get("confirms") == 0, str(r.get("confirms")))

r = run_case({"gcBlocklist": ""}, SAVED_96, False)
check("JS_CLEAR_ASKS_AND_STOPS_ON_NO", r.get("confirms") == 1 and r.get("bodies") == [] and "unchanged" in r.get("status", ""), json.dumps(r)[:200])

r = run_case({"gcBlocklist": ""}, SAVED_96, True)
check("JS_CLEAR_CONFIRMED_SENDS_EMPTY_LIST", "error" not in r and r["bodies"][0].get("symbol_blocklist") == [] and r["bodies"][0].get("confirm_clear_blocklist") is True, json.dumps(r)[:200])

r = run_case({"gcBlocklist": shown + ",XYZ:MRVL"}, SAVED_96, True)
check("JS_CHANGED_LIST_IS_SENT_WITHOUT_CONFIRM", "error" not in r and "XYZ:MRVL" in r["bodies"][0].get("symbol_blocklist", []) and r.get("confirms") == 0, json.dumps(r)[:200])

failed = [n for n, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
if __name__ == "__main__":
    raise SystemExit(1 if failed else 0)


def test_recorded_checks_pass():
    # pytest: the checks ran at import; any recorded FAIL is a test failure. Script mode keeps its exit code.
    bad = [n for n, ok in R if not ok]
    assert not bad, "failed checks: %s" % bad
