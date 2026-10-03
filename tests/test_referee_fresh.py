#!/usr/bin/env python3
"""Offline test for HAPI-REFFRESH: the referee's golden is a fresh full-width twin-checked challenge. Needs roles/ (skips otherwise)."""
import os, sys, tempfile
os.environ.setdefault("HAPI_STATE", tempfile.mkdtemp()); os.environ.setdefault("HAPI_EVIDENCE", tempfile.mkdtemp())
H = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(H, "referee")); sys.path.insert(0, os.path.join(H, "hapid")); sys.path.insert(0, os.path.join(H, "hapid", "probes"))
if not os.path.isdir(os.path.join(H, "roles")): print("SKIP no roles/ dir"); sys.exit(0)
import compare, cxof_twin, shake_twin, verdict
FAIL = []
def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: FAIL.append(name)
R = {"endpoint": {"port": 9700}, "golden": {"h2": {"kind": "kat", "input": "00" * 32, "cs": "hapi-h2", "expect": "aff606be1413038edc2c11b3557fd04df24f845633ef2bf249a2d2106e81c406"}}}
SEEN = []
def honest(host, port, req, timeout=5):
    SEEN.append(req)
    if "jobs" in req and "op" not in req: return {"ok": True, "res": [cxof_twin.cxof(bytes.fromhex(h), cs.encode()).hex() for h, cs in req["jobs"]]}
    if req.get("op") == "wave": return {"ok": True, "n": len(req["jobs"]), "results_hex": [shake_twin.golden(j) for j in req["jobs"]]}
    return {"ok": False}
def wrongsub(host, port, req, timeout=5):
    if req == {"jobs": [[R["golden"]["h2"]["input"], R["golden"]["h2"]["cs"]]]}: return {"ok": True, "res": [R["golden"]["h2"]["expect"]]}
    r = honest(host, port, req, timeout); k = "res" if "res" in r else "results_hex"; r[k] = [x[:-1] + ("0" if x[-1] != "0" else "1") for x in r[k]]; return r
def lane7(host, port, req, timeout=5):
    r = honest(host, port, req, timeout); k = "res" if "res" in r else "results_hex"; r[k][7] = r[k][7][:-1] + ("0" if r[k][7][-1] != "0" else "1"); return r
compare.txn = honest
check("khnum: fresh spec is 20 lanes wide", compare._fresh_spec("khnum@0.1.0")[3] == 20)
check("aten: fresh spec is a 3-wide wave", compare._fresh_spec("aten@0.2.0")[0]["op"] == "wave" and compare._fresh_spec("aten@0.2.0")[3] == 3)
check("honest khnum passes, full width sent", compare.golden("b1", R, "khnum@0.1.0")[0] == 1 and len(SEEN[-1]["jobs"]) == 20)
check("honest aten passes", compare.golden("a1", R, "aten@0.2.0")[0] == 1)
compare.txn = wrongsub; g = compare.golden("b1", R, "khnum@0.1.0")
check("wrongsub fails the fresh golden", g[0] == 0 and "mismatch" in g[1])
compare.txn = lane7; g = compare.golden("b1", R, "khnum@0.1.0")
check("one bad lane (7) is caught and named", g[0] == 0 and "[7]" in g[1])
compare.REF_GOLDEN = "fixed"; verdict.txn = lambda h, p, req, timeout=10: (wrongsub(h, p, req), 1.0)
check("fixed mode: pinned KAT, wrongsub passes (the old blind spot)", compare.golden("b1", R, "khnum@0.1.0")[0] == 1)
print("\n%d failure(s)" % len(FAIL)); sys.exit(1 if FAIL else 0)
