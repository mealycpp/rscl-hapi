#!/usr/bin/env python3
"""Resolve what the interpreter WOULD load, without importing it.

`pip freeze` reports what the package manager installed. It does not report
what Python resolves. A copy earlier on sys.path shadows the installed package
while changing neither the installed set nor any artifact hash -- which is
exactly the field specimen this probe exists to catch (khnum-b1: a home-dir
`pynq` shadowing the install, service green throughout).

Resolution only: find_spec and metadata, never import -- importing pynq would
touch the fabric.

  run AS the target interpreter:  <interp> - <mod,mod,...>
"""
import hashlib, json, sys
import importlib.util as iu
try: import importlib.metadata as md
except Exception: md = None

def filehash(p):
    try:
        d = hashlib.sha256()
        with open(p, "rb") as f:
            for b in iter(lambda: f.read(1 << 16), b""): d.update(b)
        return d.hexdigest()
    except Exception as e:
        return "ERR:" + type(e).__name__

mods = [x.strip() for x in (sys.argv[1].split(",") if len(sys.argv) > 1 else []) if x.strip()]
ih = filehash(sys.executable)
rows = []
for m in sorted(set(mods)):
    try:
        s = iu.find_spec(m); origin = (s.origin if s else None) or "MISSING"
    except Exception as e:
        origin = "ERR:" + type(e).__name__
    try:
        ver = md.version(m) if md else "?"
    except Exception:
        ver = "MISSING"
    rows.append([m, origin, ver])
blob = json.dumps({"i": ih, "m": rows}, sort_keys=True, separators=(",", ":"))
print(json.dumps({"sha256": hashlib.sha256(blob.encode()).hexdigest(),
                  "interpreter": sys.executable, "interpreter_sha256": ih[:16],
                  "modules": rows}))
