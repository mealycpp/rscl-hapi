#!/usr/bin/env python3
"""L7 Job model: validate a job spec. Refuses with a reason; never guesses.
  hapi job check spec.json"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import assure, verdict
ROOT = verdict.ROOT
CLASSES = ("cross-verify", "software-reference", "single-source")

def functions_available(man):
    """function -> [(role_spec, impl)] over every assigned role."""
    out = {}
    for a in (man.get("assignments") or {}).values():
        spec = a.get("role", "none") if isinstance(a, dict) else a
        if spec == "none": continue
        for fn, impls in assure.catalog(spec).get("functions", {}).items():
            for im in impls: out.setdefault(fn, []).append((spec, im))
    return out

def validate(job, man):
    errs = []
    g = job.get("graph") or {}; nodes = g.get("nodes") or {}; edges = g.get("edges") or []
    if not nodes: errs.append("graph has no nodes")
    avail = functions_available(man)
    for k, nd in nodes.items():
        fn = (nd or {}).get("fn")
        if fn not in avail: errs.append("node %r: function %r is not in any assigned role's catalog" % (k, fn))
        _refs = __import__("re").findall(r"\$[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+|\[\d+\])*", __import__("json").dumps((nd or {}).get("in", "")))
        src = _refs[0] if _refs else ""   # "in" may be a JSON template holding references
        if not (src.startswith("$input.") or (src.startswith("$") and src[1:].split(".")[0] in nodes)):
            errs.append("node %r: input %r must be $input.<name> or $<node>.<field>" % (k, src))
    for e in edges:
        if not (isinstance(e, list) and len(e) == 2 and e[0] in nodes and e[1] in nodes):
            errs.append("edge %r references unknown nodes" % (e,))
    indeg = {k: 0 for k in nodes}; succ = {k: [] for k in nodes}
    for a, b in [e for e in edges if isinstance(e, list) and len(e) == 2 and e[0] in nodes and e[1] in nodes]:
        succ[a].append(b); indeg[b] += 1
    q = [k for k in nodes if indeg[k] == 0]; seen = 0
    while q:
        n = q.pop(); seen += 1
        for m in succ[n]:
            indeg[m] -= 1
            if indeg[m] == 0: q.append(m)
    if nodes and seen != len(nodes): errs.append("graph has a cycle")
    if job.get("correctness") not in CLASSES: errs.append("correctness must be one of %s" % (CLASSES,))
    d = job.get("deadline_s")
    if not (isinstance(d, (int, float)) and d > 0): errs.append("deadline_s must be a positive number")
    if job.get("reconfigure", "never") not in ("never", "in-window"): errs.append("reconfigure must be never|in-window")
    if not isinstance(job.get("curiosity", False), bool): errs.append("curiosity must be true|false")
    inp = job.get("input") or {}
    size = len(json.dumps(inp).encode())
    limit = min([assure.catalog(s).get("input_limit_bytes", 1 << 20) for s, _ in sum(avail.values(), [])] or [1 << 20])
    if size > limit: errs.append("input is %d bytes, over the smallest catalog limit %d" % (size, limit))
    cuts = 1
    for k, nd in nodes.items(): cuts *= max(1, len(avail.get((nd or {}).get("fn"), [])))
    # beyond the placer's CUT_BOUND the fan-out path places stage by stage; the count is reported, not refused
    return errs, cuts

def main(argv):
    if argv[:1] != ["check"] or len(argv) < 2:
        print("usage: hapi job check spec.json"); return 2
    try: job = json.load(open(argv[1]))
    except Exception as x: print("REFUSED: cannot read %s: %s" % (argv[1], x)); return 1
    man = verdict.yload(os.path.join(ROOT, "manifest", "nile.yaml"))
    errs, cuts = validate(job, man)
    if errs:
        print("REFUSED:"); [print("  - " + e) for e in errs]; return 1
    print("OK: %d graph node(s), %d candidate cut(s) before filtering, correctness=%s deadline=%ss"
          % (len(job["graph"]["nodes"]), cuts, job["correctness"], job["deadline_s"])); return 0

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
