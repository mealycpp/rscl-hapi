#!/usr/bin/env python3
"""Grade a naive stream after the fact: recompute every hash stage on a READY board and verify every signature on an AUP.
  hapi grade <stream-id> [template.json]      writes <stream>.graded.jsonl with outcome on time / late / wrong / lost"""
import json, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import execute, verdict
from stream import SDIR

def main(argv):
    if not argv: print(__doc__); return 2
    sid = argv[0]; tpl = json.load(open(argv[1] if len(argv) > 1 else os.path.join(execute.ROOT, "jobs", "examples", "window8.json")))
    man, rows = execute.evidence(); L = [json.loads(l) for l in open(os.path.join(SDIR, sid + ".jsonl"))]
    khnum = [n for n in rows if rows[n].get("ready") and "hash" in ((__import__("assure").catalog((man["assignments"].get(n) or {}).get("role", "")) or {}).get("functions") or {})]
    aups = [n for n in rows if rows[n].get("ready") and "sign" in ((__import__("assure").catalog((man["assignments"].get(n) or {}).get("role", "")) or {}).get("functions") or {})]
    out = open(os.path.join(SDIR, sid + ".graded.jsonl"), "w"); tally = {}
    for r in L:
        wrong = []
        for k, v in (r.get("nodes") or {}).items():
            if v.get("status") != "DONE": continue
            if v["impl"] == "lanes" and khnum:
                n = random.choice([x for x in khnum if x != v["node"]] or khnum)
                resp, _ = verdict.txn(verdict.host_of(man, n), execute._port(man, n)[0], {"jobs": v["input"]}, timeout=20)
                if resp.get("res") != v["result"].get("res"): wrong.append(k)
            elif v["impl"] in ("sign", "sign_sw") and aups:
                sp = tpl["graph"]["nodes"]["s"]["in"]; sign_input = dict({kk: sp[kk] for kk in ("seed_hex", "bits", "h")}, **{kk: v["input"][kk] for kk in ("msg_hex",) if kk in v["input"]})
                n = [x for x in aups if x != v["node"]] or aups
                ok, _ = execute.verify_cross(man, tpl, v["node"], sign_input, v["result"], n[0])
                if not ok: wrong.append(k)
        r["wrong_stages"] = wrong
        if r.get("status") == "DONE": r["verified"] = not wrong; r["outcome"] = "wrong" if wrong else ("on time" if r.get("met") else "late"); r["met"] = r["met"] and not wrong
        out.write(json.dumps(r, sort_keys=True) + "\n"); tally[r["outcome"]] = tally.get(r["outcome"], 0) + 1
    print("GRADE %s: %d windows  %s  -> %s/%s.graded.jsonl" % (sid, len(L), tally, SDIR, sid)); return 0

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
