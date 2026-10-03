#!/usr/bin/env python3
"""Offline tests for HAPI-FRESH (lane-addressed fresh challenge). No board: verdict.txn is stubbed by a fake worker.
Run: python3 tests/test_fresh.py"""
import os, sys, tempfile
os.environ.setdefault("HAPI_STATE", tempfile.mkdtemp()); os.environ.setdefault("HAPI_EVIDENCE", tempfile.mkdtemp())
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hapid"))
import execute, verdict, ledger, cxof_twin, shake_twin

FAIL = []
def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: FAIL.append(name)

MAN = {"assignments": {"b1": {"role": "k@1"}, "a1": {"role": "aten@0.2.0"}}, "nodes": {"b1": {"addr": "b1"}, "a1": {"addr": "a1"}}}
execute._host = lambda man, n: n; execute._port = lambda man, n: (9700, "k@1", {})
execute._pace = lambda host, gap=0.004: None
ledger.profile = lambda n, k: (None, 0)
ROLE = {"golden": {"h2": {"kind": "kat", "input": "00" * 32, "cs": "hapi-h2", "expect": "aff606be1413038edc2c11b3557fd04df24f845633ef2bf249a2d2106e81c406", "timeout_s": 10}}}
KH = {"impl": "lanes", "op": "jobs", "lanes": 20, "msg_bytes": 32, "software_twin": "cxof128_32", "request_key": "jobs", "result_key": "res"}
AT = {"impl": "sign", "op": "sign", "lanes": 3, "min_gap_ms": 4}
SEEN = []

def honest(host, port, req, timeout=10):
    SEEN.append(req)
    if "jobs" in req and "op" not in req: return {"ok": True, "res": [cxof_twin.cxof(bytes.fromhex(h), cs.encode()).hex() for h, cs in req["jobs"]]}, 1.0
    if req.get("op") == "wave": return {"ok": True, "n": len(req["jobs"]), "results_hex": [shake_twin.golden(j) for j in req["jobs"]]}, 1.0
    return {"ok": False}, 1.0
def flip(h): return h[:-1] + ("0" if h[-1] != "0" else "1")
def wrong_all(host, port, req, timeout=10):
    resp, ms = honest(host, port, req, timeout); k = "res" if "res" in resp else "results_hex"
    resp[k] = [flip(x) for x in resp[k]]; return resp, ms
def wrongsub(host, port, req, timeout=10):   # corrupts everything EXCEPT the role's pinned KAT request (what inject wrong ... subtle does)
    if req == {"jobs": [[ROLE["golden"]["h2"]["input"], ROLE["golden"]["h2"]["cs"]]]}: return {"ok": True, "res": [ROLE["golden"]["h2"]["expect"]]}, 1.0
    return wrong_all(host, port, req, timeout)
def lane2_bad(host, port, req, timeout=10):  # one marginal lane: position 2 wrong, others right (aten lane-3-class defect)
    resp, ms = honest(host, port, req, timeout); k = "res" if "res" in resp else "results_hex"
    if len(resp[k]) > 2: resp[k][2] = flip(resp[k][2])
    return resp, ms

# ---- 1. honest khnum: fresh w-wide challenge passes; request is w jobs, not the pinned KAT
verdict.txn = honest; SEEN.clear()
ok, note, ms = execute.fresh_challenge(MAN, "b1", KH, 5, ROLE)
check("khnum honest: passes", ok is True)
check("khnum: challenge width = job width (5 jobs)", len(SEEN[-1]["jobs"]) == 5)
check("khnum: challenge is fresh (not the pinned KAT input)", SEEN[-1]["jobs"][0][0] != "00" * 32)
ok2, _, _ = execute.fresh_challenge(MAN, "b1", KH, 5, ROLE)
check("khnum: two challenges differ (nonce)", SEEN[-1]["jobs"] != SEEN[-2]["jobs"])

# ---- 2. wrongsub passes the pinned KAT but FAILS the fresh challenge -- the case the fixed golden could not see
verdict.txn = wrongsub
check("wrongsub: pinned KAT still passes (the blind spot)", verdict.run_kat("b1", 9700, ROLE["golden"]["h2"])[0] is True)
ok, note, ms = execute.fresh_challenge(MAN, "b1", KH, 4, ROLE)
check("wrongsub: fresh challenge refuses", ok is False and "MISMATCH" in note)

# ---- 3. wrong (all) refused; one bad lane at position 2 is named
verdict.txn = wrong_all
check("wrong: refused", execute.fresh_challenge(MAN, "b1", KH, 3, ROLE)[0] is False)
verdict.txn = lane2_bad
ok, note, _ = execute.fresh_challenge(MAN, "b1", KH, 4, ROLE)
check("marginal lane: refused and lane index reported", ok is False and "[2]" in note)
check("marginal lane: a 2-wide job (lanes 0,1) passes -- lane-addressed", execute.fresh_challenge(MAN, "b1", KH, 2, ROLE)[0] is True)

# ---- 4. aten sign stage: fresh SHAKE wave on the lanes, twin-checked
verdict.txn = honest; SEEN.clear()
ok, note, _ = execute.fresh_challenge(MAN, "a1", AT, 3, ROLE)
check("aten sign: fresh wave of width 3 passes", ok is True and SEEN[-1]["op"] == "wave" and len(SEEN[-1]["jobs"]) == 3)
verdict.txn = wrong_all
check("aten sign: corrupted wave refused", execute.fresh_challenge(MAN, "a1", AT, 3, ROLE)[0] is False)

# ---- 5. HAPI_CHALLENGE=fixed falls back to the pinned KAT
execute.CHALLENGE_MODE = "fixed"; verdict.txn = wrongsub
check("fixed mode: pinned KAT used, wrongsub passes (documented blind spot)", execute.fresh_challenge(MAN, "b1", KH, 4, ROLE)[0] is True)
execute.CHALLENGE_MODE = "fresh"

# ---- 6. no twin and unknown op -> pinned KAT
verdict.txn = honest
check("no twin: falls back to golden_now", execute.fresh_challenge(MAN, "b1", {"impl": "x", "op": "other"}, 1, {"golden": {"h2": None}}) == (True, "no h2", 0))

print("\n%d failure(s)" % len(FAIL)); sys.exit(1 if FAIL else 0)
