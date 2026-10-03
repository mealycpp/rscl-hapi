#!/usr/bin/env python3
"""HAPI-ATTEST-VERIFY: the consumer's side of flight-log attestation. Reads only files; touches no board unless asked.
  python3 tools/attest_verify.py $HAPI_STATE/streams/produce-<run>.json [--log LOG.bin] [--verify-sig NODE] [--json out.json]
For every window the producer pushed:
  delivered?      a result file exists (else: not delivered -> a GAP in the attested sequence)
  leaves          every stored leaf input (32-byte chunks) recomputed on the Ascon-CXOF128 twin == the digests the board returned
  root            the Merkle root recomputed on the SHAKE-256 twin from those digests == the root the board returned
  signed          the signature stage signed exactly that root (msg == root) and carries every signature field
  records         with --log: the window's chunks recomputed from the ORIGINAL log bytes == the chunks that were attested
                  (change one byte of one attested record and its window is reported as a MISMATCH)
  signature       with --verify-sig NODE: the signature verified on a board of the signing role through HAPI's own verify path
Verdict per window: VERIFIED | MISMATCH(<what>) | GAP. Summary: windows, verified, mismatches, gaps, first/last window time."""
import json, os, sys, collections
H = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); sys.path.insert(0, os.path.join(H, "hapid"))
import cxof_twin, shake_twin
STATE = os.environ.get("HAPI_STATE", "/var/lib/hapi")
SIG_FIELDS = ("leaf", "md_hex", "sig_hex", "auth_hex")

def tree_root(leaves, iters=1):
    lv = list(leaves)
    while len(lv) > 1:
        nx = [shake_twin.golden({"mode": 1, "iters": int(iters or 1), "a_hex": lv[i], "b_hex": lv[i + 1]}) for i in range(0, len(lv) - 1, 2)]
        lv = nx + ([lv[-1]] if len(lv) % 2 else [])
    return lv[0]

def main(argv):
    if not argv: print(__doc__); return 2
    P = json.load(open(argv[0])); opt = lambda k, d=None: argv[argv.index(k) + 1] if k in argv else d
    log = opt("--log"); vnode = opt("--verify-sig"); outj = opt("--json")
    wins = P.get("windows") or [{"i": i, "job": j} for i, j in enumerate(P["jobs"])]
    exp_chunks = {}
    if not P.get("flightlog") or not P.get("windows"):
        print("%s is not a flight-log run with a window map (produced by hapi flightlog after Sep 24); nothing to verify" % argv[0]); return 2
    if log:
        import produce_flightlog as F
        types = set(P.get("types") or []); K = int(P.get("K", 60))
        recs = [x for x in F.records(log) if x[0] is not None and (not types or x[1].upper() in types)]
        tpl = json.load(open(P["template"])); leaves = sorted(k for k in tpl["input"] if k.startswith("d"))
        for i in range(0, len(recs) - K + 1, K):
            grp = recs[i:i + K]; jobs = []
            for t, n, r in grp: jobs += [[c, "fl:%s" % n] for c in F.chunks(r)]
            per = {k: [] for k in leaves}
            for j, jb in enumerate(jobs): per[leaves[j % len(leaves)]].append(jb)
            exp_chunks[i // K] = per
    rows = []; tally = collections.Counter()
    for w in wins:
        i, jid = w["i"], w.get("job"); rec = {"window": i, "job": jid, "t_us": w.get("t_us")}
        if not jid: rec["verdict"] = "GAP(refused at the door)"; rows.append(rec); tally["gap"] += 1; continue
        rp = os.path.join(STATE, "results", "%s.json" % jid)
        if not os.path.exists(rp): rec["verdict"] = "GAP(not delivered)"; rows.append(rec); tally["gap"] += 1; continue
        R = json.load(open(rp)); prov = R["provenance"]["nodes"]; res = R["result"]; bad = []
        digests = []
        for k in sorted(x for x in res if x.startswith("d")):
            inp = (prov.get(k) or {}).get("input"); out = (res.get(k) or {}).get("res")
            if inp is None or out is None: bad.append("%s:no input/result" % k); continue
            if cxof_twin.check(inp, out): bad.append("%s:leaf digest" % k)
            if exp_chunks and exp_chunks.get(i) is not None and [list(x) for x in inp] != [list(x) for x in exp_chunks[i].get(k, [])]: bad.append("%s:records" % k)
            digests += list(out)
        t_in = (prov.get("t") or {}).get("input") or {}; root = (res.get("t") or {}).get("root_hex")
        if root is None: bad.append("t:no root")
        else:
            leaves_in = t_in.get("leaves") if isinstance(t_in, dict) else None
            if leaves_in is not None and list(leaves_in) != digests: bad.append("t:leaves != leaf digests")
            if tree_root(leaves_in if leaves_in is not None else digests, (t_in.get("iters", 1) if isinstance(t_in, dict) else 1)) != root: bad.append("t:root")
        s_in = (prov.get("s") or {}).get("input") or {}; sig = res.get("s") or {}
        if not sig: bad.append("s:no signature")
        else:
            if s_in.get("msg_hex") != root: bad.append("s:signed message != root")
            if any(f not in sig for f in SIG_FIELDS): bad.append("s:signature fields")
            if vnode:
                try:
                    import execute, verdict
                    man, _ = execute.evidence()
                    ok, ms = execute.verify_cross(man, {"graph": {"nodes": {"s": {"in": s_in}}}}, None, s_in, sig, vnode)
                    if not ok: bad.append("s:signature invalid on %s" % vnode)
                    rec["sig_verify_ms"] = ms
                except Exception as e: bad.append("s:verify error %r" % (e,))
        rec["verdict"] = "VERIFIED" if not bad else "MISMATCH(%s)" % ";".join(bad); rec["verified_by_hapi"] = R["provenance"].get("verified")
        rows.append(rec); tally["verified" if not bad else "mismatch"] += 1
    n = len(rows); ts = [r["t_us"] for r in rows if r.get("t_us")]
    print("ATTESTATION %s: %s  K=%s  types=%s" % (P["run"], os.path.basename(P.get("flightlog", "?")), P.get("K"), ",".join(P.get("types") or []) or "all"))
    print("  windows %d  verified %d  mismatch %d  gaps %d%s" % (n, tally["verified"], tally["mismatch"], tally["gap"], ("  log time %.1f s .. %.1f s" % (ts[0] / 1e6, ts[-1] / 1e6)) if ts else ""))
    print("  checks: leaf digests (Ascon-CXOF128 twin), Merkle root (SHAKE-256 twin), signed message == root, signature fields%s%s"
          % (", records vs the original log" if log else "", (", signature verified on %s" % vnode) if vnode else ""))
    for r in rows:
        if r["verdict"] != "VERIFIED": print("  window %4s  %s  %s" % (r["window"], r.get("job") or "-", r["verdict"]))
    if outj: json.dump({"run": P["run"], "summary": dict(tally), "windows": rows}, open(outj, "w"), indent=1)
    return 0 if tally["mismatch"] == 0 else 1

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
