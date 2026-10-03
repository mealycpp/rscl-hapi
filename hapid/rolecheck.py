#!/usr/bin/env python3
"""Role conformance: what a new bitstream + driver must satisfy before HAPI will run applications on it.
  hapi role check <role@version> [node]
Runs, against a live node holding the role: golden vs the declared software twin; wrong-length inputs refused;
stats answers; determinism (same input twice); measured throughput and latency per op. Writes
docs/roles/<role>-<version>-conformance.json -- placement uses measured capability, not declared lanes."""
import json, os, sys, time, statistics as st
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "probes"))
import verdict, execute
ROOT = os.path.abspath(os.path.join(HERE, ".."))
TWINS = {}
try:
    import cxof_twin; TWINS["cxof128_32"] = lambda m, cs: cxof_twin.cxof(m, cs).hex()
except Exception: pass
import hashlib as _hl
TWINS["shake256_32"] = lambda m, cs: _hl.shake_256(m).digest(32).hex()   # aten chain, mode 0, iters 1

def check(spec, node=None):
    name, ver = spec.split("@"); cat = json.load(open(os.path.join(ROOT, "roles", name, ver, "catalog.json")))
    man, rows = execute.evidence()
    cand = [n for n, a in (man.get("assignments") or {}).items() if (a.get("role") or "").startswith(name) and rows.get(n, {}).get("ready")]
    node = node or (cand[0] if cand else None)
    if not node: print("no READY node holds %s" % spec); return 2
    host = verdict.host_of(man, node); port = execute._port(man, node)[0]
    rep = {"role": spec, "node": node, "t": time.time(), "checks": [], "measured": {}}
    def ck(n, ok, d=""): rep["checks"].append({"check": n, "ok": bool(ok), "detail": d}); print("  %-34s %s  %s" % (n, "PASS" if ok else "FAIL", d))
    for fn, impls in cat.get("functions", {}).items():
        for e in impls:
            if not e.get("msg_bytes"): continue
            wave = (e.get("op") == "wave")          # the role's own request shape, from its catalog
            def _req(ms):
                return {"op": "wave", "jobs": [{"mode": 0, "iters": 1, "a_hex": m.hex()} for m in ms]} if wave else {"jobs": [[m.hex(), "rc"] for m in ms]}
            mb = int(e["msg_bytes"]); tw = TWINS.get(e.get("software_twin"))
            import hashlib
            m = hashlib.sha256(b"rolecheck").digest()[:mb].ljust(mb, b"\0"); cs = "rc"
            r, _ = verdict.txn(host, port, _req([m]), timeout=15); got = r[e["result_key"]][0]
            ck("%s/%s: twin declared" % (fn, e["impl"]), tw is not None, e.get("software_twin") or "none declared")
            if tw: ck("%s/%s: matches the twin" % (fn, e["impl"]), got == tw(m, cs.encode()), got[:16])
            r2, _ = verdict.txn(host, port, _req([m]), timeout=15)
            ck("%s/%s: deterministic" % (fn, e["impl"]), r2[e["result_key"]][0] == got)
            bad = None
            try: verdict.txn(host, port, _req([m + b"\1"]), timeout=10); bad = "accepted"
            except ValueError: bad = "refused before sending"
            except Exception as x: bad = "error %r" % x
            ck("%s/%s: wrong-length input refused" % (fn, e["impl"]), bad == "refused before sending", bad)
            lanes = int(e.get("lanes") or 1); ts = []
            for _ in range(5):
                ms = [hashlib.sha256(b"rc%d" % i).digest()[:mb].ljust(mb, b"\0") for i in range(lanes)]
                t0 = time.time(); verdict.txn(host, port, _req(ms), timeout=30); ts.append(time.time() - t0)
            t1 = []                       # per-request cost: the interface, isolated
            for _ in range(5):
                t0 = time.time(); verdict.txn(host, port, _req([m]), timeout=30); t1.append(time.time() - t0)
            per = st.median(ts); one = st.median(t1)
            rep["measured"]["%s/%s" % (fn, e["impl"])] = {"lanes_declared": lanes, "batch_s_median": round(per, 4),
                                                          "ops_per_s": round(lanes / per, 1), "request_s": round(one, 4)}
            print("  %-34s %d lanes -> %.1f ops/s (batch %.0f ms)" % ("%s/%s: measured" % (fn, e["impl"]), lanes, lanes / per, per * 1000))
    try: s, _ = verdict.txn(host, port, {"op": "stats"}, timeout=8); ck("stats op answers", bool(s), ", ".join(list(s)[:6]))
    except Exception as x: ck("stats op answers", False, repr(x))
    os.makedirs(os.path.join(ROOT, "docs", "roles"), exist_ok=True)
    p = os.path.join(ROOT, "docs", "roles", "%s-%s-%s-conformance.json" % (name, ver, node))
    json.dump(rep, open(p, "w"), indent=1); print("  report -> %s" % p)
    return 0 if all(c["ok"] for c in rep["checks"]) else 1

if __name__ == "__main__":
    a = sys.argv[1:]
    if not a or a[0] != "check": print(__doc__); sys.exit(2)
    sys.exit(check(a[1], a[2] if len(a) > 2 else None))
