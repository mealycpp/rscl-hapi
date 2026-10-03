#!/usr/bin/env python3
"""Offline tests for HAPI-POLICY (the five-policy ablation). No board, no network. Run: python3 tests/test_policy.py
Asserts, per policy, which stages run: evidence at placement / lease challenge (golden) / result check -- and that the
default (hapi) path is unchanged."""
import os, sys, tempfile, time
os.environ.setdefault("HAPI_STATE", tempfile.mkdtemp()); os.environ.setdefault("HAPI_EVIDENCE", tempfile.mkdtemp())
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hapid"))
import execute, place as placer, ledger, assure, verdict, cfg, json
def prov(jid): return json.load(open(cfg.STATE + "/results/%s.json" % jid))["provenance"]["nodes"]["d1"]

FAIL = []
def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: FAIL.append(name)

BOARDS = ["b1", "b2", "b3"]
MAN = {"assignments": {b: {"role": "k@1"} for b in BOARDS}, "nodes": {b: {"addr": b} for b in BOARDS}}
def rows_now(t_recv, dead=()):
    r = {b: {"node": b, "ready": True, "received": t_recv, "notes": [], **{c: True for c in "PSEDHM"}} for b in BOARDS}
    for b in dead: r[b].update(ready=False, H=False)
    return r
JOB = {"deadline_s": 30, "correctness": "cross-verify", "input": {},
       "graph": {"nodes": {"d1": {"fn": "hash", "in": ["aa"]}}, "edges": []}}
IMPL = {"impl": "lanes", "lanes": 2, "op": "jobs", "verify_by": "recompute", "result_key": "res"}

verdict._roles = lambda root: (lambda spec: {"golden": {"h2": {"kind": "kat"}}, "endpoint": {"port": 1}})
assure.catalog = lambda spec: {"functions": {"hash": [IMPL]}}
ledger.append = lambda *a, **k: None
CALLS = {"lease": [], "golden": [], "run": [], "place_rows": []}
def fake_lease(man, n, job, acquire=True, w=1, cap=1): CALLS["lease"].append((n, acquire)); return {"ok": True, "used": w, "cap": cap}
def fake_golden(man, n, r): CALLS["golden"].append(n); return (True, "", 1.0)
def fake_run(man, n, im, fn_input, timeout): CALLS["run"].append(n); return {"ok": True, "res": ["00" * 32]}, 1.0
execute.lease = fake_lease; execute.golden_now = fake_golden; execute.run_fn = fake_run
execute.CHALLENGE_MODE = "fixed"   # these tests stub the pinned golden; HAPI-FRESH has its own test (test_fresh.py)
execute.evidence = lambda: (_ for _ in ()).throw(AssertionError("evidence() on a window path"))
def fake_place(jobspec, man, rows):
    CALLS["place_rows"].append({b: rows[b].get("ready") for b in rows})
    ready = [b for b in BOARDS if rows[b].get("ready")]
    cuts = [{"cut": {"d1": b + "/lanes"}, "assurance": {"d1": 1.0}, "score": 1.0 if b == "b1" else 0.5, "rejected": None, "est_s": 0.1} for b in ready]
    cuts.sort(key=lambda c: -c["score"])
    return {"chosen": cuts[0] if cuts else None, "held": None if cuts else "no admissible cut", "cuts": cuts}
placer.place = fake_place

def run(pol, dead=()):
    for k in CALLS: CALLS[k].clear()
    execute.SUSPECT.clear(); execute.INFLIGHT.clear()
    if pol is None: os.environ.pop("HAPI_POLICY", None)
    else: os.environ["HAPI_POLICY"] = pol
    res = execute.run_graph(JOB, "j-" + str(pol), MAN, rows_now(time.time(), dead), out=lambda s: None)
    return res

# ---- 1. default = hapi: evidence, challenge, check all present; provenance shape unchanged
r = run(None); nd = r["nodes"]["d1"]; pv = prov("j-None")
check("default policy is hapi", execute.policy() == "hapi")
check("hapi: golden ran once", CALLS["golden"] == ["b1"])
check("hapi: stage ran and a second board re-computed (check)", CALLS["run"] == ["b1", "b2"] or CALLS["run"] == ["b1", "b3"])
check("hapi: verified True by a peer", nd["verified"] is True and nd["verifier"] in ("b2", "b3"))
check("hapi: provenance has no policy marks", pv["pre_dispatch_golden"] == {"ok": True, "ms": 1.0} and "verify_skipped" not in pv)
check("hapi: evidence respected (b1 dead -> placed on b2)", run("hapi", dead=("b1",))["nodes"]["d1"]["node"] == "b2")

# ---- 2. readiness-only: evidence at placement, NO golden, NO check
r = run("readiness-only"); nd = r["nodes"]["d1"]; pv = prov("j-readiness-only")
check("readiness-only: no golden", CALLS["golden"] == [])
check("readiness-only: stage ran once, no verifier", CALLS["run"] == ["b1"])
check("readiness-only: verified None (accepted as returned), marked", nd["verified"] is None and pv["verify_skipped"] == "readiness-only"
      and pv["pre_dispatch_golden"] == {"ok": None, "skipped": "readiness-only"})
check("readiness-only: evidence respected (b1 dead -> b2)", run("readiness-only", dead=("b1",))["nodes"]["d1"]["node"] == "b2")

# ---- 3. lease-only: evidence + golden, NO check
r = run("lease-only"); nd = r["nodes"]["d1"]; pv = prov("j-lease-only")
check("lease-only: golden ran", CALLS["golden"] == ["b1"])
check("lease-only: no verifier", CALLS["run"] == ["b1"] and nd["verified"] is None and pv["verify_skipped"] == "lease-only")

# ---- 4. check-only: NO evidence (dead board still a candidate), NO golden, check present
r = run("check-only", dead=("b1",)); nd = r["nodes"]["d1"]
check("check-only: placement ignores evidence (b1 marked dead, still placed)", nd["node"] == "b1" and CALLS["place_rows"][0] == {"b1": True, "b2": True, "b3": True})
check("check-only: no golden", CALLS["golden"] == [])
check("check-only: result checked by a peer", len(CALLS["run"]) == 2 and nd["verified"] is True)
check("check-only: refutation memory does not gate placement",
      (execute.suspect("b1", "x") or True) and run("check-only")["nodes"]["d1"]["node"] == "b1")

# ---- 5. unknown policy refused
try: os.environ["HAPI_POLICY"] = "bogus"; execute.policy(); check("bogus policy refused", False)
except SystemExit: check("bogus policy refused", True)
os.environ.pop("HAPI_POLICY", None)

print("\n%d failure(s)" % len(FAIL)); sys.exit(1 if FAIL else 0)
