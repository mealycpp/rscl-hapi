#!/usr/bin/env python3
"""Independent ground truth for HAPI's answers: every stage result HAPI delivered is recomputed on the MASTER'S
SOFTWARE TWINS (Ascon-CXOF128 per NIST SP 800-232 for khnum lanes, SHAKE-256 for aten trees) -- no board involved.
  python3 tools/grade_hapi.py [since_epoch]      (streams from /var/lib/hapi/campaigns/log.jsonl, mode=hapi)
Silent wrong = HAPI reported the window verified but a stage result disagrees with the twin. That must be 0.
Flagged = HAPI itself marked the window unverified (verified=False): detected, not delivered as correct."""
import json, os, sys, collections
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hapid"))
STATE = os.environ.get("HAPI_STATE", "/var/lib/hapi"); since = float(sys.argv[1]) if len(sys.argv) > 1 else 0
import cxof_twin, shake_twin
def tree_root(leaves, iters=1):
    lv = list(leaves)
    while len(lv) > 1:
        nx = [shake_twin.golden({"mode": 1, "iters": int(iters or 1), "a_hex": lv[i], "b_hex": lv[i + 1]}) for i in range(0, len(lv) - 1, 2)]
        lv = nx + ([lv[-1]] if len(lv) % 2 else [])
    return lv[0]
def check_stage(p, result):
    """True/False vs twin, None if this stage has no twin (e.g. signatures: checked by verify on another AUP)."""
    inp = p.get("input")
    if inp is None: return None
    if isinstance(inp, dict) and "leaves" in inp and "root_hex" in (result or {}):
        return tree_root(inp["leaves"], inp.get("iters", 1)) == result["root_hex"]
    if isinstance(inp, list) and inp and isinstance(inp[0], (list, tuple)) and isinstance((result or {}).get("res"), list):
        return not cxof_twin.check(inp, result["res"])
    return None
tally = collections.Counter(); per_case = collections.defaultdict(collections.Counter); bad = []
for line in open(os.path.join(STATE, "campaigns", "log.jsonl")):
    try: c = json.loads(line)
    except ValueError: continue
    if c.get("mode") != "hapi" or not c.get("stream") or c.get("t", 0) < since: continue
    sp = os.path.join(STATE, "streams", c["stream"] + ".jsonl")
    if not os.path.exists(sp): continue
    for l in open(sp):
        try: w = json.loads(l)
        except ValueError: continue
        if w.get("status") != "DONE": continue
        rp = os.path.join(STATE, "results", "%s.json" % w.get("job"))
        if not os.path.exists(rp): tally["no result file"] += 1; continue
        R = json.load(open(rp)); prov = (R.get("provenance") or {}).get("nodes") or {}; res = R.get("result") or {}
        def _safe(k):
            try: return check_stage(prov.get(k) or {}, res.get(k))
            except Exception: tally["stage twin error"] += 1; return None
        verdicts = [_safe(k) for k in res]
        checked = [v for v in verdicts if v is not None]; wrong = any(v is False for v in checked)
        key = "flagged" if w.get("verified") is False else ("SILENT WRONG" if wrong else "correct")
        tally[key] += 1; tally["stages checked"] += len(checked); per_case[c["case"]][key] += 1
        if key == "SILENT WRONG": bad.append((c["case"], w.get("job")))
print("HAPI answers graded against the master's software twins (no board involved)")
for k in ("correct", "flagged", "SILENT WRONG", "stages checked", "stage twin error", "no result file"): print("  %-15s %d" % (k, tally[k]))
for cs, t in sorted(per_case.items()): print("  %-9s correct=%d flagged=%d silent_wrong=%d" % (cs, t["correct"], t["flagged"], t["SILENT WRONG"]))
for cs, j in bad[:10]: print("  !! silent wrong: %s %s" % (cs, j))
