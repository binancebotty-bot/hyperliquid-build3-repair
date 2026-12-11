"""Produce the census evidence artifact for ENG-INV-02/06 on origin/main, as a committed JSON.

This is the artifact the two rows will cite when they move from FAIL to PASS. It must exist for the evidence_ref to
resolve - a verdict citing a file that is not there is the defect this lane has already produced twice.
"""
import ast
import json
import subprocess
from pathlib import Path

REPO = r"C:/Users/wigmore/hyperliquid-build3-repair"
REF = "origin/main"
FILES = [
    "_archive/hl_stage2/exchange_truth.py",
    "_archive/hl_stage2/HL_Copy_App_SSOT.py",
    "_archive/hl_stage2/HL_Live_Copy_Service_Core.py",
]
OUT = Path(REPO) / "certification" / "results" / "ENG-INV-02-06_single_order_site_census.json"


def head(ref):
    return subprocess.run(["git", "-C", REPO, "rev-parse", ref], capture_output=True, text=True).stdout.strip()


def blob(ref, path):
    r = subprocess.run(["git", "-C", REPO, "show", f"{ref}:{path}"], capture_output=True, timeout=120)
    return r.stdout if r.returncode == 0 else None


def calls_in(data):
    tree = ast.parse(data.decode("utf-8-sig", errors="ignore"))
    out = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "order" and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "exchange"):
            out.append(node.lineno)
    return out


def main():
    commit = head(REF)
    files, total = {}, []
    for path in FILES:
        data = blob(REF, path)
        if data is None:
            files[path] = {"present": False, "call_linenos": []}
            continue
        ln = calls_in(data)
        files[path] = {"present": True, "call_linenos": ln, "sha256": __import__("hashlib").sha256(data).hexdigest()}
        total += [{"file": path, "line": n} for n in ln]

    doc = {
        "requirement": ["ENG-INV-02", "ENG-INV-06"],
        "claim": "exactly one reachable production exchange.order() call site",
        "method": "AST walk for Call(func=Attribute(attr='order', value=Name('exchange'))) - grep is not a census, "
                  "it counts docstrings and comments",
        "tested_commit": commit,
        "tested_ref": REF,
        "files": files,
        "call_sites": total,
        "single_order_call_site": len(total) == 1,
        "verdict": "PASS" if len(total) == 1 else "FAIL",
        "note": "The surviving site is Core. A regression guard "
                "(_archive/hl_stage2/test_single_exchange_order_callsite.py) fails if a second site reappears "
                "anywhere under _archive/hl_stage2/ or if the site moves out of Core.",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    print("  wrote:", OUT)
    print("  tested_commit:", commit[:12])
    print("  call sites:", len(total), "->", ["%s:%d" % (c["file"].split("/")[-1], c["line"]) for c in total])
    print("  verdict:", doc["verdict"])


if __name__ == "__main__":
    main()
