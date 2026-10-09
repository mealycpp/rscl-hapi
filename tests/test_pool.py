#!/usr/bin/env python3
"""HAPI-POOL: the khnum twin runs ahead of time in its own process; fresh_challenge draws (input, answer) pairs, each
once, and makes up any shortfall inline. No board: verdict.txn is stubbed. Run: python3 tests/test_pool.py"""
import os, sys, tempfile, time
os.environ.setdefault("HAPI_STATE", tempfile.mkdtemp()); os.environ.setdefault("HAPI_EVIDENCE", tempfile.mkdtemp())
os.environ["HAPI_POOL"] = "1"; os.environ["HAPI_POOL_STOCK"] = "64"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hapid"))
import execute, verdict, ledger, cxof_twin, pool

FAIL = []
def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: FAIL.append(name)
def until(pred, t=15.0):
    t0 = time.time()
    while time.time() - t0 < t:
        if pred(): return True
        time.sleep(0.05)
    return pred()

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
    if req.get("op") == "wave":
        import shake_twin; return {"ok": True, "n": len(req["jobs"]), "results_hex": [shake_twin.golden(j) for j in req["jobs"]]}, 1.0
    return {"ok": False}, 1.0
def flip(h): return h[:-1] + ("0" if h[-1] != "0" else "1")
def wrongsub(host, port, req, timeout=10):
    if req == {"jobs": [[ROLE["golden"]["h2"]["input"], ROLE["golden"]["h2"]["cs"]]]}: return {"ok": True, "res": [ROLE["golden"]["h2"]["expect"]]}, 1.0
    resp, ms = honest(host, port, req, timeout); resp["res"] = [flip(x) for x in resp["res"]]; return resp, ms
def lane2_bad(host, port, req, timeout=10):
    resp, ms = honest(host, port, req, timeout)
    if len(resp["res"]) > 2: resp["res"][2] = flip(resp["res"][2])
    return resp, ms

# ---- 1. the child's answers are the twin's: every pair it produces checks against cxof_twin in THIS process
pool.warm(32, "hapi-fresh")
check("child started", until(lambda: pool.stock(32, "hapi-fresh")[1]))
check("stock fills (>= 40 pairs within 15 s)", until(lambda: pool.stock(32, "hapi-fresh")[0] >= 40))
pairs = pool.draw(32, "hapi-fresh", 40)
check("draw 40: 40 pairs", len(pairs) == 40)
check("every pair's answer == cxof_twin.cxof(input, b'hapi-fresh')", all(cxof_twin.cxof(bytes.fromhex(m), b"hapi-fresh").hex() == e for m, e in pairs))
check("inputs are 32 bytes, all distinct", all(len(m) == 64 for m, _ in pairs) and len(set(m for m, _ in pairs)) == 40)

# ---- 2. fresh_challenge through the pool: same request shape, same verdicts; stats say where the time went
until(lambda: pool.stock(32, "hapi-fresh")[0] >= 20)
verdict.txn = honest; SEEN.clear(); st = {}
ok, note, ms = execute.fresh_challenge(MAN, "b1", KH, 8, ROLE, stats=st)
check("honest via pool: passes, ledger ms is the request alone", ok is True and ms == 1.0)
check("request is 8 fresh jobs with cs hapi-fresh", len(SEEN[-1]["jobs"]) == 8 and all(cs == "hapi-fresh" and len(h) == 64 for h, cs in SEEN[-1]["jobs"]))
check("stats: pool=[8, 0], twin_ms ~0, wall_ms present", st.get("pool") == [8, 0] and st.get("twin_ms", 99) < 5.0 and "wall_ms" in st)
a = set(h for h, _ in SEEN[-1]["jobs"])
execute.fresh_challenge(MAN, "b1", KH, 8, ROLE, stats={})
b = set(h for h, _ in SEEN[-1]["jobs"])
check("single use: two challenges share no input", not (a & b))
verdict.txn = wrongsub; until(lambda: pool.stock(32, "hapi-fresh")[0] >= 4)
ok, note, _ = execute.fresh_challenge(MAN, "b1", KH, 4, ROLE, stats={})
check("wrongsub via pool: refused (MISMATCH)", ok is False and "MISMATCH" in note)
verdict.txn = lane2_bad; until(lambda: pool.stock(32, "hapi-fresh")[0] >= 4)
ok, note, _ = execute.fresh_challenge(MAN, "b1", KH, 4, ROLE, stats={})
check("marginal lane via pool: refused, lane [2] named", ok is False and "[2]" in note)

# ---- 3. a short stock is made up inline and recorded as misses; the challenge is still correct
verdict.txn = honest
while pool.draw(32, "hapi-fresh", 64): pass                      # drain whatever is there
st = {}; ok, _, _ = execute.fresh_challenge(MAN, "b1", KH, 20, ROLE, stats=st)
h, m = st.get("pool", [0, 0])
check("drained stock: challenge of 20 still passes", ok is True and len(SEEN[-1]["jobs"]) == 20)
check("drained stock: hit + miss == 20 and at least one miss recorded", h + m == 20 and m >= 1)
check("misses cost twin time inline (twin_ms grows with misses)", st["twin_ms"] >= 0.2 * m)   # >= 0.2 ms per inline lane on any machine

# ---- 4. pool off: everything inline, as on 26 Sep; pool=[0, w]
pool.ENABLED = False; st = {}
ok, _, _ = execute.fresh_challenge(MAN, "b1", KH, 6, ROLE, stats=st)
check("HAPI_POOL=0: passes, pool=[0, 6]", ok is True and st["pool"] == [0, 6])
pool.ENABLED = True

# ---- 5. the child dies -> draws miss (never block, never raise); after RESTART_S it is started again
P = pool._pools[(32, "hapi-fresh")]; pid0 = P.p.pid; p0 = P.p; p0.kill()
check("dead child noticed", until(lambda: not P.alive(), 10))
t0 = time.time()                                                 # the reader may be blocked in put() on a full stock: draws
while (not p0.stdout.closed or pool.stock(32, "hapi-fresh")[0]) and time.time() - t0 < 20:   # free it, it drains the pipe, ends
    pool.draw(32, "hapi-fresh", 64); time.sleep(0.01)
check("reader ended and stock empty after the child died", p0.stdout.closed and pool.stock(32, "hapi-fresh")[0] == 0)
t0 = time.time(); got = pool.draw(32, "hapi-fresh", 5); dt = time.time() - t0
check("dead child: draw returns [] at once", got == [] and dt < 0.5)
st = {}; ok, _, _ = execute.fresh_challenge(MAN, "b1", KH, 3, ROLE, stats=st)
check("dead child: challenge inline, pool=[0, 3], still passes", ok is True and st["pool"] == [0, 3])
P.started = 0.0                                                  # pretend RESTART_S has elapsed
pool.draw(32, "hapi-fresh", 1)
check("restarted: new child pid, restarts == 1", P.alive() and P.p.pid != pid0 and P.restarts == 1)
check("restarted child refills", until(lambda: pool.stock(32, "hapi-fresh")[0] >= 10))

# ---- 6. the aten path is untouched by the pool (hashlib twin, no pool key), stats still present
verdict.txn = honest; st = {}
ok, _, _ = execute.fresh_challenge(MAN, "a1", AT, 3, ROLE, stats=st)
check("aten: passes, twin_ms recorded, no pool entry", ok is True and "twin_ms" in st and "pool" not in st)

# ---- 7. fixed mode and no-twin fallbacks: stats untouched (provenance shape {"ok","ms"} unchanged for those paths)
execute.CHALLENGE_MODE = "fixed"; verdict.txn = wrongsub; st = {}
check("fixed mode: pinned KAT, stats empty", execute.fresh_challenge(MAN, "b1", KH, 4, ROLE, stats=st)[0] is True and st == {})
execute.CHALLENGE_MODE = "fresh"; st = {}
check("no twin: golden_now, stats empty", execute.fresh_challenge(MAN, "b1", {"impl": "x", "op": "other"}, 1, {"golden": {"h2": None}}, stats=st) == (True, "no h2", 0) and st == {})

# ---- 8. the child goes away with its reader: closing the pipe ends it (no orphan on the master)
P = pool._pools[(32, "hapi-fresh")]; p = P.p; p.stdout.close()
try: p.wait(timeout=10); check("child exits cleanly when the pipe closes (rc %s)" % p.returncode, p.returncode == 0)
except Exception as e: check("child exits when the pipe closes (%r)" % (e,), False)

print("\n%d failure(s)" % len(FAIL)); sys.exit(1 if FAIL else 0)
