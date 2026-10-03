#!/usr/bin/env python3
"""For the probe: per node, the role worker's interpreter and imports whose resolution is part of S.
Prints `node interpreter mod,mod,...` for every node whose role pins env_sha256. Derived from manifest + roles."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import verdict
man, _ = verdict.compute()
roles = verdict._roles(verdict.ROOT)
for n, a in (man.get("assignments") or {}).items():
    spec = (a or {}).get("role")
    if not spec: continue
    try: w = roles(spec).get("worker") or {}
    except Exception: continue
    if w.get("interpreter") and w.get("env_sha256"): print(n, w["interpreter"], ",".join(w.get("imports") or []))
