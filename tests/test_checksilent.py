#!/usr/bin/env python3
"""HAPI-CHECKSILENT: a checker that never answers is named to the refutation rules; the stage's answer is kept and the
software twin decides it. No board, no network: lease / golden / run / worker_state are stubbed.
Run: python3 tests/test_checksilent.py"""
import os, sys, tempfile, time
os.environ.setdefault("HAPI_STATE", tempfile.mkdtemp()); os.environ.setdefault("HAPI_EVIDENCE", tempfile.mkdtemp())
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hapid"))
import execute, ledger, assure, verdict, cxof_twin

FAIL = []
def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: FAIL.append(name)

BOARDS = ["b1", "b2", "b3"]
MAN = {"assignments": {b: {"role": "k@1"} for b in BOARDS}, "nodes": {b: {"addr": b} for b in BOARDS}}
def rows(ready):
    return {b: {"node": b, "ready": b in ready, "received": time.time(), "notes": [], **{c: True for c in "PSEDHM"}} for b in BOARDS}
JOB = {"deadline_s": 30, "correctness": "cross-verify", "input": {}, "graph": {"nodes": {"d1": {"fn": "hash", "in": ["aa"]}}, "edges": []}}
IMPL = {"impl": "lanes", "lanes": 2, "op": "jobs", "software_twin": "cxof128_32", "verify_by": "recompute", "result_key": "res"}
D = {"chosen": {"assurance": {"d1": 1.0}}}
verdict._roles = lambda root: (lambda spec: {"golden": {"h2": {"kind": "kat"}}, "endpoint": {"port": 1}})
assure.catalog = lambda spec: {"functions": {"hash": [IMPL]}}
ledger.append = lambda *a, **k: None
execute.lease = lambda man, n, job, acquire=True, w=1, cap=1: {"ok": True, "used": w, "cap": cap}
execute.golden_now = lambda man, n, r: (True, "", 1.0)
execute.CHALLENGE_MODE = "fixed"
ASKED = []
def state(s):
    def ws(node, man=None): ASKED.append(node); return s, "khnum-node.service"
    execute.worker_state = ws
MSG = "33" * 32; GOOD = cxof_twin.cxof(bytes.fromhex(MSG), b"hapi").hex(); IN = [[MSG, "hapi"]]
RUNS = []
def runner(fail_on, exc):
    def run_fn(man, n, im, fi, timeout):
        RUNS.append(n)
        if n == fail_on: raise exc
        return {"ok": True, "res": [GOOD]}, 1.0
    return run_fn
def reset(): execute.SUSPECT.clear(); del ASKED[:]; del RUNS[:]; os.environ.pop("HAPI_POLICY", None)
out = []
TMO = TimeoutError("timed out")

# ---- 1. stopped checker (OS says T): named and refuted, stage answer kept, twin decides, window not lost
reset(); state("T"); execute.run_fn = runner("b3", TMO)
res = execute.run_node(JOB, "j1", "d1", "b2", "lanes", IN, MAN, rows({"b2", "b3"}), D, out=out.append)
check("stage DONE and verified by the twin (status %s, verifier %s)" % (res["status"], res.get("verifier")), res["status"] == "DONE" and res.get("verified") is True and res.get("verifier") == "master-twin")
check("checker named in provenance", res["prov"].get("checker_failed", {}).get("node") == "b3" and "TimeoutError" in res["prov"]["checker_failed"]["why"])
check("stopped checker refuted; stage board not", "b3" in execute.SUSPECT and "b2" not in execute.SUSPECT)
check("the checker's OS was asked, once, about the checker", ASKED == ["b3"])
check("refutation reason names the check and the state", "silent" in execute.SUSPECT["b3"][1] and "check raised" in execute.SUSPECT["b3"][1])

# ---- 2. busy checker (OS says S): refuted too (HAPI-TIMEOUT), its state recorded; the stage completes by the twin
reset(); state("S"); execute.run_fn = runner("b3", TMO)
res = execute.run_node(JOB, "j2", "d1", "b2", "lanes", IN, MAN, rows({"b2", "b3"}), D, out=out.append)
check("busy checker: stage DONE by the twin", res["status"] == "DONE" and res.get("verified") is True and res.get("verifier") == "master-twin")
check("busy checker: refuted, state S recorded", "b3" in execute.SUSPECT and "worker state S" in execute.SUSPECT["b3"][1] and ASKED == ["b3"])

# ---- 3. refused connection from the checker: definitive, no OS question
reset(); state("S"); execute.run_fn = runner("b3", ConnectionRefusedError(111, "Connection refused"))
res = execute.run_node(JOB, "j3", "d1", "b2", "lanes", IN, MAN, rows({"b2", "b3"}), D, out=out.append)
check("refused checker: refuted without asking, stage DONE by the twin", "b3" in execute.SUSPECT and ASKED == [] and res["status"] == "DONE" and res.get("verified") is True)

# ---- 4. a refuted checker is not drafted again in the same window (rows still say READY): next stage goes to the twin
reset(); state("T"); execute.run_fn = runner("b3", TMO)
execute.run_node(JOB, "j4a", "d1", "b2", "lanes", IN, MAN, rows({"b2", "b3"}), D, out=out.append)
del RUNS[:]
res = execute.run_node(JOB, "j4b", "d1", "b2", "lanes", IN, MAN, rows({"b2", "b3"}), D, out=out.append)
check("next stage: refuted checker skipped (no run on b3), twin decides", "b3" not in RUNS and res.get("verifier") == "master-twin" and res["status"] == "DONE")

# ---- 5. check-only has no memory: a refuted board is still a checker there
reset(); state("T"); execute.suspect("b3", "golden: KAT MISMATCH"); os.environ["HAPI_POLICY"] = "check-only"; execute.run_fn = runner(None, None)
res = execute.run_node(JOB, "j5", "d1", "b2", "lanes", IN, MAN, rows({"b2", "b3"}), D, out=out.append)
check("check-only: refutation memory does not filter checkers (verifier %s)" % res.get("verifier"), res.get("verifier") == "b3" and res.get("verified") is True)
os.environ.pop("HAPI_POLICY", None)

# ---- 6. no twin for the function: the old path (the exception leaves the stage), but the checker is named first
reset(); state("T"); execute.run_fn = runner("b3", TMO); IMPL.pop("software_twin")
try:
    execute.run_node(JOB, "j6", "d1", "b2", "lanes", IN, MAN, rows({"b2", "b3"}), D, out=out.append); check("no twin: exception leaves the stage as before", False)
except TimeoutError: check("no twin: exception leaves the stage as before", True)
check("no twin: the checker was still named", "b3" in execute.SUSPECT and "b2" not in execute.SUSPECT)
IMPL["software_twin"] = "cxof128_32"

# ---- 7. honest checker answers: unchanged path (verified by the peer, no checker_failed)
reset(); state("T"); execute.run_fn = runner(None, None)
res = execute.run_node(JOB, "j7", "d1", "b2", "lanes", IN, MAN, rows({"b2", "b3"}), D, out=out.append)
check("honest checker: verified by b3, nothing named", res.get("verifier") == "b3" and res.get("verified") is True and "checker_failed" not in res["prov"] and not execute.SUSPECT)

# ---- 8. signatures: the verifying AUP fails -> named; verified on the signer, delivered flagged degraded
SIM = {"impl": "sign", "verify_by": "verify", "op": "sign"}
assure.catalog = lambda spec: {"functions": {"hash": [IMPL], "sign": [SIM]}}
SIG = {"leaf": 0, "md_hex": "ab" * 32, "sig_hex": "cd" * 64, "auth_hex": "ef" * 64}
execute.run_fn = lambda man, n, im, fi, timeout: (dict(SIG, ok=True), 2.0)
HOSTS = []
def txn(host, port, req, timeout=5):
    HOSTS.append(host)
    if host == "b2": raise TimeoutError("timed out")
    return ({"root_hex": "11" * 32} if req["op"] == "root_leaf" else {"valid": True}), 1.0
verdict.txn = txn
JS = {"deadline_s": 30, "correctness": "cross-verify", "input": {}, "graph": {"nodes": {"s": {"fn": "sign", "in": {"seed_hex": "00" * 32, "bits": 4, "h": 2, "leaf": 0, "msg_hex": "ab" * 32}}}, "edges": []}}
reset(); state("T")
res = execute.run_node(JS, "j8", "s", "b1", "sign", JS["graph"]["nodes"]["s"]["in"], MAN, rows({"b1", "b2"}), {"chosen": {"assurance": {"s": 1.0}}}, out=out.append)
check("signature: failed verifier named and refuted, self-verified on the signer, degraded (verifier %s)" % res.get("verifier"),
      res["status"] == "DONE" and res.get("verified") is True and res.get("verifier") == "b1(self)" and res["prov"].get("degraded") and res["prov"]["checker_failed"]["node"] == "b2" and "b2" in execute.SUSPECT and "b1" not in execute.SUSPECT)

print("\n%d failure(s)" % len(FAIL)); sys.exit(1 if FAIL else 0)
