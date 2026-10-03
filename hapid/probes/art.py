#!/usr/bin/env python3
"""The probe's artifact list, derived -- never hand-maintained. Every unit and
file any assigned role declares (worker, bitstream), plus the node-contract
agent. A new role is probed the moment it is assigned."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import verdict
man = verdict.yload(os.path.join(verdict.ROOT, "manifest", "nile.yaml")); get = verdict._roles(verdict.ROOT)
units, files = set(), set()
for a in (man.get("assignments") or {}).values():
    spec = a.get("role", "none") if isinstance(a, dict) else a
    if spec == "none": continue
    r = get(spec)
    for sec in ("worker", "bitstream"):
        s = r.get(sec) or {}
        if s.get("unit") and s["unit"] != "none": units.add(s["unit"])
        if s.get("file"): files.add(s["file"])
ag = ((man.get("node_contract") or {}).get("agent") or {}).get("file")
if ag: files.add(ag)
print(" ".join(sorted(units) + ["file:" + f for f in sorted(files)]))
