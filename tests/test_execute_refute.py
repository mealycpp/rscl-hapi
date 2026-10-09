#!/usr/bin/env python3
"""Offline tests for the executor changes (HAPI-REFUTE, HAPI-REPLAN, HAPI-LG, HAPI-ASYNCREL, retries).
No board, no network: lease / golden / run / placer are stubbed. Run: python3 tests/test_execute_refute.py"""
import os, sys, tempfile, time, threading
os.environ.setdefault("HAPI_STATE", tempfile.mkdtemp()); os.environ.setdefault("HAPI_EVIDENCE", tempfile.mkdtemp())
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hapid"))
import execute, place as placer, ledger, assure, verdict

FAIL = []
def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: FAIL.append(name)

BOARDS = ["b1", "b2", "b3"]
MAN = {"assignments": {b: {"role": "k@1"} for b in BOARDS}, "nodes": {b: {"addr": b} for b in BOARDS}}
def rows_now(t_recv):
    return {b: {"node": b, "ready": True, "received": t_recv, "notes": [], **{c: True for c in "PSEDHM"}} for b in BOARDS}
JOB = {"deadline_s": 30, "correctness": "none", "input": {},
       "graph": {"nodes": {"d1": {"fn": "hash", "in": ["aa"]}, "d2": {"fn": "hash", "in": ["bb"]}}, "edges": []}}
IMPL = {"impl": "lanes", "lanes": 2, "op": "jobs"}

# ---- stubs
verdict._roles = lambda root: (lambda spec: {"golden": {"h2": {"kind": "kat"}}, "endpoint": {"port": 1}})
assure.catalog = lambda spec: {"functions": {"hash": [IMPL]}}
ledger.append = lambda *a, **k: None
DEAD = set(); CALLS = {"lease": [], "golden": [], "place_rows": []}
def fake_lease(man, n, job, acquire=True, w=1, cap=1):
    CALLS["lease"].append((n, acquire))
    if n in DEAD: return {"ok": False, "error": "ssh: connect timed out"}
    return {"ok": True, "used": w, "cap": cap}
def fake_golden(man, n, r):
    CALLS["golden"].append(n); time.sleep(0.05); return (True, "", 1.0)
def fake_run(man, n, im, fn_input, timeout): return {"ok": True, "res": ["00" * 32]}, 1.0
execute.lease = fake_lease; execute.golden_now = fake_golden; execute.run_fn = fake_run
execute.CHALLENGE_MODE = "fixed"   # these tests stub the pinned golden; HAPI-FRESH has its own test (test_fresh.py)
EV = {"rows": None}
EVCALLS = [0]
def _ev(): EVCALLS[0] += 1; return (MAN, EV["rows"])
execute.evidence = _ev   # must never be called on a window's path: verdict.compute() probes every node live

def fake_place(jobspec, man, rows):
    CALLS["place_rows"].append({b: rows[b].get("ready") for b in rows})
    ready = [b for b in BOARDS if rows[b].get("ready")]
    cuts = []
    # only cuts that use a single board for both stages -> forces HAPI-REPLAN when that board dies mid-window
    for b in ready:
        cuts.append({"cut": {"d1": b + "/lanes", "d2": b + "/lanes"}, "assurance": {"d1": 1.0, "d2": 1.0}, "score": 1.0 if b == "b1" else 0.5, "rejected": None, "est_s": 0.1})
    cuts.sort(key=lambda c: -c["score"])
    return {"chosen": cuts[0] if cuts else None, "held": None if cuts else "no admissible cut", "cuts": cuts}
placer.place = fake_place

# ---- 1. screened(): refuted board hidden until evidence received AFTER the refutation
execute.SUSPECT.clear(); t0 = time.time()
execute.suspect("b1", "lease error")
r = execute.screened(rows_now(t0 - 5))
check("screened hides a refuted board", r["b1"]["ready"] is False and r["b1"]["H"] is False and r["b2"]["ready"] is True)
check("screened does not mutate the caller's rows", rows_now(t0 - 5)["b1"]["ready"] is True)
r = execute.screened(rows_now(time.time() + 1))
check("fresher evidence clears the refutation", r["b1"]["ready"] is True and "b1" not in execute.SUSPECT)

# ---- 2. a dead board mid-window: stage re-placed (re-plan, since no precomputed cut avoids it), board refuted for others
execute.SUSPECT.clear(); DEAD.clear(); DEAD.add("b1"); EV["rows"] = rows_now(time.time() - 10)
out = []
rec = execute.run_graph(JOB, "j1", MAN, rows_now(time.time() - 10), out=out.append)
check("window completes despite the dead board", rec["status"] == "DONE")
check("no stage ended on the dead board", all(v.get("node") != "b1" for v in rec["nodes"].values()))
check("dead board refuted for the dispatcher", "b1" in execute.SUSPECT)
check("replacement recorded", bool(rec["replaced"]))

# ---- 2b. HAPI-REPLAN: the placement kept only cuts through b1 (fan-out keeps <= 8); b1 dies -> re-plan
execute.SUSPECT.clear(); DEAD.clear(); DEAD.add("b1"); N = {"k": 0}
def narrow_place(jobspec, man, rows):
    N["k"] += 1; d = fake_place(jobspec, man, rows)
    if N["k"] == 1: d["cuts"] = [c for c in d["cuts"] if "b1" in c["cut"]["d1"]]; d["chosen"] = d["cuts"][0]
    return d
placer.place = narrow_place
rec = execute.run_graph(JOB, "j1b", MAN, rows_now(time.time() - 10), out=out.append)
check("re-plan when no precomputed cut avoids the dead board", rec["status"] == "DONE" and N["k"] >= 2 and all(v.get("node") != "b1" for v in rec["nodes"].values()))
check("re-plan does not call evidence() (no live cluster-wide golden round on the window's path)", EVCALLS[0] == 0)
placer.place = fake_place

# ---- 3. the next window never places on the refuted board (placer sees it not READY)
CALLS["place_rows"].clear(); CALLS["lease"].clear()
rec2 = execute.run_graph(JOB, "j2", MAN, rows_now(time.time() - 10), out=out.append)
check("next window: placer sees b1 not READY", CALLS["place_rows"][0]["b1"] is False)
check("next window: no lease attempted on b1", not any(n == "b1" and acq for n, acq in CALLS["lease"]))
check("next window completes first try", rec2["status"] == "DONE" and not rec2["replaced"])

# ---- 4. golden overlaps the lease; release is off the critical path
execute.SUSPECT.clear(); DEAD.clear()
def slow_lease(man, n, job, acquire=True, w=1, cap=1):
    time.sleep(0.2); return {"ok": True, "used": w, "cap": cap}
def slow_golden(man, n, r): time.sleep(0.2); return (True, "", 1.0)
execute.lease = slow_lease; execute.golden_now = slow_golden
t = time.time(); res = execute.run_node(JOB, "j3", "d1", "b2", "lanes", ["aa"], MAN, rows_now(time.time()), {"chosen": {"assurance": {"d1": 1.0}}}, out=out.append)
dt = time.time() - t
check("lease||golden: stage took ~one round trip (%.2fs < 0.35s), not lease+golden+release (0.6s)" % dt, res["status"] == "DONE" and dt < 0.35)

# ---- 5. a failing golden refutes the board and withdraws the stage
def bad_golden(man, n, r): return (False, "KAT MISMATCH got=deadbeef", 1.0)
execute.lease = fake_lease; execute.golden_now = bad_golden; execute.SUSPECT.clear()
res = execute.run_node(JOB, "j4", "d1", "b3", "lanes", ["aa"], MAN, rows_now(time.time()), {"chosen": {"assurance": {"d1": 1.0}}}, out=out.append)
check("golden mismatch -> WITHDRAWN and refuted", res["status"] == "WITHDRAWN" and "b3" in execute.SUSPECT)

# ---- 6. golden timeout scales to the board's own golden time
got = {}
ledger.profile = lambda n, impl, recs=None: (120.0, 50)
verdict.run_kat = lambda host, port, g: (got.setdefault("t", g.get("timeout_s")), (True, "", 1))[1]
execute._pace = lambda *a, **k: None
execute.golden_now = execute.__dict__["golden_now"]
import importlib
gn = importlib.reload(execute).golden_now if False else None
# call the real golden_now from a fresh module copy (execute.golden_now was stubbed above)
import types
src = open(execute.__file__).read()
m = types.ModuleType("ex2"); m.__file__ = execute.__file__; exec(compile(src, execute.__file__, "exec"), m.__dict__)
m.ledger.profile = ledger.profile; m.verdict.run_kat = verdict.run_kat; m._pace = lambda *a, **k: None; m.verdict._roles = verdict._roles
m.golden_now(MAN, "b1", {"golden": {"h2": {"kind": "kat", "timeout_s": 10}}})
check("golden timeout = max(3 s, 10x median 120 ms) = 3.0 s (was 10 s), got %s" % got.get("t"), got.get("t") == 3.0)

# ---- HAPI-STIME: a stage on a board that stops answering times out long before the window deadline
m.ledger.profile = lambda n, impl, recs=None: (150.0, 40) if impl == "lanes" else (None, 0)
check("stage timeout = max(5 s, 10x 150 ms) = 5 s (HAPI-STFLOOR), not the 30 s deadline", m.stage_timeout("b1", "lanes", 30) == 5.0)
check("no profile yet -> the deadline (unchanged behaviour)", m.stage_timeout("b1", "other", 30) == 30.0)
m.ledger.profile = lambda n, impl, recs=None: (9000.0, 5)
check("a slow implementation keeps its own margin, capped at the deadline", m.stage_timeout("b1", "lanes", 30) == 30.0)
# ---- HAPI-TWIN: no second READY board -> the master's software twin decides
import hashlib
leaves = [hashlib.sha256(bytes([i])).hexdigest() for i in range(5)]
def tree(ls):
    lv = list(ls)
    while len(lv) > 1:
        nx = [hashlib.shake_256(bytes.fromhex(lv[i]) + bytes.fromhex(lv[i + 1])).digest(32).hex() for i in range(0, len(lv) - 1, 2)]
        lv = nx + ([lv[-1]] if len(lv) % 2 else [])
    return lv[0]
MER = {"impl": "wave_tree", "composite": "merkle"}
check("twin: correct Merkle root (5 leaves, odd carry) verified", m.twin_verify(MER, {"leaves": leaves}, {"root_hex": tree(leaves)}) is True)
bad = tree(leaves); bad = bad[:-1] + ("0" if bad[-1] != "0" else "1")
check("twin: corrupted root rejected", m.twin_verify(MER, {"leaves": leaves}, {"root_hex": bad}) is False)
check("twin: unknown implementation -> None (stage held as before)", m.twin_verify({"impl": "x"}, [["aa" * 32, "c"]], {"res": ["00"]}) is None)
import cxof_twin
msg = "11" * 32; ref = cxof_twin.cxof(bytes.fromhex(msg), b"hapi").hex()
LAN = {"impl": "lanes", "software_twin": "cxof128_32"}
check("twin: khnum lane result checked against Ascon-CXOF128", m.twin_verify(LAN, [[msg, "hapi"]], {"res": [ref]}) is True and
      m.twin_verify(LAN, [[msg, "hapi"]], {"res": [ref[:-1] + ("0" if ref[-1] != "0" else "1")]}) is False)
# ---- twin path through run_node (Sep 21 smoke3: TypeError '%.1f' % None killed the stage after the twin decided)
execute.lease = fake_lease; execute.golden_now = fake_golden; execute.SUSPECT.clear(); DEAD.clear()
IMPL["software_twin"] = "cxof128_32"; IMPL["verify_by"] = "recompute"
JOBX = dict(JOB, correctness="cross-verify")
solo = {b: dict(v, ready=(b == "b2")) for b, v in rows_now(time.time()).items()}   # no second READY board
try:
    res = execute.run_node(JOBX, "jt", "d1", "b2", "lanes", [["11" * 32, "hapi"]], MAN, solo, {"chosen": {"assurance": {"d1": 1.0}}}, out=out.append)
    check("no READY peer -> twin decides, stage completes (verified=%s)" % res.get("verified"), res["status"] == "DONE" and res.get("verifier") == "master-twin")
except Exception as e:
    check("no READY peer -> twin decides without raising (%r)" % (e,), False)
IMPL.pop("software_twin"); IMPL.pop("verify_by")
# ---- HAPI-MOVE1: whole-cut re-place impossible -> move the failed stage alone
execute.SUSPECT.clear(); DEAD.clear(); DEAD.add("b1")
def stubborn(jobspec, man, rows):   # every cut this placer returns runs d2 on b1 as well: no whole cut can avoid b1
    c = {"cut": {"d1": "b1/lanes", "d2": "b1/lanes"}, "assurance": {"d1": 1.0, "d2": 1.0}, "score": 1.0, "rejected": None, "est_s": 0.1}
    return {"chosen": c, "held": None, "cuts": [c]}
placer.place = stubborn
placer.jobmod.functions_available = lambda man: {"hash": [("k@1", IMPL)]}
_ok_for = placer.ok_for; placer.ok_for = lambda row, im: ((1.0, {}, None) if row.get("ready") else (0.0, {}, "not READY"))
rec = execute.run_graph(JOB, "jm", MAN, rows_now(time.time() - 10), out=out.append)
check("stage moved alone when no whole cut fits (status %s, nodes %s)" % (rec["status"], {k: v.get("node") for k, v in rec["nodes"].items()}),
      rec["status"] == "DONE" and all(v.get("node") != "b1" for v in rec["nodes"].values()))
placer.ok_for = _ok_for; placer.place = fake_place
# ---- HAPI-TIMEOUT (Oct 6): a timeout at use refutes, its worker state recorded; a definitive refusal refutes as before
execute.SUSPECT.clear(); execute.worker_state = lambda node, man=None: ("S", "khnum-node.service")
execute.suspect("b2", "stage raised: TimeoutError('timed out')")
execute.suspect("b3", "golden transport: timeout('timed out')")
check("timeouts refute (state recorded)", "b2" in execute.SUSPECT and "b3" in execute.SUSPECT and "worker state S" in execute.SUSPECT["b2"][1])
execute.SUSPECT.clear()
execute.suspect("b2", "golden: KAT MISMATCH got=deadbeef"); execute.suspect("b3", "stage raised: ConnectionRefusedError(111, 'Connection refused')")
check("wrong known answer / refused connection refute", "b2" in execute.SUSPECT and "b3" in execute.SUSPECT)
# ---- HAPI-ARBITER: honest stage, lying verifier -> twin keeps the result and refutes the verifier
import cxof_twin
msg = "22" * 32; good = cxof_twin.cxof(bytes.fromhex(msg), b"hapi").hex(); liar = good[:-1] + ("0" if good[-1] != "0" else "1")
IMPL.update(software_twin="cxof128_32", verify_by="recompute", result_key="res")
execute.lease = fake_lease; execute.golden_now = fake_golden; execute.SUSPECT.clear(); DEAD.clear()
execute.run_fn = lambda man, n, im, fi, timeout: ({"ok": True, "res": [liar if n == "b3" else good]}, 1.0)
two = {b: dict(v, ready=b in ("b2", "b3")) for b, v in rows_now(time.time()).items()}   # the only peer is the liar b3
res = execute.run_node(dict(JOB, correctness="cross-verify"), "ja", "d1", "b2", "lanes", [[msg, "hapi"]], MAN, two, {"chosen": {"assurance": {"d1": 1.0}}}, out=out.append)
check("liar verifier: honest result kept (verified=%s)" % res.get("verified"), res["status"] == "DONE" and res.get("verified") is True)
check("liar verifier refuted, honest stage board not", "b3" in execute.SUSPECT and "b2" not in execute.SUSPECT)
execute.SUSPECT.clear()
execute.run_fn = lambda man, n, im, fi, timeout: ({"ok": True, "res": [liar if n == "b2" else good]}, 1.0)
res = execute.run_node(dict(JOB, correctness="cross-verify"), "jb", "d1", "b2", "lanes", [[msg, "hapi"]], MAN, two, {"chosen": {"assurance": {"d1": 1.0}}}, out=out.append)
check("lying stage board: result rejected and that board refuted", res.get("verified") is False and "b2" in execute.SUSPECT and "b3" not in execute.SUSPECT)
for k_ in ("software_twin", "verify_by", "result_key"): IMPL.pop(k_, None)
execute.run_fn = fake_run
# ---- HAPI-SIGSHAPE: a signature missing a field -> unverified, no exception, no refutation
execute.SUSPECT.clear()
try:
    v, ms = execute.verify_cross(MAN, JOB, "a1", {"seed_hex": "00" * 32, "bits": 4, "h": 2}, {"ok": True, "error": "unknown op"}, "a2")
    check("malformed signature -> (False, None), no exception", v is False and ms is None)
except Exception as e: check("malformed signature -> no exception (%r)" % (e,), False)
# ---- a dispatcher exception (KeyError) must not refute the board; a transport error must
execute.SUSPECT.clear(); DEAD.clear()
def boom(*a, **k): raise KeyError("leaf")
execute.run_fn = boom
rec = execute.run_graph(JOB, "jk", MAN, rows_now(time.time()), out=out.append)
check("KeyError inside a stage: window fails but the board is NOT refuted", not execute.SUSPECT)
def conn(*a, **k): raise ConnectionRefusedError(111, "refused")
execute.run_fn = conn
rec = execute.run_graph(JOB, "jc", MAN, rows_now(time.time()), out=out.append)
check("connection refused inside a stage: board refuted", bool(execute.SUSPECT))
execute.run_fn = fake_run; execute.SUSPECT.clear()
# ---- HAPI-SELFVERIFY: signature with no peer -> verified on the signer, flagged degraded, delivered
SIM = {"impl": "sign", "verify_by": "verify", "op": "sign"}
assure.catalog = lambda spec: {"functions": {"hash": [IMPL], "sign": [SIM]}}
SIG = {"leaf": 0, "md_hex": "ab" * 32, "sig_hex": "cd" * 64, "auth_hex": "ef" * 64}
execute.run_fn = lambda man, n, im, fi, timeout: (dict(SIG, ok=True), 2.0)
calls = []
def fake_txn(host, port, req, timeout=5):
    calls.append((host, req["op"])); return ({"root_hex": "11" * 32} if req["op"] == "root_leaf" else {"valid": True}), 1.0
verdict.txn = fake_txn
JS = {"deadline_s": 30, "correctness": "cross-verify", "input": {}, "graph": {"nodes": {"s": {"fn": "sign", "in": {"seed_hex": "00" * 32, "bits": 4, "h": 2, "leaf": 0, "msg_hex": "ab" * 32}}}, "edges": []}}
solo = {b: dict(v, ready=(b == "b1")) for b, v in rows_now(time.time()).items()}
res = execute.run_node(JS, "js", "s", "b1", "sign", JS["graph"]["nodes"]["s"]["in"], MAN, solo, {"chosen": {"assurance": {"s": 1.0}}}, out=out.append)
check("no peer AUP: self-verified on the signer, delivered, flagged degraded (%s)" % res.get("verifier"),
      res["status"] == "DONE" and res.get("verified") is True and res["prov"].get("verified_by_self") and res["prov"].get("degraded") and all(h == "b1" for h, _ in calls))
execute.run_fn = fake_run
print("\n%d failure(s)" % len(FAIL)); sys.exit(1 if FAIL else 0)
