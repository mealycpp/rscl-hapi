#!/usr/bin/env python3
"""Audit a finished window: re-derive each claim from the stored results, on boards of the auditor's choosing.
  hapi audit <job> [template.json]     hapi audit random [template.json]
Checks: result ids; root recomputed from the recorded leaves on another khnum board; signature verified on the OTHER AUP
(fresh root_leaf there); ledger records present and consistent; latency and deadline arithmetic; placement matches provenance.
The template supplies only the signing parameters (seed/bits/h) the job used; everything else comes from the record."""
import sys as _sys, os as _os; _sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".")); import cfg
import hashlib, json, os, random, re, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import execute, ingest, ledger, verdict, blackbox

def natural(k): return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", k)]


def _provides(man, rows, fn, exclude=()):
    """READY nodes whose role declares an implementation of fn -- no role name appears in HAPI's core."""
    import assure as _as
    out = []
    for n, a in (man.get("assignments") or {}).items():
        if n in exclude or not rows.get(n, {}).get("ready"): continue
        try:
            if fn in (_as.catalog(a["role"]).get("functions") or {}): out.append(n)
        except Exception: pass
    return out

def _entry(man, node, impl, fn=None):
    """The catalog entry an implementation came from (for result_key, request_key, software_twin, min_gap_ms)."""
    import assure as _as
    try:
        c = _as.catalog((man.get("assignments") or {})[node]["role"])
        for f, impls in (c.get("functions") or {}).items():
            if fn and f != fn: continue
            for e in impls:
                if e.get("impl") == impl: return e
    except Exception: pass
    return {}

def audit_one(argv):
    if not argv: print(__doc__); return 2
    jid = argv[0]; tpl = json.load(open(argv[1] if len(argv) > 1 else os.path.join(execute.ROOT, "jobs", "examples", "window8.json")))
    if jid == "random":
        S = ingest.streams(1); done = [r["job"] for r in (S[0]["jobs"] if S else []) if r.get("status") == "DONE"]
        if not done: print("no finished window to audit"); return 1
        jid = random.choice(done)
    p = cfg.STATE + "/results/%s.json" % jid
    if not os.path.exists(p): print("AUDIT %s: no result file (the window did not finish DONE)" % jid); return 1
    D = json.load(open(p)); P = D["provenance"]; R = D["result"]; rec = ingest.lookup(jid) or {}
    if not rec.get("cut"):
        for st in ingest.streams(50):
            for r in st["jobs"]:
                if r.get("job") == jid: rec = r
    skipped = []
    def nc(name, why): skipped.append(name); print("  %-34s NOT CHECKABLE  %s" % (name, why), flush=True)
    man, rows = execute.evidence(); checks = []
    def ck(name, ok, detail=""): checks.append((name, bool(ok), detail)); print("  %-34s %s  %s" % (name, "PASS" if ok else "FAIL", detail), flush=True)
    print("AUDIT %s  (%d stages, cut %s)" % (jid, len(P["nodes"]), {k: v["node"] for k, v in P["nodes"].items()}), flush=True)
    # 1. result ids
    bad = [k for k in P["nodes"] if hashlib.sha256(json.dumps(R[k], sort_keys=True).encode()).hexdigest() != P["nodes"][k].get("result_sha256")]
    ck("result ids match stored results", not bad, "mismatch: %s" % bad if bad else "%d stages" % len(P["nodes"]))
    # 2. root recomputed elsewhere
    G = (rec.get("graph") or {}); leaves = sorted([a for a, b in (G.get("edges") or []) if b == "r" and a in R], key=natural)
    if not leaves and "r" in R: nc("root recomputed on another board", "job predates recorded graphs")
    if leaves and "r" in R:
        concat = "".join(R[a]["res"][0] for a in leaves); used = {P["nodes"]["r"]["node"], P["nodes"]["r"].get("verifier")}
        cands = _provides(man, rows, (rec.get("graph") or {}).get("nodes", {}).get("r") or "hash", exclude=used)
        if cands:
            n = random.choice(cands); host = verdict.host_of(man, n); port = execute._port(man, n)[0]
            if len(concat) != 64:   # a khnum lane hashes exactly 32 B: this root never covered all its leaves
                ck("root commits all leaves", False, "root input is %d B but a khnum lane hashes 32 B -- the recorded root covers only the first leaf (window8 before the input guard)" % (len(concat) // 2))
            else:
                resp, ms = verdict.txn(host, port, {"jobs": [[concat, "hapi-root"]]}, timeout=20)
                got = (resp.get("res") or [None])[0]; ck("root recomputed on another board", got == R["r"]["res"][0], "%s: %s vs recorded %s (%d leaves, %.0f ms)" % (n, (got or "?")[:12], R["r"]["res"][0][:12], len(leaves), ms))
        else: ck("root recomputed on another board", False, "no third khnum board READY")
    # 3. signature verified on the other AUP
    if "s" in R and "s" in P["nodes"]:
        signer = P["nodes"]["s"]["node"]; other = _provides(man, rows, "verify", exclude={signer})
        sp = tpl["graph"]["nodes"]["s"]["in"]; sign_input = {k: sp[k] for k in ("seed_hex", "bits", "h")}
        if other:
            v, ms = execute.verify_cross(man, tpl, signer, sign_input, R["s"], other[0])
            ck("signature verified on the other AUP", v, "%s verifies %s's signature: %s (%.0f ms)" % (other[0], signer, v, ms))
        elif rows.get(signer, {}).get("ready"):
            v, ms = execute.verify_cross(man, tpl, signer, sign_input, R["s"], signer)
            ck("signature verified (same AUP, not independent)", v, "other AUP not READY now; %s re-verified its own signature: %s (%.0f ms)" % (signer, v, ms))
        else: nc("signature verified", "no AUP READY to verify right now")
    # 3a. khnum lane stages against the Ascon-CXOF128 reference (NIST SP 800-232) -- independent of every board
    import cxof_twin
    kv = [k for k, v in P["nodes"].items() if _entry(man, v.get("node"), v.get("impl")).get("software_twin") == "cxof128_32"
          and isinstance(v.get("input"), list) and isinstance(R.get(k), dict) and R[k].get("res")]
    if kv:
        badk = {k: cxof_twin.check(P["nodes"][k]["input"], R[k]["res"]) for k in kv}; badk = {k: x for k, x in badk.items() if x}
        ck("khnum stages match the CXOF128 reference", not badk, ("mismatch: %s" % badk) if badk else "%d stage(s), %d jobs, spec-exact" % (len(kv), sum(len(P["nodes"][k]["input"]) for k in kv)))
    else: nc("khnum stages match the CXOF128 reference", "no recorded khnum inputs in this window")
    # 3b. aten wave stages against the SHAKE-256 software twin (bit-exact with the lanes)
    import shake_twin
    for k, v in P["nodes"].items():
        if v.get("impl") == "wave_tree" and v.get("input"):
            lv = list(v["input"]["leaves"])
            while len(lv) > 1: lv = [shake_twin.golden({"mode": 1, "iters": 1, "a_hex": lv[i], "b_hex": lv[i + 1]}) for i in range(0, len(lv) - 1, 2)] + ([lv[-1]] if len(lv) % 2 else [])
            ck("aten tree matches the software twin", lv[0] == R[k]["root_hex"], "%s: %s vs %s (%d leaves)" % (k, lv[0][:12], R[k]["root_hex"][:12], len(v["input"]["leaves"])))
    wv = [k for k, v in P["nodes"].items() if v.get("impl") == "wave" and v.get("input")]
    if wv:
        bad = {k: shake_twin.check_wave(P["nodes"][k]["input"]["jobs"], R[k]["results_hex"]) for k in wv}; bad = {k: v for k, v in bad.items() if v}
        ck("aten stages match the software twin", not bad, ("mismatch: %s" % bad) if bad else "%d wave stage(s), %d jobs" % (len(wv), sum(len(P["nodes"][k]["input"]["jobs"]) for k in wv)))
    # 4. ledger
    L = [r for r in ledger.records() if r.get("job") == jid or (r.get("job") or "").startswith(jid + ".")]
    jobs = {r.get("gnode"): r for r in L if r.get("kind") == "job" and r.get("gnode")}
    miss = [k for k in P["nodes"] if k not in jobs or jobs[k].get("result_sha") != P["nodes"][k].get("result_sha256") or jobs[k].get("node") != P["nodes"][k]["node"]]
    gr = [r for r in L if r.get("kind") == "graph"]
    ck("ledger holds one job record per stage", not miss and gr and gr[-1].get("status") == "DONE", "missing/inconsistent: %s" % miss if miss else "%d records, graph=%s" % (len(L), gr[-1].get("status") if gr else None))
    # 5. latency and deadline arithmetic
    fin = max(v.get("finished_at") or 0 for v in P["nodes"].values()); t_in = rec.get("t_in") or rec.get("t")
    if not (t_in and rec.get("latency_s") is not None): nc("latency re-derived from timestamps", "no door timestamp/latency on record"); nc("deadline verdict consistent", "no latency on record")
    if t_in and rec.get("latency_s") is not None:
        lat = round(fin - t_in, 2); dl = rec.get("deadline_s")
        ck("latency re-derived from timestamps", -0.02 <= rec["latency_s"] - lat <= 0.5, "%.2f s to last stage vs %.2f s recorded (recorded includes release + record write); deadline %s -> met=%s" % (lat, rec["latency_s"], dl, rec.get("met")))
        ck("deadline verdict consistent", rec.get("met") == (rec.get("verified") is not False and (dl is None or rec["latency_s"] <= float(dl))))
    # 6. placement vs provenance
    cut = rec.get("cut") or {}
    if cut: ck("placement matches provenance", all(cut.get(k, "").split("/")[0] == v["node"] for k, v in P["nodes"].items()))
    else: nc("placement matches provenance", "no job record found")
    # 7. every stage self-tested before dispatch, every stage cross-checked
    ck("self-test before every stage", all((v.get("pre_dispatch_golden") or {}).get("ok") for v in P["nodes"].values()))
    ck("cross-check on every stage", all(v.get("verified") is True and v.get("verifier") for v in P["nodes"].values()), "; ".join("%s:%s" % (k, v.get("verified")) for k, v in P["nodes"].items() if v.get("verified") is not True))
    n_ok = sum(1 for _, ok, _ in checks if ok)
    verdict_ = "DISCREPANCY" if n_ok < len(checks) else ("CLEAN (partial: %d not checkable)" % len(skipped) if skipped else "CLEAN")
    print("AUDIT %s: %d/%d checks passed, %d not checkable -> %s" % (jid, n_ok, len(checks), len(skipped), verdict_), flush=True)
    blackbox.log("AUD", jid, "CLEN" if n_ok == len(checks) and not skipped else ("PART" if n_ok == len(checks) else "DISC"), n_ok, len(checks), ",".join(n for n, ok, _ in checks if not ok))
    try:
        with open(ALOG, "a") as f: f.write(json.dumps({"t": time.time(), "job": jid, "verdict": verdict_.split(" ")[0], "partial": bool(skipped), "passed": n_ok, "total": len(checks),
                                                      "not_checkable": skipped, "failed": [n for n, ok, _ in checks if not ok]}, sort_keys=True) + "\n")
    except Exception: pass
    return 0 if n_ok == len(checks) else 1

ALOG = cfg.STATE + "/audits.jsonl"
def _log():
    try: return [json.loads(l) for l in open(ALOG)]
    except Exception: return []

def main(argv):
    if argv[:1] == ["sample"]:
        k = int(argv[1]) if len(argv) > 1 else 3; seen = set(r["job"] for r in _log()); pool = []
        for st in ingest.streams(5):
            pool += [r["job"] for r in st["jobs"] if r.get("status") == "DONE" and r.get("job") not in seen and os.path.exists(cfg.STATE + "/results/%s.json" % r.get("job"))]
        if not pool: print("AUDIT sample: nothing new to audit"); return 0
        for j in random.sample(pool, min(k, len(pool))): audit_one([j] + argv[2:3])
        return 0   # discrepancies are findings in the log, not a service failure
    if argv[:1] == ["log"]:
        L = _log(); c = sum(1 for r in L if r["verdict"] == "CLEAN" and not r.get("partial")); pa = sum(1 for r in L if r["verdict"] == "CLEAN" and r.get("partial")); d = sum(1 for r in L if r["verdict"] != "CLEAN")
        print("AUDIT LOG: %d windows audited -- %d clean, %d clean-partial, %d discrepancy" % (len(L), c, pa, d))
        for r in L[-int(argv[1]) if len(argv) > 1 else -10:]:
            print("  %s  %-10s %-12s %d/%d%s" % (time.strftime("%H:%M:%S", time.localtime(r["t"])), r["job"], r["verdict"] + (" (partial)" if r.get("partial") else ""), r["passed"], r["total"],
                                                 ("  failed: " + ", ".join(r["failed"])) if r.get("failed") else ""))
        return 0
    return audit_one(argv)

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
