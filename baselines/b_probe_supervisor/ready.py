#!/usr/bin/env python3
"""Baseline B -- strong orchestration-style: manifested artifact identity +
process supervision + Kubernetes-style tcpSocket readiness probe + membership.
Everything HAPI checks EXCEPT the end-to-end functional transaction."""
import json, os, sys, socket, collections
H = os.path.dirname(os.path.abspath(__file__)); R = os.path.abspath(os.path.join(H, "..", ".."))
sys.path.insert(0, os.path.join(R, "hapid")); from yamlmini import yload, roles_of
from topo import host_of
man = yload(os.path.join(R, "manifest", "nile.yaml")); get = roles_of(man, R, os.path)
ev = {}
for n, a in man["assignments"].items():
    spec = a.get("role", "none") if isinstance(a, dict) else a
    if spec == "none": continue
    try: ev[n] = json.load(open("/tmp/hapi-evidence/%s.json" % n))
    except Exception: ev[n] = None
cons = {}
for n, e in ev.items():
    if not e: continue
    spec = man["assignments"][n]["role"]; r = get(spec)
    c = cons.setdefault(spec, {"bit": collections.Counter(), "wrk": collections.Counter()})
    for k, s in (("bit", "bitstream"), ("wrk", "worker")):
        if s not in r: continue
        h = e["artifacts"].get(r[s]["file"])
        if h: c[k][h] += 1
for k in cons:
    for j in ("bit", "wrk"):
        cons[k][j] = cons[k][j].most_common(1)[0][0] if cons[k][j] else None
def tcp_probe(host, port, t=3.0):
    try:
        with socket.create_connection((host, int(port)), timeout=t): return True
    except Exception: return False
out = {}
for n, e in ev.items():
    if not e: out[n] = 0; continue
    spec = man["assignments"][n]["role"]; r = get(spec); ok = True
    for k, s in (("bit", "bitstream"), ("wrk", "worker")):
        if s not in r: continue
        want = r[s].get("sha256", "TODO")
        if want == "TODO": want = cons[spec][k]
        if e["artifacts"].get(r[s]["file"]) != want: ok = False
    _u = (r.get("worker") or {}).get("unit", "none")
    if _u and _u != "none" and e["services"].get(_u, {}).get("ActiveState") != "active": ok = False
    _p = (r.get("endpoint") or {}).get("port")
    if _p and not tcp_probe(host_of(man, n), _p): ok = False
    _nc = man.get("nodes", {}) or {}
    _nd = _nc.get(n) if isinstance(_nc.get(n), dict) else {}
    if e["identity"]["hostname"] != (_nd.get("hostname") or n): ok = False
    out[n] = 1 if ok else 0
print(json.dumps(out))
