#!/usr/bin/env python3
"""HAPI-SILENT + HAPI-TIMEOUT (Oct 6): a timeout at use refutes; the worker's OS state is recorded in the reason
(stopped / zombie / gone -> "silent", running / sleeping / unknown -> "timeout at use (worker state ...)").
No board, no network: worker_state is stubbed. Run: python3 tests/test_silent.py"""
import os, sys, tempfile, time
os.environ.setdefault("HAPI_STATE", tempfile.mkdtemp()); os.environ.setdefault("HAPI_EVIDENCE", tempfile.mkdtemp())
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hapid"))
import execute

FAIL = []
def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: FAIL.append(name)

ASKED = []
def stub(state):
    def ws(node, man=None): ASKED.append(node); return state, "khnum-node.service"
    return ws
def reset(): execute.SUSPECT.clear(); del ASKED[:]
TMO = "golden: golden transport: TimeoutError('timed out')"

# 1. stopped worker + timeout -> refuted, reason names the state
reset(); execute.worker_state = stub("T"); execute.suspect("b1", TMO)
check("stopped (T): refuted", "b1" in execute.SUSPECT)
check("stopped (T): reason carries unit and state", "silent: khnum-node.service state T" in execute.SUSPECT["b1"][1])
check("stopped (T): the OS was asked once", ASKED == ["b1"])

# 2. sleeping / running worker + timeout -> refuted too (HAPI-TIMEOUT), the state recorded so F_N is countable
for st in ("S", "R", "D"):
    reset(); execute.worker_state = stub(st); execute.suspect("b1", TMO)
    check("%s: timeout refutes, state recorded" % st, "b1" in execute.SUSPECT and "timeout at use (worker state %s)" % st in execute.SUSPECT["b1"][1])

# 3. zombie / no main pid -> refuted
for st in ("Z", "nopid"):
    reset(); execute.worker_state = stub(st); execute.suspect("b1", TMO)
    check("%s: refuted" % st, "b1" in execute.SUSPECT)

# 4. could not ask (ssh failed / no unit) -> the timeout itself is the evidence: refuted, state None recorded
reset(); execute.worker_state = stub(None); execute.suspect("b1", TMO)
check("unknown state: refuted, recorded as None", "b1" in execute.SUSPECT and "worker state None" in execute.SUSPECT["b1"][1])

# 5. definitive reasons never consult the OS
for why in ("golden: FRESH MISMATCH lanes [0] of 14", "cross-check mismatch vs b2", "run failed", "lease error: ssh: connect to host b1 port 22: Connection refused"):
    reset(); execute.worker_state = stub("S"); execute.suspect("b1", why)
    check("definitive '%s': refuted without asking" % why[:24], "b1" in execute.SUSPECT and ASKED == [])

# 6. already refuted -> no second ssh, timestamp kept
reset(); execute.worker_state = stub("T"); execute.suspect("b1", TMO); t1 = execute.SUSPECT["b1"][0]; time.sleep(0.01)
execute.suspect("b1", TMO)
check("second refutation: no second ask", ASKED == ["b1"])
check("second refutation: first timestamp kept", execute.SUSPECT["b1"][0] == t1)

# 7. screened(): evidence received after the refutation clears it (unchanged path)
reset(); execute.worker_state = stub("T"); execute.suspect("b1", TMO)
rows = {"b1": {"node": "b1", "ready": True, "received": time.time() - 100, "H": True, "notes": []}}
check("screened: stale evidence -> not READY", execute.screened(rows)["b1"]["ready"] is False)
rows["b1"]["received"] = time.time() + 1
check("screened: newer evidence -> READY again, refutation dropped", execute.screened(rows)["b1"]["ready"] is True and "b1" not in execute.SUSPECT)

# 8. the real worker_state on a node the manifest does not know -> (None, None), no ssh
reset()
import importlib; importlib.reload(execute)
check("real worker_state: unknown node -> (None, None)", execute.worker_state("no-such-node") == (None, None))

print("\n%d failed" % len(FAIL)); sys.exit(1 if FAIL else 0)
