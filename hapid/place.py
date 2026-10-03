#!/usr/bin/env python3
"""L8 Placer: enumerate every cut of a job graph over (node, implementation) pairs,
filter, score, explain. Runs NOTHING on any node.
  hapi place spec.json        decision + every rejected cut with its reason"""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import itertools, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import assure, job as jobmod, ledger, verdict
ROOT = verdict.ROOT
FABRIC = ("P", "D", "H")            # coordinates a SoC-only implementation does not depend on
UNIT_W = {"fabric": 1.0, "fabric+soc": 1.0, "soc": 1.0}   # PLACEHOLDER watts until the meters record
SOC_SLOWDOWN = 12.0                 # PLACEHOLDER: measured sign_sw/sign ratio pending the ledger
REFERENCES = {"root"}               # functions with a software reference on the master today

def nodes_of(man, spec):
    return [n for n, a in (man.get("assignments") or {}).items()
            if (a.get("role", "none") if isinstance(a, dict) else a) == spec]

def impls(fn, avail):
    """distinct (role, impl) able to run fn."""
    seen, out = set(), []
    for spec, im in avail.get(fn, []):
        if (spec, im["impl"]) not in seen: seen.add((spec, im["impl"])); out.append((spec, im))
    return out

def ok_for(row, im):
    """assurance of a node for an implementation; SoC-only paths ignore fabric coordinates."""
    if not row or row.get("unassigned") or row.get("collect_failed"): return 0.0, {}, "no evidence"
    rr = dict(row)
    if im.get("unit") == "soc":
        for k in FABRIC: rr[k] = True
    s, f = assure.assure(rr)
    why = None if s > 0 else "not READY (%s)" % (",".join(k for k in assure.COORDS if rr.get(k) is not True) or "unknown")
    return s, f, why

def candidates(man, rows, fn, avail):
    out = []
    for spec, im in impls(fn, avail):
        for n in nodes_of(man, spec):
            s, f, why = ok_for(rows.get(n), im)
            out.append((n, spec, im, s, f, why))
    return out

def profile_s(n, im, rows):
    """Seed latency from the node's last golden until the ledger holds measured profiles."""
    med, k = ledger.profile(n, im["impl"])
    if med is not None: return med / 1000.0                       # measured, verified runs
    med, k = ledger.profile(n, "golden")
    ms = (rows.get(n) or {}).get("h_ms"); base = med if med is not None else (float(ms) if ms else 50.0)
    return base / 1000.0 * (SOC_SLOWDOWN if im.get("unit") == "soc" else 1.0)   # placeholder for unmeasured impls

CUT_BOUND = cfg.CUT_BOUND   # exhaustive up to here; fan-out placement beyond


_MEAS = {}
def measured(man, node, im, fn):
    """Delivered capability from the role's conformance report: (request_s, ops_per_s). None if never measured.
    Declared lanes are a claim; this is what the board actually did."""
    import json as _j, os as _o
    role = ((man.get("assignments") or {}).get(node) or {}).get("role") or ""
    if "@" not in role: return None
    nm, ver = role.split("@"); key = (nm, ver, node, fn, im.get("impl"))
    if key in _MEAS: return _MEAS[key]
    cands = [_o.path.join(ROOT, "docs", "roles", "%s-%s-%s-conformance.json" % (nm, ver, node)),
             _o.path.join(ROOT, "docs", "roles", "%s-%s-conformance.json" % (nm, ver))]   # this node first, then the role
    p = next((x for x in cands if _o.path.exists(x)), cands[-1])
    v = None
    try:
        m = _j.load(open(p)).get("measured") or {}
        e = m.get("%s/%s" % (fn, im.get("impl")))
        if e and e.get("ops_per_s"): v = (float(e.get("request_s") or 0.0), float(e["ops_per_s"]))
    except Exception: v = None
    _MEAS[key] = v; return v

def est_s(man, node, im, fn, w, fallback):
    """Estimated stage time for w messages: measured request cost + w/measured rate, else the old estimate."""
    mv = measured(man, node, im, fn)
    if not mv: return fallback
    req, ops = mv
    return req + max(0.0, (w - 1)) / max(ops, 1e-9)

def place(jobspec, man, rows):
    errs, _ = jobmod.validate(jobspec, man)
    if errs: return {"chosen": None, "held": "invalid job: " + "; ".join(errs), "cuts": []}
    avail = jobmod.functions_available(man)
    g = jobspec["graph"]; names = list(g["nodes"])
    per = {k: candidates(man, rows, g["nodes"][k]["fn"], avail) for k in names}
    job_use = str(jobspec.get("use") or "any").lower()          # HAPI-USE: job-level, with a per-stage override
    for k in names:
        u = str(g["nodes"][k].get("use") or job_use).lower()
        if u not in ("fabric", "soc"): continue
        keep = [c for c in per[k] if (c[2].get("unit") == "soc" if u == "soc" else "fabric" in (c[2].get("unit") or ""))]
        if not keep: return {"chosen": None, "held": "use=%s: no %s implementation of %s on a READY node" % (u, u, g["nodes"][k]["fn"]), "cuts": []}
        per[k] = keep
    # HAPI-MSGB: a lane that hashes exactly msg_bytes must not be offered a stage whose messages are another size (the
    # executor's input guard refuses it at run time, after a lease and a golden were spent, and the stage may be re-placed
    # onto an equally incapable node). Checked here whenever the messages are known at placement: taken from the job input.
    def _sizes(k):
        v = g["nodes"][k].get("in"); x = None
        if isinstance(v, str) and v.startswith("$input."): x = (jobspec.get("input") or {}).get(v.split(".", 1)[1])
        elif isinstance(v, list): x = v
        if isinstance(x, list) and x and all(isinstance(j, (list, tuple)) and j and isinstance(j[0], str) for j in x):
            return sorted(set(len(j[0]) // 2 for j in x))
        return None
    for k in names:
        sz = _sizes(k)
        if not sz: continue
        per[k] = [c if (c[5] or not c[2].get("msg_bytes") or sz == [int(c[2]["msg_bytes"])]) else
                  c[:5] + ("input %s B; %s/%s hashes exactly %s B" % (sz, c[0], c[2]["impl"], c[2]["msg_bytes"]),) for c in per[k]]
    def _w(k):                                                   # messages this stage carries
        v = g["nodes"][k].get("in")
        try:
            if isinstance(v, str) and v.startswith("$input."):
                x = (jobspec.get("input") or {}).get(v.split(".", 1)[1]); return len(x) if isinstance(x, list) else 1
            if isinstance(v, dict) and isinstance(v.get("leaves"), list): return len(v["leaves"])
            if isinstance(v, list): return len(v)
        except Exception: pass
        return 1
    ver_ok = {n for sp, im2 in impls("verify", avail) for n in nodes_of(man, sp) if ok_for(rows.get(n), im2)[0] > 0}   # assessed once, not per cut
    _ps = {}
    def ps(n, im):
        key = (n, im["impl"])
        if key not in _ps: _ps[key] = profile_s(n, im, rows)
        return _ps[key]
    cuts = []
    def evaluate(combo):
            cut = dict(zip(names, combo)); why = []; used = {c[0] for c in combo}
            for k, (n, spec, im, s, f, bad) in cut.items():
                if bad: why.append("%s@%s: %s" % (k, n, bad))
            if jobspec["correctness"] == "cross-verify":
                ver = ver_ok - {c[0] for c in combo if c[2].get("verify_by") == "verify"}   # only the signer's board is excluded; recomputed stages free their board after
                if not ver: why.append("cross-verify: no second READY node with verify")
            if jobspec["correctness"] == "software-reference":
                miss = [g["nodes"][k]["fn"] for k in names if g["nodes"][k]["fn"] not in REFERENCES]
                if miss: why.append("software-reference: no reference for %s" % ",".join(miss))
            lat = sum(est_s(man, c[0], c[2], g["nodes"][k]["fn"], _w(k), ps(c[0], c[2])) for k, c in zip(names, combo))
            if lat > jobspec["deadline_s"]: why.append("deadline: est %.3fs > %ss" % (lat, jobspec["deadline_s"]))
            energy = sum(est_s(man, c[0], c[2], g["nodes"][k]["fn"], _w(k), ps(c[0], c[2])) * UNIT_W.get(c[2].get("unit"), 1.0) for k, c in zip(names, combo))
            score = 1.0
            for c in combo: score *= c[3]
            score = score / max(energy, 1e-9) if not why else 0.0
            return ({"cut": {k: "%s/%s" % (c[0], c[2]["impl"]) for k, c in cut.items()},
                         "assurance": {k: c[3] for k, c in cut.items()}, "est_s": round(lat, 4),
                         "energy_j": round(energy, 5), "score": round(score, 4), "rejected": why or None})

    size = 1
    for k in names: size *= max(1, len(per[k]))
    if size <= CUT_BOUND:
        for combo in itertools.product(*[per[k] for k in names]): cuts.append(evaluate(combo))
    else:   # fan-out: stage by stage, best candidate by assurance/energy, spread across boards; up to 8 alternative cuts
        okc = {k: [c for c in per[k] if not c[5]] for k in names}
        if any(not okc[k] for k in names): cuts.append(evaluate(tuple(per[k][0] for k in names)))
        else:
            seen = set()
            for off in range(8):
                local = {}; combo = []
                for k in names:
                    cs = sorted(okc[k], key=lambda c: (local.get(c[0], 0), -(c[3] / max(ps(c[0], c[2]) * UNIT_W.get(c[2].get("unit"), 1.0), 1e-9))))
                    top = [c for c in cs if local.get(c[0], 0) == local.get(cs[0][0], 0)]
                    c = top[off % len(top)]; local[c[0]] = local.get(c[0], 0) + 1; combo.append(c)
                key = tuple(c[0] + "/" + c[2]["impl"] for c in combo)
                if key not in seen: seen.add(key); cuts.append(evaluate(tuple(combo)))
    ok = [c for c in cuts if not c["rejected"]]
    ok.sort(key=lambda c: (-c["score"], -min(c["assurance"].values())))
    return {"chosen": ok[0] if ok else None, "held": None if ok else "no admissible cut", "cuts": cuts}

def main(argv):
    if len(argv) != 1: print("usage: hapi place spec.json"); return 2
    jobspec = json.load(open(argv[0]))
    import subprocess; subprocess.run([os.path.join(ROOT, 'hapid', 'probes', 'probe_all.sh')], capture_output=True)  # never decide on stale evidence
    man, rows = verdict.compute()
    for n, r in rows.items():
        try: r["received"] = json.load(open("%s/%s.json" % (verdict.EV, n))).get("received")
        except Exception: pass
    d = place(jobspec, man, rows)
    if d["chosen"]:
        c = d["chosen"]; print("PLACE  %s   score=%.4f est=%.4fs energy=%.5f J (placeholders: 1 W, SoC x%g; ledger replaces them)"
                               % (c["cut"], c["score"], c["est_s"], c["energy_j"], SOC_SLOWDOWN))
    else: print("HELD   %s" % d["held"])
    rej = [c for c in d["cuts"] if c["rejected"]]; okc = [c for c in d["cuts"] if not c["rejected"]]
    print("%d cut(s): %d admissible, %d rejected" % (len(d["cuts"]), len(okc), len(rej)))
    for c in sorted(okc, key=lambda c: -c["score"])[1:]: print("  also ok   %s score=%.4f" % (c["cut"], c["score"]))
    for c in rej: print("  rejected  %s -- %s" % (c["cut"], "; ".join(c["rejected"])))
    return 0 if d["chosen"] else 1

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
