#!/usr/bin/env python3
"""Baseline A -- conventional embedded recovery: systemd's own view.
Consults exactly one fact: is the unit active."""
import json, os, sys
H = os.path.dirname(os.path.abspath(__file__)); R = os.path.abspath(os.path.join(H, "..", ".."))
sys.path.insert(0, os.path.join(R, "hapid")); from yamlmini import yload, roles_of
man = yload(os.path.join(R, "manifest", "nile.yaml")); get = roles_of(man, R, os.path)
out = {}
for n, a in man["assignments"].items():
    spec = a.get("role", "none") if isinstance(a, dict) else a
    if spec == "none": continue
    try:
        ev = json.load(open("/tmp/hapi-evidence/%s.json" % n))
        unit = get(spec)["worker"]["unit"]
        out[n] = 1 if ev["services"].get(unit, {}).get("ActiveState") == "active" else 0
    except Exception: out[n] = 0
print(json.dumps(out))
