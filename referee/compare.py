#!/usr/bin/env python3
"""Referee -- scores four readiness stacks against the golden transaction.

Independence discipline:
  * the golden is the REFEREE's own observation, taken separately from each
    stack's evidence. HAPI's H, B+'s exec probe and this golden are three
    distinct transactions by design -- a referee that reuses a stack's evidence
    is not independent of it.
  * ONE definition of the golden contract, applied here and nowhere else: the
    role's declared h1 op plus its declared expect_keys. A stack that judges h1
    differently would make the comparison measure our inconsistency.
  * HAPI's verdict is read STRUCTURALLY via verdict.compute(), never scraped
    from its printed table.
  * KNOWN GAP (method gap 2): this still shares hprobe.txn with hapid, so a
    transport bug makes referee and HAPI wrong together. h2 closes it by
    comparing against constants computed offline. Until then shared transport
    can only manufacture false FAILs -- the safe direction.

F_R = reported ready AND golden fails      (false-ready)
F_N = reported not-ready AND golden passes (the availability cost)

All four stacks read ONE evidence snapshot; run probe_all.sh first.
`--json` emits the full record for the trial orchestrator."""
import json, os, subprocess, sys, time
R = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(R, "hapid")); sys.path.insert(0, os.path.join(R, "hapid", "probes"))
from yamlmini import yload, roles_of
from topo import host_of
from hprobe import txn
import verdict
STACKS = ("A", "B", "B+", "HAPI")

def _stack(path):
    p = subprocess.run([sys.executable, os.path.join(R, path)], capture_output=True, text=True)
    try: return json.loads(p.stdout)
    except Exception:
        sys.stderr.write("!! %s produced no verdict: %s\n" % (path, (p.stderr or p.stdout)[:200]))
        return {}

# HAPI-REFFRESH (Sep 23): the referee's golden is a FRESH, FULL-WIDTH, twin-checked challenge -- W random inputs for a
# role with W lanes and a software twin (khnum: 20 Ascon-CXOF128 jobs; aten: 3 SHAKE-256 wave pairs), expected values
# computed offline on the master. It no longer shares the pinned known answer with HAPI's H, so F_R/F_N are measured
# against an oracle HAPI cannot have special-cased (the old 0.033-class numbers were HAPI-vs-itself).
# REFEREE_GOLDEN=fixed restores the pinned KAT.
REF_GOLDEN = os.environ.get("REFEREE_GOLDEN", "fresh")
def _fresh_spec(spec):
    """(request, key, expected, width) for a role whose catalog declares a twin-checkable lane function, else None."""
    try:
        import assure
        for fn, ims in assure.catalog(spec)["functions"].items():
            for im in ims:
                tw = str(im.get("software_twin", "")).lower(); W = int(im.get("lanes") or 1)
                if im.get("op") == "jobs" and im.get("msg_bytes") and "cxof" in tw:
                    import cxof_twin
                    jobs = [[os.urandom(int(im["msg_bytes"])).hex(), "referee"] for _ in range(W)]
                    return {"jobs": jobs}, "res", [cxof_twin.cxof(bytes.fromhex(h), cs.encode()).hex() for h, cs in jobs], W
                if im.get("op") == "wave" and "shake" in tw and not im.get("composite"):
                    import shake_twin
                    jobs = [{"mode": 1, "iters": 1, "a_hex": os.urandom(32).hex(), "b_hex": os.urandom(32).hex()} for _ in range(W)]
                    return {"op": "wave", "jobs": jobs}, "results_hex", [shake_twin.golden(j) for j in jobs], W
    except Exception as e:
        sys.stderr.write("referee: no fresh spec for %s: %r\n" % (spec, e))
    return None
def golden(node, r, spec=None):
    fs = _fresh_spec(spec) if (REF_GOLDEN == "fresh" and spec) else None
    if fs:
        req, key, exp, W = fs
        try:
            t0 = time.time(); resp = txn(node, int(r["endpoint"]["port"]), req, timeout=10); ms = int((time.time() - t0) * 1000)
            if isinstance(resp, tuple): resp = resp[0]
        except Exception as e: return 0, "fresh:" + type(e).__name__, None
        got = resp.get(key) if isinstance(resp, dict) else None
        if got is None: return 0, "fresh:no result", ms
        bad = [i for i, (a, b) in enumerate(zip(list(got), exp)) if a != b]
        if len(got) != W or bad: return 0, "fresh:mismatch lanes %s/%d" % (bad[:6], W), ms
        return 1, "", ms
    h2 = r["golden"].get("h2")
    g1 = h2 if isinstance(h2, dict) else r["golden"]["h1"]
    try:
        if g1.get("kind") == "kat":
            kok, note, ms = verdict.run_kat(node, r["endpoint"]["port"], g1)  # HAPI-KAT
            return (1, "", ms) if kok else (0, note.lower(), ms)
        elif g1.get("kind") == "command":
            t0 = time.time()
            pr = subprocess.run(["ssh", "-o", "BatchMode=yes", "xilinx@" + node, g1["run"]],
                                capture_output=True, text=True, timeout=15)
            resp = json.loads(pr.stdout); ms = int((time.time() - t0) * 1000)
        else:
            resp, ms = txn(node, int(r["endpoint"]["port"]), {"op": g1["op"]}, timeout=6)
    except Exception as e: return 0, type(e).__name__, None
    if resp.get("ok") is False: return 0, "ok:false", ms
    missing = [k for k in (g1.get("expect_keys") or []) if k not in resp]
    if missing: return 0, "missing:" + ",".join(missing), ms
    return 1, "", ms

def score():
    man = yload(os.path.join(R, "manifest", "nile.yaml")); get = roles_of(man, R, os.path)
    nodes = [n for n, a in man["assignments"].items()
             if (a.get("role", "none") if isinstance(a, dict) else a) != "none"]
    d = {"A": _stack("baselines/a_flash_systemd/ready.py"),
         "B": _stack("baselines/b_probe_supervisor/ready.py"),
         "B+": _stack("baselines/bplus_exec_probe/ready.py")}
    _, rows = verdict.compute()
    d["HAPI"] = {n: (1 if rows.get(n, {}).get("ready") else 0) for n in nodes}
    # HAPI-PARGOLD: the referee's ground-truth goldens run concurrently too,
    # so a dead node costs one timeout, not one per node in series.
    from concurrent.futures import ThreadPoolExecutor
    def one(n):
        spec = man["assignments"][n]["role"]
        g, why, ms = golden(host_of(man, n), get(spec), spec)
        return n, {"role": spec, "golden": g, "golden_why": why, "golden_ms": ms, "golden_kind": "fresh" if (REF_GOLDEN == "fresh" and _fresh_spec(spec)) else "kat",
                   "stacks": {k: d[k].get(n, 0) for k in STACKS}}
    with ThreadPoolExecutor(max_workers=max(1, len(nodes))) as ex:
        rec = dict(ex.map(one, nodes))
    rec = {n: rec[n] for n in nodes}
    tot = len(nodes) or 1
    fr = {k: sum(1 for n in nodes if rec[n]["stacks"][k] == 1 and rec[n]["golden"] == 0) for k in STACKS}
    fn = {k: sum(1 for n in nodes if rec[n]["stacks"][k] == 0 and rec[n]["golden"] == 1) for k in STACKS}
    oos = [n for n, a in man["assignments"].items()
           if (a.get("role", "none") if isinstance(a, dict) else a) == "none"]
    return {"n": len(nodes), "nodes": rec, "out_of_scope": oos, "counts": {"F_R": fr, "F_N": fn},
            "F_R": {k: fr[k]/tot for k in STACKS}, "F_N": {k: fn[k]/tot for k in STACKS}}

if __name__ == "__main__":
    out = score()
    if "--json" in sys.argv:
        print(json.dumps(out, indent=1)); raise SystemExit
    say = lambda v: "READY" if v == 1 else " NO  "
    print("%-12s %-8s %-6s %-6s %-6s %-6s %-7s %s"
          % ("node", "role", "A", "B", "B+", "HAPI", "GOLDEN", "flags"))
    for n, x in out["nodes"].items():
        s = x["stacks"]
        fr = [k for k in STACKS if s[k] == 1 and x["golden"] == 0]
        fn = [k for k in STACKS if s[k] == 0 and x["golden"] == 1]
        note = ("FR:" + ",".join(fr) if fr else "") + ("  FN:" + ",".join(fn) if fn else "")
        if x["golden_why"]: note += "  (%s)" % x["golden_why"]
        print("%-12s %-8s %-6s %-6s %-6s %-6s %-7s %s"
              % (n, x["role"].split("@")[0], say(s["A"]), say(s["B"]), say(s["B+"]),
                 say(s["HAPI"]), "pass" if x["golden"] else "FAIL", note))
    if out.get("out_of_scope"):
        print("%-12s %s" % (", ".join(out["out_of_scope"]),
              "no workload role -- juror, node contract verified, not scored"))
    print("\nover %d role-nodes" % out["n"])
    print("  F_R  " + "   ".join("%s=%.3f" % (k, out["F_R"][k]) for k in STACKS))
    print("  F_N  " + "   ".join("%s=%.3f" % (k, out["F_N"][k]) for k in STACKS))
