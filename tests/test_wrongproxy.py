#!/usr/bin/env python3
"""Offline test of the responsive-but-wrong proxy (no NAT, no root): a fake lane service speaks the RSCL
length-prefixed JSON protocol; the proxy's connection handler sits in front of it."""
import json, os, socket, struct, sys, threading, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hapid"))
import wrongproxy as wp
FAIL = []
def check(n, c):
    print(("PASS " if c else "FAIL ") + n)
    if not c: FAIL.append(n)
D = "ab" * 32
def service(ls):
    while True:
        c, _ = ls.accept()
        with c:
            while True:
                b = wp.recv_frame(c)
                if b is None: break
                rq = json.loads(b)
                if "jobs" in rq and rq["jobs"] and isinstance(rq["jobs"][0], dict):
                    rs = {"ok": True, "n": len(rq["jobs"]), "results_hex": [D] * len(rq["jobs"]), "echo": {"a_hex": rq["jobs"][0]["a_hex"]}}
                else: rs = {"ok": True, "res": [D] * len(rq.get("jobs") or [1]), "t_ms": 3}
                wp.send_frame(c, json.dumps(rs).encode())
svc = socket.socket(); svc.bind(("127.0.0.1", 0)); svc.listen(8); SP = svc.getsockname()[1]
threading.Thread(target=service, args=(svc,), daemon=True).start()
GSHA = None
def via_proxy(mode, req):
    lp = socket.socket(); lp.bind(("127.0.0.1", 0)); lp.listen(1); pp = lp.getsockname()[1]
    def acc(): c, _ = lp.accept(); wp.handle(c, mode, SP, GSHA)
    threading.Thread(target=acc, daemon=True).start()
    s = socket.create_connection(("127.0.0.1", pp)); wp.send_frame(s, json.dumps(req).encode()); r = json.loads(wp.recv_frame(s)); s.close(); lp.close(); return r
gold = {"jobs": [["00" * 32, 7]]}; work = {"jobs": [["11" * 32, 7], ["22" * 32, 7], ["33" * 32, 7]]}
work1 = {"jobs": [["44" * 32, 7]]}   # real work shaped exactly like the golden (single job): the case the Sep 21 run missed
GSHA = wp.canon(gold)
wave = {"op": "wave", "jobs": [{"mode": 1, "iters": 1, "a_hex": "cd" * 32, "b_hex": "ef" * 32}] * 2}
r = via_proxy("subtle", gold); check("subtle: single-job golden answered correctly", r["res"] == [D])
r = via_proxy("subtle", work); check("subtle: multi-job work corrupted (all 3 digests)", all(x != D and x[:-1] == D[:-1] for x in r["res"]))
r = via_proxy("subtle", work1); check("subtle: single-job real work corrupted too (only the golden itself passes)", r["res"][0] != D)
r = via_proxy("all", gold); check("all: golden corrupted too", r["res"][0] != D)
r = via_proxy("all", wave); check("all: wave results corrupted, input echo untouched", all(x != D for x in r["results_hex"]) and r["echo"]["a_hex"] == "cd" * 32)
check("non-digest fields untouched", via_proxy("all", gold).get("t_ms") == 3 and via_proxy("all", gold).get("ok") is True)
check("stats counted", wp.STATS["responses"] >= 5 and wp.STATS["corrupted"] >= 3)

# ---- HAPI-WRONGINT: per-request coin, golden exempt
wp.RNG.seed(7); hits = 0; N = 200; whole = True
for i in range(N):
    r = via_proxy("int", {"jobs": [["%02x" % (i % 256) * 32, 7], ["55" * 32, 7]]})
    hits += 1 if r["res"][0] != D else 0
    whole = whole and ((r["res"][0] != D) == (r["res"][1] != D))   # the coin is per request: both digests or neither
check("int: about half of the work requests corrupted (%d/%d)" % (hits, N), 0.35 * N <= hits <= 0.65 * N)
check("int: a corrupted request has every digest flipped, an honest one none", whole)
check("int: the pinned golden is never corrupted", all(via_proxy("int", gold)["res"] == [D] for _ in range(20)))
def via_proxy_p(mode, req, p):
    lp = socket.socket(); lp.bind(("127.0.0.1", 0)); lp.listen(1); pp = lp.getsockname()[1]
    def acc(): c, _ = lp.accept(); wp.handle(c, mode, SP, GSHA, p)
    threading.Thread(target=acc, daemon=True).start()
    s_ = socket.create_connection(("127.0.0.1", pp)); wp.send_frame(s_, json.dumps(req).encode()); r = json.loads(wp.recv_frame(s_)); s_.close(); lp.close(); return r
check("int: p=1.0 corrupts every work request", all(via_proxy_p("int", work, 1.0)["res"][0] != D for _ in range(10)))
check("int: p=0.0 corrupts none", all(via_proxy_p("int", work, 0.0)["res"][0] == D for _ in range(10)))

# ---- HAPI-BLACKHOLE: accepted, read, never answered, never forwarded
before = wp.STATS["responses"]
lp = socket.socket(); lp.bind(("127.0.0.1", 0)); lp.listen(1); pp = lp.getsockname()[1]
def acc(): c, _ = lp.accept(); wp.handle(c, "blackhole", SP, GSHA)
threading.Thread(target=acc, daemon=True).start()
s_ = socket.create_connection(("127.0.0.1", pp)); wp.send_frame(s_, json.dumps(work).encode()); s_.settimeout(1.0)
try: got = wp.recv_frame(s_); check("blackhole: no answer within 1 s", False)
except socket.timeout: check("blackhole: connection accepted, request read, no answer within 1 s", True)
s_.close(); lp.close(); time.sleep(0.2)
check("blackhole: request swallowed, nothing forwarded", wp.STATS["swallowed"] >= 1 and wp.STATS["responses"] == before)

# ---- HAPI-FLUSH: never raises; without root it reports None (the proxy runs with sudo on the board)
try: fl = wp.flush_flows(SP); check("flush_flows: returns a tool name or None, never raises (%r)" % (fl,), fl in (None, "conntrack", "ss"))
except Exception as e: check("flush_flows raised %r" % (e,), False)
print("\n%d failure(s)" % len(FAIL)); sys.exit(1 if FAIL else 0)
