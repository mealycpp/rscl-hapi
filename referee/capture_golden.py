#!/usr/bin/env python3
"""One-time golden capture (FOUNDATION rule 5 + h2 gating).
Runs ONE real job on ONE named node, records the answer as a frozen constant,
and logs the production counter delta it caused. Never runs on a timer.

  python3 referee/capture_golden.py khnum <node>     # lane vector
  python3 referee/capture_golden.py aten  <node>     # ring job
"""
import json, os, sys, time
R = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(R, "hapid", "probes"))
from hprobe import txn

# Deterministic vectors. Chosen minimal: one job, one chain.
VEC = {
 "khnum": {"port": 9700,
           "req": {"jobs": [[("00" * 32), "INIT"]]},
           "counter": ("stats", "served")},
 "aten":  {"port": 9201,
           "req": {"op": "run", "jobs": [{"mode": "CHAIN", "a_hex": "00" * 32,
                                          "b_hex": "", "iterations": 1}]},
           "counter": ("info", "batches_served")},
}

def counter(node, port, op, key):
    try:
        r, _ = txn(node, port, {"op": op}); return r.get(key)
    except Exception: return None

role, node = sys.argv[1], sys.argv[2]
v = VEC[role]; op, key = v["counter"]
before = counter(node, v["port"], op, key)
print("counter %s before: %s" % (key, before))
resp, ms = txn(node, v["port"], v["req"], timeout=30)
after = counter(node, v["port"], op, key)
print("counter %s after : %s   (delta %s)" %
      (key, after, None if None in (before, after) else after - before))
print("latency: %s ms" % ms)
print("response:", json.dumps(resp)[:400])

out = {"captured_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
       "captured_on": node, "role": role, "request": v["req"],
       "expected": resp.get("res") or resp.get("results_hex"),
       "counter_delta": None if None in (before, after) else after - before,
       "note": "frozen constant; scorer compares against THIS, never against live output"}
d = os.path.join(R, "roles", role)
ver = sorted(os.listdir(d))[-1]
p = os.path.join(d, ver, "golden", "h2.json")
json.dump(out, open(p, "w"), indent=1)
print("\nwrote", p)
