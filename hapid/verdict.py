#!/usr/bin/env python3
"""HAPI Layer 2 -- verdict map. OBSERVE ONLY: computes P S E D H M and READY.
compute() returns structured verdicts; main() prints the table."""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import json, os, subprocess, sys, time, collections
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "probes"))
from yamlmini import yload
from topo import host_of
from hprobe import txn
ROOT = os.path.abspath(os.path.join(HERE, "..")); EV = cfg.EVID + ""

def _roles(root):
    c = {}
    def g(spec):
        n, v = spec.split("@")
        if spec not in c: c[spec] = yload(os.path.join(root, "roles", n, v, "role.yaml"))
        return c[spec]
    return g

def _envhash(host, interp, mods):
    """What the interpreter would actually load. The software link has sub-links
    -- the interpreter and its resolved imports -- that no artifact hash covers,
    and that a package-manager query cannot see."""
    try:
        pr = subprocess.run(["ssh", "-o", "BatchMode=yes", "xilinx@" + host,
                             "%s - %s" % (interp, ",".join(mods))],
                            stdin=open(os.path.join(ROOT, "hapid", "probes", "envhash.py")),
                            capture_output=True, text=True, timeout=25)
        return json.loads(pr.stdout).get("sha256")
    except Exception:
        return None

def _agent_ok(man, e):
    """The node contract: every node carries HAPI's lease agent at the declared
    hash, whatever workload it runs. Reported beside the verdict, never inside
    it -- READY stays P S E D H M."""
    nc = (man.get("node_contract") or {}).get("agent") or {}
    f, want = nc.get("file"), nc.get("sha256")
    if not (f and want and e): return None
    got = (e.get("artifacts") or {}).get(f)
    return (got == want) if got else None

def run_kat(host, port, g):  # HAPI-KAT
    """Known-answer golden. Generic: `request` sent verbatim, `field` a dotted path
    into the response (list indices allowed), `expect` the pinned answer. Legacy
    khnum form: input + cs -> {"jobs": [[input, cs]]}, field res.0.
    Returns (ok, note, ms); transport errors propagate to the caller."""
    if g.get("file"):  # HAPI-KATFILE: typed golden in the role package -- JSON keeps ints ints
        g = dict(g, **json.load(open(os.path.join(ROOT, g["file"]))))
    req = g.get("request") or {"jobs": [[g["input"], g["cs"]]]}
    resp, ms = txn(host, int(port), req, timeout=float(g.get("timeout_s", 10)))
    got = resp
    for k in str(g.get("field") or "res.0").split("."):
        try: got = got[int(k)] if isinstance(got, list) else got.get(k)
        except Exception: got = None
        if got is None: break
    if got is None: return False, "KAT no result", ms
    return (True, "", ms) if got == g["expect"] else (False, "KAT MISMATCH got=%s" % str(got)[:12], ms)

def _control_row(man, n, row):
    import socket
    nd = (man.get("nodes") or {}).get(n) or {}
    local = socket.gethostname() == (nd.get("hostname") or n)
    cmd = (["python3", os.path.join(ROOT, "hapid", "master.py"), "--eligible"] if local else
           ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "xilinx@" + host_of(man, n),
            "cd ~/hapi && python3 hapid/master.py --eligible"])
    try:
        pr = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        j = json.loads(pr.stdout.strip().splitlines()[-1])
        ok = bool(j.get("eligible")) and j.get("answered", 0) >= j.get("quorum", 1 << 30)
        row["C"] = ok; row["ctl"] = j
        if not j.get("eligible"): row["notes"].append("control:NOT ELIGIBLE")
        elif not ok: row["notes"].append("control:jury %s/%s<%s" % (j.get("answered"), j.get("jury"), j.get("quorum")))
    except Exception as x:
        row["C"] = None; row["notes"].append("control:%s" % type(x).__name__)

def _golden_row(man, n, row):
    golden, port = row["_golden"]
    h2 = golden.get("h2")
    g1 = h2 if isinstance(h2, dict) else golden["h1"]
    try:
        if g1.get("kind") == "kat":
            kok, note, ms = run_kat(host_of(man, n), port, g1)
            resp = {"ok": kok}
            if note: row["notes"].append(note)
        elif g1.get("kind") == "command":
            t0 = time.time()
            pr = subprocess.run(["ssh", "-o", "BatchMode=yes", "xilinx@" + host_of(man, n), g1["run"]],
                                capture_output=True, text=True, timeout=15)
            resp = json.loads(pr.stdout); ms = int((time.time() - t0) * 1000)
        else:
            resp, ms = txn(host_of(man, n), int(port), {"op": g1["op"]}, timeout=6)
        ok = resp.get("ok") is not False
        missing = [k for k in (g1.get("expect_keys") or []) if k not in resp]
        if missing:
            ok = False; row["notes"].append("h1 missing:%s" % ",".join(missing))
        row["H"] = ok; row["h_ms"] = ms
    except Exception as x:
        row["H"] = False; row["notes"].append("H:%r" % (x,))
        if "closed" in repr(x):   # HAPI-DIAG: front end alive but jobs refused = a lane worker died
            try:
                st_, _ = txn(host_of(man, n), int(port), {"op": "stats"}, timeout=4)
                if isinstance(st_, dict) and st_.get("lanes"):
                    row["diag"] = "lane_worker_dead"; row["notes"].append("diag: lane worker dead (stats answers, jobs refused)")
            except Exception: pass

def _kand(vals):
    """Kleene conjunction: False dominates, then unknown; empty is True (vacuous)."""
    vals = list(vals)
    if any(v is False for v in vals): return False
    if any(v is None for v in vals): return None
    return True

def _derive_D(rows):  # HAPI-DAG
    """D over the dependency DAG in topological order (Kahn, O(V+E)).
    READY(d) = d's own coordinates AND D(d), so readiness is TRANSITIVE:
    A->B->C with C down makes A not ready. An unreachable or undeterminable
    dependency makes D unknown, never true (Kleene). Nodes on a cycle are
    undeterminable and say so. C is excluded from a dependency's readiness:
    control capability is replicated across masters, so a role's dependents
    do not depend on its host being eligible for mastership."""
    live = {n for n, r in rows.items() if not r.get("unassigned") and not r.get("collect_failed")}
    deps = {n: list(rows[n].get("depends") or []) for n in live}
    users = {n: [] for n in live}; indeg = dict.fromkeys(live, 0)
    for n in live:
        for d in deps[n]:
            if d in live: users[d].append(n); indeg[n] += 1
    order, q = [], [n for n in live if indeg[n] == 0]
    while q:
        n = q.pop(); order.append(n)
        for u in users[n]:
            indeg[u] -= 1
            if indeg[u] == 0: q.append(u)
    ready = {}
    for n in order:
        row = rows[n]; vals = []
        for d in deps[n]:
            dr = rows.get(d)
            if dr is None or dr.get("unassigned"):
                vals.append(False); row["notes"].append("dep %s has no role" % d); continue
            v = ready.get(d) if d in live else None
            if v is False: row["notes"].append("dep %s not ready" % d)
            elif v is None: row["notes"].append("dep %s unknown" % d)
            vals.append(v)
        row["D"] = _kand(vals)
        ready[n] = _kand([_kand(row.get(k) for k in ("P", "S", "E", "H", "M")), row["D"]])
    cyc = [n for n in live if n not in ready]
    for n in cyc:
        rows[n]["D"] = None; rows[n]["notes"].append("dependency cycle")
    return cyc

def compute(run_h=True):
    man = yload(os.path.join(ROOT, "manifest", "nile.yaml"))
    get = _roles(ROOT); assign = man.get("assignments", {})
    ev = {}
    # HAPI-STALE: evidence has a shelf life. A file older than evidence_max_age_s
    # describes a node that may no longer exist in that state; grading it is a
    # false-ready manufactured inside the detector. Stale => undeterminable.
    max_age = float((man.get("control") or {}).get("evidence_max_age_s", 120))
    stale = {}
    for n in assign:
        try:
            e = json.load(open("%s/%s.json" % (EV, n)))
            import calendar; age = time.time() - float(e.get("received") or calendar.timegm(time.strptime(e["ts"], "%Y-%m-%dT%H:%M:%SZ")))  # HAPI-RECV
            if age > max_age or age < -30: stale[n] = int(age); e = None   # HAPI-SKEW: evidence from the future is not fresh
            ev[n] = e
        except Exception: ev[n] = None
    rows = {}
    for n, a in assign.items():
        spec = a.get("role", "none") if isinstance(a, dict) else a
        row = {"node": n, "spec": spec, "notes": [], "failed": set(),
               "depends": (a.get("depends", []) if isinstance(a, dict) else []) or []}
        if spec == "none":
            e0 = ev.get(n)
            nc0 = man.get("nodes", {}) or {}
            nd0 = nc0.get(n) if isinstance(nc0.get(n), dict) else {}
            row.update(unassigned=True, collect_ok=bool(e0), agent=_agent_ok(man, e0),
                       M=(e0["identity"]["hostname"] == (nd0.get("hostname") or n)) if e0 else None)
            rows[n] = row; continue
        e = ev.get(n)
        if not e:
            row.update(collect_failed=True, failed={"collect"}, stale=stale.get(n)); rows[n] = row; continue
        r = get(spec)
        def pin(sec, ck):
            want = r[sec].get("sha256", "TODO")
            if want == "TODO":
                # Fleet majority is not ground truth -- a fleet can drift
                # together, and consensus then certifies the drift. An
                # unpinned artifact is UNDETERMINABLE, never consensus-valid.
                row["notes"].append("%s UNPINNED" % ck)
                return None
            got = e["artifacts"].get(r[sec]["file"])
            return (got == want) if (got and want) else None
        # A coordinate a role does not declare is NOT APPLICABLE, which is
        # vacuously true -- same rule as an empty dependency list. A role with
        # no fabric personality, no unit or no port can still be READY.
        if r.get("bitstream"):
            # P is the FABRIC, not the file. The file hash is necessary; the kernel's
            # record of what was last written is what makes it a personality check.
            ph = pin("bitstream", "bit")
            want = os.path.basename(r["bitstream"]["file"]).rsplit(".", 1)[0] + ".bin"
            got = ((e.get("fpga") or {}).get("loaded") or {}).get("name")
            if ph is False: row["P"] = False
            elif got is None: row["P"] = None; row["notes"].append("fabric:unattested")
            elif got != want: row["P"] = False; row["notes"].append("fabric holds " + got)
            else: row["P"] = ph
        else:
            row["P"] = True
        unit = (r.get("worker") or {}).get("unit", "none")
        if unit and unit != "none":
            sv = e["services"].get(unit)
            row["S"] = ((sv.get("ActiveState") == "active") and pin("worker", "wrk")) if sv else False
        else:
            row["S"] = pin("worker", "wrk") if r.get("worker") else True
        w = r.get("worker") or {}
        if w.get("interpreter") and w.get("env_sha256"):
            ee = e.get("env") or {}   # collected on the node by the probe (envhash.py under the role interpreter)
            got = ee.get("sha256") if (ee.get("interpreter_req") == w["interpreter"] and list(ee.get("imports_req") or []) == list(w.get("imports") or [])) else None
            if got is None:
                if row["S"] is not False: row["S"] = None
                row["notes"].append("env:unreadable")
            elif got != w["env_sha256"]:
                row["S"] = False; row["notes"].append("ENV SKEW")
        port = (r.get("endpoint") or {}).get("port")
        row["E"] = (int(port) in e["ports"]) if port else True
        nc = man.get("nodes", {}) or {}
        nd = nc.get(n) if isinstance(nc.get(n), dict) else {}
        row["M"] = e["identity"]["hostname"] == (nd.get("hostname") or n)
        row["unattested"] = not ((e.get("fpga") or {}).get("loaded") or {}).get("name")
        row["agent"] = _agent_ok(man, e)
        row["_golden"] = (r["golden"], port)  # HAPI-PARGOLD
        rows[n] = row

    # Goldens run concurrently. One dead node costs one timeout, not N in
    # series: five sequential 10 s KAT timeouts stretched a master cycle past
    # its lease TTL (the epoch 4->5 lapse). Each thread touches only its row.
    todo = [(n, row) for n, row in rows.items()
            if not row.get("unassigned") and not row.get("collect_failed")]
    # HAPI-CTRL: C (control) -- can this host act as master? Applies only to
    # control.masters; for every other node it is N/A, vacuously true. The
    # golden-scope rule applied to ourselves: a standby whose key rotated was
    # READY for two hours because no transaction exercised mastership.
    masters = (man.get("control") or {}).get("masters") or []
    ctl = [(n, row) for n, row in rows.items() if n in masters and not row.get("collect_failed")]
    if run_h and (todo or ctl):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=len(todo) + len(ctl)) as ex:
            fs = [ex.submit(_golden_row, man, n, row) for n, row in todo]
            fs += [ex.submit(_control_row, man, n, row) for n, row in ctl]
            for f in fs: f.result()
    else:
        for n, row in todo: row["H"] = None
    for row in rows.values(): row.pop("_golden", None)

    _derive_D(rows)  # HAPI-DAG
    for n, row in rows.items():
        if row.get("unassigned") or row.get("collect_failed"): continue
        row["undet"] = set()
        if n not in masters: row["C"] = True; row["C_na"] = True
        for k in ("P", "S", "E", "D", "H", "M", "C"):
            v = row.get(k)
            if v is False: row["failed"].add(k)
            elif v is None: row["undet"].add(k)
        # Kleene conjunction: READY requires every coordinate TRUE. Unknown is
        # not true. Treating "?" as pass is precisely the false-ready failure
        # mode, occurring inside the detector.
        row["ready"] = not row["failed"] and not row["undet"]
    return man, rows

def _cm(r): return "  -" if r.get("C_na") else _m(r.get("C"))
def _m(b): return " OK" if b is True else ("  ?" if b is None else " !!")

def main():
    man, rows = compute()
    print("HAPI Layer 2 -- verdict map   mode=%s   (observe: reports only, never acts)\n"
          % man.get("mode", "observe"))
    print("%-12s %-12s  P   S   E   D   H   M   C    READY  notes" % ("node", "role"))
    un = 0
    for n, r in rows.items():
        if r.get("unassigned"):
            ag = {True: "agent OK", False: "AGENT SKEW"}.get(r.get("agent"), "agent ?")
            print("%-12s %-12s %s %s %s %s %s %s %s   %s  %s"
                  % (n, "-", "  -", "  -", "  -", "  -", "  -", _m(r.get("M")), _cm(r), "  -  ",
                     "no workload role, juror, " + ("reachable" if r.get("collect_ok") else "UNREACHABLE")
                     + ", " + ag))
            continue
        if r.get("collect_failed"):
            print("%-12s %-12s  %s" % (n, r["spec"], ("STALE EVIDENCE (%ss old, budget %ss) -- undeterminable"
                  % (r["stale"], (man.get("control") or {}).get("evidence_max_age_s", 120))) if r.get("stale") else "COLLECT FAILED"))
            continue
        un += 1 if r.get("unattested") else 0
        note = list(r["notes"])
        if "P" in r["failed"]: note.append("BITSTREAM SKEW")
        if "S" in r["failed"]: note.append("WORKER SKEW")
        if "M" in r["failed"]: note.append("identity!=manifest")
        if r.get("agent") is False: note.append("AGENT SKEW")
        if r.get("undet"): note.append("UNDETERMINED:%s" % "".join(sorted(r["undet"])))
        print("%-12s %-12s %s %s %s %s %s %s %s   %s  %s" % (n, r["spec"], _m(r.get("P")),
              _m(r.get("S")), _m(r.get("E")), _m(r.get("D")), _m(r.get("H")), _m(r.get("M")), _cm(r),
              "READY" if r["ready"] else ("UNDET" if not r["failed"] else "  NO "),
              ", ".join(sorted(set(note)))))
    print("\nP=personality S=service E=endpoint D=deps H=health M=membership C=control   OK / !! fail / ? undeterminable")
    tot = sum(1 for r in rows.values() if not r.get("unassigned") and not r.get("collect_failed"))
    if un: print("fabric identity unattested on %d of %d nodes (no kernel record of the last fabric write)" % (un, tot))
    else:  print("fabric identity attested on all %d nodes by the kernel's last-write record (name-level; build-ID register pending)" % tot)
    ms = [(n, r) for n, r in rows.items() if "C" in r and not r.get("C_na")]
    if ms: print("control: %d/%d master hosts eligible to take over (%s)" % (
        sum(1 for _, r in ms if r.get("C") is True), len(ms),
        ", ".join("%s:%s" % (n, "ok" if r.get("C") is True else ("?" if r.get("C") is None else "NO")) for n, r in ms)))

if __name__ == "__main__": main()
